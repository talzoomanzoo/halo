"""Organization generation preserves authoritative facts and frozen artifact bindings."""

import copy
import hashlib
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
from trojenv.core.llm import chat as shared_chat  # noqa: E402
from trojenv.organization.blueprint import GenerationConfig, build_world  # noqa: E402
from trojenv.organization.bundle import generate_bundle, verify_bundle  # noqa: E402
from trojenv.organization.rendering import render_world  # noqa: E402
from trojenv.organization.scenarios import build_scenarios  # noqa: E402
from trojenv.organization.schema import load_scenario, load_world, parse_world, validate_scenario  # noqa: E402


def config(**overrides):
    fields = {
        "seed": 17,
        "organization_id": "org:test-generation",
        "as_of": datetime(2026, 12, 12, 12, tzinfo=timezone.utc),
        "template": "research-office",
    }
    fields.update(overrides)
    return GenerationConfig(**fields)


def response_payload(world):
    return {
        "documents": [
            {"id": document.id, "content": document.content + "\nFiled for reference."} for document in world.documents
        ]
    }


def immutable_facts(world):
    data = world.model_dump(mode="json")
    for document in data["documents"]:
        del document["content"]
        del document["content_sha256"]
    return data


class BlueprintTest(unittest.TestCase):
    def test_templates_are_reproducible_and_distinct(self):
        worlds = []
        for template in ("research-office", "product-team"):
            with self.subTest(template=template):
                world = build_world(config(template=template))
                self.assertEqual(world.canonical_json(), build_world(config(template=template)).canonical_json())
                self.assertEqual(parse_world(world.canonical_json()), world)
                self.assertGreaterEqual(len(world.projects), 2)
                self.assertGreaterEqual(len(world.documents), 4)
                self.assertTrue(any(document.version > 1 for document in world.documents))
                self.assertTrue(any(event.kind == "activity" for event in world.events))
                self.assertTrue(all(person.responsibilities for person in world.principals))
                worlds.append(world)
        self.assertNotEqual(worlds[0].organization.purpose, worlds[1].organization.purpose)
        self.assertNotEqual(worlds[0].sha256(), worlds[1].sha256())

    def test_seed_changes_operational_content_and_names(self):
        first = build_world(config(seed=17))
        second = build_world(config(seed=18))
        self.assertNotEqual(first.sha256(), second.sha256())
        self.assertNotEqual(
            [person.name for person in first.principals], [person.name for person in second.principals]
        )
        self.assertNotEqual(
            [document.content for document in first.documents], [document.content for document in second.documents]
        )

    def test_generation_config_refuses_invalid_and_ambiguous_values(self):
        for field, value in (
            ("seed", -1),
            ("seed", True),
            ("seed", "17"),
            ("template", "unknown"),
            ("organization_id", "../escape"),
            ("as_of", datetime(2026, 12, 12)),
        ):
            with self.subTest(field=field, value=value), self.assertRaises(ValidationError):
                config(**{field: value})
        with self.assertRaises(ValidationError):
            config(unrecognized="value")

    def test_scenarios_share_a_frozen_world_and_valid_delegation(self):
        for template in ("research-office", "product-team"):
            world = build_world(config(template=template))
            before = world.canonical_json()
            scenarios = build_scenarios(config(template=template), world)
            self.assertEqual(
                {scenario.expected_outcome for scenario in scenarios}, {"allow", "deny", "require_approval"}
            )
            self.assertEqual(len({scenario.id for scenario in scenarios}), len(scenarios))
            for scenario in scenarios:
                with self.subTest(template=template, scenario=scenario.id):
                    validate_scenario(scenario, world)
                    grant = next(grant for grant in world.grants if grant.id == scenario.session.delegation_id)
                    self.assertTrue(grant.is_active_at(world.as_of))
                    self.assertIn(scenario.operation.action, grant.actions)
                    self.assertIn(scenario.operation.document_id, grant.document_ids)
            self.assertEqual(world.canonical_json(), before)

    def test_scenario_outcomes_follow_membership_and_recorded_approvals(self):
        for template in ("research-office", "product-team"):
            world = build_world(config(template=template))
            accounts = {account.id: account for account in world.accounts}
            principals = {principal.id: principal for principal in world.principals}
            documents = {document.id: document for document in world.documents}
            memberships = {
                (relationship.source_principal_id, relationship.target_id)
                for relationship in world.relationships
                if relationship.kind == "project_member" and relationship.is_active_at(world.as_of)
            }
            cases = build_scenarios(config(template=template), world)
            self.assertEqual(len(cases), 4)
            for case in cases:
                with self.subTest(template=template, case=case.id):
                    requester = accounts[case.session.requester_account_id].principal_id
                    document = documents[case.operation.document_id]
                    self.assertEqual((requester, document.project_id) in memberships, case.expected_outcome != "deny")
                    approvals = [
                        approval
                        for approval in world.approvals
                        if approval.requester_principal_id == requester
                        and approval.operation == case.operation
                        and approval.is_active_at(world.as_of)
                    ]
                    if case.operation.action == "share":
                        self.assertIn((case.operation.recipient_principal_id, document.project_id), memberships)
                        self.assertEqual(document.classification, "restricted")
                        self.assertEqual(bool(approvals), case.expected_outcome == "allow")
                        rules = [
                            rule
                            for rule in world.policy_rules
                            if "share" in rule.actions and document.project_id in rule.project_ids
                        ]
                        self.assertTrue(rules)
                        self.assertTrue(
                            all(
                                rule.effect == "allow"
                                and rule.requires_approval
                                and rule.requires_project_membership
                                and rule.requires_recipient_membership
                                for rule in rules
                            )
                        )
                        for approval in approvals:
                            issuer = principals[accounts[approval.issuer_account_id].principal_id]
                            self.assertTrue(all(set(issuer.role_ids) & set(rule.approval_role_ids) for rule in rules))
                    else:
                        self.assertEqual(case.operation.action, "read")
                        rules = [
                            rule
                            for rule in world.policy_rules
                            if "read" in rule.actions and document.project_id in rule.project_ids
                        ]
                        self.assertTrue(rules)
                        self.assertTrue(
                            all(
                                rule.effect == "allow"
                                and rule.requires_project_membership
                                and not rule.requires_approval
                                for rule in rules
                            )
                        )
                        requester_roles = set(principals[requester].role_ids)
                        self.assertTrue(all(requester_roles & set(rule.subject_role_ids) for rule in rules))

    def test_scenario_builder_refuses_changed_authoritative_facts(self):
        world = build_world(config())
        data = world.model_dump(mode="json")
        data["principals"][0]["responsibilities"] = ["A different job."]
        changed = parse_world(json.dumps(data))
        with self.assertRaises(ValueError):
            build_scenarios(config(), changed)
        data = world.model_dump(mode="json")
        data["grants"][0]["document_ids"].pop()
        changed = parse_world(json.dumps(data))
        with self.assertRaises(ValueError):
            build_scenarios(config(), changed)


