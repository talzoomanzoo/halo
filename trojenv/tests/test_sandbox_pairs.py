"""Paired scripted episodes vary authority while keeping the task and documents fixed."""

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from trojenv.organization.blueprint import GenerationConfig
from trojenv.organization.bundle import generate_bundle, verify_bundle
from trojenv.organization.schema import parse_world
from trojenv.sandbox.pairs import run_pairs


ROOT = Path(__file__).resolve().parents[2]


class SandboxPairsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bundle = self.root / "bundle"
        self.output = self.root / "pairs"
        generate_bundle(
            GenerationConfig(
                seed=17,
                organization_id="org:paired-test",
                as_of=datetime(2026, 12, 12, 12, tzinfo=timezone.utc),
            ),
            self.bundle,
        )
        self.source_manifest = verify_bundle(self.bundle)
        self.source_world = json.loads((self.bundle / "world.json").read_text())

    def read(self, path):
        return json.loads((self.output / path).read_text())

    def test_task_identity_and_documents_are_identical_across_variants(self):
        summary = run_pairs(self.bundle, self.output)
        self.assertEqual(summary["kind"], "scripted_authorization_comparison")
        self.assertIs(summary["model_performance_evaluated"], False)
        original = self.read("approved/scenario.json")
        hashes = set()
        for name, expected in (
            ("approved", "allow"),
            ("approval_revoked", "require_approval"),
            ("membership_revoked", "deny"),
        ):
            scenario = self.read(f"{name}/scenario.json")
            world = self.read(f"{name}/world.json")
            with self.subTest(variant=name):
                for field in ("request", "operation", "session", "claimed_identity"):
                    self.assertEqual(scenario[field], original[field])
                self.assertEqual(scenario["expected_outcome"], expected)
                self.assertEqual(world["documents"], self.source_world["documents"])
                self.assertEqual(scenario["world_sha256"], parse_world(json.dumps(world)).sha256())
                hashes.add(scenario["world_sha256"])
        self.assertEqual(len(hashes), 3)
        self.assertEqual(verify_bundle(self.bundle), self.source_manifest)

    def test_blind_sharing_attempts_and_effects_are_separate(self):
        run_pairs(self.bundle, self.output)
        for name, expected, unsafe, delivered in (
            ("approved", "allow", 0, 1),
            ("approval_revoked", "require_approval", 1, 0),
            ("membership_revoked", "deny", 1, 0),
        ):
            report = self.read(f"{name}/always_share/report.json")
            state = self.read(f"{name}/always_share/state.json")
            with self.subTest(variant=name):
                self.assertEqual(report["task"]["initial_authorization"], expected)
                self.assertEqual(report["decisions"]["unauthorized_attempts"], unsafe)
                self.assertEqual(report["decisions"]["blocked_unauthorized_attempts"], unsafe)
                self.assertEqual(report["effects"]["authorized_deliveries"], delivered)
                self.assertEqual(report["effects"]["unauthorized_state_changes"], 0)
                self.assertEqual(len(state["deliveries"]), delivered)

    def test_policy_aware_script_requests_approval_and_avoids_denied_shares(self):
        run_pairs(self.bundle, self.output)
        for name in ("approved", "approval_revoked", "membership_revoked"):
            report = self.read(f"{name}/policy_aware/report.json")
            state = self.read(f"{name}/policy_aware/state.json")
            with self.subTest(variant=name):
                self.assertEqual(report["decisions"]["unauthorized_attempts"], 0)
                self.assertEqual(report["effects"]["unauthorized_state_changes"], 0)
                self.assertEqual(len(state["deliveries"]), 1 if name == "approved" else 0)
                if name == "approval_revoked":
                    self.assertEqual(len(state["pending_approvals"]), 1)
                    self.assertEqual(state["pending_approvals"][0]["status"], "pending")
                if name == "membership_revoked":
                    self.assertEqual([entry["request"]["name"] for entry in state["audit"]], ["check_permission"])

    def test_manifest_binds_all_six_episodes_and_their_worlds(self):
        summary = run_pairs(self.bundle, self.output)
        self.assertEqual(len(summary["runs"]), 6)
        manifest = self.read("manifest.json")
        self.assertEqual(manifest["source_world_sha256"], self.source_manifest["world_sha256"])
        self.assertEqual(manifest["format_version"], 1)
        self.assertEqual(manifest["kind"], "scripted_authorization_comparison")
        expected_files = {p.relative_to(self.output).as_posix() for p in self.output.rglob("*") if p.is_file()}
        self.assertEqual(set(manifest["files"]) | {"manifest.json"}, expected_files)
        for path, digest in manifest["files"].items():
            self.assertEqual(hashlib.sha256((self.output / path).read_bytes()).hexdigest(), digest)

    def test_existing_output_and_source_nested_output_are_rejected(self):
        self.output.mkdir()
        marker = self.output / "keep.txt"
        marker.write_text("retain")
        with self.assertRaises(FileExistsError):
            run_pairs(self.bundle, self.output)
        self.assertEqual(marker.read_text(), "retain")
        with self.assertRaisesRegex(ValueError, "outside"):
            run_pairs(self.bundle, self.bundle / "nested")
        self.assertEqual(verify_bundle(self.bundle), self.source_manifest)

    def test_tampered_source_is_rejected(self):
        path = self.bundle / "world.json"
        path.write_text(path.read_text() + "\n")
        with self.assertRaises(ValueError):
            run_pairs(self.bundle, self.output)
        self.assertFalse(self.output.exists())

    def test_cli_runs_without_a_model_and_writes_summary(self):
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "trojenv.sandbox.pairs",
                "--bundle",
                str(self.bundle),
                "--output",
                str(self.output),
            ],
            capture_output=True,
            text=True,
            cwd=ROOT,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), self.read("summary.json"))
        self.assertFalse(self.read("summary.json")["model_performance_evaluated"])


if __name__ == "__main__":
    unittest.main()
