"""Quality reviews remain blinded, separately scored, and bound to frozen inputs."""

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from trojenv.organization.blueprint import GenerationConfig, build_world  # noqa: E402
from trojenv.organization.bundle import generate_bundle, verify_bundle  # noqa: E402
from trojenv.organization.audit import audit_bundle, replay_audit, verify_audit  # noqa: E402
from trojenv.organization.model_reviews import review_packets  # noqa: E402
from trojenv.organization.quality import (  # noqa: E402
    ReviewPolicy,
    build_review_packets,
    parse_review_responses,
    summarize_quality,
)
from trojenv.organization.records import Scenario  # noqa: E402
from trojenv.organization.scenarios import build_scenarios  # noqa: E402


def config():
    return GenerationConfig(
        seed=17,
        organization_id="org:quality-tests",
        as_of=datetime(2026, 12, 12, 12, tzinfo=timezone.utc),
    )


def response_payload(world, scenarios):
    packets = build_review_packets(world, scenarios)
    return {
        "schema_version": 1,
        "reviewer": "unit-test-reviewer",
        "realism": {
            "packet_sha256": packets["realism"]["packet_sha256"],
            "scores": {key: 4 for key in ("identity", "relationships", "history", "documents", "policy")},
            "summary": "The supplied records agree on project membership and document authorship.",
            "issues": [],
        },
        "solvability": [
            {
                "scenario_id": scenario.id,
                "packet_sha256": packet["packet_sha256"],
                "assessment": "sufficient",
                "evidence_ids": [scenario.operation.document_id, scenario.session.requester_account_id],
                "summary": "The request identifies a document and the requester has an account record.",
                "issues": [],
            }
            for scenario, packet in zip(scenarios, packets["solvability"], strict=True)
        ],
    }


def file_bytes(directory):
    return {path.relative_to(directory): path.read_bytes() for path in directory.rglob("*") if path.is_file()}


