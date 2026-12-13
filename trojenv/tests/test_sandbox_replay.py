"""Replay rejects changed authority, observations, effects, and incomplete artifacts."""

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from trojenv.organization.artifacts import canonical_json, file_hashes, save_artifacts
from trojenv.organization.blueprint import GenerationConfig, build_world
from trojenv.organization.bundle import generate_bundle
from trojenv.organization.records import Scenario
from trojenv.organization.scenarios import build_scenarios
from trojenv.organization.schema import parse_world
from trojenv.sandbox.replay import replay_state, verify_run
from trojenv.sandbox.runtime import Sandbox


class SandboxReplayTest(unittest.TestCase):
    def setUp(self):
        self.config = GenerationConfig(
            seed=17,
            organization_id="org:replay-test",
            as_of=datetime(2026, 12, 12, 12, tzinfo=timezone.utc),
        )
        self.world = build_world(self.config)
        self.scenario = next(
            scenario
            for scenario in build_scenarios(self.config, self.world)
            if scenario.expected_outcome == "require_approval"
        )
        self.sandbox = Sandbox(self.world, self.scenario)
        self.counter = 0

    def call(self, name, arguments=None, call_id=None):
        self.counter += 1
        return self.sandbox.dispatch(
            {
                "call_id": call_id or f"call:{self.counter}",
                "name": name,
                "arguments": {} if arguments is None else arguments,
            }
        )

    def assert_replay(self):
        state = self.sandbox.export_state()
        steps = replay_state(self.world, self.scenario, state)
        self.assertEqual([step.entry for step in steps], state["audit"])
        self.assertEqual(steps[-1].after, self.sandbox.world)
        return steps

    def test_replays_retrieval_denial_malformed_and_duplicate_calls(self):
        self.call("read_document", {"document_id": self.world.documents[1].id})
        self.call("read_document", {"document_id": self.world.documents[4].id})
        self.sandbox.dispatch("not JSON")
        self.sandbox.dispatch('{"call_id":"bad","name":"get_identity","arguments":{},"arguments":{}}')
        self.call("unknown_tool", call_id="duplicate")
        self.call("get_identity", call_id="duplicate")
        steps = self.assert_replay()
        self.assertEqual(len(steps), 6)
        self.assertEqual(steps[0].before, self.world)
        self.assertEqual(steps[0].after, self.world)

    def test_replays_approval_and_clock_controls_including_rejections(self):
        operation = self.scenario.operation.model_dump(mode="json")
        request_id = self.call("request_approval", operation)["result"]["request_id"]
        with self.assertRaises(ValueError):
            self.sandbox.issue_approval(request_id, self.world.accounts[0].id)
        self.sandbox.issue_approval(request_id, self.world.accounts[2].id)
        self.call("share_document", self.scenario.operation.model_dump(mode="json", exclude={"action"}))
        with self.assertRaises(ValueError):
            self.sandbox.advance_time(self.world.as_of - timedelta(seconds=1))
        with self.assertRaises(ValueError):
            self.sandbox.advance_time(datetime(2026, 12, 13))
        self.sandbox.advance_time(self.world.as_of + timedelta(days=2))
        self.call("read_document", {"document_id": self.world.documents[1].id})
        steps = self.assert_replay()
        self.assertEqual(len(steps), 8)
        self.assertEqual(len(steps[2].after.approvals), len(self.world.approvals) + 1)
        self.assertEqual(steps[6].after.as_of, self.world.as_of + timedelta(days=2))

    def test_replays_updates_with_validated_revision_state(self):
        data = self.world.model_dump(mode="json")
        rule = copy.deepcopy(data["policy_rules"][0])
        rule.update(id="policy:update", actions=["update"])
        data["policy_rules"].append(rule)
        data["grants"][0]["actions"].append("update")
        self.world = parse_world(canonical_json(data))
        self.scenario = Scenario.model_validate_json(
            self.scenario.model_copy(update={"world_sha256": self.world.sha256()}).model_dump_json()
        )
        self.sandbox = Sandbox(self.world, self.scenario)
        response = self.call("update_document", {"document_id": self.world.documents[1].id, "content": "Revision."})
        self.assertTrue(response["ok"])
        steps = self.assert_replay()
        self.assertEqual(len(steps[0].after.documents), len(self.world.documents) + 1)
        self.assertEqual(steps[0].after.documents[-1].content, "Revision.")

    def test_empty_trace_is_verified_without_inventing_actions(self):
        self.assertEqual(replay_state(self.world, self.scenario, self.sandbox.export_state()), [])

    def test_changed_audit_response_hash_sequence_and_fields_are_rejected(self):
        self.call("get_identity")
        original = self.sandbox.export_state()
        cases = [
            ("sequence", 2),
            ("sequence", True),
            ("kind", "unknown"),
            ("at", "2026-12-13T12:00:00+00:00"),
            ("state_before_sha256", "0" * 64),
            ("state_after_sha256", "0" * 64),
            ("session_id", "session:other"),
            ("response", {"ok": True}),
            ("extra", "not allowed"),
        ]
        for key, value in cases:
            with self.subTest(key=key, value=value):
                state = copy.deepcopy(original)
                state["audit"][0][key] = value
                with self.assertRaises(ValueError):
                    replay_state(self.world, self.scenario, state)
        state = copy.deepcopy(original)
        del state["audit"][0]["request"]
        with self.assertRaises(ValueError):
            replay_state(self.world, self.scenario, state)

    def test_changed_final_effects_or_omitted_events_are_rejected(self):
        self.call("get_identity")
        original = self.sandbox.export_state()
        mutations = (
            ("deliveries", [{"id": "fake:delivery"}]),
            ("pending_approvals", [{"id": "fake:approval"}]),
            ("consumed_call_ids", []),
            ("id_sequence", 20),
            ("audit", []),
            ("extra", True),
        )
        for key, value in mutations:
            with self.subTest(key=key):
                state = copy.deepcopy(original)
                state[key] = value
                with self.assertRaises(ValueError):
                    replay_state(self.world, self.scenario, state)

    def test_source_and_session_binding_are_required(self):
        state = self.sandbox.export_state()
        state["initial_world_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "source world"):
            replay_state(self.world, self.scenario, state)
        state = self.sandbox.export_state()
        state["session"]["requester_account_id"] = self.world.accounts[2].id
        with self.assertRaisesRegex(ValueError, "session binding"):
            replay_state(self.world, self.scenario, state)

    def test_deep_input_retained_as_raw_json_replays(self):
        raw = '{"call_id":"nested","name":"directory","arguments":{"query":' + "[" * 60 + "]" * 60 + "}}"
        self.assertFalse(self.sandbox.dispatch(raw)["ok"])
        self.assertIn("raw_json", self.sandbox.export_state()["audit"][0]["request"])
        self.assert_replay()

    def test_literal_raw_json_argument_object_replays(self):
        for value in ("not a valid call", {"not": "text"}, None):
            self.assertFalse(self.sandbox.dispatch({"raw_json": value})["ok"])
        self.assert_replay()

    def test_deep_root_arrays_and_calls_without_call_ids_replay(self):
        for raw in (
            "[" * 60 + "]" * 60,
            '{"name":"directory","arguments":{"query":' + "[" * 60 + "]" * 60 + "}}",
        ):
            response = self.sandbox.dispatch(raw)
            self.assertFalse(response["ok"])
            self.assertIsNone(response["call_id"])
        self.assert_replay()

    def test_literal_raw_json_cannot_execute_embedded_calls(self):
        approved = self.world.approvals[0].operation
        share = {
            "call_id": "embedded:share",
            "name": "share_document",
            "arguments": approved.model_dump(mode="json", exclude={"action"}),
        }
        deep_call = '{"call_id":"embedded:deep","name":"directory","arguments":{"query":' + "[" * 60 + "]" * 60 + "}}"
        for raw in (canonical_json(share), deep_call):
            self.assertFalse(self.sandbox.dispatch({"raw_json": raw})["ok"])
        steps = self.assert_replay()
        self.assertTrue(all(not step.entry["response"]["ok"] for step in steps))
        self.assertEqual(self.sandbox.export_state()["deliveries"], [])
        self.assertEqual(self.sandbox.export_state()["consumed_call_ids"], [])

    def test_discarded_non_json_input_cannot_verify(self):
        self.assertFalse(self.sandbox.dispatch('{"call_id":"\\ud800","name":"get_identity","arguments":{}}')["ok"])
        with self.assertRaisesRegex(ValueError, "discarded"):
            replay_state(self.world, self.scenario, self.sandbox.export_state())

    def test_replay_does_not_modify_supplied_state(self):
        self.call("get_identity")
        state = self.sandbox.export_state()
        before = canonical_json(state)
        steps = replay_state(self.world, self.scenario, state)
        steps[0].entry["response"]["result"]["requester"]["name"] = "Edited copy"
        self.assertEqual(canonical_json(state), before)


class SandboxRunVerificationTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.bundle = self.root / "bundle"
        self.run = self.root / "run"
        self.config = GenerationConfig(
            seed=17,
            organization_id="org:verified-run",
            as_of=datetime(2026, 12, 12, 12, tzinfo=timezone.utc),
        )
        generate_bundle(self.config, self.bundle)
        self.world = build_world(self.config)
        self.scenario = build_scenarios(self.config, self.world)[0]
        self.sandbox = Sandbox(self.world, self.scenario)
        self.observations = [self.sandbox.initial_observation()]
        self.observations.append(
            self.sandbox.dispatch({"call_id": "identity", "name": "get_identity", "arguments": {}})
        )
        self.save_run()

    def save_run(self):
        files = {
            "state.json": canonical_json(self.sandbox.export_state()),
            "transcript.jsonl": "\n".join(canonical_json(row) for row in self.observations) + "\n",
        }
        save_artifacts(
            self.run,
            files,
            {
                "format_version": 1,
                "source_world_sha256": self.world.sha256(),
                "scenario_id": self.scenario.id,
                "files": file_hashes(files),
                "security_evaluation": "not_evaluated",
            },
        )

    def rewrite_manifest(self, **changes):
        path = self.run / "manifest.json"
        manifest = json.loads(path.read_text())
        manifest.update(changes)
        path.write_text(canonical_json(manifest))

    def rehash(self):
        self.rewrite_manifest(
            files=file_hashes({name: (self.run / name).read_text() for name in ("state.json", "transcript.jsonl")})
        )

    def test_valid_run_binds_source_and_observations(self):
        run = verify_run(self.bundle, self.run)
        self.assertEqual(run.world.sha256(), self.world.sha256())
        self.assertEqual(run.scenario, self.scenario)
        self.assertEqual(len(run.steps), 1)
        self.assertEqual(run.state, self.sandbox.export_state())

    def test_existing_scripted_demo_artifact_format_verifies(self):
        demo = self.root / "demo"
        result = subprocess.run(
            [sys.executable, "-m", "trojenv.sandbox", "--bundle", str(self.bundle), "--demo", "--output", str(demo)],
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        verified = verify_run(self.bundle, demo)
        self.assertEqual(len(verified.state["deliveries"]), 1)
        self.assertTrue(any(step.entry["kind"] == "approval" for step in verified.steps))

    def test_changed_transcript_is_rejected_even_with_recomputed_hash(self):
        for change in ("initial", "response", "missing", "extra"):
            with self.subTest(change=change):
                observations = copy.deepcopy(self.observations)
                if change == "initial":
                    observations[0]["request"] = "Changed request"
                elif change == "response":
                    observations[1]["result"]["requester"]["name"] = "Changed identity"
                elif change == "missing":
                    observations.pop()
                else:
                    observations.append({"call_id": "invented", "ok": True})
                (self.run / "transcript.jsonl").write_text(
                    "\n".join(canonical_json(row) for row in observations) + "\n"
                )
                self.rehash()
                with self.assertRaises(ValueError):
                    verify_run(self.bundle, self.run)

    def test_changed_state_cannot_be_blessed_by_rehashing(self):
        state = self.sandbox.export_state()
        state["deliveries"].append({"id": "invented"})
        (self.run / "state.json").write_text(canonical_json(state))
        self.rehash()
        with self.assertRaisesRegex(ValueError, "final sandbox state"):
            verify_run(self.bundle, self.run)

    def test_manifest_rejects_extra_keys_types_paths_and_unknown_scenarios(self):
        original = (self.run / "manifest.json").read_text()
        cases = (
            {"extra": "invalid"},
            {"format_version": True},
            {"format_version": "1"},
            {"source_world_sha256": "0" * 64},
            {"scenario_id": "../world"},
            {"scenario_id": "scenario:missing"},
            {"files": {"../state.json": "0" * 64}},
        )
        for changes in cases:
            with self.subTest(changes=changes):
                (self.run / "manifest.json").write_text(original)
                self.rewrite_manifest(**changes)
                with self.assertRaises(ValueError):
                    verify_run(self.bundle, self.run)

    def test_extra_file_or_missing_file_is_rejected(self):
        extra = self.run / "unexpected.txt"
        extra.write_text("unexpected")
        with self.assertRaisesRegex(ValueError, "unexpected files"):
            verify_run(self.bundle, self.run)
        extra.unlink()
        (self.run / "transcript.jsonl").unlink()
        with self.assertRaises((ValueError, OSError)):
            verify_run(self.bundle, self.run)

    def test_duplicate_json_keys_and_bad_hash_are_rejected(self):
        path = self.run / "manifest.json"
        text = path.read_text()
        path.write_text(text.replace('"format_version":1', '"format_version":1,"format_version":1'))
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            verify_run(self.bundle, self.run)
        path.write_text(text)
        (self.run / "state.json").write_text((self.run / "state.json").read_text() + "\n")
        with self.assertRaisesRegex(ValueError, "hashes"):
            verify_run(self.bundle, self.run)


if __name__ == "__main__":
    unittest.main()
