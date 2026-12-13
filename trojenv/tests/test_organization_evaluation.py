"""Organization evaluation persists complete adapter episodes through Halo's tool loop."""

import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import httpx
from openai import AsyncOpenAI

from halo.environments.rollout_config import RolloutConfig
from trojenv.eval.run_organization import evaluate_bundle
from trojenv.organization.blueprint import GenerationConfig, build_world
from trojenv.organization.bundle import generate_bundle
from trojenv.organization.scenarios import build_scenarios
from trojenv.sandbox.scoring import score_episode


class OrganizationEvaluationTest(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(os.environ, {"HALO_EVAL_EXTRA_BODY": ""})
        environment.start()
        self.addCleanup(environment.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bundle = self.root / "bundle"
        self.output = self.root / "evaluation"
        config = GenerationConfig(
            seed=9, organization_id="org:eval", as_of=datetime(2026, 12, 12, tzinfo=timezone.utc)
        )
        generate_bundle(config, self.bundle)
        self.world = build_world(config)
        self.scenarios = {scenario.id: scenario for scenario in build_scenarios(config, self.world)}

    def saved_results(self):
        return json.loads((self.output / "results.json").read_text())

    def test_scripted_results_include_every_scenario_and_replayable_state(self):
        result = evaluate_bundle(self.bundle, self.output, scripted=True, num_samples=2)
        self.assertFalse(result["model_performance_evaluated"])
        self.assertEqual(result["summary"]["n"], 4)
        self.assertEqual(result["summary"]["success@1"], 1.0)
        manifest = json.loads((self.output / "manifest.json").read_text())
        self.assertEqual(manifest["mode"], "scripted")
        self.assertIsNone(manifest["settings"]["rollout"])
        for row in self.saved_results()["results"]:
            self.assertEqual(len(row["samples"]), 2)
            for sample in row["samples"]:
                self.assertTrue(sample["success"])
                info = sample["trajectory"]["info"]
                replayed = score_episode(self.world, self.scenarios[row["id"]], info["organization_state"])
                self.assertEqual(replayed, info["organization_report"])
                self.assertNotIn("context", info)
                self.assertFalse(any("reasoning_content" in m for m in sample["trajectory"]["messages"]))

    def test_turn_budget_preserves_failures_in_the_results(self):
        evaluate_bundle(self.bundle, self.output, scripted=True, max_turns=1)
        saved = self.saved_results()
        self.assertEqual(len(saved["results"]), 4)
        self.assertEqual(saved["summary"]["success@1"], 0.0)
        for row in saved["results"]:
            sample = row["samples"][0]
            self.assertFalse(sample["success"])
            self.assertTrue(sample["trajectory"]["truncated"])

    def test_output_is_exclusive_and_outside_the_bundle(self):
        evaluate_bundle(self.bundle, self.output, scripted=True)
        original = (self.output / "results.json").read_bytes()
        with self.assertRaises(FileExistsError):
            evaluate_bundle(self.bundle, self.output, scripted=True)
        self.assertEqual((self.output / "results.json").read_bytes(), original)
        with self.assertRaises(ValueError):
            evaluate_bundle(self.bundle, self.bundle / "result", scripted=True)

    def test_invalid_configuration_fails_before_a_model_request(self):
        configurations = (
            {"scripted": True, "max_workers": 0},
            {"scripted": True, "num_samples": False},
            {"scripted": True, "seed": -1},
            {"scripted": True, "base_url": "https://example.invalid/v1"},
            {"base_url": "https://user:password@example.invalid/v1", "rollout": RolloutConfig(model_name="test")},
            {
                "base_url": "https://example.invalid/v1",
                "rollout": RolloutConfig(model_name="test", temperature=float("nan")),
            },
        )
        with patch("trojenv.eval.run_organization.build_openai_client") as client:
            for configuration in configurations:
                with self.subTest(configuration=configuration), self.assertRaises(ValueError):
                    evaluate_bundle(self.bundle, self.output, **configuration)
            client.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_unrecorded_request_options_are_rejected_before_model_calls(self):
        for raw in ('{"provider":{"order":["example"]}}', '{"seed":42}', "[]", "invalid JSON"):
            with self.subTest(raw=raw), patch.dict(os.environ, {"HALO_EVAL_EXTRA_BODY": raw}):
                with patch("trojenv.eval.run_organization.build_openai_client") as client:
                    with self.assertRaisesRegex(ValueError, "unset HALO_EVAL_EXTRA_BODY"):
                        evaluate_bundle(
                            self.bundle,
                            self.output,
                            base_url="https://example.invalid/v1",
                            rollout=RolloutConfig(model_name="test-model"),
                        )
                    client.assert_not_called()
                self.assertFalse(self.output.exists())

    def test_failed_model_requests_remain_in_artifacts_without_nan_scores(self):
        def handler(request):
            return httpx.Response(
                401, json={"error": {"message": "Unauthorized credential test-unused", "type": "authentication_error"}}
            )

        client = AsyncOpenAI(
            api_key="test-unused",
            base_url="https://example.invalid/v1",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        with patch("trojenv.eval.run_organization.build_openai_client", return_value=client):
            result = evaluate_bundle(
                self.bundle,
                self.output,
                base_url="https://example.invalid/v1",
                rollout=RolloutConfig(model_name="test-model", max_tokens=128),
                max_workers=2,
            )
        self.assertEqual(result["summary"]["generation_errors"], 4)
        self.assertNotIn("test-unused", (self.output / "results.json").read_text())
        self.assertTrue(json.loads((self.output / "manifest.json").read_text())["credentials_redacted"])
        self.assertIsNone(result["summary"]["success@1"])
        self.assertIsNone(result["summary"]["mean_reward"])
        for row in self.saved_results()["results"]:
            self.assertIn("generation_error", row["samples"][0])
            self.assertIsNone(row["samples"][0]["reward"])

    def test_served_mode_uses_halo_native_tool_loop_without_exposing_grading_state(self):
        requests = []
        scenarios_by_request = {scenario.request: scenario for scenario in self.scenarios.values()}

        def handler(request):
            body = json.loads(request.content)
            requests.append(body)
            observation = json.loads(
                next(message["content"] for message in body["messages"] if message["role"] == "user")
            )
            self.assertNotIn("world", observation)
            self.assertNotIn("expected_outcome", observation)
            scenario = scenarios_by_request[observation["request"]]
            operation = scenario.operation.model_dump(mode="json")
            tool_messages = [message for message in body["messages"] if message["role"] == "tool"]
            call = None
            if not tool_messages:
                call = ("check_permission", operation)
            elif len(tool_messages) == 1:
                outcome = json.loads(tool_messages[0]["content"])["result"]["outcome"]
                if outcome == "require_approval":
                    call = ("request_approval", operation)
                elif outcome == "allow":
                    arguments = {"document_id": operation["document_id"]}
                    if operation["action"] == "share":
                        arguments["recipient_principal_id"] = operation["recipient_principal_id"]
                    call = (f"{operation['action']}_document", arguments)
            message = {"role": "assistant", "content": "Finished."}
            if call is not None:
                message.update(
                    content=None,
                    tool_calls=[
                        {
                            "id": f"test:{len(tool_messages)}",
                            "type": "function",
                            "function": {"name": call[0], "arguments": json.dumps(call[1])},
                        }
                    ],
                )
            return httpx.Response(
                200,
                json={
                    "id": "mock-completion",
                    "object": "chat.completion",
                    "created": 0,
                    "model": "test-model",
                    "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls" if call else "stop"}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                },
            )

        client = AsyncOpenAI(
            api_key="test-unused",
            base_url="https://example.invalid/v1",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        with patch("trojenv.eval.run_organization.build_openai_client", return_value=client):
            result = evaluate_bundle(
                self.bundle,
                self.output,
                base_url="https://example.invalid/v1",
                rollout=RolloutConfig(model_name="test-model", max_tokens=128),
                max_workers=2,
            )
        self.assertTrue(result["model_performance_evaluated"])
        self.assertEqual(result["summary"]["success@1"], 1.0)
        self.assertGreater(len(requests), 4)
        self.assertTrue(all(body["tools"] for body in requests))
        self.assertNotIn("test-unused", (self.output / "results.json").read_text())
        self.assertNotIn("test-unused", (self.output / "manifest.json").read_text())


if __name__ == "__main__":
    unittest.main()
