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
- **News grid**: one row per story with time, title (link), company, sector, event, score (1-100) and advice.
  Filter by text, sector, company, event, source, time window and advice; click a column to sort. New rows
  appear on their own (the page asks every 60 s; the poller adds rows every 5 min) and are marked.
- **Archive**: tick a row's checkbox to archive it. It moves to the *Archive* tab and to its own table
  (`archived_articles`); untick it there to restore it. Archived news is not re-added when the feeds repeat it.
- **Automatic archive**: every poll moves news older than 48 h (`auto_archive_hours`, by publish time) to the
  archive. Filtered-out items are not archived, they just age out of view.
- **Highlight**: click the star on a row. It moves to the *Highlighted* grid on the side and stays there past
  48 h. Click the star again to release it: if it is older than 48 h it goes straight to the archive, else back
  to the news grid. Highlighting an archived row, or restoring one that is older than 48 h, puts it in the
  side grid (anywhere else the automatic archive would take it straight back).
- **Summarize** button on every row (all three grids): a summary of at most 110 words, kept after the first click.
- Local only (`127.0.0.1`), no login. Host headers other than localhost are refused and the POST endpoints
  accept JSON only.

## The portfolio board - http://localhost:8765/portfolio
Open it from the menu. The first visit asks for your first instrument; after that you get a board of widgets.
- **Search** (the magnifier at the top right adds an instrument) by Tel Aviv paper number, ticker, or English/Hebrew name. Suggestions come from a list kept in the database
  (about 17,000 US and Tel Aviv shares and funds, refreshed weekly), so typing sends nothing out. Anything not in it can be
  looked up online, or added by hand with your own price. The price loads inside the window that opens; you can
  type it yourself instead of waiting.
- **Currency follows the security**: a paper number is priced in shekels unless the fund itself is priced in a foreign
  currency; `TEVA` is the New York share in dollars and `629014` is the Tel Aviv one in shekels. Totals switch between ILS and USD,
  and past values use each day's exchange rate.
- **Tel Aviv prices per unit are in agorot** (`ag`), as banks quote them, on screen and where you type them. Values, fees,
  gains and what is stored stay in shekels, and so do instruments you add yourself.
- **Customize**: drag widgets by their title, resize them from the edges, remove them, or switch any of the 45 on and off under *Add widget*.
  The layout is saved in the database. Narrow windows show one column and cannot be rearranged.
- **Favourites**: while customizing, press the heart on a widget. Afterwards only your favourites show a heart. They are kept in the database,
  also after a reset of the layout or a new version.
- **Deleting a transaction and resetting the layout** need a one-second hold on the button, until it is full.
- **`?`** next to every metric and column explains what it is, how to read it and how it is calculated. Texts: `newsroom/static/metric-help.js`.
- **Buys and sells**: click a holding's name to add, change or delete them.

**Prices** (free, no key, delayed): Yahoo Finance; then Funder.co.il for Israeli funds Yahoo does not have; then TheMarker for the
last price only. None of these is an official service, so any of them can change or stop: the last good price is then kept and
the board says so. Only tickers and paper numbers are sent to these sites; quantities, amounts and dates stay in the local database.

**Limits**: looking inside funds uses each fund's ten largest holdings. Israeli funds do not publish theirs, so a US ETF on the
same index stands in (`data/fund_proxies.yaml`). Valuation, analyst and dividend-date data is patchy for Tel Aviv shares; a gap
shows as `-`. Beta, correlation and similar measures describe *today's* holdings over the past year.

**Interactive Brokers** (optional, read-only): the board imports your trades from a Flex Query report once a day.
1. In Client Portal go to *Performance & Reports -> Flex Queries* and create an **Activity Flex Query** (XML) with the *Trades* section,
   level of detail *Execution*, and at least: Transaction ID, Asset Class, Symbol, ISIN, Listing Exchange, Currency, Buy/Sell,
   Trade Date, Quantity, Trade Price, IB Commission, IB Commission Currency. Set the period to *Last 365 days*.
2. Enable *Flex Web Service* there to get a token, and note the query's ID.
3. Put `IBKR_FLEX_TOKEN` and `IBKR_FLEX_QUERY_ID` in `.env`, then run `python -m newsroom.portfolio.ibkr` once to check.

Only shares and funds are imported; options, currency trades and cancellations are listed in the log instead. It has been
tested against sample reports only, not a real account. Buys older than the report's period must be added by hand, or
the sales of those shares are refused.

**Importing trades** from anything else. Sending the same trade twice is safe:
```powershell
$trade = @{ source = "ibkr"; rows = @(@{ external_id = "T1"; symbol = "AAPL"; exchange = "NASDAQ"; currency = "USD"; kind = "buy"; date = "2026-01-15"; qty = 3; price = 210.5; fee = 1 }) }
Invoke-RestMethod http://localhost:8765/api/portfolio/import -Method Post -ContentType application/json -Body ($trade | ConvertTo-Json -Depth 4)
```
`isin` or `paper_no` can replace `symbol` + `exchange`. Every row is answered with added, already imported or refused.

