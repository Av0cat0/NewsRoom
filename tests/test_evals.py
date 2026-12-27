"""The headline set is sound, and its gate blocks a change that makes matching worse (rules broken here on purpose)."""
import re
import sys
from pathlib import Path

import pytest

from newsroom import universe

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evals"))
import score as evals  # noqa: E402

ROWS = evals.load()


@pytest.fixture(scope="module")
def healthy():
    return evals.score(evals.seed_universe(ROOT), ROWS)


def test_the_headline_set_is_sound():
    known = set(evals.seed_universe(ROOT).companies) | evals.NOT_LISTED_YET
    assert {c for r in ROWS for c in r["expected"]} <= known
    titles = [r["headline"] for r in ROWS]
    assert len(titles) == len(set(titles)) >= 200
    assert sum(not r["expected"] for r in ROWS) >= 60          # enough headlines where the right answer is "no company"


def test_the_same_code_is_not_blocked(healthy):
    assert not evals.is_worse(evals.score(evals.seed_universe(ROOT), ROWS), healthy)


@pytest.mark.parametrize("break_it", [
    lambda mp: mp.setattr(universe, "_EVERYDAY", {}),                         # Teva is nature and coins again
    lambda mp: mp.setattr(universe, "_CONTEXT", re.compile("")),              # ambiguous names always count
    lambda mp: mp.setattr(universe, "_CONTEXT", re.compile("(?!)")),          # ambiguous names never count
    lambda mp: mp.setattr(universe, "_alias_regex", lambda a: re.compile(re.escape(a), re.I)),        # parts of words count
    lambda mp: mp.setattr(universe, "_alias_regex", lambda a: re.compile(rf"\b{re.escape(a)}\b")),    # no Hebrew prefixes
], ids=["teva-rule", "context-always", "context-never", "parts-of-words", "no-prefixes"])
def test_the_gate_blocks_a_broken_rule(monkeypatch, healthy, break_it):
    break_it(monkeypatch)
    assert evals.is_worse(evals.score(evals.seed_universe(ROOT), ROWS), healthy)
