---
title: "Check an AI review bot's comments in one call"
description: "Use check_findings() to check review comments and answers against a Git diff before posting them."
---

# In your review bot

If you already have a review bot and only want to know which of its comments to post, you need
one function. Pass the change and what the bot said. Each result includes a decision and a reason.

```python
from attest import check_findings

results = check_findings(
    diff,  # the output of `git diff base...head`
    ["cart_total no longer checks for a missing user, so user.discount raises when user is None.",
     "The loop in cart_total reads one past the end of items."],
)

for r in results:
    if r.keep:
        post_comment(r.text)
    else:
        print("dropped:", r.text, "-", r.reason)
```

Set `ANTHROPIC_API_KEY` to supply a model key, or pass
`key=`, `provider=` and `model=` (see [models and providers](../providers.md)).

## Answers to questions

If people ask your bot questions about the change, pass the answers too. They come back after
the findings, with their `question` set.

```python
results = check_findings(
    diff,
    findings,
    answers={"Does this change the public API?": "No, only private helpers changed."},
)
```

This helper uses strict mode for both findings and answers. It drops a comment if the
checker extracts no claims. A single contradicted, unverifiable or unchecked claim
also drops the entire comment. For example, a diff might prove
that a guard was removed without showing whether any caller can pass a missing user.
Send that uncertainty to a human reviewer. The lower-level `Attest.review()` API retains
its configurable modes and defaults to lenient checks for issues.

## What you get back

One `CheckedFinding` per finding, then one per answer, in the order you passed them.

| Field | Meaning |
|---|---|
| `text` | The finding or answer. |
| `question` | The original question for an answer, or `None` for a finding. |
| `keep` | `True` when the diff backs it up. Post it only then. |
| `reason` | The check's summary when kept, or the first reason for dropping the comment. |
| `reasons` | Every finding that dropped it, one line each. Empty when kept. |

## Options

| Option | Default | Meaning |
|---|---|---|
| `diff` | | `git diff` output, or a `{path: diff}` mapping. |
| `findings` | `()` | The bot's comments, as a list of strings. |
| `answers` | `None` | `{question: answer}`. |
| `guidelines` | `None` | Your [review rules](guidelines.md), as markdown text or a path. When given, anything that breaks them is dropped too. Without them, no rules check runs, which saves a model call per comment. |
| `provider`, `model`, `key` | Anthropic, its default model, the environment | Which model checks the comments. |
| `attest` | `None` | An `Attest` you built yourself, to set anything else: [exclusions](index.md#leaving-files-out), a budget, caching, reasoning. |

For a raw Git diff, the helper decodes Git’s quoted UTF-8 filenames and checks both
sides of a rename against the configured exclusions. Invalid quoted paths raise
`ValueError` before review. For a mapping, use the actual repository-relative filenames
as keys and one diff per file. When an output refers only to excluded files, it is
dropped without grading the hidden contents.

The pull request is also scanned for planted instructions aimed at AI reviewers, and a comment
that obeyed one is dropped ([injection in diffs](injection.md)).

## When you need more

`check_findings` covers the common case. Use [`Attest().review`](index.md) when you want
per-file summaries, the files your bot read, the injection result, or attest to
[write the review](writing.md) itself.
