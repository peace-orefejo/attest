"""One call for review bots: check findings against a diff and get keep or drop with a reason."""

from __future__ import annotations

import codecs
import re
from collections.abc import Iterator, Mapping, Sequence
from io import StringIO

from pydantic import BaseModel, Field

from .api import Attest
from .code_review import PullRequest, ReviewOutput
from .code_review.guidelines import GuidelinesInput
from .code_review.review import OutputDecision
from .exclusions import Exclusions
from .providers import DEFAULT_PROVIDER
from .results import Finding

_GIT_HEADER = "diff --git "
_QUOTED_PATH = re.compile(r'"(?:[^"\\]|\\(?:[abfnrtv"\\]|[0-3][0-7]{2}))*"')
_HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@")


class CheckedFinding(BaseModel):
    """One finding or answer, and whether the diff supports it."""

    text: str
    question: str | None = None
    """The question, when this is an answer to one."""
    keep: bool
    """True when the diff backs it up. Post it only then."""
    reason: str
    """Why, in one line: what the check found, or what dropped it."""
    reasons: list[str] = Field(default_factory=list[str])
    """Every finding that dropped it, one line each. Empty when kept."""


def check_findings(
    diff: str | Mapping[str, str],
    findings: Sequence[str] = (),
    *,
    answers: Mapping[str, str] | None = None,
    guidelines: GuidelinesInput = None,
    provider: str = DEFAULT_PROVIDER,
    model: str | None = None,
    key: str | None = None,
    attest: Attest | None = None,
) -> list[CheckedFinding]:
    """Check what an AI reviewer said about a change against the change itself.

    `diff` is the output of `git diff` (or a `{path: diff}` mapping). `findings` are the
    reviewer's comments; `answers` maps each question asked about the change to the reviewer's
    answer. Returns one `CheckedFinding` per finding, then one per answer, in order.

    Both findings and answers use strict mode. Contradictions, unverifiable claims and
    unchecked claims drop the output. Pass `guidelines` (your review rules, as markdown text
    or a path) to also drop anything that breaks them. Pass an `Attest` to choose every other
    setting; otherwise one is built from `provider`, `model` and `key` (or the usual environment
    variable). Needs a model key, like every check that calls a model.
    """
    answers = dict(answers or {})
    if not findings and not answers:
        raise ValueError("Pass at least one finding or answer to check.")
    if isinstance(findings, str):
        raise TypeError("findings is a list of comments; wrap a single one in a list.")
    diffs = split_diff(diff) if isinstance(diff, str) else dict(diff)
    if not diffs:
        raise ValueError("The diff is empty: there is nothing to check the findings against.")
    outputs = [ReviewOutput(output_type="issue", text=text) for text in findings]
    outputs += [
        ReviewOutput(output_type="canvas_answer", text=answer, question=question)
        for question, answer in answers.items()
    ]
    judge = attest or Attest(key, provider=provider, model=model)
    if judge.exclusions.active:
        diffs = _respect_aliases(diffs, judge.exclusions)
    result = judge.review(
        PullRequest(diffs=diffs, changed_files=list(diffs)),
        outputs,
        modes={"issue": "strict", "canvas_answer": "strict"},
        guidelines=guidelines,
        follow_guidelines=guidelines is not None,
    )
    return [_checked(decision) for decision in result.decisions]


def split_diff(text: str) -> dict[str, str]:
    """Split a multi-file unified diff, such as `git diff` output, into `{path: diff}`.

    Raises ValueError when no file header names a path, since then the findings can't be
    matched to files.
    """
    diffs: dict[str, str] = {}
    for chunk in _chunks(text):
        names = _header_names(chunk)
        if not names:
            if any(line.startswith(("@@", _GIT_HEADER)) for line in chunk):
                raise ValueError(
                    "Could not find a file name in the diff. Pass the full `git diff` output "
                    "or a {path: diff} mapping."
                )
            continue
        path = names[0]
        diffs[path] = diffs.get(path, "") + "".join(chunk)
    return diffs


