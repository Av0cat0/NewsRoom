"use strict";
/* The six house interactions. Styles: interactions.css. No library; works with mouse, touch and keyboard. */
const Interactions = (() => {
  const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  const NS = "http://www.w3.org/2000/svg";
  const svg = (tag, attrs, ...kids) => { const e = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); e.append(...kids); return e; };

  /** 1. Toggle squash. Give any toggle the class "squash"; click covers mouse, touch and keyboard. */
  document.addEventListener("click", (e) => {
    const t = e.target.closest && e.target.closest(".squash");
    if (t && !calm()) t.animate([{ transform: "scale(1.12,.78)" }, { transform: "scale(.94,1.08)", offset: .45 }, { transform: "scale(1.03,.97)", offset: .75 }, { transform: "none" }], { duration: 280, easing: "ease-out" });
  });

  /** 2. Hold to confirm. The liquid's animation is the clock: onConfirm runs once, when it is full.
      Letting go, leaving the button or losing focus drains it. A short press only explains itself. */
  function holdToConfirm(button, onConfirm, { ms = 1000 } = {}) {
    const label = document.createElement("span"), liquid = document.createElement("span"), words = button.textContent.trim();
    label.textContent = words; label.setAttribute("aria-live", "polite"); liquid.className = "liquid"; liquid.setAttribute("aria-hidden", "true");
    button.textContent = ""; button.append(liquid, label); button.classList.add("hold");
    let rise = null, down = false, busy = false, asked = 0, hint;
    const say = (text) => { label.textContent = text; clearTimeout(hint); hint = setTimeout(() => { label.textContent = words; asked = 0; }, 4000); };
    const steady = () => { button.style.minWidth = button.offsetWidth + "px"; };      // the hint must not make the button jump
    async function confirm() {
      if (busy || !button.isConnected) return;
      busy = true; down = false; asked = 0; clearTimeout(hint); label.textContent = words; button.setAttribute("aria-busy", "true");
      try { await onConfirm(); } finally { busy = false; button.removeAttribute("aria-busy"); button.classList.remove("holding"); if (rise) { rise.cancel(); rise = null; } }
    }
    function start() {
      if (busy || down || button.disabled || button.getAttribute("aria-disabled") === "true") return;
      down = true; steady(); button.classList.add("holding");
      if (!rise) {
        rise = liquid.animate([{ transform: "translateY(100%)" }, { transform: "translateY(0)" }], { duration: ms, fill: "both" });
        rise.onfinish = () => { if (rise && rise.playbackRate > 0) confirm(); else { button.classList.remove("holding"); rise = null; } };
      } else { rise.updatePlaybackRate(1); rise.play(); }                               // pressed again while draining: carry on from there
    }
    function stop(early) {
      if (!down || busy) return;
      down = false; const quick = rise.currentTime < 350;
      rise.updatePlaybackRate(-4); rise.play();
      if (early && quick) say("Keep holding");
    }
    button.addEventListener("pointerdown", (e) => { if (e.button === 0) start(); });
    button.addEventListener("pointerup", () => stop(true));
    for (const gone of ["pointerleave", "pointercancel", "blur"]) button.addEventListener(gone, () => stop(false));
    button.addEventListener("contextmenu", (e) => { if (down) e.preventDefault(); });     // a long press on a phone
    button.addEventListener("keydown", (e) => {
      if (e.key === " " || e.key === "Enter") { e.preventDefault(); if (!e.repeat) start(); }
      else if (e.key === "Escape" && down) { e.preventDefault(); e.stopPropagation(); stop(false); }
    });
    button.addEventListener("keyup", (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); stop(true); } });
    button.addEventListener("click", (e) => {                                             // screen readers and voice control cannot hold: they press twice
      if (e.detail !== 0 || e.pointerType) return;
      if (asked) confirm(); else { steady(); say("Press again to confirm"); asked = 1; }
    });
  }

  /** 3. Pill glide. Call once on the group; it follows aria-pressed or aria-selected, also when the options are rebuilt. */
  function glide(group) {
    const pill = document.createElement("span"); pill.className = "pill"; pill.setAttribute("aria-hidden", "true"); group.classList.add("glide");
    let last = null;
    const place = (move) => {
      const on = group.querySelector('[aria-pressed="true"],[aria-selected="true"]');
      if (!on || !on.offsetWidth) { pill.remove(); last = null; return; }
      const to = { x: on.offsetLeft, y: on.offsetTop, w: on.offsetWidth, h: on.offsetHeight };
      if (pill.isConnected && last && ["x", "y", "w", "h"].every((k) => last[k] === to[k])) return;
      let from = last;
      if (pill.isConnected && pill.getAnimations().length) {                              // pressed again mid-way: leave from where it is
        const a = pill.getBoundingClientRect(), g = group.getBoundingClientRect(); from = { x: a.left - g.left - group.clientLeft, y: a.top - g.top - group.clientTop, w: a.width, h: a.height };
      }
      if (!pill.isConnected) group.append(pill);
      const at = (r) => ({ transform: `translate(${r.x}px,${r.y}px)`, width: r.w + "px", height: r.h + "px" });
      pill.getAnimations().forEach((a) => a.cancel()); Object.assign(pill.style, at(to)); last = to;
      if (move && from && !calm()) pill.animate([at(from), at(to)], { duration: 260, easing: "cubic-bezier(.3,1.25,.5,1)" });
    };
    new MutationObserver((list) => { if (list.some((m) => m.type === "attributes" || [...m.addedNodes, ...m.removedNodes].some((n) => n !== pill))) place(true); })
      .observe(group, { subtree: true, childList: true, attributes: true, attributeFilter: ["aria-pressed", "aria-selected"] });
    new ResizeObserver(() => place(false)).observe(group);
    place(false);
  }

  /** 4. Expanding search. Returns {root, input}; put root where the button belongs and listen to the input as usual.
      It grows to the side that has room. With enough free space in its row it takes that; otherwise it floats over its neighbours. */
  function expandingSearch({ label = "Search", placeholder = label, width = 260 } = {}) {
    const root = document.createElement("div"), shell = document.createElement("div"), button = document.createElement("button"), input = document.createElement("input"), x = document.createElement("button");
    root.className = "xsearch"; root.setAttribute("role", "search"); shell.className = "shell"; button.type = "button"; input.type = "search"; input.placeholder = placeholder;
    button.setAttribute("aria-label", label); button.setAttribute("aria-expanded", "false"); input.setAttribute("aria-label", label);
    button.title = label;
    button.append(svg("svg", { viewBox: "0 0 16 16", "aria-hidden": "true" }, svg("circle", { cx: 7, cy: 7, r: 4.5 }), svg("path", { d: "M10.5 10.5 14 14" })));
    x.type = "button"; x.className = "x"; x.textContent = "×"; x.title = "Close"; x.setAttribute("aria-label", "Close search");
    shell.append(button, input, x); root.append(shell);
    const isOpen = () => root.classList.contains("open");
    function freeInRow() {
      const row = root.parentElement, box = getComputedStyle(row); if (!box.display.includes("flex")) return 0;
      const mine = [...row.children].filter((c) => c.offsetWidth && Math.abs(c.getBoundingClientRect().top + c.offsetHeight / 2 - root.getBoundingClientRect().top - 17) < 17);
      const used = mine.reduce((sum, c) => sum + (parseFloat(getComputedStyle(c).flexGrow) > 0 && !c.textContent ? 0 : c.getBoundingClientRect().width), 0);          // exact: rounded widths add up to a pixel too many, and the row wraps
      return row.clientWidth - parseFloat(box.paddingLeft) - parseFloat(box.paddingRight) - used - (mine.length - 1) * (parseFloat(box.columnGap) || 0) - 1;
    }
    function open() {
      if (isOpen()) { input.focus(); return; }
      const free = freeInRow(), at = root.getBoundingClientRect(), wide = document.documentElement.clientWidth, inRow = free >= 160;
      const right = wide - at.left - 12, left = at.right - 12, before = (e) => e && ((parseFloat(getComputedStyle(e).flexGrow) > 0 && !e.textContent) || before(e.previousElementSibling));
      const fromRight = inRow ? !!before(root.previousElementSibling) : right < width && left > right;      // the magnifier must not move: free space before it means growing to the left
      const size = Math.floor(Math.min(width, inRow ? free + 34 : Math.max(left, right)));
      root.classList.toggle("in-row", inRow); root.classList.toggle("from-right", fromRight);
      const list = Math.min(440, wide - 24), edge = Math.max(12, Math.min(fromRight ? at.right - list : at.left, wide - 12 - list));      // suggestions stay on the screen
      root.style.setProperty("--drop", (fromRight ? at.right - list - edge : edge - at.left) + "px");
      shell.getBoundingClientRect();                                                       // start the growth from the button's own size
      root.classList.add("open"); shell.style.width = size + "px"; if (inRow) root.style.width = size + "px";
      button.setAttribute("aria-expanded", "true"); input.focus();
    }
    function close(back) {
      root.classList.remove("open"); shell.style.width = root.style.width = ""; button.setAttribute("aria-expanded", "false"); mark();
      if (back) button.focus();
    }
    function clear() { if (input.value) { input.value = ""; input.dispatchEvent(new Event("input", { bubbles: true })); } }
    /** Closed with a search still on: the icon is coloured and says so, so a filter is never hidden. */
    function mark() { const text = input.value.trim(); root.classList.toggle("has-text", !!text); button.setAttribute("aria-label", text ? `${label}: ${text}` : label); }
    button.addEventListener("mousedown", (e) => { if (isOpen()) e.preventDefault(); });
    button.addEventListener("click", open);
    x.addEventListener("mousedown", (e) => e.preventDefault());                            // the text box keeps the focus until the click arrives
    x.addEventListener("click", () => { clear(); close(true); });
    input.addEventListener("input", mark);
    input.addEventListener("keydown", (e) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      e.preventDefault(); e.stopPropagation();
      clear(); close(true);
    });
    root.addEventListener("focusout", (e) => { if (isOpen() && !root.contains(e.relatedTarget) && !(input.value.trim() && root.classList.contains("in-row"))) close(false); });
    return { root, input, open, close, clear };
  }

  /** 5. Liquid heart. onToggle(on) may return a promise; if it fails the heart goes back to what it was. */
  let hearts = 0;
  const HEART = "M12 20.6C5.2 15.3 2.6 12.1 2.6 8.4 2.6 5.5 4.8 3.4 7.5 3.4c1.8 0 3.5 1 4.5 2.6 1-1.6 2.7-2.6 4.5-2.6 2.7 0 4.9 2.1 4.9 5 0 3.7-2.6 6.9-9.4 12.2z";
  function heartButton({ label, pressed = false, onToggle = () => {} }) {
    const button = document.createElement("button"), id = "heart-" + ++hearts; button.type = "button"; button.className = "heart squash"; button.setAttribute("aria-label", label);
    const wave = svg("path", { class: "wave", d: "M-2 1Q1 -2 4 1T10 1T16 1T22 1T28 1T34 1T40 1V28H-2Z" }), level = svg("g", { class: "level" }, wave);
    button.append(svg("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, svg("clipPath", { id }, svg("path", { d: HEART })), svg("g", { "clip-path": `url(#${id})` }, level), svg("path", { class: "line", d: HEART })));
    let flow = null;
    function set(on, move = true) {
      const now = new DOMMatrix(getComputedStyle(level).transform).f; if (flow) flow.cancel();
      button.setAttribute("aria-pressed", String(on)); if (!move || calm()) { button.classList.remove("moving"); return; }
      button.classList.add("moving");
      const mine = flow = level.animate([{ transform: `translateY(${now}px)` }, { transform: `translateY(${on ? 0 : 24}px)` }], { duration: on ? 650 : 350, easing: on ? "cubic-bezier(.3,.1,.3,1)" : "ease-in" });
      mine.onfinish = () => { if (flow === mine) { flow = null; button.classList.remove("moving"); } };
    }
    let turn = 0;
    button.addEventListener("click", async () => {
      const on = button.getAttribute("aria-pressed") !== "true", mine = ++turn; set(on);
      try { await onToggle(on); } catch (e) { if (mine === turn) set(!on); }
    });
    button.setAttribute("aria-pressed", String(pressed));
    return { button, set };
  }

  /** 6. Number pop-in, for amounts of money. Shows text in the element; if the amount differs from the last one shown under
      this key, the characters that changed pop in, in place. The key outlives the element, so a redrawn widget still knows
      what it showed. The first showing and an unchanged amount do not move. The text is right at once, not after the movement. */
  const amounts = new Map();
  function popNumber(element, text, key) {
    text = String(text); const old = amounts.get(key); amounts.set(key, text);
    element.classList.add("amount");
    if (old === text && element.textContent === text) return element;                    // also leaves a running pop-in alone
    element.textContent = text;
    if (old === undefined || old === text || calm()) return element;
    const chars = [...text], before = [...old], shift = before.length - chars.length;    // compared from the right: units with units
    const spans = chars.map((c) => { const s = document.createElement("span"); s.textContent = c; return s; });
    const changed = spans.filter((s, i) => /\S/.test(chars[i]) && chars[i] !== before[i + shift]);
    if (!changed.length) return element;
    element.replaceChildren(...spans); element.classList.add("popping");
    const step = Math.min(35, 240 / changed.length);
    const moves = changed.map((s, i) => s.animate([{ transform: "translateY(.45em) scale(.9)", opacity: 0, filter: "blur(2px)" }, { transform: "translateY(-.06em) scale(1.03)", opacity: 1, filter: "blur(0)", offset: .7 }, { transform: "none", opacity: 1, filter: "none" }],
      { duration: 340, delay: i * step, easing: "cubic-bezier(.2,.8,.3,1)", fill: "backwards" }));
    Promise.all(moves.map((m) => m.finished)).then(() => { if (spans[0].parentNode === element) { element.textContent = text; element.classList.remove("popping"); } }, () => {});
    return element;
  }
  return { holdToConfirm, glide, expandingSearch, heartButton, popNumber };
})();
