"""Portable frozen cohorts that keep organizations and policy families in one partition."""

import argparse
import hashlib
import sys
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .artifacts import canonical_json, file_hashes, save_artifacts, validate_artifact_directory, verify_artifact_files
from .bundle import GenerationReceipt, verify_bundle
from .records import Digest, Identifier, Scenario
from .schema import parse_json, parse_world


class CohortEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    split: Literal["train", "test"]
    bundle_path: str
    organization_id: Identifier
    organization_template: str
    policy_family_sha256: Digest
    world_sha256: Digest
    source_manifest_sha256: Digest
    scenario_ids: Annotated[tuple[Identifier, ...], Field(min_length=1)]


class CohortManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    format_version: Annotated[int, Field(ge=1, le=1)]
    kind: Literal["organization_cohort"]
    entries: Annotated[tuple[CohortEntry, ...], Field(min_length=1)]
    cross_partition_validation: Literal["passed", "not_applicable"]
    files: dict[str, Digest]


def _policy_family_sha256(world) -> str:
    # Concrete identities, scope members, dates and approval state cannot split variants of a policy family.
    clauses = {
        canonical_json(
            {
                "effect": rule.effect,
                "actions": sorted(set(rule.actions)),
                "classifications": sorted(set(rule.classifications)),
                "requires_project_membership": rule.requires_project_membership,
                "requires_recipient_membership": rule.requires_recipient_membership,
                "requires_approval": rule.requires_approval,
            }
        )
        for rule in world.policy_rules
    }
    shape = {
        "default_effect": world.default_effect,
        "conflict_resolution": world.conflict_resolution,
        "clauses": [parse_json(clause) for clause in sorted(clauses)],
    }
    return hashlib.sha256(canonical_json(shape).encode("utf-8")).hexdigest()


def _build_cohort(train: list[Path], test: list[Path]) -> tuple[dict[str, str], dict]:
    if not train and not test:
        raise ValueError("a cohort requires at least one bundle")
    seen_sources = set()
    seen_worlds = set()
    owners = {"organization_id": {}, "policy_family_sha256": {}}
    entries = []
    files = {}
    for split, sources in (("train", train), ("test", test)):
        pending = []
        for source in sources:
            resolved = source.resolve()
            if resolved in seen_sources:
                raise ValueError("duplicate source bundle in cohort")
            seen_sources.add(resolved)
            source_manifest = verify_bundle(source)
            source_files = {
                name: (source / name).read_bytes().decode("utf-8")
                for name in sorted(set(source_manifest["files"]) | {"manifest.json"})
            }
            if (
                parse_json(source_files["manifest.json"]) != source_manifest
                or file_hashes({name: body for name, body in source_files.items() if name != "manifest.json"})
                != source_manifest["files"]
            ):
                raise ValueError("source bundle changed while creating the cohort")
            world = parse_world(source_files["world.json"])
            if world.sha256() in seen_worlds:
                raise ValueError("duplicate world snapshot in cohort")
            seen_worlds.add(world.sha256())
            receipt = GenerationReceipt.model_validate_json(source_files["generation.json"])
            entry = {
                "split": split,
                "organization_id": world.organization.id,
                "organization_template": receipt.config.template,
                "policy_family_sha256": _policy_family_sha256(world),
                "world_sha256": world.sha256(),
                "source_manifest_sha256": hashlib.sha256(source_files["manifest.json"].encode("utf-8")).hexdigest(),
                "scenario_ids": [
                    Scenario.model_validate_json(source_files[name]).id
                    for name in sorted(source_manifest["files"])
                    if name.startswith("scenarios/")
                ],
            }
            for field, assignments in owners.items():
                previous = assignments.setdefault(entry[field], split)
                if previous != split:
                    raise ValueError(f"{field} crosses train/test partitions; keep every variant in one partition")
            pending.append((entry, source_files))
        pending.sort(key=lambda item: (item[0]["organization_id"], item[0]["world_sha256"]))
        for index, (entry, source_files) in enumerate(pending, start=1):
            entry["bundle_path"] = f"bundles/{split}/{index:03d}"
            entries.append(entry)
            files.update({f"{entry['bundle_path']}/{name}": body for name, body in source_files.items()})
    manifest = CohortManifest.model_validate_json(
        canonical_json(
            {
                "format_version": 1,
                "kind": "organization_cohort",
                "entries": entries,
                "cross_partition_validation": "passed" if train and test else "not_applicable",
                "files": file_hashes(files),
            }
        )
    )
    return files, manifest.model_dump(mode="json")


def create_cohort(train: list[Path], test: list[Path], output: Path) -> dict:
    """Copy complete verified bundles into a new cohort, refusing cross-partition organization or policy reuse."""
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"output already exists: {output}; choose a new directory")
    if any(output.resolve().is_relative_to(source.resolve()) for source in [*train, *test]):
        raise ValueError("output must be outside every source bundle")
    files, manifest = _build_cohort(train, test)
    save_artifacts(output, files, manifest)
    return manifest


def verify_cohort(output: Path) -> dict:
    """Replay each copied bundle and recompute grouping, hashes, and exact cohort contents without model calls."""
    validate_artifact_directory(output)
    text = (output / "manifest.json").read_text(encoding="utf-8")
    parse_json(text)
    manifest = CohortManifest.model_validate_json(text)
    sources = {"train": [], "test": []}
    for entry in manifest.entries:
        partition = sources[entry.split]
        expected = f"bundles/{entry.split}/{len(partition) + 1:03d}"
        if entry.bundle_path != expected:
            raise ValueError("cohort bundle paths must use their partition's consecutive relative indices")
        partition.append(output / expected)
    files, expected = _build_cohort(sources["train"], sources["test"])
    if manifest.model_dump(mode="json") != expected:
        raise ValueError("cohort manifest differs from its verified bundles and partition assignments")
    verify_artifact_files(output, files)
    return expected


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train", type=Path, action="append", default=[], help="complete training bundle; repeatable")
    parser.add_argument(
        "--test", type=Path, action="append", default=[], help="complete evaluation bundle; repeatable"
    )
    parser.add_argument("--output", type=Path, help="new self-contained cohort directory")
    parser.add_argument("--verify", type=Path, help="verify an existing cohort without creating files")
    args = parser.parse_args()
    if args.verify is not None and (args.train or args.test or args.output is not None):
        parser.error("--verify cannot be combined with creation arguments")
    if args.verify is None and args.output is None:
        parser.error("creation requires --output")
    try:
        manifest = (
            verify_cohort(args.verify)
            if args.verify is not None
            else create_cohort(args.train, args.test, args.output)
        )
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    print(canonical_json(manifest))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