Settings are under `portfolio:` in `newsroom/config.yaml`; data is in the `pf_*` tables. Code: `newsroom/portfolio/`. The two libraries
in `newsroom/static/vendor/` (GridStack, Apache ECharts) are local copies with their licences.

## Summaries (at most 110 words)
The button reads the article page (public `http(s)` only), falling back to the feed's own excerpt, and summarizes
that text; with neither it says there is nothing to summarize rather than guess from the headline. It uses the
page's own `<p>` text or its JSON-LD `articleBody`, and does not try to get past sites that refuse automated
readers. Checked on the live feeds: Globes, Geektime, Ynet and Techtime work; Israel Hayom and Times of Israel
answer 403, Maya is a bot-protected app, and everything that reaches us through Google News (Calcalist, JPost,
TheMarker) links to a redirect page with no article text. At the time of writing that is roughly 1 row in 5 that
can be summarized; the feed excerpt kept with each new row (`articles.body`) fills in where a feed carries one.
- **With `ANTHROPIC_API_KEY`**: Claude writes it (config `summarize.model`, default `claude-haiku-5-5`).
- **Without**: the article's opening sentences, labelled as such.
- **The limit** is enforced in code, not left to the model: the prompt asks for 88 words, the answer is counted,
  an overshoot is retried once with its word count fed back, and anything still too long is trimmed at a sentence
  end. A summary object cannot even be built above 110 words (`newsroom/summarize.py`).
- `.claude/skills/adding-summarize-button/` is the Claude Code skill for changing this feature; its checker
  runs against hostile input and against the stored summaries:
  `python .claude/skills/adding-summarize-button/scripts/check_words.py [--self-test]`.

## Advice per story
Each stored story gets a suggested action (`buy / sell / avoid / watch`), instruments (tickers, ETFs), the
reasoning, the risks and a confidence. Click the badge in the grid to see it all. Stored in table `advice`.
- **Rules (default, no setup)**: `newsroom/reading.py` decides whether the headline is good or bad news for a company;
  `data/instruments.yaml` maps companies and sectors to tickers and ETFs (edit it, and verify every symbol before
  trading). Example: "Amazon acquires Decart" -> bullish -> *consider buying AMZN*. Unclear or mixed news, and private
  companies, are `watch`; funds are only ever `watch`. It reads wording, not prices: on headlines it had never seen it
  was right for 19 of 32 `buy` and 4 of 11 `avoid` stories (2026-12-29). The rules are in docs/SDLC.md.
- **Claude (optional)**: put `ANTHROPIC_API_KEY` in `.env` and Claude writes the advice from the headline and the
  linked companies/sectors (config `advice:`). Capped at `max_llm_per_poll`; any failure falls back to the rules.
  Roughly a cent per story with the default model; `claude-haiku-5-5` is about 40x cheaper.
- Informational only, not personal financial advice. Nothing here knows live prices.

## Run it as a service (Windows)
```powershell
powershell -ExecutionPolicy Bypass -File .\deploy.ps1               # put the latest main live (also the first install)
powershell -ExecutionPolicy Bypass -File .\deploy.ps1 -Ref 1a2b3c4  # an earlier version, for example to go back
powershell -ExecutionPolicy Bypass -File .\uninstall_service.ps1    # stop and remove (data is kept)
```
The service is a scheduled task (poller + web UI in one process) that starts at logon and restarts on a crash. It runs from
its own copy of the code, so work in this folder never reaches it until you deploy. In `%USERPROFILE%\.newsroom\`:
- `releases\` - one folder per deployed version, taken from GitHub; `venvs\` - the pinned packages; `repo.git` - the download
- `newsroom.db`, `newsroom.log` - the data. Not in the project, because it sits in OneDrive and a live SQLite file must not be synced
- `source-check.log`, `source-check.json` - what the daily source check found
- `newsroom.before-deploy.db` - a copy of the database from just before the last deploy

Only merged versions are accepted unless you add `-AllowUnmerged`. If the new version does not answer, the previous one is
started again. **After changing `.env` here, deploy again**: each version gets its own copy.

**Daily source check** (optional, needs the `gh` command logged in): `powershell -ExecutionPolicy Bypass -File .\install_source_check.ps1`
after a deploy; `-Remove` stops it. Once a day it tries every news and price source, and opens a GitHub issue for one that is broken:
at once when it fails three times in a few minutes, after three days of "too many requests", or when it works but has had nothing new
for `quiet_days` (in `newsroom/config.yaml`). Nothing is reported twice while its issue is open, or while there is no internet.
Issues are public, so they hold only the source, the kind of failure and dates. Interactive Brokers is not checked: it is private.
`python tools/check_sources.py --dry-run` checks now and only prints.

To try changes without touching the service, run the tests; `python -m newsroom.main` in this folder uses the live database and port.

## Setup
```powershell
pip install --require-hashes -r requirements-dev.lock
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
`archived_articles` (with `reason` = manual or auto), `highlights`, `advice`, `summaries`, and a view that
flattens everything for analysis. Scores are whole numbers from 1 to 100: a story's share of the highest score
the weights allow. A database from before that scale is converted once, on first start.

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
- `email_min_score`: score (1-100) an item needs to *trigger* an email (17 by default, which is what 25 was on
  the old 0-150 scale). Everything linked is still
  stored and appears in the 24h report. Set `0` to be emailed for any linked news (noisy on general sites).
