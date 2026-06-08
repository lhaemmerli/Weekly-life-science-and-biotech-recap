# Weekly Bio Digest

A zero-cost pipeline that emails you a weekly summary of the most important
papers, preprints, startups and trends in life-science engineering,
biotechnology and biomedical engineering.

It pulls public RSS feeds, asks **Gemini (free tier)** to pick and summarize
the best items, and emails you the result. It runs on **GitHub Actions**, so
there's no server and nothing to keep running.

## How it works

1. A weekly GitHub Actions cron job runs `weekly_digest.py`.
2. The script fetches the last 7 days from the feeds in `FEEDS`.
3. It hands the collected items to Gemini with an editor-style prompt.
4. It emails you a clean HTML digest over SMTP.

Total cost: $0. A weekly run makes ~1 model call, far under the free-tier limits.

## Setup (about 10 minutes)

### 1. Get a free Gemini API key
Go to <https://aistudio.google.com/apikey>, create a key. The free tier covers
the Flash models, which is what this uses.

### 2. Get an email app password
Easiest is Gmail:
- Turn on 2-Step Verification on your Google account.
- Create an **App Password** (Google Account -> Security -> App passwords).
- Use that 16-character password as `SMTP_PASS` (not your normal password).

Gmail SMTP settings: host `smtp.gmail.com`, port `465`.
Any other provider works too — just use its SMTP host/port.

### 3. Put the files in a GitHub repo
Create a new repo and add:
```
weekly_digest.py
requirements.txt
.github/workflows/weekly-digest.yml
```

### 4. Add your secrets
In the repo: **Settings -> Secrets and variables -> Actions -> New repository secret.**
Add each of these:

| Secret           | Example value           |
|------------------|-------------------------|
| `GEMINI_API_KEY` | (your AI Studio key)    |
| `SMTP_HOST`      | `smtp.gmail.com`        |
| `SMTP_PORT`      | `465`                   |
| `SMTP_USER`      | `you@gmail.com`         |
| `SMTP_PASS`      | (your app password)     |
| `EMAIL_FROM`     | `you@gmail.com`         |
| `EMAIL_TO`       | `you@gmail.com`         |

### 5. Test it now
Go to the **Actions** tab -> *Weekly Bio Digest* -> **Run workflow**.
Check your inbox. The run logs show exactly which feeds returned items.

After that it runs automatically every Monday at 13:00 UTC. Change the `cron`
line in the workflow file to reschedule.

## Customizing

- **Topics / sources:** edit the `FEEDS` dict in `weekly_digest.py`. Each entry
  is just `(display_name, rss_url)`. A feed that's down is skipped, not fatal.
- **Academic vs industry mix:** the digest is tuned to ~65% academic / 35%
  industry. Two knobs control it: `PER_FEED_CAP` (how many slots each side gets
  in the input pool) and the item-count guidance in `SYSTEM_PROMPT` (~6 papers
  vs ~3 industry). Adjust both together to re-balance.
- **Editorial style:** edit `SYSTEM_PROMPT` to change sections, item counts, or
  what counts as "important."
- **Time window:** set the `DAYS_BACK` secret (default 7).
- **Model:** set the `GEMINI_MODEL` secret (default `gemini-2.5-flash`).

## Notes

- Feed URLs change occasionally. If one stops returning items, find the
  publisher's current RSS link and swap it in.
- On the Gemini free tier, inputs may be used to improve Google's products.
  Everything here is public papers/news, so that's fine — just don't feed it
  anything private.
