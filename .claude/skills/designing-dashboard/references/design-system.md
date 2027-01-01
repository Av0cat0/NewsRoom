# The look of NewsRoom

Contents: colours, chart palette, type and spacing, wording, Hebrew, controls and pop-ups, phone, news page, lessons so far.

## Colours
CSS variables at the top of `portfolio.css`, with a second set for dark mode (it follows the system setting). `index.html` holds its own copy of the shared ones: change a shared colour in both files.

| Variable | For |
|---|---|
| `--bg`, `--panel` | Page and card backgrounds |
| `--ink`, `--muted` | Text; secondary text |
| `--line`, `--chip` | Borders; hover and quiet fills |
| `--accent`, `--on-accent` | Links, the one main button, the pressed choice; text on it |
| `--good`, `--bad` (and `-bg`) | Gain and loss in text, with a sign or arrow |
| `--up`, `--down`, `--mid` | Blue above, red below and grey at zero, inside charts and heat maps |
| `--s1` ... `--s8`, `--rest` | Chart series in this fixed order; everything else |
| `--grid`, `--axis` | Chart lines |
| `--heart` | Heart buttons only (in `interactions.css`) |

Text needs a contrast of 4.5 on its background; the script measures the main pairs in both modes.

## Chart palette
Checked for colour blindness with the `dataviz` skill's `validate_palette.js`, against `#ffffff` and `#1a1f29`:
- Light: `#257de0 #f47230 #00b894 #f2a600 #ee7fac #008a17 #6a4ce2 #ec4647`. Four of these are faint on white, so every chart needs labels or its table.
- Dark: `#338ced #e76624 #00a888 #d28e05 #e24d8b #0aac23 #9887ef #eb6263`. Chosen by hand, not calculated from the light ones.

After changing a colour, run the validator again for that mode. Never add a ninth: group the rest as "Other".

## Type and spacing
System font, 14 px. Main number 25 px, page title 20 px, widget title 13 px bold, notes and labels 12 px, nothing smaller (heat-map cells: 11 px). Numbers in columns use `tabular-nums`. Cards: 1 px border, 10 px corners, no shadow (only things that float have one). Controls: 7 px corners.

## Wording
Plain English, sentence case, no jargon in titles; the term itself may appear in the `?` text. Buttons say what they do ("Save targets"). An error says what happened and what to do next, never a code. Nothing sounds like financial advice.

## Hebrew
Names and headlines may be Hebrew inside an English page. Give the element `dir="auto"`, keep it left-aligned in lists, and in chart labels wrap the name in `\u2068` ... `\u2069`, or the numbers beside it change places.

## Controls and pop-ups
- `?` and other pop-ups (`openPop`) block nothing and close with Esc, the × or a click elsewhere.
- Toggles, confirm buttons, option lists, search and hearts follow [interactions.md](interactions.md).
- Use a dialog only for entering or changing data. Deleting is a hold-to-confirm button.
- Moving and resizing only work after *Customize*, also with the arrow keys (Shift resizes).
- Answer a click within a tenth of a second, even if only with a waiting text (see interactions.md).
- Animations are short and off for people who ask for reduced motion. Small round buttons keep a 28 px touch area.
- The board redraws itself. Give controls inside a widget a `data-key`, so keyboard focus survives.

## Phone
Under 760 px: one column, reading order, no Customize. Check long names, the button bar and wide tables.

## News page
Same colours, header, menu and controls. It is a dense list for scanning: the headline is strongest, everything else quiet. The rules for its Summarize button are in the `adding-summarize-button` skill.

## Lessons so far
- A filled area on an axis that didn't start at zero made small moves look dramatic.
- Pies and long legends were replaced with ranked bars. The donut for "By holding" stays because the owner chose it.
- Axis labels repeated the same month many times until they were limited to one per month.
- Starter widgets once overlapped, and the grid quietly moved them. The script now checks this.
- A Tel Aviv unit shown as ₪1.50 read as a wrong price: the owner knows it as 150 agorot. Show a price per unit with `unitPrice`, never `price`; amounts of money stay in shekels.
