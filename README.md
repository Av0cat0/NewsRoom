# NewsRoom

Follows Israeli business/hi-tech news and TASE offerings, links every story to the companies and sectors it
touches (directly or indirectly), stores everything in SQLite, shows it in a **web grid** with a suggested
action per story, and emails you when something new appears. One plain Python process, no agents.

## How it works
1. Every 5 minutes (`poll_minutes`) it polls the feeds in `newsroom/config.yaml` plus the TASE offerings API.
2. Each new article is linked to companies/sectors (see below). A story is kept if it touches a TASE company
   or sector, **or** its headline is a clear business event (IPO, M&A, a funding round with an amount) even
   with no TASE link - e.g. a foreign IPO. That one is stored with no links and scored lower. Everything else
   (politics, crime, weather) is dropped.
3. **An email is sent only if that poll found new relevant news** (first seen in this poll and published
   within `fresh_minutes`). The email lists the new items and ends with a **24-hour report** of all
   relevant news grouped by sector. No new news = no email.
4. The first run records what is already in the feeds without emailing.

## The web UI - http://localhost:8765/
- **News grid**: one row per story with time, title (link), company, sector, event, score and advice. Filter by
  text, sector, company, event, source, time window and advice; click a column to sort. New rows appear on their
  own (the page asks every 60 s; the poller adds rows every 5 min) and are highlighted.
- **Archive**: tick a row's checkbox to archive it. It moves to the *Archive* tab and to its own table
  (`archived_articles`); untick it there to restore it. Archived news is not re-added when the feeds repeat it.
- Local only (`127.0.0.1`), no login. Host headers other than localhost are refused and the POST endpoints
  accept JSON only.

## Advice per story
Each stored story gets a suggested action (`buy / sell / avoid / watch`), instruments (tickers, ETFs), the
reasoning, the risks and a confidence. Click the badge in the grid to see it all. Stored in table `advice`.
- **Rules (default, no setup)**: event type + a small word list set the direction; `data/instruments.yaml` maps
  companies and sectors to tickers and ETFs (edit it, and verify every symbol before trading). Example:
  "Nvidia CEO returns" -> bullish -> *consider NVDA + QQQ, XLK*. It only reads wording, so it can miss context
  (who is the target in a deal, whether the news is already priced in).
- **Claude (optional)**: put `ANTHROPIC_API_KEY` in `.env` and Claude writes the advice from the headline and the
  linked companies/sectors (config `advice:`). Capped at `max_llm_per_poll`; any failure falls back to the rules.
  Roughly a cent per story with the default model; `claude-haiku-5-5` is about 40x cheaper.
- Informational only, not personal financial advice. Nothing here knows live prices.

## Run it as a service (Windows)
```powershell
powershell -ExecutionPolicy Bypass -File .\install_service.ps1     # starts at logon, restarts on crash
powershell -ExecutionPolicy Bypass -File .\uninstall_service.ps1   # stop and remove (data is kept)
```
It is a scheduled task running `run_service.ps1` (poller + web UI in one process). The database and log live in
`%USERPROFILE%\.newsroom\`, not in the project, because the project sits in OneDrive and a live SQLite file must
not be synced. `python -m newsroom.main` runs the same thing in a console; `--no-web` polls only.

## Setup
```powershell
pip install -r requirements.txt
copy .env.example .env        # SMTP_USER / SMTP_APP_PASSWORD (Gmail app password) / MAIL_TO / TASE_API_KEY
python -m newsroom.main --test-notify    # sends a test email
python -m newsroom.main --once --dry-run # one poll, prints the email instead of sending
python -m newsroom.main                  # run the service
```

## Which companies and sectors
The company list is **maintained by the project** (table `companies`) - nothing limits the news to it.
- `data/universe.csv` only *seeds* the list (about 110 well-known TASE names with Hebrew/English aliases, sector,
  parent company). It is re-read on start; you never have to edit it.
- **A company named in a headline that is not in the list is added to it**, and the article links to it
  (`companies.origin = 'news'`). Names are found by rules in `newsroom/extract.py`: `X raises $40M`,
  `acquisition of X`, `Acme Ltd`, `חברת X`, `מניית X`, `הנפקת X`, Latin brand names in Hebrew headlines, and so on.
  Weaker patterns only count when the headline is also a business event (IPO, M&A, funding, layoffs...).
- Issuers in the TASE offerings feed are added too (`origin = 'tase_api'`).
- Added companies get a sector when the name or the story makes it obvious, else none. Review what was
  added with `SELECT name_en, sector_id, origin FROM companies WHERE origin <> 'seed'`.
- Limits: a company with a Hebrew and an English name can appear twice; headlines that only name a company
  in passing (no business wording) are not mined; the extractor is rule-based, so odd names get missed
  and the occasional product or person gets through. Fix by editing the row in `companies`.
- `data/sectors.yaml` - sector list, sector keywords (story is about the sector -> *direct*) and macro rules
  (e.g. a Bank of Israel rate decision -> banks, real estate, insurance -> *indirect*).
- Ambiguous names (`לאומי`, `Partner`, `Nova`) only count when the text also talks about markets/companies;
  short all-caps tickers (`NICE`, `ICL`) are case-sensitive.
- Indirect company links: parent <-> subsidiary/holding (news on Matrix also links Formula Systems).

## The database (`newsroom.db`)
`articles`, `companies`, `sectors`, `company_aliases`, `article_companies`, `article_sectors`, `company_news`,
and a view that flattens everything for analysis.

`company_news` has one row per company per article (an article about 3 companies gives 3 rows; a company in
2 articles gives 2 rows), with the article title/url/time, event type, score and the direct/indirect link:
```sql
SELECT company_name, published, relation, event_type, score, title
FROM company_news WHERE company_id='teva' ORDER BY published DESC;
```

```sql
SELECT news_time, entity_name, relation, event_type, score, title
FROM v_news_entities WHERE entity_type='company' AND entity_name LIKE 'Bezeq%' ORDER BY news_time DESC;

SELECT entity_name, COUNT(*) n, ROUND(AVG(score),1) avg_score
FROM v_news_entities WHERE entity_type='sector' AND news_time > date('now','-7 day') GROUP BY 1 ORDER BY n DESC;
```

## Tuning (`newsroom/config.yaml`)
- `email_min_score`: score an item needs to *trigger* an email (25 by default). Everything linked is still
  stored and appears in the 24h report. Set `0` to be emailed for any linked news (noisy on general sites).
- `fresh_minutes`, `report_hours`, `poll_minutes`, `event_weights`, `watchlist` (score boost only, not a filter),
  optional `quiet_hours`, and the `sources` list. Sites that block plain clients are read via Google News RSS.

## TASE offerings
Uses the TASE Data Hub "Public Offerings-Online" product (`datawise.tase.co.il`, `apikey` header, key in
`TASE_API_KEY`). A new company offering shares scores as an IPO, follow-on equity as an offering, bonds lower.
A prospectus moving from draft to final is a new event. This product does not carry general Maya filings.

## Tests
`python -m pytest -q`

Informational tool only - not financial advice.
