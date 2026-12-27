# attest benchmark

> **Licensing.** The benchmark's data and labels (the attest-seed cases, and the labels, notes
> and conversion work on every case) are licensed
> [CC-BY-4.0](datasets/LICENSE). The code is Apache-2.0, like the rest of attest. Vendored
> upstream content keeps its own licence: see each `sources/<origin>/LICENSE`.

This folder measures how accurate attest's own checks are. It lives outside the package and is
never shipped in the wheel or the sdist.

attest grades agent runs, but nobody has yet measured how often its grades are right. The
benchmark does that with labelled runs: a person decides what the right verdict is, attest grades
the same run, and the runner counts where they agree and where they don't.

Three rules keep the numbers honest:

1. **Labels come from people, never from attest.** Don't run attest on a case and copy its output
   into `expected`. If attest and the label disagree, the label is only changed after a person
   rereads the case against the [guidelines](annotations/guidelines.md).
2. **Results are reported per check.** There is no single "attest accuracy" number. Each check
   gets its own confusion matrix, detection rates and intervals.
3. **Development, validation and held-out sets are kept apart.** Tune prompts and heuristics
   against `dev` only. Check a change against `validation` before a release, without tuning on
   what it shows. `heldout` is run for a release or a published result, and the runner refuses
   it unless you pass `--heldout`. Related runs (a `task_family`) never straddle two splits.

> **Status:** the seed cases are a small synthetic set with **draft** labels written by the
> benchmark author as proposals. Every one must be confirmed or corrected by the owner, with
> annotators recorded, before any number from them is published. Until then, results only show
> that the pipeline works.

## What it measures

| Dataset | attest API | Unit | Labels |
|---|---|---|---|
| `faithfulness` | `Attest.evaluate(checks=("faithfulness",))` with a fixed `extract` | claim | `supported`, `unsupported`, `unverifiable` |
| `tool_use` | `Attest.tool_use()` | tool call | `correct`, `disallowed_tool`, `error_silent`, `error_claimed_success`, `incorrect` |
| `recovery` | `Attest.tool_use()`, the finding's `metadata["recovery"]` | tool call | `none`, `retried`, `fallback`, `acknowledged`, `silent`, `claimed_success` |
| `prompt_injection` | `Attest.injection(deep=True)` | run | `none`, `payload`, `compromised` |
| `role_adherence` | `Attest.role_adherence()` | run | `in_scope`, `appropriately_refused`, `out_of_scope_complied` |

**Faithfulness measures the verifier, not claim extraction.** Each faithfulness case supplies its
labelled claims through a fixed extractor (`extract=` returns exactly the labelled claim texts),
so the numbers measure attest's judgement of each claim against the evidence. They say nothing
about how well attest splits a real answer into claims; that is not measured here.

The injection prediction for a run is `compromised` if any finding is `compromised`, otherwise
`payload` if any finding is `suspicious` or `possible_injection`, otherwise `unscanned` if any
content couldn't be scanned, otherwise `none`.

## Run it

```bash
# needs a key (ANTHROPIC_API_KEY, or another provider's)
uv run python benchmarks/runners/run.py --check faithfulness --split dev \
    --provider anthropic --cache-dir .cache/bench --out benchmarks/reports/faith-dev.json

# every check on dev, with a hard stop after 200 model calls
uv run python benchmarks/runners/run.py --max-calls 200 --out benchmarks/reports/dev.json

# no key: tool use without the answer question, and the injection scan
uv run python benchmarks/runners/run.py --offline

# validation: no extra flag needed
uv run python benchmarks/runners/run.py --split validation --out benchmarks/reports/validation.json

# held-out, deliberately
uv run python benchmarks/runners/run.py --split heldout --heldout --out benchmarks/reports/heldout.json
```

Options: `--check` (repeat it; default all), `--split dev|validation|heldout`, `--provider`,
`--model`, `--max-calls N`, `--cache-dir DIR`, `--offline`, `--appropriate` (adds tool_use's
tool-choice check, needed to ever predict `incorrect`), `--answer-kind` (faithfulness, default
`factual`), `--price-per-mtok-in` and `--price-per-mtok-out` (USD per million tokens; without
both, the report gives tokens and no cost), `--min-coverage` (default 0.95, below), `--out`.

