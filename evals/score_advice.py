"""How often does the suggested action fit the headline? Scores the built-in advice rules against evals/advice.csv.

  python evals/score_advice.py                     the score, and every headline that is wrong
  python evals/score_advice.py --against <folder>  also score the code in another copy of the project, and exit 1 if this one is worse

The right answer is what the headline itself says, not what the price did later:
  buy    clearly good news for a listed company or a market, also when it buys another company
  avoid  clearly bad news for one (layoffs count as bad news)
  watch  everything else: unclear or mixed news, private companies, and stories that are not about business
The owner's rules for the unclear cases are in docs/SDLC.md. Most news is "watch", so the score is the average of the three shares: always saying "watch" gets 33%, not 78%.
Each headline takes the same way as in the app (event, companies, sectors, advice), without the summary, network or Claude."""
from __future__ import annotations
import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ACTIONS = ("buy", "avoid", "watch")


def load(path: Path = HERE / "advice.csv") -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def prepare(headlines: list[str]) -> tuple:
    """What the advisor gets to see of each headline, and the advisor. A new list of companies each time, so one headline cannot change the answer to the next."""
    from newsroom.advisor import NewsItem
    from newsroom.main import App, load_config
    from newsroom.models import Article
    from newsroom.storage import Store
    cfg = load_config()
    cfg["advice"] = {**(cfg.get("advice") or {}), "llm": "off"}
    store = Store(":memory:")
    app = App(cfg, store, None)
    out = []
    for title in headlines:
        app.universe = app.linker.u = store.load_universe()
        sig = app.evaluate(Article("eval", title, "https://example.com/story"))
        store.db.execute("DELETE FROM companies WHERE origin NOT IN ('seed')")
        store.db.execute("DELETE FROM company_aliases WHERE company_id NOT IN (SELECT id FROM companies)")
        # a headline the app would hide (nothing linked) is asked about all the same: which stories are shown is another question
        event, found = (sig.event_type, sig.links) if sig else ("general_news", [])
        links = {kind: [{"id": x.id, "name": x.name, "relation": x.relation} for x in found if x.kind == kind] for kind in ("company", "sector")}
        out.append(NewsItem(title, "", event, links["company"], links["sector"]))
    return app.advisor.rules, out


def suggest(headlines: list[str]) -> list[str]:
    rules, items = prepare(headlines)
    return [rules.advise(i).action for i in items]


def score(rows: list[dict], got: list[str]) -> dict:
    right, total = dict.fromkeys(ACTIONS, 0), dict.fromkeys(ACTIONS, 0)
    wrong = {}
    for r, g in zip(rows, got, strict=True):
        total[r["action"]] += 1
        if g == r["action"]:
            right[g] += 1
        else:
            wrong[r["headline"]] = {"should be": r["action"], "said": g}
    return {"right": right, "total": total, "wrong": wrong, "false_buys": sum(w["said"] == "buy" for w in wrong.values()),
            "average": sum(right[a] / max(total[a], 1) for a in ACTIONS) / len(ACTIONS)}


def is_worse(new: dict, old: dict) -> bool:
    """The average dropped, or it now says "buy" wrongly more often without as many new right ones: the costly mistake."""
    more_right, more_wrong = new["right"]["buy"] - old["right"]["buy"], new["false_buys"] - old["false_buys"]
    return new["average"] < old["average"] - 1e-9 or more_wrong > max(more_right, 0)


def describe(s: dict) -> str:
    parts = ", ".join(f"{a} {s['right'][a]} of {s['total'][a]}" for a in ACTIONS)
    return f"Average {s['average']:.1%}. Right: {parts}. Said \"buy\" when it should not: {s['false_buys']}."


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--against", type=Path, help="another copy of the project to compare with, such as main")
    ap.add_argument("--root", type=Path, default=HERE.parent, help=argparse.SUPPRESS)
    ap.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    sys.path.insert(0, str(args.root.resolve()))
    rows = load()
    new = score(rows, suggest([r["headline"] for r in rows]))
    if args.json:
        print(json.dumps(new))
        return 0
    print(describe(new))
    if not args.against:
        for headline, w in new["wrong"].items():
            print(f"  {headline}\n      said {w['said']}, should be {w['should be']}")
        return 0
    # the same headlines, run through the other copy's code in its own process
    out = subprocess.run([sys.executable, __file__, "--json", "--root", str(args.against)], capture_output=True, text=True, encoding="utf-8", check=True)
    old = json.loads(out.stdout)
    print("Before: " + describe(old))
    for title, names in (("Newly wrong", new["wrong"].keys() - old["wrong"].keys()), ("Fixed", old["wrong"].keys() - new["wrong"].keys())):
        print(f"{title}: {len(names)}" + "".join(f"\n  {n}" for n in sorted(names)))
    if is_worse(new, old):
        print("BLOCKED: the advice fits the headlines less often, or says \"buy\" wrongly more often, than before this change.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