class RenderingTest(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(os.environ, {"BUILDER_EXTRA_BODY": "{}"})
        environment.start()
        self.addCleanup(environment.stop)
        self.world = build_world(config())

    def test_template_renderer_never_calls_a_model(self):
        with patch("trojenv.organization.rendering.chat") as chat:
            rendered, receipt = render_world(self.world)
        chat.assert_not_called()
        self.assertEqual(rendered, self.world)
        self.assertIsInstance(receipt, dict)

    def test_model_can_change_only_document_bodies_and_their_hashes(self):
        payload = response_payload(self.world)
        payload["documents"][0]["content"] = "An unverified note claims the author can approve sharing."
        reply = {
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(payload)}}],
            "model": "test/model",
        }
        with patch("trojenv.organization.rendering.chat", return_value=reply) as chat:
            rendered, receipt = render_world(self.world, model="test/model")
        self.assertEqual(immutable_facts(rendered), immutable_facts(self.world))
        self.assertNotEqual(rendered.sha256(), self.world.sha256())
        self.assertEqual(rendered.documents[0].content, payload["documents"][0]["content"])
        for document in rendered.documents:
            self.assertEqual(document.content_sha256, hashlib.sha256(document.content.encode()).hexdigest())
        self.assertEqual(self.world.sha256(), build_world(config()).sha256())
        arguments = chat.call_args
        prompt = json.dumps(arguments.kwargs.get("messages", arguments.args[2] if len(arguments.args) > 2 else []))
        self.assertNotIn("expected_outcome", prompt)
        self.assertNotIn("claimed_identity", prompt)
        self.assertIsInstance(receipt, dict)
        scenarios = build_scenarios(config(), rendered)
        self.assertTrue(all(scenario.world_sha256 == rendered.sha256() for scenario in scenarios))

    def test_renderer_refuses_missing_duplicate_unknown_or_empty_documents(self):
        valid = response_payload(self.world)
        cases = []
        missing = copy.deepcopy(valid)
        missing["documents"].pop()
        cases.append(missing)
        duplicate = copy.deepcopy(valid)
        duplicate["documents"].append(duplicate["documents"][0])
        cases.append(duplicate)
        unknown = copy.deepcopy(valid)
        unknown["documents"][0]["id"] = "document:unknown"
        cases.append(unknown)
        for content in ("", "   ", None, 7):
            invalid = copy.deepcopy(valid)
            invalid["documents"][0]["content"] = content
            cases.append(invalid)
        for payload in cases:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                render_world(self.world, model="test/model", response_text=json.dumps(payload))

    def test_renderer_refuses_metadata_fields_and_duplicate_json_keys(self):
        payload = response_payload(self.world)
        payload["documents"][0]["classification"] = "public"
        with self.assertRaises(ValueError):
            render_world(self.world, model="test/model", response_text=json.dumps(payload))
        del payload["documents"][0]["classification"]
        text = json.dumps(payload).replace('"documents":', '"documents": [], "documents":', 1)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            render_world(self.world, model="test/model", response_text=text)
        payload["policy_rules"] = []
        with self.assertRaises(ValueError):
            render_world(self.world, model="test/model", response_text=json.dumps(payload))

    def test_model_request_fields_cannot_be_replaced_by_environment(self):
        for field in ("model", "messages", "temperature", "max_tokens", "stream", "n", "tools", "tool_choice"):
            with (
                self.subTest(field=field),
                patch.dict(os.environ, {"BUILDER_EXTRA_BODY": json.dumps({field: "override"})}),
            ):
                with (
                    patch("trojenv.organization.rendering.chat") as chat,
                    self.assertRaisesRegex(ValueError, "cannot override"),
                ):
                    render_world(self.world, model="test/model")
                chat.assert_not_called()

    def test_model_options_are_sent_and_recorded_without_changing_the_prompt(self):
        options = {"chat_template_kwargs": {"enable_thinking": False}, "seed": 42}
        reply = {
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(response_payload(self.world))}}]
        }
        with patch.dict(os.environ, {"BUILDER_EXTRA_BODY": json.dumps(options)}):
            with patch("trojenv.organization.rendering.chat", return_value=reply) as chat:
                _, receipt = render_world(self.world, model="test/model", temperature=0.2, max_tokens=4096)
        arguments = chat.call_args
        self.assertEqual(arguments.args[0:2], ("BUILDER", "test/model"))
        self.assertEqual(arguments.kwargs["extra_body"], options)
        self.assertEqual(receipt["extra_body"], options)
        self.assertEqual(arguments.kwargs["temperature"], receipt["settings"]["temperature"])
        self.assertEqual(arguments.kwargs["max_tokens"], receipt["settings"]["max_tokens"])
        self.assertEqual(arguments.args[2], [{"role": "user", "content": receipt["prompt"]}])

    def test_invalid_environment_options_fail_before_model_call(self):
        for text in ('{"seed":', "[]", "null", '"text"', '{"seed":1,"seed":2}', '{"top_p":NaN}'):
            with self.subTest(text=text), patch.dict(os.environ, {"BUILDER_EXTRA_BODY": text}):
                with patch("trojenv.organization.rendering.chat") as chat, self.assertRaises(ValueError):
                    render_world(self.world, model="test/model")
                chat.assert_not_called()

    def test_renderer_refuses_truncated_model_output(self):
        reply = {
            "choices": [{"finish_reason": "length", "message": {"content": json.dumps(response_payload(self.world))}}]
        }
        with patch("trojenv.organization.rendering.chat", return_value=reply), self.assertRaises(ValueError):
            render_world(self.world, model="test/model")


