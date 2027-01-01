"""The daily source check: a source broken on purpose gives exactly one issue, and nothing else does."""
import importlib.util
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from test_faults import FAULTS

from newsroom.portfolio.prices import SourceError

spec = importlib.util.spec_from_file_location("check_sources", Path(__file__).resolve().parent.parent / "tools" / "check_sources.py")
cs = importlib.util.module_from_spec(spec)
sys.modules["check_sources"] = cs          # dataclasses look their module up
spec.loader.exec_module(cs)


@pytest.fixture()
def world(monkeypatch, tmp_path):
    """A fake GitHub, internet and calendar. `run(**answers)` is one run; an answer is a bool, an error, or a list of them."""
    class World:
        issues, calls, internet, github, today = [], [], True, True, date(2027, 1, 1)
        file = tmp_path / "state.json"

        def run(self, dry_run=False, quiet_days=3, hosts=None, **answers):
            def ask(name):
                self.calls.append(name)
                a = answers[name]
                a = a.pop(0) if isinstance(a, list) else a
                if isinstance(a, Exception):
                    raise a
                return a
            sources = [cs.Source(n, (hosts or {}).get(n, n + ".example"), lambda n=n: ask(n), quiet_days) for n in answers]
            return cs.check(sources, self.file, None, dry_run, sleep=lambda s: None)

        def days(self, n, **answers):
            for _ in range(n):
                self.run(**answers)
                self.today += timedelta(days=1)

    w = World()
    w.issues, w.calls = [], []

    def gh(*args, stdin=None):
        if not w.github:
            raise OSError("gh failed")
        if args[1] == "list":
            assert args[args.index("--author") + 1] == "@me"       # a stranger's issue must not silence a report
            return json.dumps([{"body": i["body"], "closedAt": i["closedAt"]} for i in w.issues])
        w.issues.append({"title": args[args.index("--title") + 1], "body": stdin, "closedAt": None})
        return "https://github.example/1"

    class Today(date):
        @classmethod
        def today(cls):
            return w.today
    monkeypatch.setattr(cs, "gh", gh)
    monkeypatch.setattr(cs, "online", lambda client: w.internet)
    monkeypatch.setattr(cs, "date", Today)
    return w


def limited():
    return httpx.HTTPStatusError("x", request=httpx.Request("GET", "https://a"), response=httpx.Response(429))


DOWN = httpx.ConnectError("https://secret.example/?key=SECRET")


def test_a_broken_source_gives_one_issue_while_it_is_open(world):
    world.days(4, good=True, bad=DOWN)
    assert [i["title"] for i in world.issues] == ["Source check: bad stopped working"]
    assert "does not answer (ConnectError) (since 2027-01-01)" in world.issues[0]["body"]


def test_the_issue_never_holds_the_error_message(world):
    world.run(a=DOWN, b=RuntimeError("SECRET"), c=ValueError("SECRET"))
    assert len(world.issues) == 3 and "SECRET" not in json.dumps(world.issues)


def test_a_failure_that_passes_is_not_reported(world):
    assert world.run(a=[DOWN, DOWN, True]) == 0
    assert world.issues == [] and world.calls == ["a"] * 3


def test_too_many_requests_is_reported_on_the_third_day_in_a_row(world):
    world.days(2, a=limited())
    world.days(1, a=True)
    world.days(2, a=limited())
    assert world.issues == []
    world.days(1, a=limited())
    assert len(world.issues) == 1


def test_a_quiet_source_is_reported_after_its_own_number_of_checked_days(world):
    world.days(2, a=False, quiet_days=3)
    world.today += timedelta(days=30)                  # the computer was off: says nothing about the source
    assert world.issues == []
    world.days(1, a=False, quiet_days=3)
    assert len(world.issues) == 1 and world.calls == ["a"] * 3        # and quiet is not asked again the same day


def test_no_internet_reports_nothing_and_is_tried_again(world):
    world.internet = False
    assert world.run(a=DOWN) == 3
    assert world.calls == [] and not world.file.exists()
    world.internet = True
    assert world.run(a=True) == 0 and world.calls == ["a"]


def test_internet_lost_during_the_check_reports_nothing(world, monkeypatch):
    answers = [True, False]
    monkeypatch.setattr(cs, "online", lambda client: answers.pop(0))
    assert world.run(a=DOWN) == 3
    assert world.issues == [] and not world.file.exists()


