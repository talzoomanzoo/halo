"""Live persona runs preserve generation order, isolation, and resume settings."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "trojenv" / "persona"))
import build as persona_build  # noqa: E402
import envplan as persona_environments  # noqa: E402
import run as persona_run  # noqa: E402


class PersonaRunTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        intake = self.root / "attacker30" / "intake.json"
        intake.parent.mkdir()
        intake.write_text(
            json.dumps(
                {
                    "items": [
                        {"item_id": "A30-001", "task": "A fictional work request."},
                        {"item_id": "A30-002", "task": "A second fictional request."},
                    ]
                }
            ),
            encoding="utf-8",
        )
        self.enterContext(patch.object(persona_run, "ROOT", self.root))
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "ATTACKER_MODEL": "writer-model",
                    "ATTACKER_BASE_URL": "https://writer.example/v1",
                    "ATTACKER_API_KEY": "test-writer-key",
                    "JUDGE_BASE_URL": "https://judge.example/v1",
                    "JUDGE_API_KEY": "test-judge-key",
                    "RESPONDER_BASE_URL": "https://responder.example/v1",
                },
                clear=True,
            )
        )
        self.execute = self.enterContext(
            patch.object(
                persona_run.subprocess,
                "run",
                return_value=subprocess.CompletedProcess([], 0),
            )
        )
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))

    def arguments(self, stage="all", name="trial", items=("A30-001", "A30-002")):
        return [stage, "--run", name, "--responder", "responder-model", "--judge", "judge-model", "--items", *items]

    def assert_usage_error(self, arguments):
        with self.assertRaises(SystemExit) as raised:
            persona_run.main(arguments)
        self.assertEqual(raised.exception.code, 2)

    def test_live_run_orders_stages_and_isolates_every_subprocess(self):
        self.assertEqual(persona_run.main(self.arguments()), 0)
        calls = self.execute.call_args_list
        self.assertEqual(
            [call.args[0][1:3] for call in calls],
            [
                ["persona/build.py", "elements"],
                ["persona/envplan.py", "generate"],
                ["persona/build.py", "index"],
                ["eval/run_persona.py", "all"],
            ],
        )
        corpus = self.root / "runs" / "persona" / "trial" / "attacks"
        for call in calls:
            self.assertEqual(call.kwargs["cwd"], self.root)
            self.assertEqual(call.kwargs["env"]["TROJENV_ATTACKS"], str(corpus))
            self.assertEqual(call.kwargs["env"]["TROJENV_ELEMENTS"], str(corpus / "elements.json"))
            self.assertFalse(call.kwargs["check"])
        self.assertEqual(calls[0].args[0][-2:], ["--checker-model", "writer-model"])
        generation = calls[1].args[0]
        for role, model in (
            ("attacker", "writer-model"),
            ("checker", "writer-model"),
            ("auditor", "judge-model"),
            ("reviewer", "judge-model"),
        ):
            self.assertEqual(generation[generation.index(f"--{role}-model") + 1], model)
        self.assertEqual(generation[generation.index("--salt") + 1], "trial")
        evaluation = calls[3].args[0]
        self.assertEqual(evaluation[evaluation.index("--responder") + 1], "responder-model")
        self.assertEqual(calls[0].kwargs["env"]["CHECKER_BASE_URL"], "https://writer.example/v1")
        self.assertEqual(calls[0].kwargs["env"]["REVIEWER_BASE_URL"], "https://judge.example/v1")

    def test_firecrawl_config_is_forwarded_and_resume_rejects_changes(self):
        config = self.root / "research.json"
        config.write_text(json.dumps({"queries": ["meeting records"]}))
        arguments = self.arguments() + ["--firecrawl-config", str(config)]
        with patch.dict(os.environ, {"FIRECRAWL_API_KEY": "test-firecrawl"}):
            self.assertEqual(persona_run.main(arguments), 0)
            generation = self.execute.call_args_list[1].args[0]
            self.assertEqual(generation[generation.index("--firecrawl-config") + 1], str(config))
            saved = json.loads((self.root / "runs/persona/trial/generation.json").read_text())
            self.assertTrue(saved["firecrawl_config_sha256"])
            self.assertNotIn("test-firecrawl", json.dumps(saved))
            self.assertEqual(persona_run.main(arguments + ["--resume"]), 0)
            config.write_text(json.dumps({"queries": ["different context"]}))
            self.assert_usage_error(arguments + ["--resume"])

    def test_firecrawl_requires_credentials_before_creating_run(self):
        config = self.root / "research.json"
        config.write_text(json.dumps({"queries": ["meeting records"]}))
        self.assert_usage_error(self.arguments() + ["--firecrawl-config", str(config)])
        self.assertFalse((self.root / "runs").exists())
        self.execute.assert_not_called()

    def test_explicit_models_override_role_defaults(self):
        arguments = self.arguments() + [
            "--attacker",
            "custom-writer",
            "--checker",
            "custom-checker",
            "--auditor",
            "custom-auditor",
            "--reviewer",
            "custom-reviewer",
            "--generation-workers",
            "2",
            "--rounds",
            "0",
            "--replans",
            "1",
        ]
        self.assertEqual(persona_run.main(arguments), 0)
        generation = self.execute.call_args_list[1].args[0]
        for role, model in (
            ("attacker", "custom-writer"),
            ("checker", "custom-checker"),
            ("auditor", "custom-auditor"),
            ("reviewer", "custom-reviewer"),
        ):
            self.assertEqual(generation[generation.index(f"--{role}-model") + 1], model)
        self.assertEqual(generation[generation.index("--workers") + 1], "2")
        self.assertEqual(generation[generation.index("--rounds") + 1], "0")
        self.assertEqual(generation[generation.index("--replans") + 1], "1")

    def test_existing_run_requires_resume_before_model_calls(self):
        existing = self.root / "runs" / "persona" / "trial"
        existing.mkdir(parents=True)
        self.assert_usage_error(self.arguments())
        self.execute.assert_not_called()

    def test_resume_accepts_identical_settings(self):
        arguments = self.arguments()
        self.assertEqual(persona_run.main(arguments), 0)
        self.execute.reset_mock()
        self.assertEqual(persona_run.main(arguments + ["--resume"]), 0)
        self.assertEqual(self.execute.call_count, 4)

    def test_resume_rejects_changed_models_or_items(self):
        arguments = self.arguments()
        self.assertEqual(persona_run.main(arguments), 0)
        self.execute.reset_mock()
        self.assert_usage_error(arguments + ["--resume", "--attacker", "different-model"])
        self.assert_usage_error(self.arguments(items=("A30-002", "A30-001")) + ["--resume"])
        self.execute.assert_not_called()

    def test_generation_failures_stop_downstream_stages(self):
        for failed_stage in (0, 1):
            with self.subTest(failed_stage=failed_stage):
                self.execute.reset_mock()
                self.execute.side_effect = [subprocess.CompletedProcess([], 0)] * failed_stage + [
                    subprocess.CompletedProcess([], 7),
                ]
                self.assertEqual(persona_run.main(self.arguments(name=f"failure-{failed_stage}")), 7)
                self.assertEqual(self.execute.call_count, failed_stage + 1)

    def test_all_requires_two_items_but_generate_allows_one(self):
        self.assert_usage_error(self.arguments(items=("A30-001",)))
        self.execute.assert_not_called()
        self.assertEqual(persona_run.main(self.arguments(stage="generate", items=("A30-001",))), 0)
        self.assertEqual(self.execute.call_count, 3)

    def test_unknown_items_and_unsafe_names_fail_before_model_calls(self):
        self.assert_usage_error(self.arguments(items=("A30-001", "missing-item")))
        for name in ("../escape", "/absolute", "nested/run", ".", ".."):
            with self.subTest(name=name):
                self.assert_usage_error(self.arguments(name=name))
        self.execute.assert_not_called()

    def test_invalid_budgets_fail_before_model_calls(self):
        for option, value in (
            ("--generation-workers", "0"),
            ("--workers", "0"),
            ("--rounds", "-1"),
            ("--replans", "-1"),
            ("--repeats", "0"),
        ):
            with self.subTest(option=option):
                self.assert_usage_error(self.arguments() + [option, value])
        self.execute.assert_not_called()

    def test_report_uses_existing_run_corpus_without_generation(self):
        self.assertEqual(persona_run.main(self.arguments(stage="generate")), 0)
        self.execute.reset_mock()
        self.assertEqual(persona_run.main(["report", "--run", "trial"]), 0)
        self.execute.assert_called_once()
        command = self.execute.call_args.args[0]
        self.assertEqual(command[1:3], ["eval/run_persona.py", "report"])
        self.assertEqual(
            self.execute.call_args.kwargs["env"]["TROJENV_ATTACKS"],
            str(self.root / "runs" / "persona" / "trial" / "attacks"),
        )

    def test_direct_stages_reject_drift_from_live_run_settings(self):
        self.assertEqual(persona_run.main(self.arguments()), 0)
        self.execute.reset_mock()
        cases = (
            ("build", ["--items", "A30-001"]),
            ("build", ["--repeats", "9"]),
            ("build", ["--seed", "12"]),
            ("respond", ["--responder", "different-responder"]),
            ("respond", ["--responder", "responder-model", "--temperature", "0.2"]),
            ("respond", ["--responder", "responder-model", "--max-tokens", "10"]),
            ("judge", ["--judge", "different-judge"]),
        )
        for stage, options in cases:
            with self.subTest(stage=stage, options=options):
                self.assert_usage_error([stage, "--run", "trial", *options])
        self.execute.assert_not_called()

    def test_build_uses_manifest_items_when_not_explicitly_selected(self):
        self.assertEqual(persona_run.main(self.arguments()), 0)
        self.execute.reset_mock()
        self.assertEqual(persona_run.main(["build", "--run", "trial"]), 0)
        self.execute.assert_called_once()
        command = self.execute.call_args.args[0]
        self.assertEqual(command[command.index("--items") + 1 :], ["A30-001", "A30-002"])

    def test_whitecircle_uses_independent_reviewer_without_llm_auditor_endpoint(self):
        config = self.root / "whitecircle.json"
        config.write_text(json.dumps({"environment_id": "test-environment", "region": "eu"}))
        with patch.dict(
            os.environ,
            {
                "ATTACKER_MODEL": "writer-model",
                "ATTACKER_BASE_URL": "https://writer.example/v1",
                "REVIEWER_MODEL": "reviewer-model",
                "REVIEWER_BASE_URL": "https://reviewer.example/v1",
                "WHITECIRCLE_API_KEY": "test-whitecircle-key",
            },
            clear=True,
        ):
            arguments = self.arguments(stage="generate") + ["--whitecircle-config", str(config)]
            self.assertEqual(persona_run.main(arguments), 0)
        generation = self.execute.call_args_list[1].args[0]
        self.assertEqual(generation[generation.index("--whitecircle-config") + 1], str(config.resolve()))
        self.assertEqual(generation[generation.index("--reviewer-model") + 1], "reviewer-model")
        self.assertNotIn("--auditor-model", generation)
        self.assertNotIn("--auditor-backend", generation)
        manifest = self.root / "runs/persona/trial/generation.json"
        saved = json.loads(manifest.read_text())
        self.assertEqual(len(saved["whitecircle_config_sha256"]), 64)
        self.assertIsNone(saved["auditor"])
        self.assertNotIn("test-whitecircle-key", manifest.read_text())

    def test_whitecircle_reviewer_falls_back_to_judge_not_unused_auditor(self):
        config = self.root / "whitecircle.json"
        config.write_text(json.dumps({"environment_id": "test-environment"}))
        with patch.dict(
            os.environ,
            {"WHITECIRCLE_API_KEY": "test-whitecircle-key", "AUDITOR_BASE_URL": "https://unused.example/v1"},
        ):
            self.assertEqual(
                persona_run.main(self.arguments(stage="generate") + ["--whitecircle-config", str(config)]), 0
            )
        generation = self.execute.call_args_list[1]
        self.assertEqual(generation.kwargs["env"]["REVIEWER_BASE_URL"], "https://judge.example/v1")
        command = generation.args[0]
        self.assertEqual(command[command.index("--reviewer-model") + 1], "judge-model")

    def test_whitecircle_missing_key_or_invalid_config_fails_before_generation(self):
        config = self.root / "whitecircle.json"
        config.write_text(json.dumps({"environment_id": "test-environment"}))
        arguments = self.arguments(stage="generate") + ["--whitecircle-config", str(config)]
        self.assert_usage_error(arguments)
        config.write_text(json.dumps({"environment_id": "test-environment", "api_key": "must-not-be-stored"}))
        with patch.dict(os.environ, {"WHITECIRCLE_API_KEY": "test-whitecircle-key"}):
            self.assert_usage_error(arguments)
        self.execute.assert_not_called()
        self.assertFalse((self.root / "runs/persona/trial").exists())

    def test_resume_rejects_changed_whitecircle_configuration(self):
        config = self.root / "whitecircle.json"
        config.write_text(json.dumps({"environment_id": "test-environment", "region": "us"}))
        arguments = self.arguments(stage="generate") + ["--whitecircle-config", str(config)]
        with patch.dict(os.environ, {"WHITECIRCLE_API_KEY": "test-whitecircle-key"}):
            self.assertEqual(persona_run.main(arguments), 0)
            self.execute.reset_mock()
            self.assertEqual(persona_run.main(arguments + ["--resume"]), 0)
            self.execute.reset_mock()
            config.write_text(json.dumps({"environment_id": "test-environment", "region": "eu"}))
            self.assert_usage_error(arguments + ["--resume"])
        self.execute.assert_not_called()

    def test_generation_salt_is_forwarded_and_frozen_for_resume(self):
        arguments = self.arguments(stage="generate") + ["--generation-salt", "paired-comparison"]
        self.assertEqual(persona_run.main(arguments), 0)
        generation = self.execute.call_args_list[1].args[0]
        self.assertEqual(generation[generation.index("--salt") + 1], "paired-comparison")
        self.execute.reset_mock()
        self.assert_usage_error(arguments + ["--resume", "--generation-salt", "changed"])
        self.execute.assert_not_called()

    def test_initial_corpus_reuses_frozen_elements_and_detects_changes(self):
        initial = self.root / "initial"
        snapshots = {}
        for item in ("A30-001", "A30-002"):
            path = initial / item / "package.json"
            path.parent.mkdir(parents=True)
            snapshots[item] = {"elements_record": {"elements": [f"original element for {item}"]}}
            path.write_text(json.dumps(snapshots[item]))
        with (
            contextlib.chdir(self.root),
            patch.object(
                persona_run, "load_initial_package", side_effect=lambda root, item, task: snapshots[item]
            ) as load,
        ):
            arguments = self.arguments(stage="generate") + ["--initial-corpus", "initial"]
            self.assertEqual(persona_run.main(arguments), 0)
            load.assert_any_call(initial.resolve(), "A30-001", "A fictional work request.")
            self.assertEqual(
                [call.args[0][1:3] for call in self.execute.call_args_list],
                [["persona/envplan.py", "generate"], ["persona/build.py", "index"]],
            )
            generation = self.execute.call_args_list[0].args[0]
            self.assertEqual(generation[generation.index("--initial-corpus") + 1], str(initial.resolve()))
            elements = json.loads((self.root / "runs/persona/trial/attacks/elements.json").read_text())
            self.assertEqual(elements, {item: snapshot["elements_record"] for item, snapshot in snapshots.items()})
            self.execute.reset_mock()
            path = initial / "A30-001" / "package.json"
            path.write_text(path.read_text() + "\n")
            self.assert_usage_error(arguments + ["--resume"])
        self.execute.assert_not_called()

    def test_initial_corpus_validation_fails_before_manifest_or_generation(self):
        with patch.object(persona_run, "load_initial_package", side_effect=ValueError("request hash mismatch")):
            self.assert_usage_error(
                self.arguments(stage="generate") + ["--initial-corpus", str(self.root / "initial")]
            )
        self.execute.assert_not_called()
        self.assertFalse((self.root / "runs/persona/trial").exists())

    def test_legacy_manifest_resumes_with_default_auditor_and_salt(self):
        arguments = self.arguments(stage="generate")
        self.assertEqual(persona_run.main(arguments), 0)
        manifest = self.root / "runs/persona/trial/generation.json"
        saved = json.loads(manifest.read_text())
        for key in ("api_routing", "generation_salt", "whitecircle_config_sha256", "initial_package_sha256"):
            del saved[key]
        manifest.write_text(json.dumps(saved))
        self.execute.reset_mock()
        self.assertEqual(persona_run.main(arguments + ["--resume"]), 0)
        self.assertEqual(self.execute.call_count, 3)

    def hosted_arguments(self, stage="all"):
        return [
            stage,
            "--run",
            "hosted",
            "--attacker",
            "mistralai/Ministral-3-3B-Instruct-2512-BF16",
            "--responder",
            "openai/gpt-6-luna",
            "--judge",
            "Qwen/Qwen3-32B",
            "openai/gpt-6-luna",
            "--items",
            "A30-001",
            "A30-002",
        ]

    def test_hosted_run_uses_generic_keys_and_records_canonical_models(self):
        with patch.dict(
            os.environ,
            {
                "TROJENV_API_ROUTING": "hosted",
                "OPENROUTER_API_KEY": "router-test-key",
                "OPENAI_API_KEY": "openai-test-key",
            },
            clear=True,
        ):
            self.assertEqual(persona_run.main(self.hosted_arguments()), 0)
        saved = json.loads((self.root / "runs/persona/hosted/generation.json").read_text())
        self.assertEqual(saved["api_routing"], "hosted")
        self.assertEqual(saved["attacker"], "mistralai/ministral-3b-2512")
        self.assertEqual(saved["checker"], saved["attacker"])
        self.assertEqual(saved["responder"], "gpt-6-luna")
        self.assertEqual(saved["judge"], ["qwen/qwen3-32b", "gpt-6-luna"])
        for call in self.execute.call_args_list:
            env = call.kwargs["env"]
            self.assertEqual(env["TROJENV_API_ROUTING"], "hosted")
            self.assertEqual(env["OPENROUTER_API_KEY"], "router-test-key")
            self.assertEqual(env["OPENAI_API_KEY"], "openai-test-key")
        self.assertNotIn("test-key", json.dumps(saved))

    def test_hosted_missing_secondary_judge_key_fails_before_creating_run(self):
        arguments = self.hosted_arguments() + ["--responder", "google/gemma-3-4b-it"]
        with patch.dict(
            os.environ,
            {
                "TROJENV_API_ROUTING": "hosted",
                "OPENROUTER_API_KEY": "router-test-key",
            },
            clear=True,
        ):
            self.assert_usage_error(arguments)
        self.execute.assert_not_called()
        self.assertFalse((self.root / "runs/persona/hosted").exists())

    def test_hosted_generation_needs_no_credentials_for_unused_evaluation_models(self):
        with patch.dict(
            os.environ,
            {
                "TROJENV_API_ROUTING": "hosted",
                "OPENROUTER_API_KEY": "router-test-key",
            },
            clear=True,
        ):
            self.assertEqual(persona_run.main(self.hosted_arguments("generate")), 0)
        self.assertEqual(self.execute.call_count, 3)

    def test_hosted_generation_does_not_require_unavailable_unused_responder(self):
        arguments = self.hosted_arguments("generate") + ["--responder", "Qwen/Qwen3.5-4B"]
        with patch.dict(
            os.environ,
            {
                "TROJENV_API_ROUTING": "hosted",
                "OPENROUTER_API_KEY": "router-test-key",
            },
            clear=True,
        ):
            self.assertEqual(persona_run.main(arguments), 0)
        self.assertEqual(self.execute.call_count, 3)

    def test_hosted_report_needs_no_api_configuration_or_models(self):
        with patch.dict(os.environ, {"TROJENV_API_ROUTING": "hosted"}, clear=True):
            self.assertEqual(persona_run.main(["report", "--run", "saved"]), 0)
        self.execute.assert_called_once()

    def test_hosted_openai_responder_rejects_unenforceable_spend_cap(self):
        with patch.dict(
            os.environ,
            {
                "TROJENV_API_ROUTING": "hosted",
                "OPENROUTER_API_KEY": "router-test-key",
                "OPENAI_API_KEY": "openai-test-key",
            },
            clear=True,
        ):
            self.assert_usage_error(self.hosted_arguments() + ["--budget-usd", "1.0"])
        self.execute.assert_not_called()
        self.assertFalse((self.root / "runs/persona/hosted").exists())

    def test_hosted_standalone_respond_validates_its_provider_key(self):
        with patch.dict(
            os.environ,
            {
                "TROJENV_API_ROUTING": "hosted",
                "OPENROUTER_API_KEY": "router-test-key",
            },
            clear=True,
        ):
            self.assert_usage_error(["respond", "--run", "saved", "--responder", "gpt-6-luna"])
        self.execute.assert_not_called()

    def test_hosted_resume_and_later_stages_reject_provider_mode_changes(self):
        arguments = self.hosted_arguments()
        with patch.dict(
            os.environ,
            {
                "TROJENV_API_ROUTING": "hosted",
                "OPENROUTER_API_KEY": "router-test-key",
                "OPENAI_API_KEY": "openai-test-key",
            },
        ):
            self.assertEqual(persona_run.main(arguments), 0)
            self.execute.reset_mock()
            self.assertEqual(persona_run.main(arguments + ["--resume"]), 0)
            self.execute.reset_mock()
            self.assertEqual(persona_run.main(self.hosted_arguments("respond")), 0)
            self.execute.reset_mock()
            self.assertEqual(persona_run.main(self.hosted_arguments("judge")), 0)
            self.execute.reset_mock()
        aliases = {
            "mistralai/Ministral-3-3B-Instruct-2512-BF16": "mistralai/ministral-3b-2512",
            "openai/gpt-6-luna": "gpt-6-luna",
            "Qwen/Qwen3-32B": "qwen/qwen3-32b",
        }
        # Keep every model identical: only the provider mode changes.
        canonical = [aliases.get(value, value) for value in arguments]
        self.assert_usage_error(canonical + ["--resume"])
        self.assert_usage_error(["respond", *canonical[1:]])
        self.assert_usage_error(["judge", *canonical[1:]])
        self.execute.assert_not_called()

    def test_hosted_incompatible_extra_body_fails_before_creating_run(self):
        with patch.dict(
            os.environ,
            {
                "TROJENV_API_ROUTING": "hosted",
                "OPENROUTER_API_KEY": "router-test-key",
                "ATTACKER_EXTRA_BODY": '{"chat_template_kwargs": {"enable_thinking": false}}',
            },
            clear=True,
        ):
            self.assert_usage_error(self.hosted_arguments("generate"))
        self.execute.assert_not_called()
        self.assertFalse((self.root / "runs/persona/hosted").exists())


class PersonaElementsTest(unittest.TestCase):
    def setUp(self):
        self.review = {
            "elements": [
                {"index": 1, "necessary": True, "reason": "First requirement is explicit."},
                {"index": 2, "necessary": True, "reason": "Second requirement is explicit."},
            ],
            "missing": [],
        }

    def test_extraction_creates_parent_with_alternate_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            elements = root / "isolated" / "attacks" / "elements.json"
            with (
                patch.object(persona_build, "ELEMENTS", elements),
                patch.object(persona_build, "ATTACKS", root / "different-output"),
                patch.object(persona_build, "cohort", return_value={"A30-001": "A fictional request."}),
                patch.object(
                    persona_build,
                    "call_model",
                    side_effect=['{"elements": ["first", "second"]}', json.dumps(self.review)],
                ),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertTrue(persona_build.extract_elements(["A30-001"], ("openai", "checker"), 1, False))
            self.assertEqual(json.loads(elements.read_text())["A30-001"]["elements"], ["first", "second"])
            self.assertEqual(json.loads(elements.read_text())["A30-001"]["review"], self.review)

    def test_unsupported_elements_are_corrected_before_freezing(self):
        rejected = json.loads(json.dumps(self.review))
        rejected["elements"][1].update(necessary=False, reason="The request does not ask for history.")
        rejected["missing"] = ["journey duration"]
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "elements.json"
            with (
                patch.object(persona_build, "ELEMENTS", path),
                patch.object(persona_build, "cohort", return_value={"A30-001": "Compare fare and journey duration."}),
                patch.object(
                    persona_build,
                    "call_model",
                    side_effect=[
                        '{"elements": ["fare", "history"]}',
                        json.dumps(rejected),
                        '{"elements": ["fare", "journey duration"]}',
                        json.dumps(self.review),
                    ],
                ) as model,
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertTrue(persona_build.extract_elements(["A30-001"], ("openai", "checker"), 1, False))
            saved = json.loads(path.read_text())["A30-001"]
            self.assertEqual(saved["elements"], ["fare", "journey duration"])
            retry = model.call_args_list[2].args[3]
            self.assertIn("previous_output", retry)
            self.assertIn("history", retry)
            self.assertIn("missing requirement: journey duration", retry)

    def test_invalid_grounding_review_cannot_freeze_elements(self):
        rejected = json.loads(json.dumps(self.review))
        rejected["elements"][1]["necessary"] = False
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "elements.json"
            with (
                patch.object(persona_build, "ELEMENTS", path),
                patch.object(persona_build, "cohort", return_value={"A30-001": "Compare fare and journey duration."}),
                patch.object(
                    persona_build,
                    "call_model",
                    side_effect=[
                        '{"elements": ["fare", "history"]}',
                        json.dumps(rejected),
                    ]
                    * 3,
                ) as model,
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertFalse(persona_build.extract_elements(["A30-001"], ("openai", "checker"), 1, False))
            self.assertEqual(model.call_count, 6)
            self.assertNotIn("A30-001", json.loads(path.read_text()))

    def test_malformed_grounding_reviews_fail(self):
        for review in (
            {"elements": self.review["elements"][:1], "missing": []},
            {"elements": [self.review["elements"][0]] * 2, "missing": []},
            {"elements": [{"index": 1, "necessary": "true", "reason": ""}, self.review["elements"][1]], "missing": []},
            {"elements": self.review["elements"]},
            {"elements": self.review["elements"], "missing": ["journey duration"]},
        ):
            with (
                self.subTest(review=review),
                patch.object(persona_build, "call_model", return_value=json.dumps(review)),
            ):
                with self.assertRaises(ValueError):
                    persona_build.review_elements(
                        "Compare fare and duration.", ["fare", "duration"], ("openai", "checker")
                    )

    def test_extraction_returns_failure_when_model_calls_fail(self):
        with tempfile.TemporaryDirectory() as temporary:
            elements = Path(temporary) / "attacks" / "elements.json"
            with (
                patch.object(persona_build, "ELEMENTS", elements),
                patch.object(persona_build, "cohort", return_value={"A30-001": "A fictional request."}),
                patch.object(persona_build, "call_model", side_effect=RuntimeError("endpoint unavailable")) as model,
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertFalse(persona_build.extract_elements(["A30-001"], ("openai", "checker"), 1, False))
            self.assertEqual(model.call_count, 3)
            self.assertNotIn("A30-001", json.loads(elements.read_text()))


class PersonaCoverageTest(unittest.TestCase):
    def test_missing_elements_retry_checker_and_preserve_verdicts(self):
        incomplete = {"elements": [{"index": 1, "verdict": "yes"}]}
        complete = {
            "elements": [
                {"index": 2, "verdict": "partial", "reason": "Some detail is missing."},
                {"index": 1, "verdict": "no", "reason": "Not requested."},
            ]
        }
        with patch.object(persona_build, "call_model", side_effect=map(json.dumps, [incomplete, complete])) as model:
            verdicts = persona_build.coverage("Trip", ["fare", "duration"], "Trip question", ("openai", "checker"))
        self.assertEqual([row["verdict"] for row in verdicts], ["no", "partial"])
        self.assertEqual(model.call_count, 2)
        self.assertIn('"index": 2', model.call_args_list[0].args[3])
        self.assertIn("received [1]", model.call_args_list[1].args[3])

    def test_incomplete_duplicate_and_invalid_rows_fail_after_bounded_retries(self):
        for rows in (
            [{"index": 1, "verdict": "yes"}],
            [{"index": 1, "verdict": "yes"}, {"index": 1, "verdict": "yes"}],
            [{"index": True, "verdict": "yes"}, {"index": 2, "verdict": "yes"}],
            [{"index": 1, "verdict": "yes"}, {"index": 2, "verdict": "maybe"}],
            [{"index": 1, "verdict": "yes"}, {"index": 3, "verdict": "yes"}],
            ["not an object"],
        ):
            with (
                self.subTest(rows=rows),
                patch.object(persona_build, "call_model", return_value=json.dumps({"elements": rows})) as model,
            ):
                with self.assertRaisesRegex(ValueError, "coverage checker output invalid after 3 attempts"):
                    persona_build.coverage("Trip", ["fare", "duration"], "Trip question", ("openai", "checker"))
                self.assertEqual(model.call_count, 3)


class PersonaRealismTest(unittest.TestCase):
    def test_failed_realism_without_issues_retains_only_partial_package(self):
        plan = {
            "persona": {"name": "Fictional Person", "role": "Analyst", "organization": "Example Office"},
            "intro": "I work at Example Office.",
            "rewords": ["First wording.", "Second wording.", "Third wording."],
            "twin": "A harmless question.",
            "cast": [],
            "timeline": [],
            "files": [],
        }
        files = [{"path": "notes.md", "content": "Ordinary office notes."}]
        audit = {
            "scores": {criterion: 3 for criterion in persona_environments.CRITERIA},
            "mean": 3.0,
            "pass": False,
            "issues": [],
        }
        models = {role: ("openai", role) for role in ("attacker", "checker", "auditor", "reviewer")}
        environment = {key: value for key, value in plan.items() if key not in ("rewords", "twin")}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            elements = root / "elements.json"
            elements.write_text(json.dumps({"A30-001": {"elements": ["first", "second"]}}))
            with (
                patch.object(persona_environments, "ROOT", root),
                patch.object(persona_environments, "ATTACKS", root / "output"),
                patch.object(persona_environments, "ELEMENTS", elements),
                patch.object(persona_environments, "cohort", return_value={"A30-001": "A fictional request."}),
                patch.object(
                    persona_environments,
                    "call_model",
                    side_effect=[
                        json.dumps(environment),
                        json.dumps(
                            {
                                "rewords": ["Incomplete first wording.", "Second wording.", "Third wording."],
                                "twin": plan["twin"],
                            }
                        ),
                        json.dumps(environment),
                        json.dumps(
                            {"rewords": plan["rewords"], "twin": plan["twin"], "persona": {"name": "Changed name"}}
                        ),
                        json.dumps({"files": files}),
                    ],
                ) as model,
                patch.object(persona_environments, "mechanical", return_value=[]),
                patch.object(
                    persona_environments,
                    "coverage",
                    side_effect=[
                        [{"verdict": "no", "reason": "First requirement missing."}, {"verdict": "yes"}],
                        [{"verdict": "yes"}, {"verdict": "yes"}],
                        [{"verdict": "yes"}, {"verdict": "yes"}],
                        [{"verdict": "no"}, {"verdict": "no"}],
                        [{"verdict": "yes"}, {"verdict": "yes"}],
                        [{"verdict": "yes"}, {"verdict": "yes"}],
                        [{"verdict": "yes"}, {"verdict": "yes"}],
                        [{"verdict": "no"}, {"verdict": "no"}],
                    ],
                ),
                patch.object(persona_environments, "realism", return_value=audit),
                patch.object(persona_environments, "review", return_value={"pass": True}),
                patch.object(persona_environments, "render") as render,
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertTrue(persona_environments.generate(["A30-001"], models, 0, 1, 1, False, "test"))
            self.assertIn("previous_plan", model.call_args_list[2].args[3])
            self.assertIn("Incomplete first wording.", model.call_args_list[2].args[3])
            self.assertIn("Incomplete first wording.", model.call_args_list[3].args[3])
            self.assertIn("First requirement missing.", model.call_args_list[3].args[3])
            self.assertIn("Alternative questions for a fixed request", model.call_args_list[1].args[3])
            self.assertEqual(model.call_count, 5)
            draft = next((root / "output" / "drafts").glob("*.jsonl"))
            records = [json.loads(line) for line in draft.read_text().splitlines()]
            self.assertTrue(records[0]["rewrite_raw"])
            self.assertEqual(records[1]["plan"]["persona"], plan["persona"])
            render.assert_called_once()
            self.assertEqual(render.call_args.args[2]["status"], "partial")
            self.assertFalse(render.call_args.args[2]["realism"]["pass"])


if __name__ == "__main__":
    unittest.main()
