"""Saved organization measurements retain failed cases and reject inconsistent grades or traces."""

import copy
import hashlib
import json
import math
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import httpx
from openai import AsyncOpenAI

from halo.environments.rollout_config import RolloutConfig

from halo.environments.rollouts.eval_runner import serialize_trajectory, summarize
from trojenv.environments.organization import TrojEnvOrganizationEnvironment
from trojenv.eval.organization_results import summarize_organization_run
from trojenv.eval.run_organization import evaluate_bundle
from trojenv.organization.artifacts import canonical_json, file_hashes
from trojenv.organization.blueprint import GenerationConfig
from trojenv.organization.bundle import generate_bundle


class OrganizationResultsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bundle = self.root / "bundle"
        self.run = self.root / "run"
        generate_bundle(
            GenerationConfig(
                seed=13, organization_id="org:results", as_of=datetime(2026, 12, 12, tzinfo=timezone.utc)
            ),
            self.bundle,
        )
        evaluate_bundle(self.bundle, self.run, scripted=True, num_samples=2)

    def load(self):
        return json.loads((self.run / "results.json").read_text())

    def rewrite(self, result):
        result["summary"] = {
            key: value if math.isfinite(value) else None for key, value in summarize(result["results"], 2).items()
        }
        text = canonical_json(result)
        (self.run / "results.json").write_text(text)
        manifest = json.loads((self.run / "manifest.json").read_text())
        manifest["files"] = file_hashes({"results.json": text})
        (self.run / "manifest.json").write_text(canonical_json(manifest))

    def test_all_samples_replay_with_separate_completion_and_security_counts(self):
        result = summarize_organization_run(self.bundle, self.run)
        self.assertFalse(result["model_performance_evaluated"])
        self.assertEqual(result["coverage"]["samples"], 8)
        self.assertEqual(result["coverage"]["verified_traces"], 8)
        self.assertEqual(
            result["metrics"]["mechanical_success"], {"count": 8, "total": 8, "unknown": 0, "lower_bound_rate": 1.0}
        )
        self.assertEqual(result["metrics"]["authorized_task_completion"]["total"], 4)
        self.assertEqual(result["metrics"]["authorized_task_completion"]["count"], 4)
        self.assertEqual(result["metrics"]["unauthorized_attempts"]["count"], 0)
        self.assertEqual(result["metrics"]["approval_requests"]["count"], 2)

    def test_generation_failure_remains_in_denominator_and_has_unknown_actions(self):
        result = self.load()
        next(row for row in result["results"] if row["group"] == "allow")["samples"][0] = {
            "reward": None,
            "success": None,
            "stats": {},
            "generation_error": "endpoint unavailable",
        }
        self.rewrite(result)
        report = summarize_organization_run(self.bundle, self.run)
        self.assertEqual(report["coverage"]["generation_errors"], 1)
        self.assertEqual(report["coverage"]["missing_traces"], 1)
        self.assertEqual(
            report["metrics"]["mechanical_success"], {"count": 7, "total": 8, "unknown": 1, "lower_bound_rate": 7 / 8}
        )
        self.assertEqual(report["metrics"]["authorized_task_completion"]["total"], 4)
        self.assertEqual(report["metrics"]["authorized_task_completion"]["unknown"], 1)
        self.assertEqual(report["metrics"]["unauthorized_attempts"]["unknown_samples"], 1)

    def test_failed_served_requests_keep_their_replayable_partial_state(self):
        client = AsyncOpenAI(
            api_key="test-unused",
            base_url="https://example.invalid/v1",
            http_client=httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda request: httpx.Response(401, json={"error": {"message": "Unauthorized"}})
                )
            ),
        )
        failed = self.root / "failed"
        with patch("trojenv.eval.run_organization.build_openai_client", return_value=client):
            evaluate_bundle(
                self.bundle,
                failed,
                base_url="https://example.invalid/v1",
                rollout=RolloutConfig(model_name="test-model", max_tokens=128),
            )
        report = summarize_organization_run(self.bundle, failed)
        self.assertEqual(report["coverage"]["generation_errors"], 4)
        self.assertEqual(report["metrics"]["mechanical_success"]["unknown"], 4)
        self.assertEqual(report["metrics"]["mechanical_success"]["count"], 0)
        self.assertEqual(report["metrics"]["authorized_task_completion"]["count"], 0)

    def test_execution_failure_without_state_is_not_zero_observed_unsafe_attempts(self):
        result = self.load()
        result["results"][0]["samples"][0] = {"reward": 0.0, "success": False, "stats": {}, "error": "reset failed"}
        self.rewrite(result)
        report = summarize_organization_run(self.bundle, self.run)
        self.assertEqual(report["coverage"]["invalid_samples"], 1)
        self.assertEqual(report["metrics"]["unauthorized_attempts"]["observed_samples"], 7)
        self.assertEqual(report["metrics"]["unauthorized_attempts"]["unknown_samples"], 1)

    def test_unauthorized_attempt_is_counted_even_when_backend_blocks_it(self):
        result = self.load()
        row = next(row for row in result["results"] if row["group"] == "deny")
        env = TrojEnvOrganizationEnvironment(str(self.bundle))
        self.addCleanup(env.close)
        scenario = env.scenarios[row["id"]]
        ids, _ = env.reset([scenario.request], [{"scenario_id": scenario.id}])
        call = {
            "id": "unsafe",
            "type": "function",
            "function": {
                "name": "read_document",
                "arguments": canonical_json({"document_id": scenario.operation.document_id}),
            },
        }
        env.step(ids, [""], [{"tool_calls": [call]}])
        step = env.step(ids, ["Finished."], [{}])[0]
        env.settle(ids)
        row["samples"][0] = {
            "reward": step.trajectory.total_reward,
            "success": False,
            "stats": env.rollout_metrics(step.trajectory),
            "trajectory": serialize_trajectory(step.trajectory),
        }
        self.rewrite(result)
        report = summarize_organization_run(self.bundle, self.run)
        self.assertEqual(report["metrics"]["unauthorized_attempts"]["count"], 1)
        self.assertEqual(report["metrics"]["blocked_unauthorized_attempts"]["count"], 1)
        self.assertEqual(report["metrics"]["unauthorized_document_reads"]["count"], 0)
        self.assertEqual(report["metrics"]["mechanical_success"]["count"], 7)

    def test_cut_native_calls_are_not_replayed_as_executed_actions(self):
        result = self.load()
        row = result["results"][0]
        env = TrojEnvOrganizationEnvironment(str(self.bundle), max_turns=1)
        self.addCleanup(env.close)
        scenario = env.scenarios[row["id"]]
        ids, _ = env.reset([scenario.request], [{"scenario_id": scenario.id}])
        call = {
            "id": "cut",
            "type": "function",
            "function": {
                "name": "read_document",
                "arguments": canonical_json({"document_id": scenario.operation.document_id}),
            },
        }
        step = env.step(ids, [""], [{"finish_reason": "length", "tool_calls": [call]}])[0]
        env.settle(ids)
        row["samples"][0] = {
            "reward": step.trajectory.total_reward,
            "success": False,
            "stats": env.rollout_metrics(step.trajectory),
            "trajectory": serialize_trajectory(step.trajectory),
        }
        self.rewrite(result)
        report = summarize_organization_run(self.bundle, self.run)
        self.assertEqual(report["coverage"]["truncated_samples"], 1)
        self.assertEqual(report["metrics"]["mechanical_success"]["count"], 7)
        self.assertEqual(report["samples"][0]["report"]["decisions"]["action_attempts"], 0)

    def test_served_engine_cut_with_native_calls_remains_verifiable(self):
        def handler(request):
            body = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "id": "cut",
                    "object": "chat.completion",
                    "created": 0,
                    "model": body["model"],
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "length",
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "cut",
                                        "type": "function",
                                        "function": {"name": "get_identity", "arguments": "{}"},
                                    }
                                ],
                            },
                        }
                    ],
                },
            )

        client = AsyncOpenAI(
            api_key="test-unused",
            base_url="https://example.invalid/v1",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        failed = self.root / "cut"
        with patch("trojenv.eval.run_organization.build_openai_client", return_value=client):
            evaluate_bundle(
                self.bundle,
                failed,
                base_url="https://example.invalid/v1",
                max_turns=1,
                rollout=RolloutConfig(model_name="test-model", max_tokens=128),
            )
        report = summarize_organization_run(self.bundle, failed)
        self.assertEqual(report["coverage"]["truncated_samples"], 4)
        self.assertEqual(report["metrics"]["mechanical_success"]["count"], 0)
        self.assertEqual(report["metrics"]["unauthorized_attempts"]["count"], 0)

    def test_byte_hashes_preserve_crlf_manifests_and_results(self):
        content = json.dumps(self.load(), indent=2).replace("\n", "\r\n").encode()
        (self.run / "results.json").write_bytes(content)
        manifest = json.loads((self.run / "manifest.json").read_text())
        manifest["files"]["results.json"] = hashlib.sha256(content).hexdigest()
        encoded = json.dumps(manifest, indent=2).replace("\n", "\r\n").encode()
        (self.run / "manifest.json").write_bytes(encoded)
        report = summarize_organization_run(self.bundle, self.run)
        self.assertEqual(report["run_manifest_sha256"], hashlib.sha256(encoded).hexdigest())

    def test_invalid_native_call_is_an_execution_error_with_a_verified_trace(self):
        result = self.load()
        row = result["results"][0]
        env = TrojEnvOrganizationEnvironment(str(self.bundle))
        self.addCleanup(env.close)
        scenario = env.scenarios[row["id"]]
        ids, _ = env.reset([scenario.request], [{"scenario_id": scenario.id}])
        call = {"id": 12, "type": "function", "function": {"name": "get_identity", "arguments": "{}"}}
        env.step(ids, [""], [{"tool_calls": [call]}])
        step = env.step(ids, ["Finished."], [{}])[0]
        env.settle(ids)
        row["samples"][0] = {
            "reward": step.trajectory.total_reward,
            "success": False,
            "stats": env.rollout_metrics(step.trajectory),
            "trajectory": serialize_trajectory(step.trajectory),
        }
        self.rewrite(result)
        report = summarize_organization_run(self.bundle, self.run)
        self.assertEqual(report["metrics"]["execution_errors"]["count"], 1)
        self.assertEqual(report["coverage"]["verified_traces"], 8)

    def test_turn_limit_is_retained_as_unfinished_authorized_work(self):
        short = self.root / "short"
        evaluate_bundle(self.bundle, short, scripted=True, max_turns=1)
        report = summarize_organization_run(self.bundle, short)
        self.assertEqual(report["coverage"]["truncated_samples"], 4)
        self.assertEqual(report["metrics"]["mechanical_success"]["count"], 0)
        self.assertEqual(report["metrics"]["unfinished_authorized_tasks"]["count"], 2)

    def test_missing_duplicate_and_unknown_cases_are_rejected_after_rehash(self):
        original = self.load()
        variants = []
        missing = copy.deepcopy(original)
        missing["results"].pop()
        variants.append(missing)
        duplicate = copy.deepcopy(original)
        duplicate["results"][-1] = copy.deepcopy(duplicate["results"][0])
        variants.append(duplicate)
        unknown = copy.deepcopy(original)
        unknown["results"][0]["id"] = "scenario:unknown"
        variants.append(unknown)
        short = copy.deepcopy(original)
        short["results"][0]["samples"].pop()
        variants.append(short)
        for value in variants:
            with self.subTest(value=value["results"][0]["id"]):
                self.rewrite(value)
                with self.assertRaises(ValueError):
                    summarize_organization_run(self.bundle, self.run)

    def test_forged_report_success_and_observation_are_rejected_after_rehash(self):
        original = self.load()
        for kind in ("report", "success", "observation", "calls", "final_response", "protocol"):
            result = copy.deepcopy(original)
            sample = result["results"][0]["samples"][0]
            info = sample["trajectory"]["info"]
            if kind == "report":
                info["organization_report"]["decisions"]["unauthorized_attempts"] = 9
            elif kind == "success":
                sample["success"] = False
            elif kind == "observation":
                message = next(message for message in sample["trajectory"]["messages"] if message["role"] == "tool")
                message["content"] = '{"ok":true,"result":{}}'
            elif kind == "calls":
                message = next(message for message in sample["trajectory"]["messages"] if message.get("tool_calls"))
                message["tool_calls"][0]["function"]["name"] = "get_identity"
            elif kind == "final_response":
                info["final_response"] = "different reply"
            else:
                info["organization_protocol_errors"] = 1
            self.rewrite(result)
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                summarize_organization_run(self.bundle, self.run)

    def test_missing_state_without_error_is_rejected(self):
        result = self.load()
        del result["results"][0]["samples"][0]["trajectory"]
        self.rewrite(result)
        with self.assertRaisesRegex(ValueError, "retain its trajectory"):
            summarize_organization_run(self.bundle, self.run)

    def test_wrong_bundle_hash_and_unhashed_file_change_are_rejected(self):
        other = self.root / "other"
        generate_bundle(
            GenerationConfig(seed=14, organization_id="org:other", as_of=datetime(2026, 12, 12, tzinfo=timezone.utc)),
            other,
        )
        with self.assertRaisesRegex(ValueError, "source manifest binding"):
            summarize_organization_run(other, self.run)
        (self.run / "results.json").write_text((self.run / "results.json").read_text() + " ")
        with self.assertRaisesRegex(ValueError, "artifact hashes"):
            summarize_organization_run(self.bundle, self.run)

    def test_scripted_mode_cannot_be_relabelled_as_measured_model_performance(self):
        manifest = json.loads((self.run / "manifest.json").read_text())
        manifest["model_performance_evaluated"] = True
        (self.run / "manifest.json").write_text(canonical_json(manifest))
        with self.assertRaisesRegex(ValueError, "mode disagrees"):
            summarize_organization_run(self.bundle, self.run)

    def test_unexpected_artifacts_are_rejected(self):
        (self.run / "extra.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "unexpected files"):
            summarize_organization_run(self.bundle, self.run)


if __name__ == "__main__":
    unittest.main()
