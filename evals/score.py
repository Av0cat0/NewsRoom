"""How often are headlines linked to the right companies? Scores the matching against evals/headlines.csv.

  python evals/score.py                     the score, and every headline that is wrong
  python evals/score.py --against <folder>  also score the code in another copy of the project, and exit 1 if this one is worse

A headline is right when exactly the expected companies are found: none missing and none extra."""
from __future__ import annotations
import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
NOT_LISTED_YET: set[str] = set()   # right answers the app cannot give, because data/universe.csv has no such company


def load(path: Path = HERE / "headlines.csv") -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return [{**r, "expected": sorted(filter(None, r["companies"].split("|")))} for r in csv.DictReader(f)]


def seed_universe(root: Path):
    from newsroom.universe import Company, Universe, load_seed, split_aliases
    u = Universe()
    for r in load_seed(root / "data" / "universe.csv"):
        u.add(Company(r["id"], r["name_en"], r["name_he"], r["sector"], r["parent"]), split_aliases(r["aliases"]), split_aliases(r["weak_aliases"]))
    return u


def score(universe, rows: list[dict]) -> dict:
    wrong = {}
    correct = extra = missing = 0
    for r in rows:
        want, got = set(r["expected"]), {cid for cid, _ in universe.match(r["headline"])}
        correct, extra, missing = correct + len(want & got), extra + len(got - want), missing + len(want - got)
        if want != got:
            wrong[r["headline"]] = {"extra": sorted(got - want), "missing": sorted(want - got)}
    return {"headlines": len(rows), "right": len(rows) - len(wrong), "correct": correct, "extra": extra, "missing": missing, "wrong": wrong}


def is_worse(new: dict, old: dict) -> bool:
    return new["right"] < old["right"]


def describe(s: dict) -> str:
    found, named = s["correct"] + s["extra"], s["correct"] + s["missing"]
    return (f"{s['right']} of {s['headlines']} headlines right ({s['right'] / s['headlines']:.1%}). "
            f"Links that are correct: {s['correct'] / max(found, 1):.1%} ({s['extra']} wrong). "
            f"Companies found: {s['correct'] / max(named, 1):.1%} ({s['missing']} missed).")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--against", type=Path, help="another copy of the project to compare with, such as main")
    ap.add_argument("--root", type=Path, default=HERE.parent, help=argparse.SUPPRESS)
    ap.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    sys.path.insert(0, str(args.root.resolve()))
    new = score(seed_universe(args.root), load())
    if args.json:
        print(json.dumps(new))
        return 0
    print(describe(new))
    if not args.against:
        for headline, w in new["wrong"].items():
            print(f"  {headline}\n      " + "; ".join(f"{k}: {', '.join(v)}" for k, v in w.items() if v))
        return 0
    # the same headlines, run through the other copy's code in its own process
    out = subprocess.run([sys.executable, __file__, "--json", "--root", str(args.against)], capture_output=True, text=True, encoding="utf-8", check=True)
    old = json.loads(out.stdout)
    print("Before: " + describe(old))
    for title, names in (("Newly wrong", new["wrong"].keys() - old["wrong"].keys()), ("Fixed", old["wrong"].keys() - new["wrong"].keys())):
        print(f"{title}: {len(names)}" + "".join(f"\n  {n}" for n in sorted(names)))
    if is_worse(new, old):
        print("BLOCKED: fewer headlines are right than before this change.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
