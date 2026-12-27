---
name: adding-summarize-button
description: Adds or changes the per-news "Summarize" button in the NewsRoom web grid (button, API endpoint, summarizer, cache) and guarantees every summary is at most 110 words. Use when asked for summaries, a summarize or TL;DR button on news rows, or to change the summary length, wording or model.
---

# Adding the Summarize button

Every summary must be **110 words or fewer**. A model cannot be trusted to count (it works in tokens, and `max_tokens` cuts mid-sentence), so the limit is enforced in code, in layers, and then checked by a script. Do not tell the user the limit holds until step 7 passes.

Where things live: `newsroom/summarize.py` (limit, summarizer, page text), `newsroom/web.py` (`POST /api/summarize`), `newsroom/storage.py` (`summaries` table), `newsroom/static/index.html` (button), `tests/test_summarize.py`.

## Workflow

Copy this checklist and tick it off in order:

```
- [ ] 1. Limit holds for hostile input:  python ${CLAUDE_SKILL_DIR}/scripts/check_words.py --self-test
- [ ] 2. Source text: article page, else feed excerpt, else none
- [ ] 3. Summarizer with the layered limit (below)
- [ ] 4. Endpoint: JSON POST {uid}, cached, failures not cached
- [ ] 5. Button, following the UX rules (below)
- [ ] 6. Tests:  python -m pytest tests/test_summarize.py -q
- [ ] 7. Real data:  python ${CLAUDE_SKILL_DIR}/scripts/check_words.py   (exit 0 = OK; on FAIL fix and rerun from step 1)
```

Run the scripts, do not read them. `check_words.py --text "..."` counts one text.

### 2. Source text
Never summarize the headline alone: with no readable text the endpoint answers `no_text` and the button says so plainly. Fetch only public `http(s)` URLs (the URL comes from a feed). Aggregator links (Google News) are redirect pages with no article text, so expect `no_text` for them.

### 3. The layered limit (every layer stays)
1. The prompt asks for `TARGET_WORDS` (80% of the limit), so ordinary overshoot still fits.
2. `max_tokens` is a backstop only. Keep it generous: Hebrew takes more tokens per word.
3. Count with `word_count()` (whitespace-separated, as `wc -w`). Over the limit: retry once, telling the model its own count and asking for `RETRY_WORDS`.
4. `fit()` trims what is still too long, at a sentence end if it keeps half the limit, else with `…`.
5. `Summary` raises if built above the limit, so nothing longer can be stored or shown.

Change the limit in `MAX_WORDS` only; the other numbers derive from it. Without an API key the summary is the opening sentences (`lead_summary`) and is labelled that way.

### 5. Button rules
- Put it inline in the row it acts on. Label it with the action ("Summarize"), not "AI".
- Answer within ~100 ms: disable the button, show "Summarizing…" and set `aria-busy` before the request returns.
- One request per item at a time: use `aria-disabled` and a guard in the click handler, not `disabled`. A disabled button drops keyboard focus when the grid is rebuilt. When a summary exists the button toggles "Show summary" / "Hide summary".
- Failure: one plain sentence and "Try again", never a status code.
- Under the text show `N words (limit 110) · who wrote it · machine-generated: check the original`.
- The grids are rebuilt on every refresh: keep summary state keyed by uid and restore keyboard focus via `data-key`.

The research behind these rules, with sources, is in [reference/button-ux.md](reference/button-ux.md). Read it before changing the button's behaviour.
