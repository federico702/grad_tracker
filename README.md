# grad-tracker

Tracks graduate programmes (2027 start) and internships in **Europe** in **trading, quant and macro**
at prop shops, hedge funds, banks, asset managers and central banks.

GitHub Actions scrapes every firm's own careers backend twice a day, keeps only European
early-careers roles, works out which ones are new or closed, and publishes a filterable page on
GitHub Pages (`docs/`). New graduate roles in focus open a GitHub issue, so GitHub emails you.

## How it works

| Piece | What it does |
|---|---|
| `firms.yaml` | The firm list: type, careers URL, which feed(s) to read, programme pages to watch |
| `scraper/adapters.py` | One adapter per job-board system: Greenhouse, Lever, Ashby, Workday, SmartRecruiters, Workable, Recruitee, Pinpoint, Personio, Eightfold, Oracle Recruiting Cloud, Radancy, Oleeo (tal.net), Avature, plus a generic `links` adapter for custom listing pages (optionally rendered in headless Chromium) |
| `scraper/custom.py` | Firms with their own backend (Jane Street's JSON feed, ...) |
| `scraper/watch.py` | Programme-page monitor for schemes that never appear in a feed until they open: reads "applications open / closed / opening soon" wording and records when the page last changed |
| `scraper/classify.py` | Europe filter, graduate vs internship vs insight, function (Trading / Quant / Macro & research / Tech / Other), start year, deadline |
| `scraper/run.py` | Runs every source in parallel, diffs against `data/state.json` (first-seen dates, closed roles), writes `docs/data.json` + `docs/roles.csv`, raises alerts |
| `tools/discover.py` | ATS fingerprinting: loads a careers page in Chromium, records network calls and links, reports which backend it uses |

A source that fails on a given run never wipes its roles: they stay listed (flagged) for up to 14 days.

## Good-citizen rules

- The scraper identifies itself (`grad-tracker/1.0` user agent with a link to this repo) and does not disguise automation.
- HTML pages are only fetched when the site's `robots.txt` allows it; public job-board APIs (Greenhouse, Lever, Workday, ...) are read at a gentle pace.
- If a site refuses automated access (bot protection, rate limits), the source is shown as down. It is not worked around.
  Today that applies to Workday-hosted boards when called from GitHub's servers (Citi, Barclays, PIMCO, Fidelity,
  M&G, Invesco, Wellington, Jain Global) and to a few banks whose sites block automated visitors (BofA, BNP Paribas,
  Societe Generale, UBS, MUFG). Use the programme-watch list or the firms' own alerts for those.

## Adding a firm

1. Add it to `firms.yaml` with its `careers` URL.
2. Run the **discover** workflow (Actions tab → discover → Run workflow, type the firm name).
3. Read `discovery/report.json` and add the source it found, for example
   `- {adapter: greenhouse, token: somefirm}` or `- {adapter: workday, url: https://x.wd3.myworkdayjobs.com/Site}`.

## Email alerts (optional)

Issues already trigger GitHub notification emails. For direct email, add repository secrets
`SMTP_HOST`, `SMTP_PORT` (587), `SMTP_USER`, `SMTP_PASS` (an app password) and `ALERT_TO`.

## Run locally

```
pip install -r requirements.txt && python -m playwright install chromium
python -m scraper.run --only "Optiver,Jane Street" --no-notify --no-write
```
