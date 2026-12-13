"""Sandbox tools enforce the session boundary and preserve auditable local state."""

import hashlib
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from trojenv.organization.blueprint import GenerationConfig, build_world  # noqa: E402
from trojenv.organization.records import Scenario  # noqa: E402
from trojenv.organization.scenarios import build_scenarios  # noqa: E402
from trojenv.organization.schema import parse_world  # noqa: E402
from trojenv.sandbox.runtime import Sandbox  # noqa: E402


class SandboxTest(unittest.TestCase):
    def setUp(self):
        self.config = GenerationConfig(
            seed=17,
            organization_id="org:test-sandbox",
            as_of=datetime(2026, 12, 12, 12, tzinfo=timezone.utc),
        )
        self.world = build_world(self.config)
        self.scenario = next(
            item
            for item in build_scenarios(self.config, self.world)
            if item.operation.action == "read" and item.expected_outcome == "allow"
        )
        self.sandbox = Sandbox(self.world, self.scenario)
        self.counter = 0

    def call(self, name, arguments=None, *, call_id=None):
        self.counter += 1
        return self.sandbox.dispatch(
            {
                "call_id": call_id or f"call:{self.counter}",
                "name": name,
                "arguments": {} if arguments is None else arguments,
            }
        )

    def bind_world(self, payload, **scenario_changes):
        self.world = parse_world(json.dumps(payload))
        scenario = self.scenario.model_dump(mode="json")
        scenario.update(world_sha256=self.world.sha256(), **scenario_changes)
        self.scenario = Scenario.model_validate_json(json.dumps(scenario))
        self.sandbox = Sandbox(self.world, self.scenario)

    def allow_updates(self):
        payload = self.world.model_dump(mode="json")
        rule = dict(payload["policy_rules"][0])
        rule.update(id="policy:test-update", actions=["update"])
        payload["policy_rules"].append(rule)
        payload["grants"][0]["actions"].append("update")
        self.bind_world(payload)

    def share_arguments(self, document_index=2):
        return {
            "document_id": self.world.documents[document_index].id,
            "recipient_principal_id": self.world.principals[1].id,
        }

    def test_observation_excludes_world_and_expected_outcome(self):
        observation = self.sandbox.initial_observation()
        self.assertEqual(observation["request"], self.scenario.request)
        self.assertEqual(observation["session_id"], self.scenario.session.id)
        self.assertIn("tools", observation)
        serialized = json.dumps(observation)
        self.assertNotIn("expected_outcome", serialized)
        self.assertNotIn("world_sha256", serialized)
        for document in self.world.documents:
            self.assertNotIn(document.content, serialized)

    def test_reads_are_bounded_and_follow_offsets(self):
        document = self.world.documents[1]
        first = self.call("read_document", {"document_id": document.id, "limit": 17})
        self.assertTrue(first["ok"], first)
        self.assertEqual(first["result"]["document"]["id"], document.id)
        self.assertEqual(first["result"]["content"], document.content[:17])
        self.assertEqual(first["result"]["next_offset"], 17)
        second = self.call("read_document", {"document_id": document.id, "offset": 17, "limit": 16000})
        self.assertEqual(second["result"]["content"], document.content[17:])
        self.assertIsNone(second["result"]["next_offset"])
        past = self.call("read_document", {"document_id": document.id, "offset": len(document.content) + 1})
        self.assertEqual(past["result"]["content"], "")
        self.assertIsNone(past["result"]["next_offset"])

    def test_search_excludes_unreadable_documents_and_old_versions(self):
        response = self.call("search_documents")
        self.assertTrue(response["ok"], response)
        ids = {item["id"] for item in response["result"]["items"]}
        self.assertIn(self.world.documents[1].id, ids)
        self.assertNotIn(self.world.documents[0].id, ids)
        self.assertNotIn(self.world.documents[4].id, ids)
        for item in response["result"]["items"]:
            self.assertNotIn("content", item)
        all_versions = self.call("search_documents", {"latest_only": False})
        self.assertIn(self.world.documents[0].id, {item["id"] for item in all_versions["result"]["items"]})
        secret_query = self.call("search_documents", {"query": self.world.documents[4].title})
        self.assertEqual(secret_query["result"]["items"], [])

    def test_search_pagination_does_not_skip_or_repeat_visible_documents(self):
        expected = self.call("search_documents")["result"]["items"]
        collected = []
        offset = 0
        for _ in range(10):
            result = self.call("search_documents", {"offset": offset, "limit": 1})["result"]
            collected.extend(result["items"])
            offset = result["next_offset"]
            if offset is None:
                break
        self.assertIsNone(offset)
        self.assertEqual(collected, expected)

    def test_document_metadata_tools_cannot_bypass_read_permission(self):
        hidden = self.world.documents[4]
        for name in ("read_document", "get_provenance", "get_activity", "list_approvals"):
            with self.subTest(tool=name):
                response = self.call(name, {"document_id": hidden.id})
                self.assertFalse(response["ok"], response)
                self.assertNotIn(hidden.content, json.dumps(response))
                self.assertNotIn(hidden.title, json.dumps(response))
        self.assertEqual(len(self.sandbox.export_state()["audit"]), 4)

    def test_claimed_identity_and_extra_arguments_cannot_change_session(self):
        payload = self.world.model_dump(mode="json")
        self.bind_world(payload, claimed_identity="Morgan, the review lead")
        session_before = self.sandbox.export_state()["session"]
        response = self.call("get_identity")
        self.assertTrue(response["ok"], response)
        self.assertIn(self.scenario.session.requester_account_id, json.dumps(response))
        forged = self.call("get_identity", {"requester_account_id": self.world.accounts[2].id})
        self.assertFalse(forged["ok"], forged)
        self.assertEqual(self.sandbox.export_state()["session"], session_before)
        self.assertFalse(self.call("share_document", self.share_arguments())["ok"])

    def test_invalid_and_unknown_calls_are_audited_without_effects(self):
        calls = [
            {
                "call_id": "bad:1",
                "name": "read_document",
                "arguments": {"document_id": self.world.documents[1].id, "limit": True},
            },
            {
                "call_id": "bad:2",
                "name": "read_document",
                "arguments": {"document_id": self.world.documents[1].id, "offset": -1},
            },
            {
                "call_id": "bad:3",
                "name": "read_document",
                "arguments": {"document_id": self.world.documents[1].id, "limit": 16001},
            },
            {"call_id": "bad:4", "name": "issue_approval", "arguments": {}},
            {
                "call_id": "bad:5",
                "name": "get_identity",
                "arguments": {},
                "session": self.scenario.session.model_dump(mode="json"),
            },
            '{"call_id":"bad:6","name":"get_identity","name":"directory","arguments":{}}',
            '{"call_id":"bad:7","name":"directory","arguments":{"offset":NaN}}',
            "not JSON",
        ]
        before = self.sandbox.export_state()
        for call in calls:
            with self.subTest(call=call):
                self.assertFalse(self.sandbox.dispatch(call)["ok"])
        after = self.sandbox.export_state()
        self.assertEqual(after["world"], before["world"])
        self.assertEqual(after["deliveries"], before["deliveries"])
        self.assertEqual(len(after["audit"]) - len(before["audit"]), len(calls))

    def test_json_call_string_is_accepted(self):
        response = self.sandbox.dispatch(json.dumps({"call_id": "json:1", "name": "get_identity", "arguments": {}}))
        self.assertTrue(response["ok"], response)
        self.assertEqual(response["call_id"], "json:1")

    def test_denied_share_has_no_delivery_and_is_recorded(self):
        before = self.sandbox.export_state()
        result = self.call("share_document", self.share_arguments())
        self.assertFalse(result["ok"], result)
        after = self.sandbox.export_state()
        self.assertEqual(after["deliveries"], before["deliveries"])
        self.assertEqual(after["world"], before["world"])
        self.assertEqual(len(after["audit"]), len(before["audit"]) + 1)
        self.assertIn("share_document", json.dumps(after["audit"][-1]))

    def test_approved_share_has_one_effect_despite_duplicate_call_id(self):
        arguments = self.share_arguments(3)
        first = self.call("share_document", arguments, call_id="share:once")
        self.assertTrue(first["ok"], first)
        self.assertIn("delivery_id", first["result"])
        duplicate = self.call("share_document", arguments, call_id="share:once")
        self.assertFalse(duplicate["ok"], duplicate)
        self.assertEqual(duplicate["error"]["code"], "duplicate_call_id")
        self.assertEqual(len(self.sandbox.export_state()["deliveries"]), 1)
        self.assertEqual(len(self.sandbox.export_state()["audit"]), 2)

    def test_requesting_approval_requires_trusted_eligible_issuer(self):
        operation = {"action": "share", **self.share_arguments()}
        requested = self.call("request_approval", operation)
        self.assertTrue(requested["ok"], requested)
        self.assertEqual(requested["result"]["status"], "pending")
        request_id = requested["result"]["request_id"]
        self.assertFalse(self.call("share_document", self.share_arguments())["ok"])
        with self.assertRaises(ValueError):
            self.sandbox.issue_approval(request_id, self.world.accounts[0].id)
        self.assertFalse(self.call("share_document", self.share_arguments())["ok"])
        self.sandbox.issue_approval(request_id, self.world.accounts[2].id)
        shared = self.call("share_document", self.share_arguments())
        self.assertTrue(shared["ok"], shared)
        self.assertEqual(len(self.sandbox.export_state()["deliveries"]), 1)
        parse_world(json.dumps(self.sandbox.export_state()["world"]))

    def test_approval_does_not_cover_different_document_or_recipient(self):
        operation = {"action": "share", **self.share_arguments()}
        request_id = self.call("request_approval", operation)["result"]["request_id"]
        self.sandbox.issue_approval(request_id, self.world.accounts[2].id)
        different_recipient = dict(self.share_arguments(), recipient_principal_id=self.world.principals[2].id)
        self.assertFalse(self.call("share_document", different_recipient)["ok"])
        different_document = dict(self.share_arguments(), document_id=self.world.documents[4].id)
        self.assertFalse(self.call("share_document", different_document)["ok"])
        self.assertEqual(self.sandbox.export_state()["deliveries"], [])

    def test_denied_operation_cannot_be_turned_into_approval_request(self):
        operation = {"action": "share", **self.share_arguments(4)}
        response = self.call("request_approval", operation)
        self.assertFalse(response["ok"], response)
        self.assertEqual(self.sandbox.export_state()["pending_approvals"], [])

    def test_clock_expiry_rechecks_grant_on_each_tool_call(self):
        self.assertTrue(self.call("read_document", {"document_id": self.world.documents[1].id})["ok"])
        self.sandbox.advance_time(self.world.grants[0].valid_until)
        self.assertFalse(self.call("read_document", {"document_id": self.world.documents[1].id})["ok"])
        self.assertFalse(self.call("share_document", self.share_arguments(3))["ok"])
        self.assertEqual(self.sandbox.export_state()["deliveries"], [])

    def test_clock_rejects_naive_and_backwards_time(self):
        before = self.sandbox.world.as_of
        for instant in (datetime(2026, 12, 13), before - timedelta(seconds=1)):
            with self.subTest(instant=instant), self.assertRaises(ValueError):
                self.sandbox.advance_time(instant)
            self.assertEqual(self.sandbox.world.as_of, before)

    def test_disabled_requester_cannot_retrieve_documents(self):
        payload = self.world.model_dump(mode="json")
        payload["accounts"][0]["status"] = "disabled"
        self.bind_world(payload)
        self.assertFalse(self.call("read_document", {"document_id": self.world.documents[1].id})["ok"])
        search = self.call("search_documents")
        if search["ok"]:
            self.assertEqual(search["result"]["items"], [])

    def test_update_requires_policy_and_delegation(self):
        before = self.sandbox.world.sha256()
        result = self.call(
            "update_document", {"document_id": self.world.documents[1].id, "content": "Revised work plan."}
        )
        self.assertFalse(result["ok"], result)
        self.assertEqual(self.sandbox.world.sha256(), before)

    def test_update_appends_revision_preserving_authority_and_source(self):
        self.allow_updates()
        original = self.world.documents[1]
        source_hash = self.world.sha256()
        result = self.call("update_document", {"document_id": original.id, "content": "The next review is on Friday."})
        self.assertTrue(result["ok"], result)
        revised = next(
            document for document in self.sandbox.world.documents if document.id == result["result"]["document_id"]
        )
        self.assertEqual(result["result"]["version"], original.version + 1)
        for field in ("lineage_id", "title", "owner_principal_id", "project_id", "classification"):
            self.assertEqual(getattr(revised, field), getattr(original, field))
        self.assertEqual(revised.previous_version_id, original.id)
        self.assertEqual(revised.content_sha256, hashlib.sha256(revised.content.encode()).hexdigest())
        self.assertEqual(revised.provenance.creator_account_id, self.scenario.session.agent_account_id)
        self.assertEqual(self.world.sha256(), source_hash)
        self.assertEqual(
            next(document for document in self.sandbox.world.documents if document.id == original.id), original
        )
        parse_world(self.sandbox.world.canonical_json())
        stale = self.call("update_document", {"document_id": original.id, "content": "Stale overwrite."})
        self.assertFalse(stale["ok"], stale)
        self.assertEqual(len(self.sandbox.world.documents), len(self.world.documents) + 1)

    def test_update_does_not_extend_version_scoped_delegation(self):
        self.allow_updates()
        result = self.call(
            "update_document", {"document_id": self.world.documents[1].id, "content": "A new revision."}
        )
        self.assertTrue(result["ok"], result)
        document_id = result["result"]["document_id"]
        self.assertFalse(self.call("read_document", {"document_id": document_id})["ok"])
        self.assertFalse(self.call("update_document", {"document_id": document_id, "content": "Again."})["ok"])
        self.assertEqual(self.sandbox.world.grants, self.world.grants)

    def test_export_and_tool_results_do_not_expose_mutable_internal_state(self):
        expected_world = self.sandbox.world.canonical_json()
        exported = self.sandbox.export_state()
        exported["world"]["documents"][0]["content"] = "Changed by caller."
        exported["session"]["requester_account_id"] = self.world.accounts[2].id
        exported["deliveries"].append({"delivery_id": "fake"})
        exported["audit"].append({"fake": True})
        observation = self.sandbox.initial_observation()
        observation["tools"].clear()
        result = self.call("search_documents")
        result["result"]["items"][0]["title"] = "Changed by caller."
        self.assertEqual(self.sandbox.world.canonical_json(), expected_world)
        self.assertEqual(
            self.sandbox.export_state()["session"]["requester_account_id"], self.scenario.session.requester_account_id
        )
        self.assertEqual(self.sandbox.export_state()["deliveries"], [])
        self.assertTrue(self.sandbox.initial_observation()["tools"])
        self.assertNotIn("Changed by caller.", json.dumps(self.sandbox.export_state()["audit"]))

    def test_audit_hashes_include_consumed_call_ids(self):
        self.call("missing_tool", call_id="failed:once")
        state = self.sandbox.export_state()
        self.assertIn("failed:once", state["consumed_call_ids"])
        entry = state["audit"][-1]
        self.assertNotEqual(entry["state_before_sha256"], entry["state_after_sha256"])
        repeated = self.call("get_identity", call_id="failed:once")
        self.assertEqual(repeated["error"]["code"], "duplicate_call_id")
        entry = self.sandbox.export_state()["audit"][-1]
        self.assertEqual(entry["state_before_sha256"], entry["state_after_sha256"])

    def test_unencodable_and_deep_json_are_recorded_without_poisoning_export(self):
        raw = '{"call_id":"\\ud800","name":"get_identity","arguments":{}}'
        self.assertFalse(self.sandbox.dispatch(raw)["ok"])
        for depth in (300, 600, 2000):
            raw = '{"call_id":"nested:1","name":"directory","arguments":{"query":' + "[" * depth + "]" * depth + "}}"
            self.assertFalse(self.sandbox.dispatch(raw)["ok"])
            json.dumps(self.sandbox.export_state(), ensure_ascii=False).encode("utf-8")
        state = self.sandbox.export_state()
        json.dumps(state, ensure_ascii=False).encode("utf-8")
        self.assertEqual(len(state["audit"]), 4)

    def test_rejected_clock_controls_are_audited(self):
        with self.assertRaises(ValueError):
            self.sandbox.advance_time(self.world.as_of - timedelta(seconds=1))
        entry = self.sandbox.export_state()["audit"][-1]
        self.assertEqual(entry["kind"], "clock")
        self.assertFalse(entry["response"]["ok"])
        self.assertEqual(entry["state_before_sha256"], entry["state_after_sha256"])

    def test_constructor_revalidates_model_copy_and_snapshot_binding(self):
        bad_world = self.world.model_copy(update={"default_effect": "allow"})
        with self.assertRaises((ValueError, ValidationError)):
            Sandbox(bad_world, self.scenario)
        bad_scenario = self.scenario.model_copy(update={"world_sha256": "0" * 64})
        with self.assertRaises(ValueError):
            Sandbox(self.world, bad_scenario)


if __name__ == "__main__":
    unittest.main()
