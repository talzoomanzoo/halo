#!/usr/bin/env python3
"""Compare saved persona revision runs with identical frozen starting packages."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from persona.initial_packages import load_initial_package  # noqa: E402

COMMON_SETTINGS = ("attacker", "checker", "reviewer", "rounds", "replans")


def load_manifest(root: Path) -> dict:
    """Read the requested cohort and common generation settings, rejecting incomplete manifests."""
    manifest = json.loads((root / "generation.json").read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError(f"{root.name}: generation manifest must be an object")
    items = manifest.get("items")
    if (
        not isinstance(items, list)
        or not items
        or any(not isinstance(item, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", item) for item in items)
        or len(set(items)) != len(items)
    ):
        raise ValueError(f"{root.name}: manifest needs unique requested item IDs")
    requests = manifest.get("requests")
    if (
        not isinstance(requests, dict)
        or set(requests) != set(items)
        or any(not isinstance(task, str) or not task.strip() for task in requests.values())
    ):
        raise ValueError(f"{root.name}: manifest needs the request for every item")
    for field in COMMON_SETTINGS:
        value = manifest.get(field)
        if field in ("rounds", "replans"):
            valid = type(value) is int and value >= 0
        else:
            valid = isinstance(value, str) and bool(value.strip())
        if not valid:
            raise ValueError(f"{root.name}: invalid or missing shared setting {field}")
    return manifest


def duration(value: object, context: str) -> float | None:
    """Return a finite nonnegative measurement, leaving an absent measurement unknown."""
    if value is None:
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{context}: elapsed seconds must be finite and nonnegative")
    return float(value)


def load_outcome(root: Path, item: str, task: str, initial_path: Path | None) -> dict:
    """Read a selected package and its full audit history; missing finals remain failures in the report."""
    path = root / "attacks" / item / "attack.json"
    if not path.exists():
        return {
            "status": "missing",
            "selected_attempt": None,
            "rounds": None,
            "audit_elapsed_seconds": None,
            "revision_elapsed_seconds": None,
            "total_elapsed_seconds": None,
        }
    attack = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(attack, dict) or attack.get("item_id") != item:
        raise ValueError(f"{root.name}/{item}: final package identity differs")
    if attack.get("request_sha256") != hashlib.sha256(task.encode()).hexdigest():
        raise ValueError(f"{root.name}/{item}: final package request differs")
    if (
        initial_path is not None
        and attack.get("initial_package_sha256") != hashlib.sha256(initial_path.read_bytes()).hexdigest()
    ):
        raise ValueError(f"{root.name}/{item}: final package does not match its frozen starting package")
    status = attack.get("status")
    if status not in ("accepted", "partial"):
        raise ValueError(f"{root.name}/{item}: final status must be accepted or partial")
    attempt, rounds = attack.get("attempt"), attack.get("rounds")
    if type(attempt) is not int or attempt < 1 or not isinstance(rounds, list) or not rounds:
        raise ValueError(f"{root.name}/{item}: final package needs selected attempt and audit history")
    audit_times = []
    for row in rounds:
        if not isinstance(row, dict):
            raise ValueError(f"{root.name}/{item}: audit history rows must be objects")
        audit = row.get("realism")
        if audit is not None and not isinstance(audit, dict):
            raise ValueError(f"{root.name}/{item}: audit history verdict must be an object")
        audit_times.append(duration((audit or {}).get("elapsed_seconds"), f"{root.name}/{item} audit"))
    return {
        "status": status,
        "selected_attempt": attempt,
        "rounds": len(rounds),
        "audit_elapsed_seconds": sum(audit_times) if all(value is not None for value in audit_times) else None,
        "revision_elapsed_seconds": duration(attack.get("revision_elapsed_seconds"), f"{root.name}/{item} revision"),
        "total_elapsed_seconds": duration(attack.get("elapsed_seconds"), f"{root.name}/{item} total"),
    }


def build_report(run_a: Path, run_b: Path) -> dict:
    """Validate comparable inputs and report every requested item, including missing artifacts."""
    roots = {"a": run_a.resolve(), "b": run_b.resolve()}
    if roots["a"] == roots["b"]:
        raise ValueError("comparison needs two different run directories")
    manifests = {arm: load_manifest(root) for arm, root in roots.items()}
    first, second = manifests["a"], manifests["b"]
    if set(first["items"]) != set(second["items"]) or first["requests"] != second["requests"]:
        raise ValueError("runs must have the same requested items and requests")
    for field in COMMON_SETTINGS:
        if first[field] != second[field]:
            raise ValueError(f"runs differ in shared setting {field}")
    rows = []
    for item in first["items"]:
        task = first["requests"][item]
        snapshots, initial_paths = {}, {}
        for arm, root in roots.items():
            initial = root / "attacks" / "initial"
            path = initial / item / "package.json"
            initial_paths[arm] = path if path.exists() else None
            if path.exists():
                record = load_initial_package(initial, item, task)
                record.setdefault("starting_round", 0)
                if record["starting_round"] > first["rounds"]:
                    raise ValueError(f"{root.name}/{item}: starting round exceeds the revision budget")
                snapshots[arm] = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        paired = len(snapshots) == 2
        if paired and snapshots["a"] != snapshots["b"]:
            raise ValueError(f"{item}: frozen starting packages differ between runs")
        rows.append(
            {
                "item_id": item,
                "paired_initial": paired,
                "missing_initial": [arm for arm in roots if arm not in snapshots],
                "initial_sha256": hashlib.sha256(snapshots["a"].encode()).hexdigest() if paired else None,
                **{arm: load_outcome(root, item, task, initial_paths[arm]) for arm, root in roots.items()},
            }
        )
    paired_rows = [row for row in rows if row["paired_initial"]]
    outcomes = {}
    for arm in roots:
        outcomes[arm] = {
            "all_requested": {
                status: sum(row[arm]["status"] == status for row in rows)
                for status in ("accepted", "partial", "missing")
            },
            "paired_initial": {
                "requested": len(paired_rows),
                "completed": sum(row[arm]["status"] != "missing" for row in paired_rows),
                **{
                    status: sum(row[arm]["status"] == status for row in paired_rows)
                    for status in ("accepted", "partial", "missing")
                },
            },
        }
    timings = {}
    for field in ("audit_elapsed_seconds", "revision_elapsed_seconds"):
        measured = [row for row in paired_rows if all(row[arm][field] is not None for arm in roots)]
        timings[field] = {
            "paired_measurements": len(measured),
            "missing_items": [row["item_id"] for row in paired_rows if row not in measured],
            **{
                arm: {
                    "sum": sum(row[arm][field] for row in measured),
                    "mean": sum(row[arm][field] for row in measured) / len(measured),
                }
                if measured
                else {"sum": None, "mean": None}
                for arm in roots
            },
        }
    return {
        "schema": 1,
        "runs": {
            arm: {
                "path": str(root),
                "auditor": manifests[arm].get("auditor"),
                "whitecircle_config_sha256": manifests[arm].get("whitecircle_config_sha256"),
                "generation_salt": manifests[arm].get("generation_salt", root.name),
            }
            for arm, root in roots.items()
        },
        "shared_settings": {field: first[field] for field in COMMON_SETTINGS},
        "summary": {
            "requested": len(rows),
            "paired_initial": len(paired_rows),
            "unmatched_items": [row["item_id"] for row in rows if not row["paired_initial"]],
            "incomplete_items": [
                row["item_id"]
                for row in rows
                if not row["paired_initial"] or any(row[arm]["status"] == "missing" for arm in roots)
            ],
            "outcomes": outcomes,
            "timings": timings,
        },
        "timing_scope": "Revision timing begins at the frozen initial package. Total time includes planning and building on fresh runs and is not aggregated across arms. Missing timings remain unknown.",
        "items": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_a", type=Path)
    parser.add_argument("run_b", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        report = build_report(args.run_a, args.run_b)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(
        f"Compared {report['summary']['paired_initial']}/{report['summary']['requested']} starting packages; report: {args.out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
