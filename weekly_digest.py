#!/usr/bin/env python3
"""
Weekly Life-Science / Biotech / Biomedical-Engineering digest.

Pulls the last 7 days of papers, preprints and industry news from free RSS
feeds, asks Gemini (free tier) to pick and summarize the important items,
and emails the result. Designed to run once a week on GitHub Actions.

Required environment variables (set as GitHub Actions secrets):
    GEMINI_API_KEY   - from https://aistudio.google.com/apikey
    SMTP_HOST        - e.g. smtp.gmail.com
    SMTP_PORT        - e.g. 465 (SSL) or 587 (STARTTLS)
    SMTP_USER        - your email login
    SMTP_PASS        - app password (NOT your normal password)
    EMAIL_FROM       - sender address (usually == SMTP_USER)
    EMAIL_TO         - where to send the digest

Optional:
    GEMINI_MODEL     - defaults to "gemini-2.5-flash"
    DAYS_BACK        - defaults to 7
"""

import os
import re
import sys
import smtplib
import datetime as dt
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import requests
import feedparser
from google import genai
from google.genai import types

# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------

DAYS_BACK = int(os.environ.get("DAYS_BACK", "7"))
MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")

# Target mix: ~65% academic, ~35% industry. This is enforced two ways -
#   1. the academic pool is fed more slots per feed (PER_FEED_CAP below), and
#   2. the editor prompt is told to keep roughly a 65/35 split.
# Each feed section carries its own per-feed cap so the input pool is already
# weighted before the model ever sees it.
PER_FEED_CAP = {
    "academic": 10,   # more slots -> more academic items in the pool
    "industry": 6,
}

# Feeds grouped by section. Add/remove freely - a broken feed is just skipped.
# "weight" tags the section as academic or industry for the cap above.
FEEDS = {
    "Papers & Preprints": {
        "weight": "academic",
        "feeds": [
            ("bioRxiv - Bioengineering",
             "https://connect.biorxiv.org/biorxiv_xml.php?subject=bioengineering"),
            ("bioRxiv - Synthetic Biology",
             "https://connect.biorxiv.org/biorxiv_xml.php?subject=synthetic_biology"),
            ("bioRxiv - Systems Biology",
             "https://connect.biorxiv.org/biorxiv_xml.php?subject=systems_biology"),
            ("arXiv - Quantitative Biology",
             "https://rss.arxiv.org/rss/q-bio"),
            ("Nature Biotechnology",
             "https://www.nature.com/nbt.rss"),
            ("Nature Biomedical Engineering",
             "https://www.nature.com/natbiomedeng.rss"),
            ("Nature Methods",
             "https://www.nature.com/nmeth.rss"),
        ],
    },
    "Industry, Startups & News": {
        "weight": "industry",
        "feeds": [
            ("Fierce Biotech", "https://www.fiercebiotech.com/rss/xml"),
            ("BioPharma Dive", "https://www.biopharmadive.com/feeds/news/"),
            ("Endpoints News", "https://endpts.com/feed/"),
        ],
    },
}

HEADERS = {"User-Agent": "weekly-biotech-digest/1.0 (+github actions)"}

# --------------------------------------------------------------------------
# Fetching
# --------------------------------------------------------------------------


def entry_date(entry):
    """Best-effort UTC datetime for a feed entry, or None."""
    for key in ("published_parsed", "updated_parsed"):
        t = entry.get(key)
        if t:
            return dt.datetime(*t[:6], tzinfo=dt.timezone.utc)
    return None


def clean(text, limit=400):
    """Strip HTML tags / whitespace and truncate."""
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def fetch_feed(name, url, cutoff, limit):
    """Return a list of recent item dicts from one feed. Never raises."""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=25)
        resp.raise_for_status()
        parsed = feedparser.parse(resp.content)
    except Exception as exc:  # noqa: BLE001 - we want to keep going
        print(f"  ! skipped {name}: {exc}", file=sys.stderr)
        return []

    items = []
    for entry in parsed.entries[:limit]:
        when = entry_date(entry)
        # Keep if recent, or if the feed gives no date at all (assume recent).
        if when is not None and when < cutoff:
            continue
        title = clean(entry.get("title", ""), 250)
        if not title:
            continue
        items.append({
            "source": name,
            "title": title,
            "link": entry.get("link", ""),
            "summary": clean(entry.get("summary", "")),
            "date": when.date().isoformat() if when else "",
        })
    print(f"  - {name}: {len(items)} recent item(s)")
    return items


def collect():
    """Gather, dedupe and cap items across all feeds."""
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=DAYS_BACK)
    sections = {}
    seen = set()
    for section, conf in FEEDS.items():
        print(f"[{section}]")
        limit = PER_FEED_CAP.get(conf["weight"], 8)
        bucket = []
        for name, url in conf["feeds"]:
            for item in fetch_feed(name, url, cutoff, limit):
                key = re.sub(r"[^a-z0-9]", "", item["title"].lower())[:60]
                if key in seen:
                    continue
                seen.add(key)
                bucket.append(item)
        sections[section] = bucket
    return sections


# --------------------------------------------------------------------------
# Summarize with Gemini
# --------------------------------------------------------------------------

