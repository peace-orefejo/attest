"""A requested review, from its GitHub event to the outbound comment, entirely offline."""

import json
from unittest.mock import Mock, patch

import pytest

from attest import Attest, CheckResult, Finding, Report, Severity
from attest.code_review.writer import write as writer
from attest.github_action import main
from attest.github_action.github import GitHub, PullFile, PullRequestData
from attest.github_action.settings import Settings


@pytest.fixture
def request_review(tmp_path):
    event = {
        "action": "review_requested",
        "pull_request": {"number": 7, "state": "open"},
        "requested_reviewer": {"login": "attest-bot"},
    }
    path = tmp_path / "event.json"
    path.write_text(json.dumps(event))
    settings = Settings(
        token="t",
        api_key="offline",
        repository="o/r",
        reviewer="attest-bot",
        event_name="pull_request",
        event_path=path,
        fail_on_error=True,
        output_path=tmp_path / "out",
        summary_path=tmp_path / "summary",
    )
    github = Mock(spec=GitHub)
    github.pull_request.return_value = PullRequestData(
        number=7,
        base_sha="base",
        head_sha="head",
        files=[
            PullFile(path="cart.py", patch="@@ -1 +1 @@\n-total = 0\n+total = 1"),
            PullFile(path="new.py", previous_path="private/old.py", patch="+private_marker"),
        ],
    )
    files = {("REVIEW.md", "base"): None, (".attestignore", "base"): "private/"}
    github.file_at.side_effect = lambda path, ref: files[path, ref]
    github.post_review.return_value = "https://github.com/o/r/pull/7"
    return settings, github


def test_only_verified_issues_are_posted_without_unchecked_suggestions(request_review, tmp_path):
    settings, github = request_review
    issues = [
        writer.WrittenIssue(
            file="cart.py", line=1, text="Total starts at one.", suggestion="x = 9"
        ),
        writer.WrittenIssue(file="cart.py", line=1, text="Checkout breaks."),
    ]
    steps = [writer.Understanding(), writer.Design(), writer.Findings(issues=issues)]
    grades = [
        Report(results=[CheckResult(check="faithfulness", passed=True, findings=[finding])])
        for finding in (
            Finding(severity=Severity.PASS, verdict="supported", subject="total"),
            Finding(severity=Severity.WARN, verdict="unverifiable", subject="checkout"),
        )
    ]
    with (
        patch.object(writer, "call", side_effect=steps) as calls,
        patch.object(Attest, "evaluate", side_effect=grades),
    ):
        assert main(settings, github) == 0

    assert "private_marker" not in str(calls.call_args_list)
    github.post_review.assert_called_once()
    number, head, body, comments = github.post_review.call_args.args
    assert (number, head) == (7, "head")
    assert comments == [{"path": "cart.py", "line": 1, "side": "RIGHT", "body": issues[0].text}]
    published = body + (tmp_path / "summary").read_text()
    assert "Checkout breaks" not in published and "x = 9" not in published
    assert "dropped=1" in (tmp_path / "out").read_text()


def test_failed_review_does_not_expose_diagnostics(request_review, tmp_path, capsys):
    settings, github = request_review
    with patch.object(Attest, "review", side_effect=RuntimeError("private diagnostic")):
        assert main(settings, github) == 1

    github.post_review.assert_not_called()
    github.post_comment.assert_called_once()
    assert "private diagnostic" not in str(github.post_comment.call_args) + str(capsys.readouterr())
    assert (tmp_path / "out").read_text().strip() == "reviewed=false"
