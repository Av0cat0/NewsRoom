---
name: designing-dashboard
description: Designs and restyles the NewsRoom web pages, above all the portfolio dashboard (widgets, charts, tables, colours, dark mode, layout, phone view, "?" explanations, dialogs, toggles, confirm and heart buttons, option lists, search boxes, animations), and checks the result in a real browser. Use when asked to add, change, move, resize or remove a widget, KPI, chart or table column, to show or hide something on the dashboard or in the holdings table ("can it also show..."), to make the dashboard or the news page look or feel better, clearer, smoother or more modern, to fix something cut off, crowded, misaligned or hard to read, or to review the design, and before editing portfolio.html, portfolio.css, portfolio.js, metric-help.js or the styles in index.html. Do NOT use for how a figure is calculated, price sources, imports, news matching, scoring or deployment when nothing on screen changes, nor for the Summarize button's behaviour (use adding-summarize-button).
---

# Designing the NewsRoom dashboard

The board is for one private investor who wants to understand their money at a glance, not for a trader. Every choice serves that: plain words, few colours, honest charts, nothing that moves without a reason.

**Never call a design change finished before step 5 passes and you have looked at the pictures yourself.** The script finds what is broken; only looking finds what is ugly or confusing.

## Workflow

Copy this checklist and tick it off in order:

```
- [ ] 1. Say in one sentence what the owner should see or do better after the change
- [ ] 2. Look at the current state:  python ${CLAUDE_SKILL_DIR}/scripts/check_board.py
- [ ] 3. Choose the form (table below); read the reference that fits
- [ ] 4. Build it from the existing building blocks
- [ ] 5. Check:  python ${CLAUDE_SKILL_DIR}/scripts/check_board.py --widget ID   (exit 0; on FAIL fix and run again)
- [ ] 6. Open the pictures: light, dark and phone. Fix what looks wrong, back to step 5
- [ ] 7. Tests, then a pull request with what changed on screen (steps in docs/SDLC.md)
```

If the request is open ("make it nicer"), do step 2 first, then propose at most three concrete changes, the best one first, and build after the owner chooses. If the request is specific, build it.

The script needs no network, uses invented holdings and never touches the live service. It takes about 30 seconds. Run it, do not read it.

### Where things live
All in `newsroom/static/`: `portfolio.js` (`WIDGETS`, `COLUMNS`, building blocks), `portfolio.css` (colours and styles), `portfolio.html`, `metric-help.js` (the `?` texts), `interactions.js` and `.css` (how controls feel, both pages), `index.html` (news page, with its own styles inside). The numbers come from `summary()` in `newsroom/portfolio/service.py`.

### 3. Choose the form
| The owner asks | Form | Building block |
|---|---|---|
| How much? | One big number and one short note | `big`, `note` |
| How did it change over time? | Line, at most three lines | `lines` |
| Which is largest? What gained or lost? | Ranked bars | `bars` |
| How is one whole divided (up to six parts)? | One split bar | `split` |
| Amounts per month or year | Columns | `columns` |
| Exact figures, several per row | Table | `table` |

No pies or donuts ("By holding" is the owner's one exception), gauges, 3D, or two scales in one chart.
- Any new chart or colour: load the `dataviz` skill as well. It has the method and the palette check; this skill has the project's values and wins where they differ.
- Adding or changing a widget, column or `?` text: read [references/widgets.md](references/widgets.md).
- Any toggle, confirm or delete button, option list, search or heart button, any amount of money, and any wait for an answer: read [references/interactions.md](references/interactions.md) and use its ready code.
- Colours, spacing, wording, dialogs, phone view, or anything on the news page: read [references/design-system.md](references/design-system.md).

### House interactions
The owner chose how these feel. Use the code in `newsroom/static/interactions.js`; the details are in [references/interactions.md](references/interactions.md).

| Control | What it does |
|---|---|
| Toggle | Squashes when pressed, springs back |
| Confirm button (delete, reset) | Hold to confirm: fills with liquid until the hold is done |
| Option list (periods, currency, tabs) | One pill glides to the new choice |
| Search | The button itself grows into the text box, in place |
| Heart button, when asked for | Fills with liquid when pressed |
| Amount of money | Number pop-in: when the amount changes, its new digits pop in, in place |

After changing their code: `python ${CLAUDE_SKILL_DIR}/scripts/check_interactions.py`

### Rules that are never traded away
- Colours come from the CSS variables, never typed into `portfolio.js`. A new or changed one gets a light and a dark value.
- Text is never in a chart colour. Green and red mean gain and loss only, and always come with a sign or an arrow.
- Missing data shows `-` or a sentence that says what is needed. Never 0, never an empty box.
- Names and headlines go in through `el()` / `textContent`, chart tooltips too (`tip()`). Never `innerHTML`.
- Everything works with a keyboard, and a pop-up never blocks the page.
- No CDN, web fonts or new library without the owner's word.
- The owner's saved layout is theirs: a design change never resets or rearranges it. A new widget goes under *Add widget* (`size`), and on the starter board (`at`) only when the owner asks.

## Examples
**"Add a widget with my dividends per company"**: a ranking, so `bars`. Check that `summary()` has the numbers; if not, add them there with a test. Entry in `WIDGETS` with `size`, text in `HELP`, then steps 5-7.

**"The dashboard feels crowded"**: open request. Pictures first, then up to three proposals, such as a smaller starter board, shorter notes or fewer columns shown at first. Wait for the choice.

**"This title is cut off on my phone"**: a defect. Reproduce it with the script, fix it, and look at the other widgets in the phone picture too.

**"Let me remove a holding"**: a confirm button, so `holdToConfirm` with "Hold to delete", in the holding's dialog.

**"Show my gain for the chosen period"**: an amount that changes with the period, so `bigM`, which is `big` with the pop-in. The percentage beside it just changes.

## Troubleshooting
| The script says | Cause and fix |
|---|---|
| `Playwright is missing` | `python -m pip install playwright`. It uses the Edge that is already installed |
| `could not be drawn` | The widget threw an error; the `console:` line above it gives the place in `portfolio.js` |
| `shows undefined` / `NaN` | A missing value got past the formatters. Use `M`, `pct`, `num`, `day`: they turn missing into `-` |
| `no explanation in metric-help.js` | Every widget and column needs an entry in `HELP` with the same id |
| `overlap on the starter board` | Two `at` places collide. `at` is `[x, y, width, height]` in 12 columns |
| `preparing the board failed` | The app's API changed, not the design. Update `start_server` in the script |
| `toggle without squash`, `option list without ...`, `confirm button without hold` | A control doesn't follow [references/interactions.md](references/interactions.md) |
| `amount without pop-in` | An amount of money is put in as plain text. Use `bigM` or `amount` |
| `asks another site for` | Something loads from the internet. Put a local copy in `static/vendor/` or drop it |

When the owner corrects a design, add the lesson to the matching reference file in the same pull request, so it isn't repeated.