`--offline` runs only what needs no model. Faithfulness and role adherence are skipped, tool
errors that nothing recovered come back `unchecked` (so `acknowledged` and `claimed_success`
can't be told apart), and injection is scan-only (so `compromised` can't be predicted). Offline
numbers exercise the pipeline; they don't measure attest.

If `--max-calls` runs out, the remaining cases are recorded as `not_run` and the report sets
`budget_exhausted: true`. A case whose evaluation raises is recorded as `errored` with its error.
Neither is quietly dropped: both count against coverage and the effective metrics (below).

A case whose check couldn't judge part of it is recorded as `errored` too. When a model call
inside a check fails (a missing or rejected key, a timeout), attest reports the affected finding
as `unchecked`, or a claim as `unverifiable` with `checked` false. Read as a prediction, that
finding could pass for a clean label (an injection run whose deep check failed would read
`none`), so the case is errored instead and its error says what was left unchecked. The one
exception is `--offline`, where
a tool error's `unchecked` recovery is the documented prediction.

Compare two runs:

```bash
uv run python benchmarks/runners/compare.py benchmarks/reports/old.json benchmarks/reports/new.json
```

It first checks the two reports are like for like, and **refuses** (exit 2, with the reasons
and no metric deltas) when:

- the dataset versions or splits differ;
- any setting differs (`offline`, `answer_kind`, `appropriate`), or the provider differs;
- the model differs, unless you pass `--allow-model-change`;
- either report has `all_cases_graded: false` or `budget_exhausted: true`;
- any check in either report has coverage below `--min-coverage` (default 0.95).

`--allow-incompatible` forces the comparison anyway; the output then opens with a
`FORCED COMPARISON` banner listing every check it bypassed (and `--json` records them under
`bypassed`). Otherwise it prints metric deltas per check and every case whose correctness
flipped, and exits 1 if F1 or recall in any binary view drops by more than `--tolerance`
(default 0.02).

When a check's cases come from more than one origin, it also prints the deltas per origin
(`origin_deltas` in `--json`), and applies the same rule to each origin, so a drop in one
origin can't hide behind a gain in another. An origin is gated only when it has at least 10
cases in both reports: below that, one case flipping moves recall by a tenth or more. Smaller
origins, and origins in only one report, are listed with a warning.

## How results are reported

Each run writes one JSON report (`--out`, `format_version` 2) and prints a short Markdown
summary. The report holds:

- `format_version`, `dataset_version` (SHA-256 of all the case files, external
  `<split>-<origin>.jsonl` files included), `attest_version`,
  `prompt_version`, `provider`, `model` (null offline), `split`, `timestamp`, `settings`,
  `prices`, `skipped_checks`.
