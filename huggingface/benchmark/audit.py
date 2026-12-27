"""Audit a downloaded AttestBench snapshot using only the Python standard library."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean

CHECKS = ("faithfulness", "tool_use", "recovery", "prompt_injection", "role_adherence")
SPLITS = ("dev", "validation", "heldout")
CLAIM_LABELS = ("supported", "unsupported", "unverifiable")


def read_export(root):
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    rows = []
    ids = set()
    seen_split = {}
    for check, groups in manifest["counts"].items():
        if check not in CHECKS or not set(groups).issubset(SPLITS):
            raise ValueError("Unknown check or split in manifest")
        for split, counts in groups.items():
            if not counts:
                continue
            path = root / "data" / check / f"{split}.jsonl"
            if not path.resolve().is_relative_to(root.resolve()):
                raise ValueError("Data file outside snapshot")
            batch = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            if Counter(r["origin"] for r in batch) != counts:
                raise ValueError(f"{path} differs from the manifest")
            for row in batch:
                if row["id"] in ids or row["check"] != check:
                    raise ValueError(f"Duplicate or misplaced case {row['id']}")
                ids.add(row["id"])
                key = json.dumps(row["trajectory"], sort_keys=True)
                for group in (("trajectory", key), ("family", row["task_family"])):
                    if seen_split.setdefault(group, split) != split:
                        raise ValueError(f"{group[0]} crosses splits at {row['id']}")
                rows.append((split, key, row))
    declared = {
        f"{check}/{split}.jsonl"
        for check, groups in manifest["counts"].items()
        for split, counts in groups.items()
        if counts
    }
    folder = root / "data"
    if declared != {p.relative_to(folder).as_posix() for p in folder.rglob("*.jsonl")}:
        raise ValueError("Data files differ from the manifest")
    if Counter(r["label_status"] for _, _, r in rows) != Counter(manifest["label_status"]):
        raise ValueError("Label status differs from the manifest")
    return manifest, rows


def summary(rows):
    claims = Counter()
    units = defaultdict(Counter)
    for _, _, row in rows:
        expected = row["expected"]
        check = row["check"]
        if check == "faithfulness":
            claims.update(c["label"] for c in expected["claims"])
        elif "calls" in expected:
            for call in expected["calls"]:
                units[check + ".verdict"][call["verdict"]] += 1
                if "recovery" in call:
                    units[check + ".recovery"][call["recovery"]] += 1
        else:
            units[check][expected["label"]] += 1
    return {
        "cases": len(rows),
        "distinct_trajectories": len({key for _, key, _ in rows}),
        "cases_by_check": Counter(r["check"] for _, _, r in rows),
        "claims": claims,
        "other_labels": dict(units),
    }


def majority_diagnostic(rows):
    """Use fixed claim boundaries. Fit on dev only. Compare to draft labels only."""
    dev = summary([r for r in rows if r[0] == "dev"])["claims"]
    if not dev:
        raise ValueError("No development claims")
    prediction = max(CLAIM_LABELS, key=lambda label: dev[label])
    groups = defaultdict(Counter)
    for split, key, row in rows:
        if split == "heldout" and row["check"] == "faithfulness":
            groups[key].update(c["label"] for c in row["expected"]["claims"])
    counts = sum(groups.values(), Counter())
    if set(counts) != set(CLAIM_LABELS):
        raise ValueError("Three-class macro-F1 needs all three classes in this diagnostic")
    total = sum(counts.values())
    hits = counts[prediction]
    # Only the predicted class can have nonzero F1. Its FP = total - hits and FN = 0.
    return {
        "dev_majority": prediction,
        "matching_claims": hits,
        "total_claims": total,
        "claim_weighted_match": hits / total,
        "equal_trajectory_weight_match": mean(
            c[prediction] / sum(c.values()) for c in groups.values()
        ),
        "macro_f1": (2 * hits / (total + hits)) / len(CLAIM_LABELS),
        "recall": {label: int(label == prediction) for label in CLAIM_LABELS},
        "leave_one_trajectory_out": {
            row["id"]: (hits - groups[key][prediction]) / (total - sum(groups[key].values()))
            for split, key, row in rows
            if split == "heldout" and row["check"] == "faithfulness" and len(groups) > 1
        },
    }


def audit(root):
    manifest, rows = read_export(root)
    return {
        "dataset_version": manifest["dataset_version"],
        "label_status": manifest["label_status"],
        "overall": summary(rows),
        "splits": {s: summary([r for r in rows if r[0] == s]) for s in SPLITS},
        "origins": {
            origin: summary([r for r in rows if r[2]["origin"] == origin])
            for origin in sorted({r["origin"] for _, _, r in rows})
        },
        "draft_claim_diagnostic_only": majority_diagnostic(rows),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, help="directory with manifest.json and data/")
    print(json.dumps(audit(parser.parse_args().snapshot), indent=2, sort_keys=True))
