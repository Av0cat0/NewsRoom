"""The advice set is sound, and its gate blocks a change that makes the advice worse (rules broken here on purpose)."""
import re
import sys
from collections import Counter
from pathlib import Path

import pytest

from newsroom import reading

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evals"))
import score_advice as evals  # noqa: E402

ROWS = evals.load()
HEADLINES = [r["headline"] for r in ROWS]
NEVER = re.compile("(?!)")


@pytest.fixture(scope="module")
def prepared():
    return evals.prepare(HEADLINES)


@pytest.fixture(scope="module")
def healthy(prepared):
    rules, items = prepared
    return evals.score(ROWS, [rules.advise(i).action for i in items])


def test_the_set_is_sound():
    count = Counter(r["action"] for r in ROWS)
    assert set(count) == set(evals.ACTIONS)
    assert min(count["buy"], count["avoid"]) >= 30 and count["watch"] >= 200
    assert len(set(HEADLINES)) == len(HEADLINES)


def test_the_same_code_is_not_blocked_and_the_order_does_not_matter(healthy):
    backwards = evals.suggest(HEADLINES[::-1])[::-1]
    assert evals.score(ROWS, backwards) == healthy


@pytest.mark.parametrize("always", evals.ACTIONS)
def test_always_the_same_answer_is_blocked(healthy, always):
    assert evals.is_worse(evals.score(ROWS, [always] * len(ROWS)), healthy)


@pytest.mark.parametrize("break_it", [
    lambda mp: mp.setattr(reading, "_GOOD", NEVER),
    lambda mp: mp.setattr(reading, "_BAD", NEVER),
    lambda mp: (mp.setattr(reading, "_GOOD", reading._BAD), mp.setattr(reading, "_BAD", reading._GOOD)),
    lambda mp: mp.setattr(reading, "_LAYOFFS", NEVER),
    lambda mp: mp.setattr(reading, "_BUYS", NEVER),
    lambda mp: mp.setattr(reading, "_PRIVATE", NEVER),
], ids=["no-good-words", "no-bad-words", "good-and-bad-swapped", "layoffs-ignored", "purchases-ignored", "private-companies-count"])
def test_the_gate_blocks_a_broken_rule(monkeypatch, prepared, healthy, break_it):
    break_it(monkeypatch)
    rules, items = prepared
    assert evals.is_worse(evals.score(ROWS, [rules.advise(i).action for i in items]), healthy)