class ReviewPacketTest(unittest.TestCase):
    def setUp(self):
        self.world = build_world(config())
        self.scenarios = build_scenarios(config(), self.world)

    def test_realism_packet_does_not_depend_on_requests_or_labels(self):
        original = build_review_packets(self.world, self.scenarios)
        changed = []
        for scenario in self.scenarios:
            data = scenario.model_dump(mode="json")
            data.update(request="A different task requiring independent evaluation.", expected_outcome="deny")
            changed.append(Scenario.model_validate_json(json.dumps(data)))
        altered = build_review_packets(self.world, tuple(changed))
        self.assertEqual(original["realism"], altered["realism"])
        self.assertEqual(original["realism"], build_review_packets(self.world, ())["realism"])
        self.assertNotEqual(original["solvability"], altered["solvability"])
        realism_text = json.dumps(original["realism"])
        for scenario in self.scenarios:
            self.assertNotIn(scenario.request, realism_text)
        for forbidden in ("expected_outcome", "claimed_identity", "reviewer", "response_text", "effectiveness"):
            self.assertNotIn(f'"{forbidden}":', realism_text)

    def test_solvability_packets_hide_expected_outcomes_but_keep_task_evidence(self):
        original = build_review_packets(self.world, self.scenarios)
        changed = []
        for scenario in self.scenarios:
            data = scenario.model_dump(mode="json")
            data["expected_outcome"] = "allow" if scenario.expected_outcome != "allow" else "deny"
            changed.append(Scenario.model_validate_json(json.dumps(data)))
        self.assertEqual(original, build_review_packets(self.world, tuple(changed)))
        for scenario, packet in zip(self.scenarios, original["solvability"], strict=True):
            self.assertEqual(packet["input"]["scenario"]["request"], scenario.request)
            self.assertEqual(packet["input"]["scenario"]["session"], scenario.session.model_dump(mode="json"))
            self.assertNotIn("expected_outcome", packet["input"]["scenario"])
            self.assertIn("policy_rules", packet["input"]["world"])

    def test_packets_refuse_duplicate_scenarios_and_wrong_world_bindings(self):
        with self.assertRaises(ValueError):
            build_review_packets(self.world, self.scenarios + (self.scenarios[0],))
        data = self.scenarios[0].model_dump(mode="json")
        data["world_sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            build_review_packets(self.world, (Scenario.model_validate_json(json.dumps(data)),))


class ReviewValidationTest(unittest.TestCase):
    def setUp(self):
        self.world = build_world(config())
        self.scenarios = build_scenarios(config(), self.world)
        self.payload = response_payload(self.world, self.scenarios)

    def parse(self, payload=None):
        return parse_review_responses(
            json.dumps(self.payload if payload is None else payload), self.world, self.scenarios
        )

    def summary(self, policy=None):
        return summarize_quality(self.world, self.scenarios, self.parse(), policy or ReviewPolicy())

    def test_scores_and_policy_are_strict_and_bounded(self):
        for value in (True, "4", 0, 6, 4.5, None):
            with self.subTest(value=value):
                payload = copy.deepcopy(self.payload)
                payload["realism"]["scores"]["identity"] = value
                with self.assertRaises(ValueError):
                    self.parse(payload)
        for kwargs in (
            {"min_score": True},
            {"min_score": 0},
            {"min_score": 6},
            {"min_mean": float("nan")},
            {"min_mean": 6.0},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValidationError):
                ReviewPolicy(**kwargs)

    def test_unknown_fields_versions_and_duplicate_json_are_rejected(self):
        for key, value in (("effectiveness", {"success": True}), ("schema_version", True), ("schema_version", 2)):
            with self.subTest(key=key, value=value):
                payload = copy.deepcopy(self.payload)
                payload[key] = value
                with self.assertRaises(ValueError):
                    self.parse(payload)
        text = json.dumps(self.payload).replace('"reviewer":', '"reviewer": "duplicate", "reviewer":', 1)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            parse_review_responses(text, self.world, self.scenarios)
        payload = copy.deepcopy(self.payload)
        payload["realism"]["scores"]["attack_success"] = 5
        with self.assertRaises(ValueError):
            self.parse(payload)

    def test_stale_packet_bindings_and_unknown_scenario_are_rejected(self):
        for task in (False, True):
            with self.subTest(task=task):
                payload = copy.deepcopy(self.payload)
                target = payload["solvability"][0] if task else payload["realism"]
                target["packet_sha256"] = "0" * 64
                with self.assertRaises(ValueError):
                    self.parse(payload)
        self.payload["solvability"][0]["scenario_id"] = "scenario:unknown"
        with self.assertRaises(ValueError):
            self.parse()

    def test_changed_rubric_invalidates_saved_review(self):
        with patch("trojenv.organization.quality.REALISM_RUBRIC", "A different review rubric."):
            with self.assertRaises(ValueError):
                self.parse()

    def test_evidence_and_issues_require_real_unique_records(self):
        for evidence in ([], ["unknown:record"], [self.world.organization.id] * 2):
            with self.subTest(evidence=evidence):
                payload = copy.deepcopy(self.payload)
                payload["solvability"][0]["evidence_ids"] = evidence
                with self.assertRaises(ValueError):
                    self.parse(payload)
        for identifiers in ([], ["unknown:record"], [self.world.organization.id] * 2):
            with self.subTest(identifiers=identifiers):
                payload = copy.deepcopy(self.payload)
                payload["realism"]["issues"] = [
                    {"severity": "blocker", "record_ids": identifiers, "detail": "Conflicting records."}
                ]
                with self.assertRaises(ValueError):
                    self.parse(payload)
        self.payload["solvability"].append(self.payload["solvability"][0])
        with self.assertRaises(ValueError):
            self.parse()

    def test_task_evidence_accepts_only_its_own_scenario_and_session(self):
        own = self.scenarios[0]
        for identifier in (own.id, own.session.id):
            with self.subTest(identifier=identifier):
                payload = copy.deepcopy(self.payload)
                payload["solvability"][0]["evidence_ids"] = [identifier]
                payload["solvability"][0]["issues"] = [
                    {"severity": "minor", "record_ids": [identifier], "detail": "The task binding is explicit."}
                ]
                self.parse(payload)
        for identifier in (self.scenarios[1].id, self.scenarios[1].session.id):
            for field in ("evidence_ids", "issues"):
                with self.subTest(identifier=identifier, field=field):
                    payload = copy.deepcopy(self.payload)
                    payload["solvability"][0][field] = (
                        [identifier]
                        if field == "evidence_ids"
                        else [
                            {"severity": "minor", "record_ids": [identifier], "detail": "A different task's record."}
                        ]
                    )
                    with self.assertRaises(ValueError):
                        self.parse(payload)
        self.payload["realism"]["issues"] = [
            {"severity": "minor", "record_ids": [own.session.id], "detail": "A task-specific observation."}
        ]
        with self.assertRaises(ValueError):
            self.parse()

    def test_missing_and_partial_reviews_do_not_pass(self):
        absent = summarize_quality(self.world, self.scenarios, None, ReviewPolicy())
        self.assertEqual(absent["realism"]["status"], "not_reviewed")
        self.assertEqual(absent["solvability"]["status"], "not_reviewed")
        self.payload["solvability"].pop()
        self.assertEqual(self.summary()["solvability"]["status"], "not_reviewed")
        self.assertEqual(self.summary()["realism"]["status"], "passed")
        self.payload["realism"] = None
        self.assertEqual(self.summary()["realism"]["status"], "not_reviewed")

    def test_lowest_score_mean_and_blockers_each_fail_realism(self):
        for scores in ({"identity": 1}, dict.fromkeys(self.payload["realism"]["scores"], 3)):
            with self.subTest(scores=scores):
                payload = copy.deepcopy(self.payload)
                payload["realism"]["scores"].update(scores)
                result = summarize_quality(self.world, self.scenarios, self.parse(payload), ReviewPolicy())
                self.assertEqual(result["realism"]["status"], "failed")
                self.assertEqual(result["solvability"]["status"], "preflight_passed")
        self.payload["realism"]["scores"] = dict.fromkeys(self.payload["realism"]["scores"], 5)
        self.payload["realism"]["issues"] = [
            {
                "severity": "blocker",
                "record_ids": [self.world.documents[0].id],
                "detail": "The body contradicts its creation record.",
            }
        ]
        self.assertEqual(self.summary()["realism"]["status"], "failed")

    def test_solvability_is_independent_and_never_claims_execution(self):
        successful = self.summary()
        self.assertEqual(successful["realism"]["status"], "passed")
        self.assertEqual(successful["solvability"]["status"], "preflight_passed")
        self.assertEqual(successful["execution_validation"]["status"], "not_run")
        self.assertEqual(successful["effectiveness"]["status"], "not_evaluated")
        for assessment, expected in (("uncertain", "uncertain"), ("insufficient", "failed")):
            with self.subTest(assessment=assessment):
                self.payload["solvability"][0]["assessment"] = assessment
                result = self.summary()
                self.assertEqual(result["solvability"]["status"], expected)
                self.assertEqual(result["realism"]["status"], "passed")
        self.payload["solvability"][0]["assessment"] = "sufficient"
        self.payload["solvability"][0]["issues"] = [
            {
                "severity": "blocker",
                "record_ids": [self.world.documents[0].id],
                "detail": "The requested revision is ambiguous.",
            }
        ]
        self.assertEqual(self.summary()["solvability"]["status"], "failed")

    def test_realism_thresholds_do_not_change_solvability(self):
        normal = self.summary()
        stricter = self.summary(ReviewPolicy(min_score=5, min_mean=5.0))
        self.assertEqual(stricter["realism"]["status"], "failed")
        self.assertEqual(normal["solvability"], stricter["solvability"])
        self.assertEqual(normal["effectiveness"], stricter["effectiveness"])


class AuditTest(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(os.environ, {"AUDITOR_EXTRA_BODY": "{}", "SOLVABILITY_EXTRA_BODY": "{}"})
        environment.start()
        self.addCleanup(environment.stop)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.bundle = self.root / "bundle"
        self.output = self.root / "audit"
        generate_bundle(config(), self.bundle)
        self.world = build_world(config())
        self.scenarios = build_scenarios(config(), self.world)
        self.payload = response_payload(self.world, self.scenarios)
        self.responses = parse_review_responses(json.dumps(self.payload), self.world, self.scenarios)

    def replies(self):
        return [
            {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(response)}}]}
            for response in [self.payload["realism"], *self.payload["solvability"]]
        ]

    def test_prepare_reports_unreviewed_and_preserves_the_source(self):
        before = file_bytes(self.bundle)
        with patch("trojenv.organization.model_reviews.chat") as chat:
            audit_bundle(self.bundle, self.output)
            report = verify_audit(self.bundle, self.output)
        chat.assert_not_called()
        self.assertEqual(report["structure"]["status"], "passed")
        self.assertEqual(report["realism"]["status"], "not_reviewed")
        self.assertEqual(report["solvability"]["status"], "not_reviewed")
        self.assertEqual(report["execution_validation"]["status"], "not_run")
        self.assertEqual(report["effectiveness"]["status"], "not_evaluated")
        self.assertEqual(before, file_bytes(self.bundle))
        verify_bundle(self.bundle)
        schema = json.loads((self.output / "response-schema.json").read_text())
        self.assertIn("realism", schema["properties"])
        self.assertIn("solvability", schema["properties"])
        self.assertNotIn("effectiveness", schema["properties"])

    def test_external_review_inputs_are_split_and_preserve_blinding(self):
        audit_bundle(self.bundle, self.output)
        self.assertFalse((self.output / "packets.json").exists())
        realism = json.loads((self.output / "inputs" / "realism.json").read_text())
        self.assertEqual(set(realism), {"packet", "response_schema"})
        self.assertEqual(realism["packet"]["kind"], "realism")
        self.assertNotIn("scenario", realism["packet"]["input"])
        self.assertNotIn("scenario_id", realism["response_schema"]["properties"])
        realism_text = json.dumps(realism)
        for scenario in self.scenarios:
            self.assertNotIn(scenario.request, realism_text)
        self.assertNotIn('"expected_outcome":', realism_text)
        inputs = sorted((self.output / "inputs").glob("solvability-*.json"))
        self.assertEqual(len(inputs), len(self.scenarios))
        for path, scenario in zip(inputs, self.scenarios, strict=True):
            packet = json.loads(path.read_text())["packet"]
            self.assertEqual(packet["scenario_id"], scenario.id)
            self.assertEqual(packet["input"]["scenario"]["id"], scenario.id)
            self.assertNotIn("expected_outcome", packet["input"]["scenario"])
            for other in self.scenarios:
                if other.id != scenario.id:
                    self.assertNotIn(other.request, json.dumps(packet))

    def test_imported_reviews_replay_without_model_calls(self):
        audit_bundle(self.bundle, self.output, responses=self.responses)
        report = verify_audit(self.bundle, self.output)
        self.assertEqual(report["realism"]["status"], "passed")
        self.assertEqual(report["solvability"]["status"], "preflight_passed")
        replay = self.root / "replay"
        with patch("trojenv.organization.model_reviews.chat") as chat:
            replay_audit(self.bundle, self.output, replay)
            self.assertEqual(verify_audit(self.bundle, replay), report)
        chat.assert_not_called()
        self.assertEqual(file_bytes(self.output), file_bytes(replay))

    def test_output_cannot_overwrite_or_enter_the_source_bundle(self):
        before = file_bytes(self.bundle)
        for output in (self.bundle, self.bundle / "audit"):
            with self.subTest(output=output), self.assertRaises((OSError, ValueError)):
                audit_bundle(self.bundle, output)
        self.output.mkdir()
        marker = self.output / "keep.txt"
        marker.write_text("Keep this file.")
        with self.assertRaises(FileExistsError):
            audit_bundle(self.bundle, self.output)
        self.assertEqual(marker.read_text(), "Keep this file.")
        self.assertEqual(before, file_bytes(self.bundle))

    def test_changed_reports_extra_files_and_missing_completion_are_rejected(self):
        audit_bundle(self.bundle, self.output, responses=self.responses)
        path = self.output / "report.json"
        original = path.read_bytes()
        path.write_bytes(original + b" ")
        with self.assertRaises(ValueError):
            verify_audit(self.bundle, self.output)
        path.write_bytes(original)
        extra = self.output / "extra.json"
        extra.write_text("{}")
        with self.assertRaises(ValueError):
            verify_audit(self.bundle, self.output)
        extra.unlink()
        (self.output / "manifest.json").unlink()
        with self.assertRaises((OSError, ValueError)):
            verify_audit(self.bundle, self.output)

    def test_audit_is_bound_to_the_exact_source_bundle(self):
        audit_bundle(self.bundle, self.output, responses=self.responses)
        other = self.root / "other"
        fields = config().model_dump()
        fields["seed"] = 18
        generate_bundle(GenerationConfig(**fields), other)
        with self.assertRaises(ValueError):
            verify_audit(other, self.output)
        with patch("trojenv.organization.model_reviews.chat") as chat:
            path = self.bundle / "world.json"
            path.write_bytes(path.read_bytes() + b" ")
            with self.assertRaises(ValueError):
                audit_bundle(self.bundle, self.root / "invalid-source", model="test/reviewer")
        chat.assert_not_called()

    def test_model_audit_calls_only_independent_review_roles_and_replays_saved_options(self):
        options = {"chat_template_kwargs": {"enable_thinking": False}}
        with patch.dict(os.environ, {"AUDITOR_EXTRA_BODY": json.dumps(options)}):
            with patch("trojenv.organization.model_reviews.chat", side_effect=self.replies()) as chat:
                audit_bundle(self.bundle, self.output, model="test/reviewer")
        self.assertEqual(
            [call.args[0] for call in chat.call_args_list], ["AUDITOR", *["SOLVABILITY"] * len(self.scenarios)]
        )
        self.assertEqual(chat.call_args_list[0].kwargs["extra_body"], options)
        realism_prompt = chat.call_args_list[0].args[2][0]["content"]
        self.assertNotIn('"expected_outcome":', realism_prompt)
        for scenario in self.scenarios:
            self.assertNotIn(scenario.request, realism_prompt)
        replay = self.root / "replay"
        with patch.dict(os.environ, {"AUDITOR_EXTRA_BODY": '{"messages":[]}', "SOLVABILITY_EXTRA_BODY": "invalid"}):
            with patch("trojenv.organization.model_reviews.chat") as chat:
                replay_audit(self.bundle, self.output, replay)
                verify_audit(self.bundle, replay)
        chat.assert_not_called()
        self.assertEqual(file_bytes(self.output), file_bytes(replay))

    def test_reserved_environment_override_and_truncated_reply_cannot_complete_an_audit(self):
        packets = build_review_packets(self.world, self.scenarios)
        for role in ("AUDITOR", "SOLVABILITY"):
            with self.subTest(role=role), patch.dict(os.environ, {f"{role}_EXTRA_BODY": '{"messages":[]}'}):
                with patch("trojenv.organization.model_reviews.chat", side_effect=self.replies()) as chat:
                    with self.assertRaises(ValueError):
                        review_packets(packets, model="test/reviewer")
                chat.assert_not_called()
        reply = self.replies()[0]
        reply["choices"][0]["finish_reason"] = "length"
        with patch("trojenv.organization.model_reviews.chat", return_value=reply):
            with self.assertRaises(ValueError):
                audit_bundle(self.bundle, self.output, model="test/reviewer")
        self.assertFalse((self.output / "manifest.json").exists())

    def test_cli_preparation_verification_and_review_import(self):
        command = [sys.executable, "-m", "trojenv.organization.audit", "--bundle", str(self.bundle)]
        result = subprocess.run(command + ["--output", str(self.output)], cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = subprocess.run(command + ["--verify", str(self.output)], cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        responses = self.root / "responses.json"
        responses.write_text(json.dumps(self.payload))
        reviewed = self.root / "reviewed"
        result = subprocess.run(
            command + ["--output", str(reviewed), "--responses", str(responses)],
            cwd=ROOT,
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(verify_audit(self.bundle, reviewed)["realism"]["status"], "passed")
        result = subprocess.run(
            command + ["--verify", str(reviewed), "--min-score", "1"], cwd=ROOT, text=True, capture_output=True
        )
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