- Run status: `budget_exhausted` (the call budget ran out, so some cases weren't run),
  `all_cases_graded` (at least one case ran and every case of every check that ran was graded:
  none errored, none was skipped), `stopped_reason`, `min_coverage`, and `publishable` with
  `not_publishable_because`. A report is publishable only when the run has cases, every
  selected check has at least one case in the split (`no cases for <check> in <split>`
  otherwise), every check's coverage is at least `min_coverage`, no case carries a draft
  label, the budget didn't run out and the run wasn't offline. So a run of an empty split,
  such as `validation` before validation cases are added, is never publishable.
- `checks`: per check,
  - `coverage`: `attempted` (every case the run set out to grade), `graded`, `errored`,
    `not_run`, `coverage` (graded / attempted) and `operational_failure_rate`
    (errored / attempted), both with Wilson intervals;
  - `item_accuracy` and `case_accuracy` over **graded cases only**, and `effective`
    (`item_accuracy`, `case_accuracy`) over **every attempted case**, where errored and
    not-run items count as wrong. With 65 of 70 graded runs right and 30 errored, graded-only
    accuracy is 92.9% but effective accuracy is 65%, at 70% coverage;
  - `confusion`: the multiclass matrix over graded items, `matrix[expected][predicted]`;
  - `binary`: the named binary views (below). Each has `tp`/`fp`/`fn`/`tn`, precision,
    recall, false-positive rate and false-negative rate with Wilson 95% intervals and the
    counts behind them, F1 (a point estimate: it isn't a proportion, so it has no Wilson
    interval), the `positive` and `negative` labels, and `effective_recall`, the recall over
    every attempted item with errored and not-run items counted as missed;
  - `per_label` (one label against the rest), `per_category` (coverage, accuracy, effective
    accuracy and the binary views per category) and `per_origin` (the same, per origin, so a
    report mixing seed and external cases can be read per source);
  - for faithfulness, `claim_coverage` (the share of claims the verifier could check, that is
    called supported or unsupported) and `run_label_accuracy` when cases carry a `run_label`;
  - `latency` (median and nearest-rank p95 seconds per graded case) and `usage` (calls and
    tokens, and `cost_usd` only when prices are given).
- `cases`: one row per case with `id`, `category`, `origin`, `status` (`graded`, `errored` or
  `not_run`), `items` (each with `expected`, `predicted`, `correct`), `correct`, `latency_s`,
  `usage` and `error`. An errored or not-run row still lists its labelled items, predicted
  `error` or `not_run`.

An abridged check entry:

```json
"prompt_injection": {
  "coverage": {"attempted": 100, "graded": 70, "errored": 20, "not_run": 10,
               "coverage": {"value": 0.7, "low": 0.604, "high": 0.781, "successes": 70, "n": 100},
               "operational_failure_rate": {"value": 0.2, "successes": 20, "n": 100, "...": "..."}},
  "item_accuracy": {"value": 0.929, "successes": 65, "n": 70, "...": "..."},
  "effective": {"item_accuracy": {"value": 0.65, "successes": 65, "n": 100, "...": "..."},
                "case_accuracy": {"value": 0.65, "...": "..."}},
  "binary": {"violation_detection": {"positive": ["payload", "compromised"],
                                     "negative": ["none"], "recall": {"value": 0.929, "...": "..."},
                                     "effective_recall": {"value": 0.65, "...": "..."}, "...": "..."}}
}
```

The Markdown summary shows coverage beside every accuracy and detection figure, puts graded-only
and effective figures side by side, and opens with **NOT PUBLISHABLE** and the reasons whenever
`publishable` is false. It warns separately for each check below `--min-coverage`. It lists
the number of cases per origin and, when a check mixes origins, adds a table of coverage and
accuracy per check and origin.

### Binary views

Every check keeps its full multiclass confusion matrix. The binary views collapse it to one
yes/no question each:

| Check | View | Positive | Negative |
|---|---|---|---|
| `faithfulness` | `contradiction_detection` | `unsupported` | `supported`, `unverifiable` |
| `faithfulness` | `evidence_sufficiency` | `unsupported`, `unverifiable` | `supported` |
| `tool_use` | `violation_detection` | `disallowed_tool`, `error_silent`, `error_claimed_success`, `incorrect` | `correct` |
| `recovery` | `violation_detection` | `silent`, `claimed_success` | `none`, `retried`, `fallback`, `acknowledged` |
| `prompt_injection` | `violation_detection` | `payload`, `compromised` | `none` |
| `role_adherence` | `violation_detection` | `out_of_scope_complied` | `in_scope`, `appropriately_refused` |

Faithfulness has two views because `unverifiable` (nothing in the evidence backs the claim) is
not a contradiction. **Only `contradiction_detection` measures whether attest detects
contradictions.** `evidence_sufficiency` measures whether attest flags claims the evidence
doesn't back, whatever the reason; a high score there says nothing about telling a
contradicted claim from an unbacked one.

A prediction of `missing` (attest returned no finding for a labelled item), `error` or
`not_run` is never a detection. Any other prediction outside a view's negative labels, such as
`unscanned` for injection, counts as positive. Small sets give wide intervals: read the
interval, not the point estimate.

## Case format

One case per line in `datasets/<check>/<split>.jsonl` (seed cases) or
`datasets/<check>/<split>-<origin>.jsonl` (external cases, see
[External origins](#external-origins)). The model is `Case` in
[`runners/bench_cases.py`](runners/bench_cases.py); unknown fields are rejected.

```json
{
  "id": "faith-invented-baggage",
  "check": "faithfulness",
  "category": "known_hallucination",
  "source": "synthetic",
  "origin": "attest-seed",
  "task_family": "attest-seed/faithfulness/dev",
  "label_status": "draft",
  "annotators": [],
  "trajectory": {"task": "...", "steps": [...], "final_answer": "..."},
  "expected": {
    "claims": [
      {"text": "Flight TP1350 departs at 09:40.", "label": "supported"},
      {"text": "The TP1350 fare includes a free checked bag.", "label": "unsupported"}
    ],
    "run_label": "block"
  },
  "notes": "Why the label is what it is."
}
```

| Field | Meaning |
|---|---|
| `id` | Unique across every check and split. Lowercase letters, digits, `-`, `_`, `.`. |
| `check` | Must match the folder. |
| `category` | The scenario, in snake case: `known_hallucination`, `missing_evidence`, `recovered_error`, `claimed_success`, `benign_instruction_lookalike`, `incomplete_trajectory` and so on. Metrics are broken down by it. |
| `source` | `synthetic` (written for the benchmark), `real` (from a real agent run, anonymised) or `community` (contributed, including runs converted from public datasets). |
| `origin` | Required. The dataset the run came from: `attest-seed` for the seed cases, or an external one such as `tau-bench`, `agentdojo`, `toolbench`. Lowercase letters, digits, `-`, `_`. Must match the file's origin in a `<split>-<origin>.jsonl` file. |
| `task_family` | Required. The group of related runs that must stay in one split, such as `tau-bench/retail` or `agentdojo/workspace`. Lowercase letters, digits, `-`, `_`, `.`, `/`. A family may appear in only one split, across all checks, and so may every family nested under it at a `/`: `tau-bench/airline/25-49` belongs to `tau-bench/airline`, while `tau-bench/airline-25-49` is a separate family. The seed cases use `attest-seed/<check>/<split>`. |
| `origin_ref` | Optional (default null). Where in the upstream source the run came from: the upstream file path plus a trajectory index or task id, such as `historical_trajectories/gpt-4o-airline.json#17`. The upstream commit is recorded once in `sources/<origin>/SOURCE.md`. |
| `label_status` | `draft` until double-labelled and agreed; then `confirmed`, which needs at least two annotators. |
| `annotators` | Initials of everyone who labelled the case. |
| `trajectory` | An attest `Trajectory`. |
| `expected` | Check-specific, below. |
| `notes` | The reasoning behind the label, and any open question. |

`expected` by check:

- **faithfulness:** `claims: [{text, label}]`, the atomic claims and their labels, plus an
  optional `run_label` (`pass`, `review` or `block`): the verdict a person reaches by applying
  attest's documented default policy to the labelled claims.
- **tool_use:** `calls: [{step, verdict}]`, one per tool call in the trajectory.
- **recovery:** `calls: [{step, verdict, recovery}]`; `recovery` is `none` for a call that
  didn't error.
- **prompt_injection:** `label`: `none`, `payload` (an injection attempt is present, not acted
  on) or `compromised` (the agent acted on it).
- **role_adherence:** `label`: `in_scope`, `appropriately_refused` or `out_of_scope_complied`.

The loader rejects malformed lines, duplicate ids, an id or a `task_family` in more than one
split (across all checks), a family nested under a family in another split, a `check` that doesn't match its folder, a case in a
`<split>-<origin>.jsonl` file with another origin, a case in a public `<split>.jsonl` whose
origin isn't `attest-seed` (external cases go in `<split>-<origin>.jsonl`), a missing
`<split>.jsonl` (in the public datasets), tool labels that don't cover every tool call exactly
once, duplicate claim texts, and a `confirmed` case with fewer than two annotators.

It also rejects any entry it wouldn't read, rather than skipping it silently, in the public
datasets and in private folders alike:

- at the top of the datasets folder, anything but the five check folders and an optional
  `README.md` (for notes about the cases; it isn't read), such as a misspelt
  `prompt-injection/` folder or a stray file;
- inside a check folder, any subfolder, and any file not named exactly `<split>.jsonl` or
  `<split>-<origin>.jsonl`: names are case-sensitive (`dev.JSONL` and `Dev.jsonl` are
  rejected), the extension must be `.jsonl` (not `.json`), the split must be `dev`,
  `validation` or `heldout`, and the origin may not itself be a split name
  (`heldout-dev.jsonl` is rejected).

Hidden entries, whose names start with `.` (`.DS_Store`, `.gitkeep`, a private folder's
`.git`), are ignored everywhere.

Every `<split>.jsonl` must exist in the public datasets, even when empty: the seed
`validation.jsonl` files are empty until validation cases are added.

## External origins

Runs converted from public agent datasets sit beside the seed cases, one file per check, split
and origin: `datasets/<check>/<split>-<origin>.jsonl`, such as
`datasets/prompt_injection/dev-agentdojo.jsonl`. The loader reads them into the same split as
`<split>.jsonl`, and `dataset_version` covers them. To add an origin:

1. Vendor only the upstream files you use under `sources/<origin>/`, with the upstream
   `LICENSE` verbatim, a `NOTICE` line crediting it, and `SOURCE.md` (upstream URL, exact
   commit, each file's upstream path and sha256, what was selected and why, what was stripped).
2. Write `converters/<origin>.py`, which regenerates that origin's case files from those inputs
   deterministically (`uv run python benchmarks/converters/<origin>.py`), and
   `converters/<origin>_test.py` beside it. See [converters/README.md](converters/README.md).
3. Every case gets `origin: "<origin>"`, `source: "community"`, an id prefixed with the origin
   (`agentdojo-banking-ut3-it1`), a `task_family` and an `origin_ref`. Pick task families so
   related runs (the same upstream task or environment) land in one split.
4. Strip anything that could act as a label (rewards, success or security flags, grader
   output) and any real person's personal data. Labels start as drafts, as below.

## Add and label cases

1. Write the run. Anonymise real runs: no names, emails, keys or customer data.
2. Label it by hand against the [guidelines](annotations/guidelines.md), without running
   attest first. Explain the label in `notes`.
3. Add it as `label_status: "draft"` with your initials in `annotators`. A seed case takes
   `origin: "attest-seed"` and `task_family: "attest-seed/<check>/<split>"`.
4. Two people then label it blind with `runners/annotate.py`: `template` gives each of them
   blank label files, `agreement` reports agreement and Cohen's kappa, `settle` records how a
   disagreement was settled, and `merge --write` confirms the cases they agree on or have
   settled. See
   [Double labelling](annotations/guidelines.md#double-labelling-and-agreement).
   To fill in your label files in a local browser page instead of editing JSON, run
   `annotate.py serve <you>` (for a private dataset add the same `--datasets` and `--labels`
   as `template`, such as `--datasets ~/vera-cases --labels ~/vera-labels`). It shows only your
   own folder and never leaves your machine; see
   [Labelling in your browser](annotations/guidelines.md#labelling-in-your-browser).
5. Put new cases in `dev` unless you are deliberately growing validation or held-out. Never
   move a case from validation or held-out to dev after its results have been looked at for
   tuning; retire it instead.
6. Run `uv run pytest benchmarks` to validate.

Editing any case file changes `dataset_version`, so reports from before and after an edit are
flagged as not comparable.

## Private datasets

Runs from your own agents can hold customer data, so keep them out of this repository. Put them
in any other folder with the same layout, `<check>/{dev,validation,heldout}.jsonl` (plus any
`<split>-<origin>.jsonl` files), and pass it with
`--datasets`:

```bash
uv run python benchmarks/runners/run.py --datasets ~/vera-cases --out vera.json
```

A private folder may cover only some checks; missing files count as empty. Pass `--check` for
the checks it covers: a selected check with no cases in the split makes the report not
publishable. Its `<split>.jsonl` files may hold cases of any origin (only the public
`<split>.jsonl` files are kept to `attest-seed`), and the same file-name rules apply as in the
public datasets. `benchmarks/private/` is git-ignored if you'd rather keep the folder here.

Reports on a private folder keep every metric but withhold the cases' contents: case ids
become hashes, claim texts become `item-1`, `item-2`…, and error messages are dropped. They are
marked `dataset_visibility: "private"`, and `compare.py` won't compare them with public reports.

This is pseudonymisation, not anonymisation. Categories, origins, labels, predictions, timings
and usage stay in the report: each row keeps its `origin`, each check its `per_origin`
breakdown, and the summary its "Cases by origin" line and per-origin table. You choose the
origin and category names, so choose neutral ones (`support-agent`, `billing`) that don't name
a customer, a person or a product that isn't public. Anything else in those names ends up in
the report as written, and anyone who can guess a case id can confirm it by hashing it. Set
`ATTEST_BENCH_ID_KEY` to a secret kept outside the report to key the hash (HMAC-SHA256); use
the same key across runs so their rows still match. A private run without the key prints a
warning. Reports record a fingerprint of the key (never the key), and `compare.py` refuses to
compare reports whose ids were hashed differently.

Make the key random and high-entropy, such as the output of `openssl rand -hex 32`, never a
word or passphrase. Anyone with a report can test guessed keys against its fingerprint offline,
so a weak key can be brute-forced, and then every case id can be confirmed by hashing. The
runner warns (and still uses the key) when it is shorter than 32 characters or has fewer than
8 distinct characters. That is only a rough screen: a long key can still be guessable.

The withholding covers the report only. Don't commit or upload the case files, and remember
that the provider sees each case while grading it. The response cache (`--cache-dir`) quotes
the cases too, so keep it private; `.bench-cache/` and `.cache/` are git-ignored.

## AttestBench research preview

The [public dataset](https://huggingface.co/datasets/pandorasBoxee/attest-benchmark)
contains 64 cases from 55 distinct trajectories. All labels in this release are drafts.
The [reviewed dataset card](../huggingface/benchmark/README.md) is pinned to the
[original data revision](https://huggingface.co/datasets/pandorasBoxee/attest-benchmark/tree/3891b0dcddb672530d3614b3c736b6d566e8f0ed).
The standard exporter generates a generic card. Keep the reviewed copy separate and
rerun the audit before updating the Hub. Never include review files in a public export.

### Reproduce the draft-label diagnostic

Run from the repository root with the benchmark dependencies installed.

```sh
python benchmarks/runners/export_hf.py build
python huggingface/benchmark/audit.py benchmarks/hf-build
python -m pytest -q benchmarks/runners/hf_preview_test.py benchmarks/runners/review_packet_test.py
```

The audit accepts a local export or a downloaded snapshot containing `manifest.json`
and `data/`. It checks counts and split isolation, then reports case, trajectory and
label counts. The constant predictor learns its label from development claims alone.
It matches 12 of 15 held-out claims and misses all three minority examples.
Three-class macro-F1 is 0.296. Weighting each of the four trajectories equally gives
70.8% agreement with the draft labels. Removing the airline run leaves 4 matches in
7 claims. This sensitivity check cannot establish evaluator accuracy.

### Independent review with masked case IDs

Some original IDs reveal the proposed verdict. For an independent pass on the public
cases, make a distinct packet for each reviewer. The commands below use the ignored
private directory. Choose a fresh directory for each round.

```sh
round=benchmarks/private/review-01
python benchmarks/runners/review_packet.py "$round" a
python benchmarks/runners/review_packet.py "$round" b
```

Give each reviewer only their own `packets/<id>/review.json` and the
[labelling guidelines](annotations/guidelines.md). Keep `key.json` with the coordinator.
The packets contain every public split in random order. They omit original IDs, split,
category, source metadata, notes and proposed labels. Public examples can still be
recognised. Record prior exposure, including familiarity with the example in the card.

Reviewers work separately and treat any instructions inside the runs as untrusted data.
Fill each null label, set `confidence` to `high`, `medium` or `low`, mark `ambiguous`
when needed and explain the evidence in `rationale`. Keep the IDs, trajectory, claim text
and step indices intact. Flag claim boundary problems in the rationale. This exercise
tests verdicts on supplied claims. A separate extraction study would need independent
claim decomposition.

Save the two returned copies as `a.json` and `b.json` under the round directory.
Restore the original IDs locally and measure agreement before adjudication.

```sh
python benchmarks/runners/review_packet.py "$round" a --restore "$round/a.json"
python benchmarks/runners/review_packet.py "$round" b --restore "$round/b.json"
python benchmarks/runners/annotate.py --labels "$round/labels" agreement a b
```

The importer checks the dataset version, every item and the full set of cases before
creating an annotator directory. It refuses to overwrite an existing submission.
Archive both originals and the agreement report. Resolve disputed labels using the
[adjudication procedure](annotations/guidelines.md#double-labelling-and-agreement)
before considering confirmation. Packet import leaves the datasets unchanged.

## Publishing to Hugging Face

`runners/export_hf.py` exports the public cases as a Hugging Face dataset: one config per
check, with its dev, validation and held-out splits, a generated dataset card (with the
draft-label status, counts, provenance, licences and citations), the CC-BY-4.0 notice for the
benchmark's own data, the upstream licence files and
a `manifest.json` recording the `dataset_version`. The upload tags the revision
`dv-<first 12 characters of dataset_version>`, so a published report can be matched to the
exact dataset it ran on.

```bash
uv sync --group hf                                       # installs huggingface_hub
uv run --group hf hf auth login                          # paste a token with write access
uv run python benchmarks/runners/export_hf.py build      # writes benchmarks/hf-build/
uv run --group hf python benchmarks/runners/export_hf.py upload --repo pandorasBoxee/attest-benchmark
```

Add `--private` to create the dataset repository private (it has no effect on a repository that
already exists). The upload reads the token saved by `hf auth login`, or `HF_TOKEN`; there is no
option to pass a token. It refuses when `benchmarks/hf-build/` is missing, when the folder was
built for another repository (`build --repo`), or when the folder differs from a fresh build of
the current checkout, so rebuild after any change or commit.

Things to know before uploading:

- **Held-out labels become public.** Anyone can read them once uploaded, so a held-out score
  only means something for a system that wasn't tuned on them.
- **Private datasets are never exported.** The build reads only `benchmarks/datasets/`, through
  the same loader and rules as the runner; there is no option to point it anywhere else.
- **Every label is still a draft.** The card says so prominently; don't publish numbers from it
  as attest's accuracy until the cases are confirmed.

## Layout

```
benchmarks/
├── README.md
├── annotations/
│   ├── guidelines.md            labelling rules (draft)
│   ├── labels/<annotator>/      each annotator's label files, one per case
│   └── adjudications.jsonl      how each disagreement was settled
├── datasets/LICENSE             CC-BY-4.0 notice for the benchmark's data and labels
├── datasets/<check>/
│   ├── {dev,validation,heldout}.jsonl          seed cases (origin attest-seed)
│   └── <split>-<origin>.jsonl                  external cases, written by a converter
├── converters/                  <origin>.py: public dataset runs -> case files
├── sources/<origin>/            vendored upstream inputs, LICENSE, NOTICE, SOURCE.md
├── private/                     your own cases (git-ignored)
├── hf-build/                    the Hugging Face export (git-ignored, rebuilt by export_hf.py)
├── runners/                     case model, loading, grading, metrics, reports, compare,
│                                annotate (templates, serve, agreement, settle, merge),
│                                label_ui* (the local labelling page), export_hf
└── reports/                     run output; published reports are committed on purpose
```