def test_once_a_day(world):
    world.run(a=True)
    world.run(a=True)
    assert world.calls == ["a"]


def test_github_failing_is_tried_again_the_same_day(world):
    world.github = False
    assert world.run(a=DOWN) == 1
    world.github = True
    assert world.run(a=DOWN) == 0 and len(world.issues) == 1


def test_after_the_issue_is_closed_there_is_time_to_deploy_the_fix(world):
    world.days(1, a=DOWN)
    world.issues[0]["closedAt"] = datetime.now(timezone.utc).isoformat()
    world.days(1, a=DOWN)
    assert len(world.issues) == 1
    world.issues[0]["closedAt"] = (datetime.now(timezone.utc) - timedelta(days=4)).isoformat()
    world.days(1, a=DOWN)
    assert len(world.issues) == 2


def test_one_cause_gives_one_issue(world):
    world.run(a=DOWN, b=DOWN, c=DOWN, hosts={"a": "google", "b": "google"})
    assert [i["title"] for i in world.issues] == ["Source check: 2 sources at google stopped working", "Source check: c stopped working"]
    world.issues.clear()
    world.today += timedelta(days=1)
    world.run(**{n: DOWN for n in "abcdef"})
    assert [i["title"] for i in world.issues] == ["Source check: 6 sources stopped working"]


def test_a_preview_changes_nothing(world):
    assert world.run(dry_run=True, a=DOWN) == 0
    assert world.issues == [] and not world.file.exists()


# ---- the real list of sources, with every source broken in every way of the fault tests ----------------------
@pytest.fixture()
def sources(cfg, monkeypatch):
    monkeypatch.setenv("TASE_API_KEY", "test")
    return lambda answer: (lambda c: cs.news_sources(cfg, c) + cs.price_sources(cfg, c))(httpx.Client(transport=httpx.MockTransport(answer)))


@pytest.mark.parametrize("fault", FAULTS, ids=FAULTS.keys())
def test_every_source_notices_every_fault(sources, fault):
    results = {s.name: cs.ask(s) for s in sources(FAULTS[fault])}
    assert len(results) > 25
    # an offerings list of the wrong shape looks like a day without offerings; quiet_days catches that one
    passed = {n: r for n, r in results.items() if r.kind != (cs.LIMITED if fault == "too many 429" else cs.FAILED)}
    assert set(passed) <= ({"TASE Offerings"} if fault == "wrong shape" else set()), passed
    assert all(r.kind != cs.OK for r in results.values())


def feed(days_ago):
    when = (datetime.now(timezone.utc) - timedelta(days=days_ago)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    return (f'<rss version="2.0"><channel><title>x</title><item><title>t</title><link>https://x/1</link><pubDate>{when}</pubDate>'
            '</item></channel></rss>')


@pytest.mark.parametrize("body,kind", [(feed(0), "ok"), (feed(30), "quiet"), ('<rss version="2.0"><channel><title>x</title></channel></rss>', "quiet")])
def test_a_feed_that_stopped_publishing_is_quiet(sources, body, kind):
    found = {cs.ask(s).kind for s in sources(lambda r: httpx.Response(200, text=body)) if s.name in ("Ynet", "Geektime")}
    assert found == {kind}


def test_an_old_price_is_a_failure(sources):
    chart = {"chart": {"result": [{"meta": {"currency": "USD", "regularMarketPrice": 5, "regularMarketTime": 1700000000, "symbol": "AAPL"}}]}}
    s = next(s for s in sources(lambda r: httpx.Response(200, json=chart)) if s.name == "Yahoo: US prices")
    assert cs.ask(s).kind == cs.FAILED and "days old" in cs.ask(s).text


def test_no_key_means_not_set_up_rather_than_broken(cfg, monkeypatch):
    monkeypatch.delenv("TASE_API_KEY", raising=False)
    assert "TASE Offerings" not in [s.name for s in cs.news_sources(cfg, None)]


def test_price_sources_429_is_a_limit():
    def ask():
        raise SourceError("Yahoo answered 429")
    assert cs.ask(cs.Source("a", "a", ask)).kind == cs.LIMITED
