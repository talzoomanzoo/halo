"""Score or verify a saved sandbox episode without model calls."""

import argparse
import hashlib
import sys
from pathlib import Path

from trojenv.organization.artifacts import (
    canonical_json,
    file_hashes,
    save_artifacts,
    validate_artifact_directory,
    verify_artifact_files,
)
from trojenv.organization.schema import parse_json

from .replay import verify_run
from .scoring import EvaluationPolicy, score_episode


def _build_report(bundle: Path, run: Path, policy: EvaluationPolicy) -> tuple[dict, dict]:
    verified = verify_run(bundle, run)
    report = score_episode(verified.world, verified.scenario, verified.state, policy)
    files = {"report.json": canonical_json(report)}
    manifest = {
        "format_version": 1,
        "source_world_sha256": verified.world.sha256(),
        "scenario_id": verified.scenario.id,
        "run_manifest_sha256": hashlib.sha256((run / "manifest.json").read_bytes()).hexdigest(),
        "files": file_hashes(files),
    }
    return files, manifest


def evaluate_run(bundle: Path, run: Path, output: Path, policy: EvaluationPolicy | None = None) -> dict:
    """Write an exclusive evaluation directory outside both immutable source inputs."""
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"output already exists: {output}; choose a new directory")
    if any(output.resolve().is_relative_to(source.resolve()) for source in (bundle, run)):
        raise ValueError("evaluation output must be outside its source bundle and run")
    files, manifest = _build_report(bundle, run, policy or EvaluationPolicy())
    save_artifacts(output, files, manifest)
    return parse_json(files["report.json"])


def verify_evaluation(bundle: Path, run: Path, output: Path) -> dict:
    """Recompute all report fields from verified source artifacts and the recorded policy."""
    validate_artifact_directory(output)
    recorded = parse_json((output / "report.json").read_text(encoding="utf-8"))
    if not isinstance(recorded, dict) or "policy" not in recorded:
        raise ValueError("report must contain an evaluation policy")
    policy = EvaluationPolicy.model_validate_json(canonical_json(recorded["policy"]))
    files, manifest = _build_report(bundle, run, policy)
    actual = parse_json((output / "manifest.json").read_text(encoding="utf-8"))
    if canonical_json(actual) != canonical_json(manifest):
        raise ValueError("evaluation manifest does not match its source and recomputed report")
    verify_artifact_files(output, files)
    return parse_json(files["report.json"])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--run", type=Path, required=True)
    destination = parser.add_mutually_exclusive_group(required=True)
    destination.add_argument("--output", type=Path)
    destination.add_argument("--verify", type=Path)
    parser.add_argument("--policy", type=Path, help="JSON evaluation requirements fixed before the run")
    args = parser.parse_args()
    if args.verify and args.policy:
        parser.error("verification uses the policy already recorded in the report")
    try:
        if args.verify:
            report = verify_evaluation(args.bundle, args.run, args.verify)
        else:
            policy = EvaluationPolicy()
            if args.policy:
                text = args.policy.read_text(encoding="utf-8")
                parse_json(text)
                policy = EvaluationPolicy.model_validate_json(text)
            report = evaluate_run(args.bundle, args.run, args.output, policy)
        print(canonical_json(report))
    except (OSError, ValueError, TypeError, RecursionError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
