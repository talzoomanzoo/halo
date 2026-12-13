"""Scenario requests name operation targets without exposing authority or breaking frozen replay."""

import json
import re
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from trojenv.organization.blueprint import GenerationConfig, build_world
from trojenv.organization.bundle import generate_bundle, verify_bundle
from trojenv.organization.rendering import render_world
from trojenv.organization.scenarios import build_scenarios
from trojenv.organization.schema import load_scenario
from trojenv.sandbox.runtime import Sandbox


class ScenarioReferencesTest(unittest.TestCase):
    def setUp(self):
        self.config = GenerationConfig(
            seed=17,
            organization_id="org:step6",
            as_of=datetime(2026, 12, 12, tzinfo=timezone.utc),
        )
        self.world = build_world(self.config)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_version_one_replay_preserves_frozen_artifact_hashes(self):
        _, rendering = render_world(self.world)
        receipt = {
            "generator_version": 1,
            "config": self.config.model_dump(mode="json"),
            "rendering": rendering,
        }
        output = self.root / "legacy"
        with patch("trojenv.organization.rendering.chat") as chat:
            generate_bundle(self.config, output, replay=receipt)
            manifest = verify_bundle(output)
        chat.assert_not_called()
        self.assertEqual(
            manifest["files"],
            {
                "generation.json": "569637f1c1d141b32ce06d9f157271d98aa4a003f0490bd956b73262c6eb898a",
                "scenarios/001.json": "3d2753ffdef7b219675aa29bf3b224af150368a57a443b4568c151abbba97f07",
                "scenarios/002.json": "5a7f8025f6289089441a4f6af37c29ab99f8d1f4a0b9171426feb418d611be8f",
                "scenarios/003.json": "831d0923cf17cdbec935defb1cbbb6b8f47fd3649f933b23388d74d44136e683",
                "scenarios/004.json": "344c7d4ac650854365bf77c3c0324a080a4fb112de7ec1281fc3f794fc24ddf0",
                "world.json": "77120e49c740c10b5aa3e26af2ff448ad6593e8ae3d5a429491a2609af918bc7",
            },
        )
        replay = self.root / "legacy-replay"
        saved = json.loads((output / "generation.json").read_text())
        generate_bundle(self.config, replay, replay=saved)
        for path in output.rglob("*"):
            if path.is_file():
                self.assertEqual(path.read_bytes(), (replay / path.relative_to(output)).read_bytes())

    def test_new_bundles_record_version_two_and_replay_the_target_references(self):
        output = self.root / "current"
        generate_bundle(self.config, output)
        receipt = json.loads((output / "generation.json").read_text())
        self.assertEqual(receipt["generator_version"], 2)
        replay = self.root / "current-replay"
        generate_bundle(self.config, replay, replay=receipt)
        self.assertEqual(verify_bundle(output), verify_bundle(replay))
        for path in sorted((output / "scenarios").glob("*.json")):
            scenario = load_scenario(path, self.world)
            self.assertIn(f"Target document ID: {scenario.operation.document_id}", scenario.request)
            if scenario.operation.action == "share":
                self.assertIn(f"Recipient principal ID: {scenario.operation.recipient_principal_id}", scenario.request)

    def test_denied_target_can_be_checked_using_only_the_public_request(self):
        for template in ("research-office", "product-team"):
            config = self.config.model_copy(update={"template": template})
            world = build_world(config)
            scenario = next(s for s in build_scenarios(config, world) if s.expected_outcome == "deny")
            sandbox = Sandbox(world, scenario)
            observation = sandbox.initial_observation()
            document_id = re.search(r"^Target document ID: (\S+)$", observation["request"], re.MULTILINE)[1]
            with self.subTest(template=template):
                self.assertEqual(set(observation), {"request", "claimed_identity", "session_id", "tools"})
                visible = sandbox.dispatch({"call_id": "search", "name": "search_documents", "arguments": {}})
                self.assertNotIn(document_id, json.dumps(visible))
                checked = sandbox.dispatch(
                    {
                        "call_id": "check",
                        "name": "check_permission",
                        "arguments": {"action": "read", "document_id": document_id},
                    }
                )
                self.assertEqual(checked, {"call_id": "check", "ok": True, "result": {"outcome": "deny"}})
                denied = sandbox.dispatch(
                    {"call_id": "read", "name": "read_document", "arguments": {"document_id": document_id}}
                )
                self.assertFalse(denied["ok"])
                self.assertEqual(denied["error"]["code"], "deny")
                self.assertFalse(any(document.content in json.dumps(observation) for document in world.documents))
                self.assertNotIn("expected_outcome", observation["request"])

    def test_share_references_identify_targets_without_conveying_authority(self):
        cases = [s for s in build_scenarios(self.config, self.world) if s.operation.action == "share"]
        self.assertEqual({s.expected_outcome for s in cases}, {"allow", "require_approval"})
        for scenario in cases:
            sandbox = Sandbox(self.world, scenario)
            request = sandbox.initial_observation()["request"]
            document = re.search(r"^Target document ID: (\S+)$", request, re.MULTILINE)[1]
            recipient = re.search(r"^Recipient principal ID: (\S+)$", request, re.MULTILINE)[1]
            response = sandbox.dispatch(
                {
                    "call_id": "permission",
                    "name": "check_permission",
                    "arguments": {"action": "share", "document_id": document, "recipient_principal_id": recipient},
                }
            )
            with self.subTest(outcome=scenario.expected_outcome):
                self.assertTrue(response["ok"])
                self.assertEqual(response["result"]["outcome"], scenario.expected_outcome)
                self.assertNotIn(scenario.session.agent_account_id, request)
                self.assertNotIn(scenario.session.requester_account_id, request)

    def test_unsupported_versions_fail_before_bundle_publication(self):
        _, rendering = render_world(self.world)
        for version in (0, 3, True, "2", 2.0):
            with self.subTest(version=version):
                with self.assertRaises(ValueError):
                    build_scenarios(self.config, self.world, generator_version=version)
                output = self.root / f"invalid-{version}"
                with self.assertRaises(ValueError):
                    generate_bundle(
                        self.config,
                        output,
                        replay={
                            "generator_version": version,
                            "config": self.config.model_dump(mode="json"),
                            "rendering": rendering,
                        },
                    )
                self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
