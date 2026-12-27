"""Run one review: decide from the event, fetch the pull request, review it, post the result."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable

from ..api import Attest
from ..code_review import PullRequest, ReviewGuidelines, ReviewResult
from ..code_review.guidelines import parse_guidelines
from ..exclusions import Exclusions, as_exclusions, excluded_note
from ..llm.reasoning import parse_reasoning
from .comment import Failure, failure_body, inline_comments, review_body
from .github import GitHub, GitHubError, PullRequestData
from .payload import Json, as_obj, obj, text
from .settings import Settings
from .trigger import Skip, Trigger, decide


def main(settings: Settings | None = None, github: GitHub | None = None) -> int:
    """Review the pull request the event names, if it asks for one. Returns the exit code."""
    try:
        settings = settings or Settings.from_env()
        event = _load_event(settings)
        outcome = decide(settings.event_name, event, settings)
        if isinstance(outcome, Skip):
            _log("Skipping this event.")
            _outputs(settings, reviewed="false")
            return 0
        github = github or GitHub(settings.token, settings.repository, settings.api_url)
    except Exception:
        # Even validation errors can include the original environment or event fields.
        _report_failure(Failure.SETUP)
        return 1 if settings is None or settings.fail_on_error else 0
    try:
        return _review(settings, event, outcome, github)
    except _MissingRules:
        failure = Failure.RULES
    except GitHubError:
        failure = Failure.GITHUB
    except Exception:
        failure = Failure.REVIEW
    return _fail(settings, outcome, github, failure)


def _review(settings: Settings, event: Json, trigger: Trigger, github: GitHub) -> int:
    if not settings.api_key:
        return _fail(settings, trigger, github, _missing_key(settings, event))
    if trigger.comment_id is not None:
        _best_effort(lambda: github.react(trigger.comment_id or 0))
    data = github.pull_request(trigger.number)
    undiffed = [f.path for f in data.files if f.patch is None]
    if len(undiffed) == len(data.files):
        _log("Skipping: GitHub sent no diff for any file in this pull request.")
        _outputs(settings, reviewed="false")
        return 0
    rules = _rules(settings, github, data.base_sha)
    exclude = as_exclusions(_exclusions(settings, github, data.base_sha))
    pr = _pull_request(data, exclude)
    _log(f"Reviewing #{data.number} ({trigger.reason}): {len(pr.diffs)} file(s) with a diff.")
    result = Attest(
        settings.api_key,
        provider=settings.provider,
        model=settings.model,
        exclude=exclude,
        reasoning=parse_reasoning(settings.reasoning),
    ).review(pr, None, guidelines=rules, modes={"issue": "strict"})
    if result.writer_failure is not None:
        return _fail(settings, trigger, github, Failure.WRITER)
    url, body = _post(github, data, result, undiffed, rules is not None)
    _summary(settings, body)
    kept = len(result.kept)
    _outputs(
        settings,
        reviewed="true",
        kept=str(kept),
        dropped=str(len(result.decisions) - kept),
        review_url=url,
    )
    _log("Posted the review.")
    return 0


def _post(
    github: GitHub,
    data: PullRequestData,
    result: ReviewResult,
    undiffed: list[str],
    rules: bool,
) -> tuple[str, str]:
    """Post issues on their lines; if GitHub refuses a line, post them all in the body instead."""
    comments = inline_comments(result)
    body = review_body(result, head_sha=data.head_sha, undiffed=undiffed, rules=rules)
    if comments:
        try:
            return github.post_review(data.number, data.head_sha, body, comments), body
        except GitHubError as exc:
            if exc.status != 422:
                raise
            _log("GitHub refused the line comments. Posting them in the review body.")
    body = review_body(result, head_sha=data.head_sha, undiffed=undiffed, rules=rules, inline=False)
    return github.post_review(data.number, data.head_sha, body), body


def _pull_request(data: PullRequestData, exclude: Exclusions) -> PullRequest:
    diffs: dict[str, str] = {}
    for file in data.files:
        if file.patch is None:
            continue
        old = file.previous_path or file.path
        # Match GitHub's exact paths before serialization. Tabs and newlines in filenames
        # can otherwise be misread as separators in unified diff headers.
        if exclude.excludes(file.path) or (old != file.path and exclude.excludes(old)):
            diffs[file.path] = excluded_note(file.path)
        else:
            diffs[file.path] = f"--- a/{old}\n+++ b/{file.path}\n{file.patch}\n"
    return PullRequest(
        diffs=diffs,
        changed_files=[f.path for f in data.files],
        title=data.title,
        description=data.body,
        commit_messages=data.commit_messages,
    )


class _MissingRules(ValueError):
    """The configured rules file is missing from the base branch."""


def _rules(settings: Settings, github: GitHub, base_sha: str) -> ReviewGuidelines | None:
    """The review rules from the base branch, so the pull request can't rewrite them."""
    text = github.file_at(settings.guidelines, base_sha)
    if text is None:
        if settings.guidelines_set:
            raise _MissingRules
        return None
    return parse_guidelines(text, settings.guidelines)


def _exclusions(settings: Settings, github: GitHub, base_sha: str) -> list[str]:
    """`.attestignore` patterns from the base branch, so the pull request can't add or drop any."""
    if not settings.attestignore:
        return []
    text = github.file_at(".attestignore", base_sha)
    return text.splitlines() if text else []


def _missing_key(settings: Settings, event: Json) -> Failure:
    head = text(obj(obj(obj(event, "pull_request"), "head"), "repo"), "full_name")
    if settings.event_name == "pull_request" and head and head != settings.repository:
        return Failure.FORK
    return Failure.KEY


def _report_failure(reason: Failure) -> None:
    print(f"::error title=attest review::{reason.value}", file=sys.stderr)


def _fail(settings: Settings, trigger: Trigger, github: GitHub, reason: Failure) -> int:
    _report_failure(reason)
    if trigger.asked:
        _best_effort(lambda: github.post_comment(trigger.number, failure_body(reason)))
    _best_effort(lambda: _outputs(settings, reviewed="false"))
    return 1 if settings.fail_on_error else 0


def _load_event(settings: Settings) -> Json:
    try:
        with settings.event_path.open(encoding="utf-8") as handle:
            event: object = json.load(handle)
    except (OSError, ValueError):
        return {}
    return as_obj(event)


def _best_effort(call: Callable[[], object]) -> None:
    try:
        call()
    except Exception:
        _log("An optional notification or output could not be written.")


def _summary(settings: Settings, body: str) -> None:
    if settings.summary_path is not None:
        with settings.summary_path.open("a", encoding="utf-8") as handle:
            handle.write(body + "\n")


def _outputs(settings: Settings, **values: str) -> None:
    if settings.output_path is None:
        return
    with settings.output_path.open("a", encoding="utf-8") as handle:
        for name, value in values.items():
            handle.write(f"{name.replace('_', '-')}={value}\n")


def _log(message: str) -> None:
    print(message, flush=True)
