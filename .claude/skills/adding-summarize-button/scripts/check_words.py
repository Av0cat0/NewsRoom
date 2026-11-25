#!/usr/bin/env python3
"""Checks NewsRoom's rule that a summary is never longer than MAX_WORDS (110) words.

  check_words.py                  every summary stored in the database
  check_words.py --self-test      the limit holds for hostile input; needs no database, network or API key
  check_words.py --text "..."     one text ('-' reads it from stdin)

Exit code: 0 = the rule holds, 1 = it is broken, 2 = the check could not run."""
from __future__ import annotations
import argparse
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[4]     # <repo>/.claude/skills/<skill>/scripts/check_words.py
sys.path.insert(0, str(ROOT))

try:
    from newsroom.summarize import MAX_WORDS, Summarizer, Summary, fit, lead_summary, word_count
except ImportError as exc:
    print(f"Cannot import the newsroom package from {ROOT}: {exc}")
    sys.exit(2)


def check_database() -> int:
    from newsroom.main import data_path, load_config
    path = data_path(load_config().get("db_path", "newsroom.db"))
    if not path.exists():
        print(f"No database at {path}. Start the service once, or run: python -m newsroom.main --once")
        return 2
    db = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)       # read-only: never touches the live data
    try:
        rows = db.execute("SELECT uid, text, words FROM summaries").fetchall()
    except sqlite3.OperationalError:
        print("The database has no summaries table yet (the service has not been updated or restarted).")
        return 2
    bad = [(uid, word_count(text), words) for uid, text, words in rows
           if word_count(text) > MAX_WORDS or word_count(text) != words]
    for uid, counted, stored in bad:
        print(f"FAIL {uid[:12]}: {counted} words counted, {stored} stored, limit {MAX_WORDS}")
    longest = max((word_count(t) for _, t, _ in rows), default=0)
    print(f"{'FAIL' if bad else 'OK'}: {len(rows)} summaries checked, longest {longest} words, limit {MAX_WORDS}")
    return 1 if bad else 0


def check_text(text: str) -> int:
    n = word_count(text)
    print(f"{'OK' if n <= MAX_WORDS else 'FAIL'}: {n} words, limit {MAX_WORDS}")
    return 0 if n <= MAX_WORDS else 1


def _sentences(n: int, per: int = 10) -> str:
    return " ".join(f"w{i}" + ("." if (i + 1) % per == 0 else "") for i in range(n))


def self_test() -> int:
    """Feed the limit-enforcing code input designed to break it. Each case must come out at <= MAX_WORDS words."""
    class Stubborn:                                   # a "model" that ignores every request to be shorter
        def __init__(self):
            self.calls = 0
            self.messages = SimpleNamespace(create=self._create)

        def _create(self, **kw):
            self.calls += 1
            return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=_sentences(400))])

    cases = {
        "empty": "", "whitespace only": " \n\t ", "one word": "word",
        "exactly the limit": _sentences(MAX_WORDS), "one over": _sentences(MAX_WORDS + 1),
        "5000 words, sentences": _sentences(5000), "5000 words, no punctuation": " ".join(["x"] * 5000),
        "long first sentence": "x " * 400 + ". Short one.", "Hebrew": "שלום עולם. " * 300,
        "no spaces at all": "x" * 20000, "newlines and tabs": "a\n\n\tb " * 400,
    }
    failed = 0
    for name, text in cases.items():
        for label, out in (("fit", fit(text)), ("lead", fit(lead_summary(text)))):
            n = word_count(out)
            ok = n <= MAX_WORDS
            failed += not ok
            print(f"{'ok  ' if ok else 'FAIL'} {label:4} {name}: {n} words")

    stubborn = Stubborn()
    out = Summarizer({}, client=stubborn).summarize("headline", "some article text " * 30)
    ok = out.words <= MAX_WORDS and stubborn.calls == 2 and out.source.startswith("llm:")
    failed += not ok
    print(f"{'ok  ' if ok else 'FAIL'} model that ignores the limit: {out.words} words after {stubborn.calls} calls (expected 2)")

    try:
        Summary(_sentences(MAX_WORDS + 1), "extract")
        refused = False
    except ValueError:
        refused = True
    failed += not refused
    print(f"{'ok  ' if refused else 'FAIL'} an over-long Summary cannot be built")
    print("FAIL" if failed else "OK", f"- {failed} problem(s), limit {MAX_WORDS}")
    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--text", help="check this text; '-' reads stdin")
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):           # Hebrew in output must not crash a cp1252 console
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if args.self_test:
        return self_test()
    if args.text is not None:
        return check_text(sys.stdin.read() if args.text == "-" else args.text)
    return check_database()


if __name__ == "__main__":
    sys.exit(main())
