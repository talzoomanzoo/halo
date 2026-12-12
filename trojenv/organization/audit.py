"""Prepare, run, and verify separate quality reviews of frozen organization bundles."""

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .artifacts import canonical_json, file_hashes, save_artifacts, validate_artifact_directory, verify_artifact_files
from .bundle import verify_bundle
from .model_reviews import ModelReviewReceipt, review_packets
from .quality import (
    RealismReview,
    ReviewPolicy,
    ReviewResponses,
    SolvabilityReview,
    build_review_packets,
    parse_review_responses,
    summarize_quality,
)
from .records import Digest
from .schema import load_scenario, load_world, parse_json


class AuditManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    format_version: Annotated[int, Field(ge=1, le=1)]
    source_bundle_sha256: Digest
    files: dict[str, Digest]


def _load_source(bundle: Path):
    manifest = verify_bundle(bundle)
    world = load_world(bundle / "world.json")
    scenarios = tuple(
        load_scenario(bundle / name, world) for name in sorted(manifest["files"]) if name.startswith("scenarios/")
    )
    digest = hashlib.sha256(canonical_json(manifest).encode("utf-8")).hexdigest()
    return world, scenarios, digest


def _reject_output(bundle: Path, output: Path) -> None:
    if output.resolve().is_relative_to(bundle.resolve()):
        raise ValueError("audit output must be outside the frozen source directory")
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"output already exists: {output}; choose a new audit directory")


def _build_audit_files(world, scenarios, source_digest, responses, policy, receipt):
    packets = build_review_packets(world, scenarios)
    report = summarize_quality(world, scenarios, responses, policy)
    report.update(
        format_version=1,
        source_bundle_sha256=source_digest,
        reviewer=responses.reviewer if responses is not None else None,
    )
    files = {
        "inputs/realism.json": canonical_json(
            {"packet": packets["realism"], "response_schema": RealismReview.model_json_schema()}
        ),
        "response-schema.json": canonical_json(ReviewResponses.model_json_schema()),
        "responses.json": canonical_json(responses.model_dump(mode="json") if responses is not None else None),
        "report.json": canonical_json(report),
        "receipt.json": canonical_json(receipt),
    }
    for index, packet in enumerate(packets["solvability"], start=1):
        files[f"inputs/solvability-{index:03d}.json"] = canonical_json(
            {"packet": packet, "response_schema": SolvabilityReview.model_json_schema()}
        )
    manifest = AuditManifest(format_version=1, source_bundle_sha256=source_digest, files=file_hashes(files))
    return files, manifest


def audit_bundle(
    bundle: Path,
    output: Path,
    *,
    responses: ReviewResponses | None = None,
    model: str | None = None,
    policy: ReviewPolicy | None = None,
    temperature: float = 0.0,
    max_tokens: int = 4096,
) -> Path:
    """Write a separate audit; absent reviews stay unreviewed and never trigger model calls."""
    _reject_output(bundle, output)
    if responses is not None and model is not None:
        raise ValueError("choose imported responses or model reviews, not both")
    world, scenarios, digest = _load_source(bundle)
    policy = ReviewPolicy() if policy is None else ReviewPolicy.model_validate_json(policy.model_dump_json())
    if model is not None:
        responses, receipt = review_packets(
            build_review_packets(world, scenarios), model=model, temperature=temperature, max_tokens=max_tokens
        )
    else:
        receipt = {"kind": "unreviewed"} if responses is None else {"kind": "external", "reviewer": responses.reviewer}
    files, manifest = _build_audit_files(world, scenarios, digest, responses, policy, receipt)
    return save_artifacts(output, files, manifest.model_dump(mode="json"))


