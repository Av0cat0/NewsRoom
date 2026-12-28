# House interactions

The owner chose these six (2026-12-28). They are in use: the controls on both pages, number pop-in on the portfolio board. Everything new of these kinds follows them. Still in the old form: the search and company boxes on the news page. Offer it, do not convert them unasked.

Contents: how to use the code, then toggle squash, hold to confirm, pill glide, expanding search, liquid heart, number pop-in, shared rules.

## Use the code, don't rewrite it
Working code: `newsroom/static/interactions.js` and `interactions.css`, loaded by both pages. `assets/interactions-demo.html` shows all six with that same code (open it in a browser, no server needed).

1. Connect the control as shown below. In `portfolio.js`, `options()` makes a finished pill list and `favouriteButton()` the heart of a widget.
2. After changing the shared code, run `scripts/check_interactions.py` (about 35 seconds) and look at its pictures.
3. `scripts/check_board.py` reports a toggle without squash, an option list without a pill and a delete or reset button without a hold, in the dialogs too. Add a new dialog to its `DIALOGS`.

## 1. Toggle squash
Every toggle goes flat while pressed and springs back: switches, checkboxes, on/off icon buttons (the star, the table button).
- Add `class="squash"`. A setting that applies at once is a switch: `<input type="checkbox" class="switch squash">`. Putting widgets on the board is a switch too. Choosing several items from a list stays a checkbox.
- Not for ordinary buttons or for the options of a pill group: those have their own answer.

## 2. Hold to confirm
A button that confirms something is held for one second while it fills with liquid. Full means done; letting go early drains it and nothing happens.
- `Interactions.holdToConfirm(button, async () => { ... })`. The label says what holding does: "Hold to delete".
- It confirms what cannot be undone or loses work: delete a transaction, reset the layout, disconnect an account. It replaces "Really delete?" and any "Are you sure?" dialog; never use both.
- Save, Add, Done and Close stay ordinary buttons: they are used all the time and a mistake is easily corrected.
- A short press shows "Keep holding". Space and Enter can be held too. Screen readers and voice control cannot hold, so they press twice. Keep all three.
- Put it in a dialog or a bar, not inside a widget: the board redraws every minute and would interrupt the hold.

## 3. Pill glide
In a short list of options where one is chosen (period, currency, bought/sold, tabs), one pill slides from the old choice to the new one.
- Call `Interactions.glide(group)` once. The options are buttons with `aria-pressed`, or tabs with `aria-selected`; the pill follows by itself, also when the buttons are rebuilt. The group element itself must stay.
- The pill leaves when pressed; do not wait for the data.
- Up to about seven short options. More, or long names: a `select`.

## 4. Expanding search
Search is a round button with a magnifier. Pressed, that same button grows into the text box, where it stands, with the magnifier still in place and the cursor ready.
- `const s = Interactions.expandingSearch({ label: "Search titles" })`; place `s.root`, listen to `s.input`.
- Never swap the button for a box, open a dialog for it, or move it. It grows into free space in its row (to the left when that space is before it, so the magnifier stays put); with none, it floats over its neighbours, towards the side with room.
- Esc, or the small × that shows while it is open, empties it and brings the button back. Closed with a search still on, the icon is coloured and its label names the search.
- Suggestions and messages go in a `.drop` element in `s.root`, outside the `.shell`. *Add instrument* does this: `picker(onPick, s)`.
- Exception, always open: where searching is the only thing to do, such as "Add your first instrument".

## 5. Liquid heart
When a request includes a heart button, pressing it fills the heart with liquid from the bottom; pressing again empties it.
- `Interactions.heartButton({ label: "Favourite Apple", pressed, onToggle: async (on) => { ... } }).button`. If `onToggle` fails, the heart returns to what it was; also say so with `toast()`.
- The label names the thing and stays the same; `aria-pressed` carries the state.
- Red (`--heart`), empty or filled: the owner asked for red. It is used for nothing else.
- Only when a heart is asked for. The star that keeps a story stays a star.
- Favourite widgets: while customizing, every widget has a heart to press. Otherwise only the filled hearts show, as a mark that cannot be pressed. They are saved in the database by widget id, apart from the layout, so they survive a reset, removing the widget and a new version.

## 6. Number pop-in
Every number that is an amount of money changes in place with a pop-in: the new digits rise into the spot of the old ones. It applies when the market value changes, and when another period or currency gives another amount.
- In `portfolio.js`: `bigM("value.main", value)` for the main number, `amount("value.cash", M(cash))` for any other, `cell(h, "value", ...)` in the holdings table, `money: "contribution"` for `bars`. They call `Interactions.popNumber`, which decides on every draw whether to move.
- The key names the place on the board, not the period or currency: `"unrealized.main"`, `"holdings." + id + ".value"`. The same key across redraws is what makes it work; two places never share one.
- Only the digits that changed move. The first showing and a redraw with the same amount stay still.
- Money only: values, gains, costs, prices, dividends, cash. Percentages, ratios, quantities, counts and dates simply change.
- Never count up through amounts that were never true, and never flash a colour: green and red still mean gain and loss only.
- Not for amounts inside a chart, its axis or tooltip, nor in a box where the owner types.

- `check_board.py` reports an amount that is shown without it.

## Waiting for something
When a window needs a slow answer, such as a price, open the window first and wait inside it. Never make the owner wait for the window.
- Only the field that waits is disabled. In it stands `waiting("Retrieving price")`: a light passes over the text and the dots go from one to three. The rest can be filled in meanwhile.
- Below it, an option list lets the owner type the value instead (*Retrieve price* / *Enter manually*). What they typed is never overwritten; a failed answer switches to typing and says why.
- With nothing to show in a window yet (a look-up of something not in the list), the same text waits where the search is.

## Shared rules
- Movement only answers a press or an amount of money that really changed; nothing else moves by itself, and nothing lasts longer than 0.7 seconds except a hold and a waiting text.
- People who ask their system for less motion keep the state and the hold's rising level, without waves, squash, glide, pop-in or shimmer.
- Everything works by keyboard, and the action never waits for the animation (the hold is the one exception).
