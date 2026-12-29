"""The advice set is sound, and its gate blocks a change that makes the advice worse (rules broken here on purpose)."""
import re
import sys
from collections import Counter
from pathlib import Path

import pytest

from newsroom import advisor

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evals"))
import score_advice as evals  # noqa: E402

ROWS = evals.load()
HEADLINES = [r["headline"] for r in ROWS]
NEVER = re.compile("(?!)")


@pytest.fixture(scope="module")
def healthy():
    return evals.score(ROWS, evals.suggest(HEADLINES))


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
    lambda mp: mp.setattr(advisor, "_POS", NEVER),
    lambda mp: mp.setattr(advisor, "_NEG", NEVER),
    lambda mp: (mp.setattr(advisor, "_POS", advisor._NEG), mp.setattr(advisor, "_NEG", advisor._POS)),
    lambda mp: mp.setitem(advisor._EVENTS, "distress", advisor._EVENTS["funding_round"]),
    lambda mp: mp.setitem(advisor._EVENTS, "exit_acquisition", advisor._EVENTS["distress"]),
], ids=["no-good-words", "no-bad-words", "good-and-bad-swapped", "layoffs-are-good", "deals-are-bad"])
def test_the_gate_blocks_a_broken_rule(monkeypatch, healthy, break_it):
    break_it(monkeypatch)
    assert evals.is_worse(evals.score(ROWS, evals.suggest(HEADLINES)), healthy)
