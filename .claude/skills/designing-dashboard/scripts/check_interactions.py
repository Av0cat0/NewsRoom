"""Try the six house interactions in a real browser: mouse, touch-style taps, keyboard and reduced motion.

    python .claude/skills/designing-dashboard/scripts/check_interactions.py [--look light|dark|calm|phone] [--shots FOLDER]

Exit 0 = all work. Opens assets/interactions-demo.html from disk: no server, no network. Needs Edge and Playwright.
"""
import argparse
import sys
import tempfile
from pathlib import Path

DEMO = Path(__file__).resolve().parents[1] / "assets" / "interactions-demo.html"
RATIO = """([fg, bg]) => { const c = document.createElement('canvas').getContext('2d', {willReadFrequently: true});
  const lum = (v) => { c.fillStyle = v; c.fillRect(0, 0, 1, 1); const d = [...c.getImageData(0, 0, 1, 1).data].slice(0, 3).map((x) => x / 255).map((x) => x <= .03928 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4); return .2126 * d[0] + .7152 * d[1] + .0722 * d[2]; };
  const x = lum(fg), y = lum(bg); return (Math.max(x, y) + .05) / (Math.min(x, y) + .05); }"""

PARTWAY = """async ([button, moving, side]) => {        // press, stop the movement part-way, measure, let it finish: does not depend on the computer's speed
  document.querySelector(button).click(); await new Promise((r) => setTimeout(r));
  const e = document.querySelector(moving), all = e.getAnimations(); if (!all.length) return null;
  for (const a of all) { a.pause(); a.currentTime = a.effect.getTiming().duration * .15; }
  const at = e.getBoundingClientRect()[side]; all.forEach((a) => a.finish()); return at;
}"""


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--shots", help="folder for the pictures (default: a new temporary folder)")
    ap.add_argument("--look", choices=["light", "dark", "calm", "phone"], help="only this one; the four can run side by side")
    args = ap.parse_args()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        sys.exit("Playwright is missing: python -m pip install playwright")
    shots = Path(args.shots or tempfile.mkdtemp(prefix="newsroom-shots-")).resolve()
    shots.mkdir(parents=True, exist_ok=True)
    failed = []

    def ok(name, passed, detail=""):
        print("ok  " if passed else "FAIL", name, detail)
        if not passed:
            failed.append(name)

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
        for look, options in (("light", {}), ("dark", {"color_scheme": "dark"}), ("calm", {"reduced_motion": "reduce"}), ("phone", {"viewport": {"width": 390, "height": 800}, "has_touch": True})):
            if args.look and look != args.look:
                continue
            page = browser.new_context(**{"viewport": {"width": 960, "height": 800}, **options}).new_page()
            page.set_default_timeout(5000)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            page.goto(DEMO.as_uri())
            box = lambda sel: page.locator(sel).bounding_box()  # noqa: E731

            def press(sel):
                b = box(sel)
                page.mouse.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
                page.mouse.down()

            if look == "phone":
                x0 = box("#full .xsearch")
                page.locator("#full .xsearch button:not(.x)").tap()
                page.wait_for_timeout(400)
                b = box("#full .shell")
                ok("phone: search fits the screen", b["x"] >= 0 and b["x"] + b["width"] <= 390 and b["width"] > 150, f"{b['x']:.0f}+{b['width']:.0f}")
                ok("phone: search stays where its button is", b["y"] == x0["y"] and (abs(b["x"] - x0["x"]) < 1 or abs(b["x"] + b["width"] - x0["x"] - x0["width"]) < 1))
                ok("phone: no sideways scroll", page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
                page.screenshot(path=str(shots / "phone.png"))
                ok("phone: no script errors", not errors, str(errors[:2]))
                continue

            # 1 squash
            press("#sw")
            flat = 1
            for _ in range(12):                          # the first frames of a new page can be late
                page.wait_for_timeout(50)
                flat = min(flat, page.evaluate("new DOMMatrix(getComputedStyle(document.getElementById('sw')).transform).d"))
            page.mouse.up()
            ok(f"{look}: toggle squashes while pressed", (flat < .85) if look != "calm" else flat == 1, f"height x{flat:.2f}")
            ok(f"{look}: toggle still toggles", page.is_checked("#sw"))
            page.focus("#cb")
            page.keyboard.press("Space")
            moving = page.evaluate("document.getElementById('cb').getAnimations().length")
            ok(f"{look}: squash with the keyboard", (moving > 0) == (look != "calm") and page.is_checked("#cb"))

            # 2 hold
            count = lambda: page.evaluate("confirmed")  # noqa: E731
            press("#del")
            page.wait_for_timeout(120)
            page.mouse.up()
            ok(f"{look}: a short press only gives a hint", count() == 0 and page.inner_text("#del") == "Keep holding")
            page.wait_for_timeout(300)
            press("#del")
            page.wait_for_timeout(500)
            level = page.evaluate("new DOMMatrix(getComputedStyle(document.querySelector('#del .liquid')).transform).f / document.querySelector('#del .liquid').offsetHeight")
            ok(f"{look}: half-way it is about half full", .25 < level < .7, f"{(1 - level) * 100:.0f}% full")
            page.screenshot(path=str(shots / f"{look}-holding.png"))
            page.wait_for_timeout(800)
            page.mouse.up()
            ok(f"{look}: a full hold confirms once", count() == 1, str(count()))
            press("#del")
            page.wait_for_timeout(400)
            page.mouse.move(5, 5)
            page.wait_for_timeout(900)
            page.mouse.up()
            ok(f"{look}: leaving the button cancels", count() == 1)
            page.focus("#del")
            page.keyboard.down("Enter")
            page.wait_for_timeout(1250)
            page.keyboard.up("Enter")
            ok(f"{look}: holding Enter confirms once", count() == 2, str(count()))
            page.evaluate("document.getElementById('del').click()")
            asked = count() == 2 and page.inner_text("#del") == "Press again to confirm"
            page.evaluate("document.getElementById('del').click()")
            ok(f"{look}: a screen reader presses twice", asked and count() == 3)
            ratio = page.evaluate(RATIO, page.evaluate("[getComputedStyle(document.getElementById('del')).color, getComputedStyle(document.querySelector('#del .liquid'), '::after').backgroundColor]"))
            ok(f"{look}: label readable on the liquid", ratio >= 4.5, f"{ratio:.1f}")

            # 3 glide
            start, end = box("#ranges .pill"), box("#ranges button:nth-child(1)")
            half = page.evaluate(PARTWAY, ["#ranges button:nth-child(1)", "#ranges .pill", "x"])
            landed = box("#ranges .pill")
            ok(f"{look}: pill glides", half is None if look == "calm" else half is not None and end["x"] + 2 < half < start["x"] - 2, f"{start['x']:.0f} > {half and round(half)} > {landed['x']:.0f}")
            ok(f"{look}: pill lands on the choice", abs(landed["x"] - end["x"]) < 1.5 and abs(landed["width"] - end["width"]) < 1.5 and page.locator("#ranges .pill").count() == 1)

            # 4 search
            for row in ("#row", "#full"):
                before, others = box(f"{row} .shell"), page.evaluate("(r) => [...document.querySelectorAll(r + ' > button')].map((b) => b.getBoundingClientRect().x)", row)
                half = page.evaluate(PARTWAY, [f"{row} .shell button:not(.x)", f"{row} .shell", "width"])
                after = box(f"{row} .shell")
                ok(f"{look}: {row} " + ("takes free room" if row == "#row" else "floats when the row is full"), page.evaluate("(r) => document.querySelector(r + ' .xsearch').classList.contains('in-row')", row) == (row == "#row"))
                ok(f"{look}: {row} search grows from its button", after["width"] > 200 and after["y"] == before["y"] and (abs(after["x"] - before["x"]) < 1 or abs(after["x"] + after["width"] - before["x"] - before["width"]) < 1)
                   and (half is None if look == "calm" else half is not None and before["width"] + 2 < half < after["width"] - 2), f"{before['width']:.0f} > {half and round(half)} > {after['width']:.0f}")
                ok(f"{look}: {row} nothing else moves", others == page.evaluate("(r) => [...document.querySelectorAll(r + ' > button')].map((b) => b.getBoundingClientRect().x)", row))
                page.keyboard.type("teva")
                ok(f"{look}: {row} typing goes straight in", page.input_value(f"{row} input") == "teva")
                if row == "#row":
                    page.screenshot(path=str(shots / f"{look}-search.png"))
                else:
                    page.mouse.click(5, 5)
                    ok(f"{look}: a closed search says it is on", "teva" in page.get_attribute(f"{row} .shell button:not(.x)", "aria-label"))
                    page.click(f"{row} .shell button:not(.x)")
                if row == "#row":
                    page.click(f"{row} .shell .x")        # the x and Esc do the same
                else:
                    page.keyboard.press("Escape")
                page.wait_for_timeout(300)
                ok(f"{look}: {row} " + ("x" if row == "#row" else "Esc") + " empties and closes", box(f"{row} .shell")["width"] == before["width"] and page.input_value(f"{row} input") == "" and page.evaluate("document.activeElement.getAttribute('aria-expanded')") == "false")

            # 5 heart
            level = "new DOMMatrix(getComputedStyle(document.querySelector('.heart .level')).transform).f"
            ok(f"{look}: heart is big enough to see", box(".heart svg >> nth=0")["width"] >= 20)
            page.click(".heart >> nth=0")
            page.wait_for_timeout(220)
            half = page.evaluate(level)
            page.locator("#hearts").screenshot(path=str(shots / f"{look}-heart.png"))
            page.wait_for_timeout(600)
            ok(f"{look}: heart fills with liquid", ((1 < half < 23) if look != "calm" else half == 0) and page.evaluate(level) == 0 and page.get_attribute(".heart >> nth=0", "aria-pressed") == "true", f"{100 - half / .24:.0f}% part-way")
            page.click(".heart >> nth=0")
            page.wait_for_timeout(500)
            ok(f"{look}: heart empties again", page.evaluate(level) == 24)

            # 6 number pop-in: [text at once, characters moving, all characters], part-way
            pop = """(sel) => { document.querySelector(sel).click(); const e = document.querySelector('#money .amount'), all = e.getAnimations({subtree: true});
              all.forEach((a) => { a.pause(); a.currentTime = a.effect.getTiming().delay + 90; }); return [e.textContent, all.length, e.children.length, e.offsetHeight]; }"""
            finish = "document.querySelector('#money .amount').getAnimations({subtree: true}).forEach((a) => a.finish())"
            plain = "document.querySelector('#money .amount').children.length"
            height = page.evaluate("document.querySelector('#money .amount').offsetHeight")
            ok(f"{look}: an amount doesn't move when first shown", page.evaluate(plain) == 0)
            text, moving, _, tall = page.evaluate(pop, "#periods button:nth-child(2)")
            ok(f"{look}: another period pops the amount in", text == "₪18,930.25" and ((moving > 3) if look != "calm" else moving == 0), f"{text}, {moving} moving")
            ok(f"{look}: the amount keeps its place", tall == height, f"{height} > {tall}")
            page.locator("#money").screenshot(path=str(shots / f"{look}-amount.png"))
            page.evaluate(finish)
            page.wait_for_timeout(50)
            ok(f"{look}: afterwards it is plain text", page.evaluate(plain) == 0 and page.inner_text("#money") == "₪18,930.25")
            text, moving, _, _ = page.evaluate(pop, "#tick")
            ok(f"{look}: a small change moves only its digits", text == "₪18,930.28" and moving == (look != "calm"), f"{moving} moving")
            page.evaluate(finish)
            page.wait_for_timeout(50)
            ok(f"{look}: the same amount redrawn stays still", page.evaluate(pop, "#same")[1:3] == [0, 0])
            page.evaluate("document.querySelector('#periods button:nth-child(1)').click(); document.querySelector('#periods button:nth-child(3)').click()")
            page.wait_for_timeout(800)
            ok(f"{look}: two quick changes end on the last", page.inner_text("#money") == "₪41,877.90" and page.evaluate(plain) == 0)

            page.mouse.move(5, 5)
            ok(f"{look}: nothing moves by itself", page.wait_for_timeout(300) is None and page.evaluate("document.getAnimations().length") == 0)
            ok(f"{look}: no script errors", not errors, str(errors[:2]))
        browser.close()
    print(f"{len(failed)} failed. Pictures, to be looked at: {shots}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
