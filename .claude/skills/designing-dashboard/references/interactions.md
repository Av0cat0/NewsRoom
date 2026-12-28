# House interactions

The owner chose these five (2026-12-28). They are the default for every new control of that kind, and for an old one when it is changed anyway. Do not convert the rest of the app unasked: offer it.

Contents: how to use the code, then toggle squash, hold to confirm, pill glide, expanding search, liquid heart, shared rules.

## Use the code, don't rewrite it
Working code is in `assets/interactions.js` and `assets/interactions.css`; `assets/interactions-demo.html` shows all five (open it in a browser, no server needed).

1. If `newsroom/static/interactions.js` exists, that is the app's copy: use it. If not, copy both files to `newsroom/static/` and load them in the page, the script before `portfolio.js`, the styles after `portfolio.css`. `index.html` has no `--on-accent`: add it there in light and dark.
2. Connect the control as shown below.
3. A change goes into both copies. Then run `scripts/check_interactions.py` (about 35 seconds) and look at its pictures, and run `scripts/check_board.py` for the page itself.

## 1. Toggle squash
Every toggle goes flat while pressed and springs back: switches, checkboxes, on/off icon buttons (the star, the table button).
- Add `class="squash"`. A setting that applies at once is a switch: `<input type="checkbox" class="switch squash">`. Choosing several items from a list stays a checkbox.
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
- Never swap the button for a box, open a dialog for it, or move it. It grows into free space in its row; with none, it floats over its neighbours, towards the side with room.
- Esc empties and closes it. Closed with a search still on, the icon is coloured and its label names the search.
- A list of suggestions goes under `s.root`, outside the `.shell`, or it is cut off.
- Exception, always open: where searching is the only thing to do, such as "Add your first instrument" and the Add instrument dialog.

## 5. Liquid heart
When a request includes a heart button, pressing it fills the heart with liquid from the bottom; pressing again empties it.
- `Interactions.heartButton({ label: "Favourite Apple", pressed, onToggle: async (on) => { ... } }).button`. If `onToggle` fails, the heart returns to what it was; also say so with `toast()`.
- The label names the thing and stays the same; `aria-pressed` carries the state.
- Colour `--heart`, a pink used for nothing else, so it isn't read as a loss.
- Only when a heart is asked for. The star that keeps a story stays a star.

## Shared rules
- Movement only answers a press; nothing moves by itself, and nothing lasts longer than 0.7 seconds except a hold.
- People who ask their system for less motion keep the state and the hold's rising level, without waves, squash or glide.
- Everything works by keyboard, and the action never waits for the animation (the hold is the one exception).