SYSTEM_PROMPT = """You are the editor of a weekly briefing for a reader who \
works in life-science engineering, biotechnology and biomedical engineering. \
You receive a raw, unfiltered list of this week's papers, preprints and \
industry news. Your job is to turn it into a sharp, skimmable digest.

Rules:
- Select only the genuinely notable items. Quality over quantity. It is fine \
to include fewer if the week was quiet.
- Weight the digest roughly 65% academic / 35% industry. Concretely, aim for \
about 6 items under "Notable Papers & Preprints" and about 3 under "Startups, \
Funding & Industry". Treat the papers/preprints section as the heart of the \
briefing.
- Organize into exactly these three sections, in this order, using <h2> tags:
    "Notable Papers & Preprints", "Startups, Funding & Industry", \
"Hot Topics & Trends".
- "Hot Topics & Trends" should be your 2-4 sentence synthesis of the themes \
running through the week's items - not a list of links.
- For each item in the first two sections: one line on what it is, one line on \
why it matters.
- Prefer platform / methods / capability advances over incremental results.
- Skip anything off-topic, duplicated, or low-signal.
- Be concrete and specific; never pad.

Output: a clean HTML fragment only (no <html>, <head> or <body> tags). \
Use <h2> for section headers, <p> for the trends synthesis, and for each item \
use this shape:
<p><strong><a href="LINK">Title</a></strong><br>
<em>Source</em> - what it is. Why it matters.</p>
Do not wrap the output in code fences."""


def build_input(sections):
    lines = []
    for section, items in sections.items():
        lines.append(f"=== {section} ===")
        if not items:
            lines.append("(no items this week)")
        for it in items:
            lines.append(
                f"- TITLE: {it['title']}\n"
                f"  SOURCE: {it['source']} | DATE: {it['date']}\n"
                f"  LINK: {it['link']}\n"
                f"  SNIPPET: {it['summary']}"
            )
        lines.append("")
    return "\n".join(lines)


def summarize(sections):
    raw = build_input(sections)
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"],http_options=types.HttpOptions(
        api_version="v1beta",
    ),)
    resp = client.models.generate_content(
        model=MODEL,
        contents=raw,
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            temperature=0.3,
        ),
    )
    html = (resp.text or "").strip()
    # Strip stray code fences just in case the model adds them.
    html = re.sub(r"^```[a-z]*\n?|\n?```$", "", html).strip()
    return html


# --------------------------------------------------------------------------
# Email
# --------------------------------------------------------------------------

EMAIL_CSS = """
  body{font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;
       color:#1a1a1a;line-height:1.5;max-width:640px;margin:0 auto;padding:24px}
  h1{font-size:20px;margin:0 0 4px}
  h2{font-size:16px;margin:28px 0 8px;padding-bottom:4px;
     border-bottom:2px solid #eee;color:#0b6b5e}
  p{margin:0 0 12px}
  a{color:#0b6b5e}
  .meta{color:#888;font-size:13px;margin-bottom:8px}
  .foot{color:#aaa;font-size:12px;margin-top:32px;border-top:1px solid #eee;
        padding-top:12px}
"""


def make_email(body_html):
    today = dt.date.today().strftime("%B %d, %Y")
    full_html = f"""<html><head><style>{EMAIL_CSS}</style></head><body>
      <h1>Weekly Bio Digest</h1>
      <div class="meta">Life science &middot; Biotech &middot; Biomedical engineering &mdash; {today}</div>
      {body_html}
      <div class="foot">Auto-generated from public RSS feeds and summarized by Gemini.</div>
    </body></html>"""
    plain = re.sub(r"<[^>]+>", "", body_html)
    plain = re.sub(r"\n\s*\n", "\n\n", plain).strip()
    return full_html, plain, today


def send_email(body_html):
    full_html, plain, today = make_email(body_html)
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"Weekly Bio Digest - {today}"
    msg["From"] = os.environ["EMAIL_FROM"]
    msg["To"] = os.environ["EMAIL_TO"]
    msg.attach(MIMEText(plain, "plain", "utf-8"))
    msg.attach(MIMEText(full_html, "html", "utf-8"))

    host = os.environ["SMTP_HOST"]
    port = int(os.environ.get("SMTP_PORT", "465"))
    user = os.environ["SMTP_USER"]
    password = os.environ["SMTP_PASS"]

    if port == 465:
        server = smtplib.SMTP_SSL(host, port, timeout=30)
    else:
        server = smtplib.SMTP(host, port, timeout=30)
        server.starttls()
    with server:
        server.login(user, password)
        server.send_message(msg)
    print(f"Email sent to {os.environ['EMAIL_TO']}")


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------


def main():
    print(f"Collecting items from the last {DAYS_BACK} days...")
    sections = collect()
    total = sum(len(v) for v in sections.values())
    print(f"Collected {total} item(s) total.")

    if total == 0:
        body = ("<p>No new items found in the feeds this week. "
                "The feed list may need updating.</p>")
    else:
        print(f"Summarizing with {MODEL}...")
        body = summarize(sections)

    send_email(body)


if __name__ == "__main__":
    main()