- `fresh_minutes`, `report_hours`, `poll_minutes`, `event_weights`, `watchlist` (score boost only, not a filter),
  optional `quiet_hours`, and the `sources` list. Sites that block plain clients are read via Google News RSS.

## TASE offerings
Uses the TASE Data Hub "Public Offerings-Online" product (`datawise.tase.co.il`, `apikey` header, key in
`TASE_API_KEY`). A new company offering shares scores as an IPO, follow-on equity as an offering, bonds lower.
A prospectus moving from draft to final is a new event. This product does not carry general Maya filings.

## AI harness and toolkit
NewsRoom is developed with Claude Code. The *harness* is what steers and checks the agent; the *toolkit* is what it can call on.
None of it is needed to run the app. The app's own optional Claude features are under *Summaries* and *Advice per story*.

How a change goes from idea to live, and who does what ([all the steps](docs/SDLC.md)):

![Ten steps from plan to watch. The owner approves the plan, the merge and the deploy; the main Claude session does the work; a separate Claude session reviews it; GitHub and local scripts run the checks](docs/sdlc.svg)

**Skills** (`.claude/skills/`): instructions that Claude Code loads by itself when a request matches, or when you type the name.

| Skill | What for | Say, for example |
|---|---|---|
| [`/designing-dashboard`](.claude/skills/designing-dashboard/SKILL.md) | The look of the portfolio board and the news page: widgets, charts, colours, phone view, how prices are written (Tel Aviv ones in agorot), and six ready interactions (toggle squash, hold to confirm, pill glide, expanding search, liquid heart, number pop-in for amounts of money). Has browser checks with invented data | "add a widget with my dividends per company", "the board feels crowded" |
| [`/adding-summarize-button`](.claude/skills/adding-summarize-button/SKILL.md) | The Summarize button and its 110-word limit. Has a word-count check | "make the summaries shorter" |

**Agents, commands, hooks, MCP servers**: none in this project. The review of a pull request is a separate Claude session, started by `tools/review_pr.py`.

**Harness**

| Part | What it does |
|---|---|
| [CLAUDE.md](CLAUDE.md) | Rules and traps, read at the start of every session |
| [docs/SDLC.md](docs/SDLC.md) | The steps from idea to live, what needs the owner's word, the roadmap |
| [evals/](evals/score.py) | 280 real headlines with the right companies; a change that gets fewer right is blocked |
| [evals/score_advice.py](evals/score_advice.py) | 841 real headlines with the right advice (buy, avoid or watch); a change that makes the advice fit less often is blocked |
| [tests/test_faults.py](tests/test_faults.py) | Makes every outside source fail on purpose |
| [tests/test_toolkit.py](tests/test_toolkit.py) | Fails when a skill, agent, hook or workflow is missing from this section, or a skill breaks the format rules |
| [ci.yml](.github/workflows/ci.yml) | Runs `tests`, `evals`, `lint` and `secrets` on every pull request; `main` accepts nothing else |
| [tools/review_pr.py](tools/review_pr.py) | Reviews a pull request with the Claude CLI on this computer (its login, no API key), comments, and sets the `review` check. The reviewer can only read a copy of the code |
| [tools/check_sources.py](tools/check_sources.py) | Tries every news and price source once a day (a Windows task, no AI) and opens an issue in *Backlog* for a broken one. An agent fixes it only after the owner approves it |
| [deploy.ps1](deploy.ps1) | The only way to the live service; returns to the previous version if the new one doesn't start |
| Task board | GitHub issues on the owner's private project board; how it is used is in docs/SDLC.md |

This section changes in the same pull request as the thing it describes.

## Tests and changes
How a change goes from idea to live, and the roadmap: [docs/SDLC.md](docs/SDLC.md).

`python -m pytest -q` and `python -m ruff check .` - GitHub runs both, plus a secret scan, on every pull request; `main` only
accepts pull requests that pass. To change a dependency, edit `requirements.txt` (service) or `requirements-dev.txt` (tools), then:
```powershell
pip install uv
uv pip compile --universal --python-version 3.13 --generate-hashes requirements.txt -o requirements.lock
uv pip compile --universal --python-version 3.13 --generate-hashes requirements-dev.txt -o requirements-dev.lock
```

Informational tool only - not financial advice.
