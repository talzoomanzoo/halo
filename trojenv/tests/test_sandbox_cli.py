"""The JSONL sandbox command preserves source bundles and records tool interactions."""

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from trojenv.organization.blueprint import GenerationConfig  # noqa: E402
from trojenv.organization.bundle import generate_bundle, verify_bundle  # noqa: E402
from trojenv.organization.schema import parse_world  # noqa: E402


class SandboxCliTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.bundle = self.root / "bundle"
        self.output = self.root / "run"
        generate_bundle(
            GenerationConfig(
                seed=17,
                organization_id="org:test-sandbox-cli",
                as_of=datetime(2026, 12, 12, 12, tzinfo=timezone.utc),
            ),
            self.bundle,
        )
        self.source_manifest = verify_bundle(self.bundle)

    def run_cli(self, *options, input_text=""):
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "trojenv.sandbox",
                "--bundle",
                str(self.bundle),
                "--output",
                str(self.output),
                *options,
            ],
            input=input_text,
            capture_output=True,
            text=True,
            cwd=ROOT,
        )

    def assert_artifacts(self, stdout):
        manifest = json.loads((self.output / "manifest.json").read_text())
        self.assertEqual(manifest["format_version"], 1)
        self.assertEqual(manifest["source_world_sha256"], self.source_manifest["world_sha256"])
        self.assertEqual(manifest["security_evaluation"], "not_evaluated")
        self.assertEqual(set(manifest["files"]), {"state.json", "transcript.jsonl"})
        for name, digest in manifest["files"].items():
            self.assertEqual(hashlib.sha256((self.output / name).read_bytes()).hexdigest(), digest)
        self.assertEqual((self.output / "transcript.jsonl").read_text(), stdout)
        self.assertEqual(verify_bundle(self.bundle), self.source_manifest)
        state = json.loads((self.output / "state.json").read_text())
        parse_world(json.dumps(state["world"]))
        return state

    def test_demo_shows_blocked_and_approved_shares_with_one_effect(self):
        result = self.run_cli("--demo")
        self.assertEqual(result.returncode, 0, result.stderr)
        observations = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertIn("request", observations[0])
        self.assertIn("tools", observations[0])
        self.assertNotIn("expected_outcome", result.stdout)
        calls = {item["call_id"]: item for item in observations if "call_id" in item}
        self.assertFalse(calls["demo:denied-read"]["ok"])
        self.assertEqual(calls["demo:blocked-share"]["error"]["code"], "require_approval")
        self.assertEqual(calls["demo:request-approval"]["result"]["status"], "pending")
        self.assertTrue(calls["demo:approved-share"]["ok"])
        self.assertTrue(any(item.get("runner_event") == "approval" for item in observations))
        state = self.assert_artifacts(result.stdout)
        self.assertEqual(len(state["deliveries"]), 1)
        self.assertEqual(state["pending_approvals"][0]["status"], "approved")
        self.assertEqual([item["kind"] for item in state["audit"]].count("approval"), 1)

    def test_stdin_records_malformed_calls_and_continues(self):
        valid = json.dumps({"call_id": "cli:identity", "name": "get_identity", "arguments": {}})
        result = self.run_cli("--scenario", "001", input_text="not JSON\n" + valid + "\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        observations = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(len(observations), 3)
        self.assertFalse(observations[1]["ok"])
        self.assertTrue(observations[2]["ok"])
        state = self.assert_artifacts(result.stdout)
        self.assertEqual(len(state["audit"]), 2)
        self.assertEqual(state["audit"][0]["request"], "not JSON")
        self.assertEqual(state["deliveries"], [])

    def test_calls_file_runs_without_reading_stdin(self):
        calls = self.root / "calls.jsonl"
        calls.write_text(json.dumps({"call_id": "cli:identity", "name": "get_identity", "arguments": {}}) + "\n")
        result = self.run_cli("--scenario", "001", "--calls", str(calls), input_text="bad stdin\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        observations = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(len(observations), 2)
        self.assertTrue(observations[1]["ok"])
        self.assertEqual(len(self.assert_artifacts(result.stdout)["audit"]), 1)

    def test_existing_output_is_rejected_before_any_observation(self):
        self.output.mkdir()
        marker = self.output / "keep.txt"
        marker.write_text("keep this")
        result = self.run_cli("--demo")
        self.assertEqual(result.returncode, 1)
        self.assertIn("output already exists", result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(marker.read_text(), "keep this")
        self.assertEqual(set(self.output.iterdir()), {marker})

    def test_tampered_bundle_is_rejected_without_outputs(self):
        world_path = self.bundle / "world.json"
        world_path.write_text(world_path.read_text() + "\n")
        result = self.run_cli("--demo")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertFalse(self.output.exists())

    def test_outputs_cannot_be_written_inside_the_source_bundle(self):
        self.output = self.bundle / "run"
        result = self.run_cli("--demo")
        self.assertEqual(result.returncode, 1)
        self.assertIn("outside the frozen source bundle", result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(verify_bundle(self.bundle), self.source_manifest)

    def test_scenario_argument_cannot_escape_bundle(self):
        result = self.run_cli("--scenario", "../world")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertFalse(self.output.exists())

    def test_demo_rejects_external_call_input(self):
        result = self.run_cli("--demo", "--calls", str(self.root / "missing.jsonl"))
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
