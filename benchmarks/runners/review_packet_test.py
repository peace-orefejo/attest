"""Check masking and import against the public cases without contacting a model."""

import json

import pytest

from bench_annotations import template
from bench_label_files import load_annotations
from bench_load import load_datasets
from review_packet import prepare, restore


@pytest.fixture
def review(tmp_path):
    data = load_datasets()
    cases = {c.id: c for by in data.cases.values() for rows in by.values() for c in rows}
    folder = tmp_path / "packet"
    prepare(data, folder)
    key = json.loads((folder / "key.json").read_text())["cases"]
    rows = json.loads((folder / "review.json").read_text())
    assert len(rows) == len(cases)
    for row in rows:
        case = cases[key[row["case_id"]]]
        blank = template(case)
        del blank["case_id"], blank["run_sha256"]
        assert row["case_id"] not in cases
        assert row == {**blank, "case_id": row["case_id"]}
        # Exercise round-trip validation with fixture answers, never as human data.
        row.update(
            labels=case.expected.model_dump(exclude={"run_label"}),
            confidence="high",
            rationale="test fixture",
        )
    return data, cases, folder, rows


def test_restore_public_review(review, tmp_path):
    data, cases, folder, rows = review
    answers = tmp_path / "returned.json"
    answers.write_text(json.dumps(rows[::-1]))
    target = tmp_path / "labels" / "a"
    restore(data, folder, answers, target)
    loaded = load_annotations(target.parent, cases)
    assert not loaded.stale and not loaded.unfinished
    assert loaded.annotations["a"].keys() == cases.keys()
    with pytest.raises(FileExistsError):
        restore(data, folder, answers, target)


@pytest.mark.parametrize(
    "error", ["unknown", "duplicate", "missing", "edited", "blank", "version", "changed_claim"]
)
def test_invalid_packet_cannot_write_partial_labels(review, tmp_path, error):
    data, _, folder, rows = review
    if error == "unknown":
        prepare(data, tmp_path / "other")
        folder = tmp_path / "other"
    elif error == "duplicate":
        rows[-1] = rows[0]
    elif error == "missing":
        rows.pop()
    elif error == "edited":
        rows[-1]["trajectory"]["task"] += " edited"
    elif error == "blank":
        rows[-1]["rationale"] = " "
    elif error == "version":
        data.version = "changed"
    else:
        faith = next(r for r in rows if r["check"] == "faithfulness")
        faith["labels"]["claims"][0]["text"] += " edited"
    answers = tmp_path / "returned.json"
    answers.write_text(json.dumps(rows))
    with pytest.raises(ValueError):
        restore(data, folder, answers, tmp_path / "out")
    assert not (tmp_path / "out").exists()