def _chunks(text: str) -> Iterator[list[str]]:
    """Only treat ---/+++ as headers outside the line counts of a unified hunk."""
    lines = list(StringIO(text))
    current: list[str] = []
    old = new = 0
    git_header = False
    for i, line in enumerate(lines):
        if line.startswith(_GIT_HEADER):
            if current:
                yield current
            current = []
            old = new = 0
            git_header = True
        elif header := _HUNK.match(line):
            git_header = False
            old = int(header[1] or "1")
            new = int(header[2] or "1")
        elif old or new:
            if line[0] in "- ":
                old = max(0, old - 1)
            if line[0] in "+ ":
                new = max(0, new - 1)
        elif (
            current
            and not git_header
            and line.startswith("--- ")
            and i + 1 < len(lines)
            and lines[i + 1].startswith("+++ ")
        ):
            yield current
            current = []
        current.append(line)
    if current:
        yield current


def _header_names(chunk: list[str]) -> list[str]:
    """Prefer the new name, retaining the old name for deletion and exclusion checks."""
    before: list[str] = []
    after: list[str] = []
    for line in chunk:
        line = line.rstrip("\r\n")
        if line.startswith("@@"):
            break
        if line.startswith(("+++ ", "--- ")):
            path = _unquote(line[4:].split("\t", 1)[0])
            if path and path != "/dev/null":
                names = after if line.startswith("+++") else before
                names.append(path[2:] if path.startswith(("a/", "b/")) else path)
        elif line.startswith(("rename to ", "copy to ")):
            after.append(_unquote(line.split(" ", 2)[2]))
        elif line.startswith(("rename from ", "copy from ")):
            before.append(_unquote(line.split(" ", 2)[2]))
    if after or before:
        return after + before
    # Mode-only and binary changes have no ---/+++ pair or rename metadata.
    if chunk[0].startswith(_GIT_HEADER):
        rest = chunk[0][len(_GIT_HEADER) :].rstrip("\r\n")
        if rest.startswith('"'):
            first = _QUOTED_PATH.match(rest)
            if first is None:
                raise ValueError("Invalid quoted Git file name")
            second = rest[first.end() :].removeprefix(" ")
            return [_unquote(second).removeprefix("b/"), _unquote(first[0]).removeprefix("a/")]
        # Both sides name the same file. A path may itself contain the string " b/".
        half = len(rest) // 2
        if rest[half : half + 3] == " b/" and rest[2:half] == rest[half + 3 :]:
            return [rest[half + 3 :]]
    return []


def _unquote(path: str) -> str:
    """Git represents non-ASCII bytes as octal escapes. Decode the bytes as UTF-8 once."""
    if not path.startswith('"'):
        return path
    if not _QUOTED_PATH.fullmatch(path):
        raise ValueError("Invalid quoted Git file name")
    return codecs.escape_decode(path[1:-1].encode())[0].decode("utf-8")


def _respect_aliases(diffs: dict[str, str], exclusions: Exclusions) -> dict[str, str]:
    """Key a renamed or mapped diff by any excluded alias so review masks it everywhere."""
    result: dict[str, str] = {}
    for path, body in diffs.items():
        aliases = (name for chunk in _chunks(body) for name in _header_names(chunk))
        target = next((name for name in aliases if exclusions.excludes(name)), path)
        result[target] = result.get(target, "") + body
    return result


def _checked(decision: OutputDecision) -> CheckedFinding:
    reasons = [_line(finding) for finding in decision.reasons]
    if decision.keep:
        reason = decision.summary or "Passed strict review."
    elif reasons:
        extra = len(reasons) - 1
        reason = reasons[0] + (f" (and {extra} more)" if extra else "")
    else:
        reason = "Dropped: " + (decision.summary or "it could not be checked.")
    return CheckedFinding(
        text=decision.text,
        question=decision.question,
        keep=decision.keep,
        reason=reason,
        reasons=reasons,
    )


def _line(finding: Finding) -> str:
    what = finding.verdict.replace("_", " ")
    subject = finding.subject.strip()
    line = f"{what}: {subject}" if subject else what
    reason = finding.reason.strip()
    return f"{line} ({reason})" if reason else line