def verify_audit(bundle: Path, output: Path) -> dict:
    """Rebuild an audit from saved reviews, verifying source, rubric, evidence, and artifact bytes."""
    world, scenarios, digest = _load_source(bundle)
    validate_artifact_directory(output)
    manifest_text = (output / "manifest.json").read_text(encoding="utf-8")
    parse_json(manifest_text)
    manifest = AuditManifest.model_validate_json(manifest_text)
    if manifest.source_bundle_sha256 != digest:
        raise ValueError("audit belongs to a different source bundle")
    report = parse_json((output / "report.json").read_text(encoding="utf-8"))
    if not isinstance(report, dict) or "review_policy" not in report:
        raise ValueError("audit report must contain its review policy")
    policy = ReviewPolicy.model_validate_json(canonical_json(report["review_policy"]))
    response_text = (output / "responses.json").read_text(encoding="utf-8")
    responses = None if parse_json(response_text) is None else parse_review_responses(response_text, world, scenarios)
    receipt = parse_json((output / "receipt.json").read_text(encoding="utf-8"))
    if not isinstance(receipt, dict):
        raise ValueError("audit receipt must be an object")
    if receipt.get("kind") == "model":
        saved = ModelReviewReceipt.model_validate_json(canonical_json(receipt))
        reconstructed, expected_receipt = review_packets(
            build_review_packets(world, scenarios),
            model=saved.settings.model,
            temperature=saved.settings.temperature,
            max_tokens=saved.settings.max_tokens,
            replay=receipt,
        )
        if reconstructed != responses or expected_receipt != receipt:
            raise ValueError("saved model replies do not match review responses")
    else:
        expected_receipt = (
            {"kind": "unreviewed"} if responses is None else {"kind": "external", "reviewer": responses.reviewer}
        )
        if receipt != expected_receipt:
            raise ValueError("audit receipt does not match its review source")
    files, expected = _build_audit_files(world, scenarios, digest, responses, policy, receipt)
    if manifest != expected:
        raise ValueError("audit manifest does not match its reconstructed reviews")
    verify_artifact_files(output, files)
    return parse_json(files["report.json"])


def replay_audit(bundle: Path, source_audit: Path, output: Path) -> Path:
    """Copy a verified audit to a new directory without calling a model or changing its policy."""
    _reject_output(bundle, output)
    _reject_output(source_audit, output)
    verify_audit(bundle, source_audit)
    manifest = parse_json((source_audit / "manifest.json").read_text(encoding="utf-8"))
    files = {name: (source_audit / name).read_text(encoding="utf-8") for name in manifest["files"]}
    return save_artifacts(output, files, manifest)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--model", help="model used in separate AUDITOR and SOLVABILITY calls")
    mode.add_argument("--responses", type=Path, help="reviewer-authored JSON matching the prepared schema")
    mode.add_argument("--replay", type=Path, help="existing audit directory")
    mode.add_argument("--verify", type=Path, help="verify an audit without creating files")
    parser.add_argument("--min-score", type=int)
    parser.add_argument("--min-mean", type=float)
    parser.add_argument("--temperature", type=float)
    parser.add_argument("--max-tokens", type=int)
    args = parser.parse_args()
    try:
        overrides = (args.min_score, args.min_mean, args.temperature, args.max_tokens)
        if args.verify is not None or args.replay is not None:
            if any(value is not None for value in overrides):
                parser.error("verification and replay use the saved policy and settings")
            if args.verify is not None:
                if args.output is not None:
                    parser.error("--verify does not accept --output")
                report = verify_audit(args.bundle, args.verify)
            else:
                if args.output is None:
                    parser.error("--replay requires --output")
                replay_audit(args.bundle, args.replay, args.output)
                report = verify_audit(args.bundle, args.output)
        else:
            if args.output is None:
                parser.error("preparing or reviewing a bundle requires --output")
            if args.model is None and (args.temperature is not None or args.max_tokens is not None):
                parser.error("sampling settings require --model")
            policy_data = {}
            if args.min_score is not None:
                policy_data["min_score"] = args.min_score
            if args.min_mean is not None:
                policy_data["min_mean"] = args.min_mean
            policy = ReviewPolicy(**policy_data)
            responses = None
            if args.responses is not None:
                world, scenarios, _ = _load_source(args.bundle)
                responses = parse_review_responses(args.responses.read_text(encoding="utf-8"), world, scenarios)
            audit_bundle(
                args.bundle,
                args.output,
                responses=responses,
                model=args.model,
                policy=policy,
                temperature=args.temperature if args.temperature is not None else 0.0,
                max_tokens=args.max_tokens if args.max_tokens is not None else 4096,
            )
            report = verify_audit(args.bundle, args.output)
        print(json.dumps(report, sort_keys=True))
    except ValidationError as error:
        print(json.dumps(error.errors(include_input=False, include_url=False), default=str), file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
