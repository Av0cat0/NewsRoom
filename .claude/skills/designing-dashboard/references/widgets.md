# Widgets, columns and explanations

Contents: the entry, sizes, building blocks, formatters, charts, columns, explanations, removing or renaming.

## The entry
One object in `WIDGETS` in `portfolio.js`. The key is the widget's id: lower-case letters, digits and `_`, at most 30.

```js
// a number or HTML
cost: { group: "Overview", title: "Cost", size: [3, 2], draw: () => [big(M(H().cost)), note("paid for what you still hold")] },
// a chart: always with its table twin
history: { group: "Performance", title: "Value over time", at: [0, 2, 6, 6], range: true,
  chart: () => lines(P().days, [{ name: "Value", data: P().value, color: series(0) }], { fmt: M }),
  table: () => thin([["Date"], ["Value", 1]], P().days, (i) => [day(P().days[i]), M(P().value[i])]) },
```

| Field | Meaning |
|---|---|
| `group` | Overview, Performance, Allocation, Risk, Income or Holdings |
| `title` | Plain words, at most about 25 letters, no abbreviations ("A bad day", not "VaR 95%") |
| `size: [w, h]` | Added from *Add widget*. `at: [x, y, w, h]` instead puts it on the starter board |
| `range: true` | It follows the period buttons (1M ... All); the period is then shown beside the title |
| `sub()` | A short extra beside the title: a total or a unit |
| `minW` | Smallest width; the default is 2 |
| `draw()` | Returns elements. Or `chart()` (ECharts options) together with `table()` |

Data: `H()` headline, `P()` performance, `A()` allocation, `R()` risk, `I()` income, `D.holdings`, `D.news`. Calculations belong in Python with tests, not in the widget.

## Sizes
12 columns; one row is 56 px, gaps included. Below 760 px the board is one column in reading order.

| Content | Size |
|---|---|
| One number | 3 × 2 |
| Split bar | 4 × 2 to 6 × 3 |
| Bars or a short table | 5 × 5 |
| Line or column chart | 6 × 5 or 6 × 6 |
| Wide table | 12 × 9, with `minW: 4` |

It must also be usable at half its width: long text ends with `…`, tables scroll inside the widget, the page never scrolls sideways.

## Building blocks
`el(tag, props, ...kids)`, `big(text, tone)`, `note(...)`, `enough(text)` for "not enough data", `bars(items, {fmt})`, `split(items)`, `table(cols, rows)`, `thin(...)` (month ends of a long series), `lines(days, list, {...})`, `columns(names, list, {...})`, `tip(...)`, `signed(v, text)` (arrow and tone), `diverge(v, full)` with `inkOn(colour)` for heat maps. Add an option to one of these before writing a new one.

## Formatters
`M(v)` totals currency · `money(v, ccy)` · `price(v, ccy)` · `pct(v)` · `num(v, digits)` · `day(iso)` · `month("2026-12")`. All turn a missing value into `-`. Use `{sign: true}` for changes, `{compact: true}` on axes and in notes, `{sign: false}` for shares of a whole.

## Charts
- In line and column charts `series(0)` is always "You", `series(1)` the benchmark, `css("--rest")` a quiet reference line.
- Fill under a line only when the axis starts at zero.
- One label per month on long date axes (`dateLabels` does this).
- A legend from two series up; none for one.
- Nothing but `chart()` and `table()` may differ between the two views: same rows, same units.

## Columns of the holdings table
`COLUMNS` in `portfolio.js`: `id: [heading, sort value, cell, shown at first]`. Ids start with `c_`. New ones start hidden unless the owner says otherwise. Numbers are right-aligned; empty values sort last.

## Explanations
`HELP` in `metric-help.js`, same id as the widget or column:
- `what`: the idea in one or two sentences, for someone who has never met the term.
- `read` (when useful): how to use it, with what is good or bad and its limits.
- `how` (when calculated): the method in words, and where the data comes from.

No advice to buy or sell. Say so when a figure is rough, late or partly missing.

## Removing or renaming
Ids are stored in the owner's saved layout and favourites. Changing the title is safe; changing the id makes the widget vanish from their board and lose its heart, so ask first. When a widget goes, its `HELP` entry goes too. If the number of widgets changes, update it in `README.md` (*The portfolio board*).
