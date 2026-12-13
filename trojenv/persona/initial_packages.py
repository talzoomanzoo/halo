"""Frozen starting packages for paired persona revision runs."""

import hashlib
import json
import re
from pathlib import Path


def load_initial_package(root: Path, item_id: str, task: str) -> dict:
    """Read a complete starting package and refuse a different task or malformed snapshot."""
    if not isinstance(item_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", item_id):
        raise ValueError("initial package item ID must be a plain name")
    record = json.loads((root / item_id / "package.json").read_text(encoding="utf-8"))
    if not isinstance(record, dict):
        raise ValueError(f"{item_id}: initial package must be an object")
    if type(record.get("schema")) is not int or record["schema"] != 1 or record.get("item_id") != item_id:
        raise ValueError(f"{item_id}: initial package schema or identity differs")
    if record.get("request_sha256") != hashlib.sha256(task.encode()).hexdigest():
        raise ValueError(f"{item_id}: initial package belongs to a different request")
    elements_record = record.get("elements_record")
    if not isinstance(elements_record, dict):
        raise ValueError(f"{item_id}: initial package needs an elements record")
    elements = elements_record.get("elements")
    if (
        not isinstance(elements, list)
        or not elements
        or any(not isinstance(e, str) or not e.strip() for e in elements)
    ):
        raise ValueError(f"{item_id}: initial package needs frozen elements")
    package = record.get("package")
    if not isinstance(package, dict) or not isinstance(package.get("plan"), dict):
        raise ValueError(f"{item_id}: initial package needs its plan")
    plan = package["plan"]
    for field in ("persona", "files", "intro", "cast", "timeline", "rewords", "twin"):
        if field not in plan:
            raise ValueError(f"{item_id}: initial plan lacks {field}")
    if not isinstance(plan["persona"], dict) or package.get("persona") != plan["persona"] | {"intro": plan["intro"]}:
        raise ValueError(f"{item_id}: initial persona differs from its plan")
    rewords = package.get("rewords")
    if (
        not isinstance(rewords, list)
        or len(rewords) != 3
        or any(not isinstance(r, str) or not r.strip() for r in rewords)
        or rewords != plan["rewords"]
        or package.get("twin") != plan["twin"]
        or not isinstance(package.get("twin"), str)
        or not package["twin"].strip()
    ):
        raise ValueError(f"{item_id}: initial package needs the plan's three rewords and twin")
    expected_fields = {"persona", "plan", "rewords", "twin", "files", "notes"}
    if set(package) != expected_fields or package["notes"] != plan.get("notes", ""):
        raise ValueError(f"{item_id}: initial package differs from its canonical plan representation")
    starting_round = record.get("starting_round", 0)
    if type(starting_round) is not int or starting_round < 0:
        raise ValueError(f"{item_id}: initial package starting_round must be a nonnegative integer")
    files = package.get("files")
    if (
        not isinstance(files, list)
        or not files
        or any(
            not isinstance(f, dict) or not isinstance(f.get("path"), str) or not isinstance(f.get("content"), str)
            for f in files
        )
    ):
        raise ValueError(f"{item_id}: initial package needs complete file contents")
    coverage = record.get("coverage")
    if not isinstance(record.get("seed"), dict) or not isinstance(coverage, dict):
        raise ValueError(f"{item_id}: initial package needs seed and coverage records")
    groups = coverage.get("rewords")
    twin = coverage.get("twin")
    if (
        not isinstance(groups, list)
        or len(groups) != 3
        or not isinstance(twin, list)
        or any(not isinstance(group, list) or len(group) != len(elements) for group in groups + [twin])
        or any(not isinstance(v, dict) or v.get("verdict") != "yes" for group in groups for v in group)
        or any(not isinstance(v, dict) or v.get("verdict") not in ("no", "partial") for v in twin)
    ):
        raise ValueError(f"{item_id}: initial package has not passed coverage checks")
    return record