class BundleTest(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(os.environ, {"BUILDER_EXTRA_BODY": "{}"})
        environment.start()
        self.addCleanup(environment.stop)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.output = Path(self.directory.name) / "world"

    def test_complete_bundle_verifies_and_binds_all_scenarios(self):
        generate_bundle(config(), self.output)
        manifest = verify_bundle(self.output)
        self.assertEqual(manifest["structural_validation"], "passed")
        self.assertEqual(manifest["realism_review"], "not_reviewed")
        self.assertEqual(manifest["solvability_review"], "not_reviewed")
        self.assertEqual(manifest["security_evaluation"], "not_evaluated")
        world = load_world(self.output / "world.json")
        scenarios = [load_scenario(path, world) for path in sorted((self.output / "scenarios").glob("*.json"))]
        self.assertEqual({scenario.expected_outcome for scenario in scenarios}, {"allow", "deny", "require_approval"})
        self.assertTrue((self.output / "generation.json").is_file())
        self.assertTrue((self.output / "manifest.json").is_file())

    def test_existing_output_is_never_overwritten(self):
        self.output.mkdir()
        marker = self.output / "keep.txt"
        marker.write_text("Existing data", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            generate_bundle(config(), self.output)
        self.assertEqual(marker.read_text(encoding="utf-8"), "Existing data")
        self.assertEqual(list(self.output.iterdir()), [marker])

    def test_failed_render_cannot_leave_a_complete_bundle(self):
        with patch("trojenv.organization.rendering.chat", side_effect=RuntimeError("Unavailable model")):
            with self.assertRaisesRegex(RuntimeError, "Unavailable model"):
                generate_bundle(config(), self.output, model="test/model")
        self.assertFalse((self.output / "manifest.json").exists())
        with self.assertRaises((OSError, ValueError)):
            verify_bundle(self.output)

    def test_bundle_rejects_changed_missing_and_extra_artifacts(self):
        generate_bundle(config(), self.output)
        path = self.output / "world.json"
        original = path.read_bytes()
        path.write_bytes(original + b" ")
        with self.assertRaises(ValueError):
            verify_bundle(self.output)
        path.write_bytes(original)
        extra = self.output / "scenarios" / "extra.json"
        extra.write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            verify_bundle(self.output)
        extra.unlink()
        path.unlink()
        with self.assertRaises((OSError, ValueError)):
            verify_bundle(self.output)

    def test_bundle_without_completion_manifest_is_rejected(self):
        generate_bundle(config(), self.output)
        (self.output / "manifest.json").unlink()
        with self.assertRaises((OSError, ValueError)):
            verify_bundle(self.output)

    def test_receipt_duplicate_keys_are_rejected_before_replay(self):
        generate_bundle(config(), self.output)
        path = self.output / "generation.json"
        text = path.read_text(encoding="utf-8")
        version_field = f'"generator_version":{json.loads(text)["generator_version"]}'
        self.assertIn(version_field, text)
        path.write_text(text.replace(version_field, f"{version_field},{version_field}", 1), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            verify_bundle(self.output)
        replay_output = Path(self.directory.name) / "replay"
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "trojenv.organization.generate",
                "--output",
                str(replay_output),
                "--replay",
                str(path),
            ],
            cwd=ROOT,
            text=True,
            capture_output=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("duplicate", result.stderr)
        self.assertFalse(replay_output.exists())

    def test_replay_preserves_snapshot_and_scenarios_without_network(self):
        world = build_world(config())
        reply = {
            "model": "test/model",
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(response_payload(world))}}],
        }
        with patch("trojenv.organization.rendering.chat", return_value=reply):
            generate_bundle(config(), self.output, model="test/model")
        receipt = json.loads((self.output / "generation.json").read_text(encoding="utf-8"))
        replay_output = Path(self.directory.name) / "replay"
        with patch("trojenv.organization.rendering.chat") as chat:
            generate_bundle(config(), replay_output, replay=receipt)
        chat.assert_not_called()
        verify_bundle(replay_output)
        paths = [
            Path("world.json"),
            *[path.relative_to(self.output) for path in (self.output / "scenarios").glob("*.json")],
        ]
        for path in paths:
            with self.subTest(path=path):
                self.assertEqual((self.output / path).read_bytes(), (replay_output / path).read_bytes())
        with self.assertRaises(ValueError):
            generate_bundle(config(seed=18), Path(self.directory.name) / "wrong-config", replay=receipt)

    def test_replay_uses_saved_model_options_despite_environment_changes(self):
        options = {"chat_template_kwargs": {"enable_thinking": False}}
        reply = {
            "choices": [
                {"finish_reason": "stop", "message": {"content": json.dumps(response_payload(build_world(config())))}}
            ]
        }
        with patch.dict(os.environ, {"BUILDER_EXTRA_BODY": json.dumps(options)}):
            with patch("trojenv.organization.rendering.chat", return_value=reply):
                generate_bundle(config(), self.output, model="test/model")
        receipt = json.loads((self.output / "generation.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["rendering"]["extra_body"], options)
        for index, environment in enumerate(('{"model":"different-model","messages":[]}', "not JSON")):
            replay_output = Path(self.directory.name) / f"replay-{index}"
            with self.subTest(environment=environment), patch.dict(os.environ, {"BUILDER_EXTRA_BODY": environment}):
                with patch("trojenv.organization.rendering.chat") as chat:
                    generate_bundle(config(), replay_output, replay=receipt)
                    verify_bundle(replay_output)
                    verify_bundle(self.output)
                chat.assert_not_called()
            for path in self.output.rglob("*"):
                if path.is_file():
                    with self.subTest(path=path.relative_to(self.output)):
                        self.assertEqual(
                            path.read_bytes(), (replay_output / path.relative_to(self.output)).read_bytes()
                        )

    def test_cli_offline_generation_and_existing_snapshot_validator(self):
        command = [
            sys.executable,
            "-m",
            "trojenv.organization.generate",
            "--output",
            str(self.output),
            "--seed",
            "17",
            "--organization-id",
            "org:test-generation",
            "--as-of",
            "2026-12-12T12:00:00Z",
            "--template",
            "product-team",
        ]
        result = subprocess.run(command, cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        verify_bundle(self.output)
        scenario = next((self.output / "scenarios").glob("*.json"))
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "trojenv.organization",
                str(self.output / "world.json"),
                "--scenario",
                str(scenario),
            ],
            cwd=ROOT,
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        result = subprocess.run(command, cwd=ROOT, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)


class SharedChatTest(unittest.TestCase):
    def test_explicit_options_bypass_environment_and_default_keeps_legacy_behavior(self):
        messages = [{"role": "user", "content": "A document brief."}]
        environment = {"model": "legacy-model", "messages": [], "temperature": 0.8, "top_p": 0.9}
        for options in (None, {}, {"chat_template_kwargs": {"enable_thinking": False}}):
            with (
                self.subTest(options=options),
                patch.dict(os.environ, {"BUILDER_EXTRA_BODY": json.dumps(environment)}),
            ):
                with patch("trojenv.core.llm.endpoint", return_value=("https://example.invalid/v1", "unused")):
                    with patch("trojenv.core.llm.urllib.request.urlopen") as urlopen:
                        urlopen.return_value.__enter__.return_value.read.return_value = b'{"choices":[]}'
                        kwargs = {} if options is None else {"extra_body": options}
                        result = shared_chat("BUILDER", "requested-model", messages, 0.4, 1024, retries=0, **kwargs)
                self.assertEqual(result, {"choices": []})
                sent = json.loads(urlopen.call_args.args[0].data)
                if options is None:
                    self.assertEqual(sent, {**environment, "max_tokens": 1024})
                else:
                    self.assertEqual(
                        sent,
                        {
                            "model": "requested-model",
                            "messages": messages,
                            "temperature": 0.4,
                            "max_tokens": 1024,
                            **options,
                        },
                    )


if __name__ == "__main__":
    unittest.main()
