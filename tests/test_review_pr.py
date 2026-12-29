"""The local review: who is reviewed, what the reviewer may do, and that a failed review never counts as a pass."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import review_pr as rv  # noqa: E402

PR = {"number": 5, "state": "OPEN", "author": {"login": "owner"}, "isCrossRepository": False, "headRefOid": "a" * 40, "baseRefName": "main"}
BUG = {"severity": "important", "file": "newsroom/web.py", "line": 7, "problem": "It crashes", "when": "The list is empty"}


@pytest.fixture
def github(monkeypatch):
    """Records what the script tells GitHub; nothing leaves the test."""
    calls, pr = [], dict(PR)

    def run(*cmd, stdin=None):
        calls.append((cmd, stdin))
        if cmd[:3] == ("gh", "repo", "view"):
            return json.dumps({"nameWithOwner": "owner/repo", "owner": {"login": "owner"}})
        return json.dumps(pr) if cmd[:3] == ("gh", "pr", "view") else ""
    monkeypatch.setattr(rv, "run", run)
    monkeypatch.setattr(rv, "unpack", lambda pr, folder: None)
    run.pr, run.calls = pr, calls
    run.states = lambda: [a.split("=")[1] for cmd, _ in calls for a in cmd if a.startswith("state=")]
    run.comments = lambda: [text for cmd, text in calls if cmd[:3] == ("gh", "pr", "comment")]
    return run


def reply(monkeypatch, *findings):
    monkeypatch.setattr(rv, "ask", lambda folder, model: {"summary": "A change", "findings": list(findings)})


def test_a_clean_review_passes_and_an_important_finding_blocks(github, monkeypatch):
    reply(monkeypatch, {**BUG, "severity": "minor"})
    assert rv.review(5, "sonnet", False) == 0 and github.states() == ["pending", "success"]
    reply(monkeypatch, BUG)
    assert rv.review(5, "sonnet", False) == 1 and github.states()[-1] == "failure"
    assert "It crashes" in github.comments()[-1]


@pytest.mark.parametrize("change", [{"isCrossRepository": True}, {"author": {"login": "stranger"}}, {"state": "MERGED"}])
def test_only_the_owners_open_pull_requests(github, monkeypatch, change):
    github.pr.update(change)
    monkeypatch.setattr(rv, "ask", lambda *a: pytest.fail("a stranger's code reached the reviewer"))
    with pytest.raises(rv.NotReviewed):
        rv.review(5, "sonnet", False)
    assert github.states() == [] and github.comments() == []


def test_a_review_that_fails_is_never_a_pass(github, monkeypatch):
    def fail(folder, model):
        raise rv.NotReviewed("usage limit")
    monkeypatch.setattr(rv, "ask", fail)
    with pytest.raises(rv.NotReviewed):
        rv.review(5, "sonnet", False)
    assert github.states() == ["pending", "error"] and github.comments() == []


def test_a_crash_while_unpacking_is_not_reported_as_problems_found(github, monkeypatch):
    def broken(pr, folder):
        raise rv.tarfile.AbsoluteLinkError(rv.tarfile.TarInfo("link"))
    monkeypatch.setattr(rv, "unpack", broken)
    monkeypatch.setattr(sys, "argv", ["review_pr.py", "5"])
    monkeypatch.setattr(sys.stdout, "reconfigure", lambda **k: None, raising=False)
    assert rv.main() == 2 and github.states() == ["pending", "error"]


def test_a_dry_run_sends_nothing(github, monkeypatch):
    reply(monkeypatch, BUG)
    assert rv.review(5, "sonnet", True) == 1
    assert github.states() == [] and github.comments() == []


@pytest.mark.parametrize("out", [
    "", "not json", "[]", "{}", json.dumps({"is_error": True, "result": "limit reached"}), json.dumps({"result": "Looks good!"}),
    json.dumps({"structured_output": {"summary": "x"}}), json.dumps({"structured_output": {"summary": "x", "findings": [{**BUG, "severity": "fine"}]}}),
])
def test_an_unusable_answer_is_no_review(out):
    with pytest.raises(rv.NotReviewed):
        rv.answer(out)


def test_a_good_answer_is_read():
    assert rv.answer(json.dumps({"structured_output": {"summary": "x", "findings": [BUG]}}))["findings"] == [BUG]


def test_the_reviewer_can_only_read_and_gets_no_keys(monkeypatch):
    cmd = rv.command("claude", "sonnet")
    assert cmd[cmd.index("--tools") + 1] == "Read,Grep,Glob" and cmd[cmd.index("--permission-mode") + 1] == "dontAsk"
    assert {"--safe-mode", "--restricted", "--strict-mcp-config"} <= set(cmd)
    for name in ("ANTHROPIC_API_KEY", "GH_TOKEN", "TASE_KEY", "SMTP_PASSWORD"):
        monkeypatch.setenv(name, "x")
    assert not {"ANTHROPIC_API_KEY", "GH_TOKEN", "TASE_KEY", "SMTP_PASSWORD"} & set(rv.environment()) and "PATH" in {k.upper() for k in rv.environment()}


def test_a_line_that_does_not_exist_is_left_out(tmp_path):
    (tmp_path / "a.py").write_text("one\ntwo\n", encoding="utf-8")
    result = {"summary": "x", "findings": [{**BUG, "file": f, "line": n} for f, n in (("a.py", 2), ("a.py", 3), ("gone.py", 1), ("../a.py", 1))]}
    rv.check_lines(result, tmp_path)
    assert [f["line"] for f in result["findings"]] == [2, 0, 0, 0]
    assert "a.py, line 2:" in rv.comment(result, "c" * 40, "sonnet") and "line 0" not in rv.comment(result, "c" * 40, "sonnet")


def test_libraries_and_lock_files_are_named_although_they_are_not_shown(tmp_path, monkeypatch):
    def run(*cmd, stdin=None):
        if "--name-only" in cmd:
            return "newsroom/web.py\n" + ("" if rv.SKIP[0] in cmd else "requirements.lock\n")
        return "DIFF" if cmd[1] == "diff" else ""
    empty = rv.io.BytesIO()
    rv.tarfile.open(fileobj=empty, mode="w").close()
    monkeypatch.setattr(rv, "run", run)
    monkeypatch.setattr(rv.subprocess, "run", lambda *a, **k: type("R", (), {"stdout": empty.getvalue()}))
    rv.unpack(PR, tmp_path)
    text = (tmp_path / "change.diff").read_text(encoding="utf-8")
    assert "requirements.lock" in text and "newsroom/web.py" not in text and text.endswith("DIFF")


def test_text_in_a_comment_stays_text():
    text = rv.comment({"summary": "<img src=x> @someone ![a](https://evil.example/x) www.evil.example", "findings": [{**BUG, "problem": "line\n\n# big `code`"}]}, "b" * 40, "sonnet")
    assert "<img" not in text and "@someone" not in text and "](" not in text.replace("\\](", "") and "https://" not in text and "www." not in text and "\n# big" not in text
