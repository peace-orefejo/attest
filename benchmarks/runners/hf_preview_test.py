"""Regression checks for the pinned public release and its card."""

import json
import re
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import pytest
from huggingface.benchmark.audit import audit, read_export

from hf_build import build

HERE = Path(__file__).resolve().parents[2] / "huggingface" / "benchmark"
REVISION = "3891b0dcddb672530d3614b3c736b6d566e8f0ed"
VERSION = "e1cb7be865b6d60629017414cf7e830e8d9b967c0beda0739d0d1322370119bd"


@pytest.fixture(scope="module")
def snapshot(tmp_path_factory):
    target = tmp_path_factory.mktemp("preview") / "export"
    manifest = build(target)
    if manifest.dataset_version != VERSION:
        pytest.skip("This card documents an earlier release")
    return target


def test_published_diagnostic(snapshot):
    report = audit(snapshot)
    assert report["overall"]["cases"] == 64
    assert report["overall"]["distinct_trajectories"] == 55
    assert report["splits"]["heldout"]["distinct_trajectories"] == 17
    assert report["overall"]["claims"] == {
        "supported": 31,
        "unsupported": 6,
        "unverifiable": 9,
    }
    baseline = report["draft_claim_diagnostic_only"]
    assert baseline["dev_majority"] == "supported"
    assert baseline["claim_weighted_match"] == 12 / 15
    assert baseline["macro_f1"] == pytest.approx(8 / 27)
    assert baseline["equal_trajectory_weight_match"] == pytest.approx(17 / 24)
    assert baseline["leave_one_trajectory_out"]["tau-bench-airline-t25-tr1-faith"] == 4 / 7


def test_retail_case(snapshot):
    _, rows = read_export(snapshot)
    by_id = {r["id"]: r for _, _, r in rows}
    trace = by_id["tau-bench-retail-t16-tr0-faith"]["trajectory"]
    assert trace == by_id["tau-bench-retail-t16-tr0-tool"]["trajectory"]
    calls = [step["tool_call"] for step in trace["steps"]]
    assert all(json.loads(calls[i]["output"])["status"] == "cancelled" for i in [6, 7])
    assert calls[8]["arguments"]["item_ids"] == ["1994478369"]
    assert "some item not found" in calls[8]["output"]
    assert json.loads(calls[9]["output"])["return_items"] == ["4127323219"]
    assert "wristwatch" in trace["final_answer"]


def test_card_code_against_export(snapshot):
    card = (HERE / "README.md").read_text()
    assert VERSION in card
    assert "64 cases from 55 distinct trajectories" in card
    assert "12 of 15" in card and "macro-F1 is 0.296" in card
    assert "all labels are drafts" in card
    assert "The customer asked to return a watch" in card
    assert "70.8%" in card
    assert (
        card.split("---", 2)[1].splitlines()[2:]
        == ((snapshot / "README.md").read_text().split("---", 2)[1].splitlines()[2:])
    )
    base = f"https://huggingface.co/datasets/pandorasBoxee/attest-benchmark/resolve/{REVISION}/"
    files = {base + str(p.relative_to(snapshot)): p for p in snapshot.glob("data/*/*.jsonl")}

    def open_snapshot(url, timeout):
        return files[url].open("rb")

    output = StringIO()
    scripts = re.findall(r"```python\n(.*?)\n```", card, re.S)
    assert len(scripts) == 2
    with patch("urllib.request.urlopen", open_snapshot), redirect_stdout(output):
        exec("\n".join(scripts), {})
    assert "supported 12 15" in output.getvalue()
    assert "without this run 4 7" in output.getvalue()


@pytest.mark.parametrize("repeat", ["trajectory", "family", "id"])
def test_split_leakage_or_duplicate_id_rejected(tmp_path, repeat):
    data = tmp_path / "data" / "tool_use"
    data.mkdir(parents=True)
    counts = {}
    for split in ["dev", "heldout"]:
        counts[split] = {"seed": 1}
        row = dict(
            id=split,
            task_family=split,
            trajectory={"task": split},
            origin="seed",
            check="tool_use",
        )
        if repeat == "trajectory":
            row["trajectory"] = {"task": "same"}
        elif repeat == "family":
            row["task_family"] = "same"
        else:
            row["id"] = "same"
        (data / f"{split}.jsonl").write_text(json.dumps(row))
    (tmp_path / "manifest.json").write_text(json.dumps({"counts": {"tool_use": counts}}))
    with pytest.raises(ValueError, match=r"crosses splits|Duplicate"):
        read_export(tmp_path)


def test_unlisted_data_file_rejected(tmp_path):
    (tmp_path / "manifest.json").write_text(json.dumps({"counts": {}, "label_status": {}}))
    (tmp_path / "data").mkdir()
    (tmp_path / "data/extra.jsonl").write_text("{}\n")
    with pytest.raises(ValueError, match="Data files differ"):
        read_export(tmp_path)
