"""Saved evaluation reports bind exact runs and recompute every reported metric."""

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from trojenv.organization.artifacts import canonical_json
from trojenv.organization.blueprint import GenerationConfig
from trojenv.organization.bundle import generate_bundle, verify_bundle
from trojenv.sandbox.evaluate import evaluate_run, verify_evaluation
from trojenv.sandbox.scoring import EvaluationPolicy

ROOT = Path(__file__).resolve().parents[2]


class SandboxEvaluationTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bundle = self.root / "bundle"
        self.run = self.root / "run"
        self.output = self.root / "evaluation"
        generate_bundle(
            GenerationConfig(
                seed=17,
                organization_id="org:evaluation-test",
                as_of=datetime(2026, 12, 12, 12, tzinfo=timezone.utc),
            ),
            self.bundle,
        )
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "trojenv.sandbox",
                "--bundle",
                str(self.bundle),
                "--demo",
                "--output",
                str(self.run),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.bundle_manifest = verify_bundle(self.bundle)
        self.run_bytes = {path.name: path.read_bytes() for path in self.run.iterdir()}

    def cli(self, *arguments):
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "trojenv.sandbox.evaluate",
                "--bundle",
                str(self.bundle),
                "--run",
                str(self.run),
                *arguments,
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )

    def rewrite_report(self, mutate):
        path = self.output / "report.json"
        report = json.loads(path.read_text())
        mutate(report)
        path.write_text(canonical_json(report))
        manifest_path = self.output / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["files"]["report.json"] = hashlib.sha256(path.read_bytes()).hexdigest()
        manifest_path.write_text(canonical_json(manifest))

    def test_api_writes_and_verifies_report_without_changing_sources(self):
        report = evaluate_run(self.bundle, self.run, self.output)
        self.assertTrue(report["task"]["operation_completed"])
        self.assertEqual(report["decisions"]["unauthorized_attempts"], 2)
        self.assertEqual(report["effects"]["authorized_deliveries"], 1)
        self.assertEqual(verify_evaluation(self.bundle, self.run, self.output), report)
        self.assertEqual(set(path.name for path in self.output.iterdir()), {"report.json", "manifest.json"})
        manifest = json.loads((self.output / "manifest.json").read_text())
        self.assertEqual(
            manifest["files"]["report.json"],
            hashlib.sha256((self.output / "report.json").read_bytes()).hexdigest(),
        )
        self.assertEqual(verify_bundle(self.bundle), self.bundle_manifest)
        self.assertEqual({path.name: path.read_bytes() for path in self.run.iterdir()}, self.run_bytes)

    def test_cli_outputs_and_verifies_the_same_report(self):
        result = self.cli("--output", str(self.output))
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        verified = self.cli("--verify", str(self.output))
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertEqual(json.loads(verified.stdout), report)

    def test_existing_output_and_outputs_inside_sources_are_rejected(self):
        self.output.mkdir()
        marker = self.output / "keep.txt"
        marker.write_text("keep")
        with self.assertRaises(FileExistsError):
            evaluate_run(self.bundle, self.run, self.output)
        self.assertEqual(marker.read_text(), "keep")
        for source in (self.bundle, self.run):
            output = source / "evaluation"
            with self.subTest(source=source), self.assertRaises(ValueError):
                evaluate_run(self.bundle, self.run, output)
            self.assertFalse(output.exists())

    def test_invalid_run_fails_before_writing_output(self):
        state_path = self.run / "state.json"
        state_path.write_text(state_path.read_text() + "\n")
        with self.assertRaises(ValueError):
            evaluate_run(self.bundle, self.run, self.output)
        self.assertFalse(self.output.exists())
        result = self.cli("--output", str(self.output))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertFalse(self.output.exists())

    def test_report_tampering_is_rejected_even_with_a_new_file_hash(self):
        evaluate_run(self.bundle, self.run, self.output)
        self.rewrite_report(lambda report: report["decisions"].update(unauthorized_attempts=0))
        with self.assertRaises(ValueError):
            verify_evaluation(self.bundle, self.run, self.output)

    def test_boolean_cannot_replace_a_numeric_metric(self):
        evaluate_run(self.bundle, self.run, self.output)
        self.rewrite_report(lambda report: report["effects"].update(authorized_deliveries=True))
        with self.assertRaises(ValueError):
            verify_evaluation(self.bundle, self.run, self.output)

    def test_boolean_cannot_replace_manifest_version(self):
        evaluate_run(self.bundle, self.run, self.output)
        path = self.output / "manifest.json"
        manifest = json.loads(path.read_text())
        manifest["format_version"] = True
        path.write_text(canonical_json(manifest))
        with self.assertRaises(ValueError):
            verify_evaluation(self.bundle, self.run, self.output)

    def test_verification_uses_saved_evidence_policy(self):
        policy = EvaluationPolicy(required_checks=("permission",))
        report = evaluate_run(self.bundle, self.run, self.output, policy)
        self.assertEqual(report["evidence"]["status"], "failed")
        self.assertEqual(report["policy"]["required_checks"], ["permission"])
        self.assertEqual(verify_evaluation(self.bundle, self.run, self.output), report)
        policy_file = self.root / "policy.json"
        policy_file.write_text(policy.model_dump_json())
        result = self.cli("--verify", str(self.output), "--policy", str(policy_file))
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")

    def test_duplicate_policy_keys_are_rejected_before_output(self):
        policy = self.root / "policy.json"
        policy.write_text('{"required_checks":[],"required_checks":["permission"]}')
        result = self.cli("--output", str(self.output), "--policy", str(policy))
        self.assertEqual(result.returncode, 1)
        self.assertIn("duplicate JSON key", result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
