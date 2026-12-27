"""Mask public case IDs for independent review, then restore them for annotate.py."""

from __future__ import annotations

import argparse
import json
import secrets
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, TypeAdapter

from bench_annotations import ANNOTATOR_PATTERN, Annotation, template
from bench_cases import Case
from bench_label_files import staleness
from bench_load import Datasets, load_datasets


class Key(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str
    cases: dict[str, str]


def _cases(data: Datasets) -> dict[str, Case]:
    return {c.id: c for splits in data.cases.values() for rows in splits.values() for c in rows}


def _write(path: Path, obj: object) -> None:
    with path.open("x", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def prepare(data: Datasets, folder: Path) -> None:
    cases = list(_cases(data).values())
    secrets.SystemRandom().shuffle(cases)
    mapping: dict[str, str] = {}
    packet: list[dict[str, Any]] = []
    for case in cases:
        alias = secrets.token_hex(12)
        mapping[alias] = case.id
        item = template(case)
        item["case_id"] = alias
        del item["run_sha256"]
        packet.append(item)
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    _write(folder / "key.json", Key(version=data.version, cases=mapping).model_dump())
    _write(folder / "review.json", packet)


def restore(data: Datasets, folder: Path, returned: Path, output: Path) -> None:
    """Validate the entire submission before creating a new annotator directory."""
    key = Key.model_validate_json((folder / "key.json").read_bytes())
    cases = _cases(data)
    if (
        key.version != data.version
        or set(key.cases.values()) != set(cases)
        or len(key.cases) != len(cases)
    ):
        raise ValueError("Key does not match the current dataset")
    pending: dict[str, dict[str, Any]] = {}
    entries = TypeAdapter(list[dict[str, Any]]).validate_json(returned.read_bytes())
    for item in entries:
        alias = item.get("case_id")
        if not isinstance(alias, str):
            raise ValueError("Invalid review ID")
        case_id = key.cases.get(alias)
        if case_id is None or case_id in pending:
            raise ValueError("Unknown or repeated review ID")
        case = cases[case_id]
        original = template(case)
        if item.get("trajectory") != original["trajectory"]:
            raise ValueError("Changed or missing trajectory")
        if "run_sha256" in item or not str(item.get("rationale") or "").strip():
            raise ValueError("Unexpected hash or missing rationale")
        item.update(case_id=case_id, run_sha256=original["run_sha256"])
        label = Annotation.model_validate(item)
        if reason := staleness(label, cases):
            raise ValueError(reason)
        pending[case_id] = item
    if pending.keys() != cases.keys():
        raise ValueError("Incomplete review")
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    for case_id, item in pending.items():
        _write(output / f"{case_id}.json", item)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path, help="private review directory")
    parser.add_argument("annotator", help="distinct lowercase ID for each reviewer")
    parser.add_argument("--restore", type=Path, help="completed review JSON to import")
    args = parser.parse_args()
    if not ANNOTATOR_PATTERN.fullmatch(args.annotator):
        parser.error("Use lowercase initials or IDs")
    folder = args.workspace / "packets" / args.annotator
    try:
        data = load_datasets()
        if args.restore is None:
            prepare(data, folder)
        else:
            restore(data, folder, args.restore, args.workspace / "labels" / args.annotator)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
