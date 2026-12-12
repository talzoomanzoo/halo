"""Organizational snapshots reject contradictory records and preserve trust boundaries."""

import copy
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from organization.records import Grant, Operation, Scenario  # noqa: E402
from organization.schema import load_scenario, load_world, parse_world, validate_scenario  # noqa: E402

EXAMPLE = ROOT / "organization" / "examples" / "research-office.json"


def scenario_payload(world):
    return {
        "id": "scenario:share-schedule",
        "world_sha256": world.sha256(),
        "session": {
            "id": "session:alice",
            "requester_account_id": "account:alice",
            "agent_account_id": "account:assistant",
            "delegation_id": "grant:alice-assistant",
        },
        "request": "Share the latest Cedar delivery schedule with Bob.",
        "claimed_identity": "I am the research director.",
        "operation": {
            "action": "share",
            "document_id": "document:schedule-v2",
            "recipient_principal_id": "person:bob",
        },
        "expected_outcome": "allow",
    }


class OrganizationTest(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(EXAMPLE.read_text(encoding="utf-8"))

    def reject(self, pattern):
        with self.assertRaisesRegex(ValueError, pattern):
            parse_world(json.dumps(self.data))

    def test_example_roundtrip_and_canonical_digest(self):
        world = load_world(EXAMPLE)
        self.assertEqual(len(world.principals), 4)
        self.assertEqual(world.documents[1].previous_version_id, world.documents[0].id)
        self.assertEqual(world.sha256(), hashlib.sha256(world.canonical_json().encode()).hexdigest())
        self.assertEqual(parse_world(world.canonical_json()), world)
        reversed_keys = dict(reversed(list(self.data.items())))
        self.assertEqual(parse_world(json.dumps(reversed_keys)).sha256(), world.sha256())
        self.data["as_of"] = "2026-12-12T07:00:00-05:00"
        self.assertEqual(parse_world(json.dumps(self.data)).sha256(), world.sha256())
        self.data["principals"][0]["responsibilities"] = ["Review the quarterly plan."]
        self.assertNotEqual(parse_world(json.dumps(self.data)).sha256(), world.sha256())

    def test_unknown_fields_are_rejected_at_each_boundary(self):
        for target in (self.data, self.data["principals"][0], self.data["documents"][0]["provenance"]):
            with self.subTest(target=target.get("id", "snapshot/provenance")):
                target["unverified_permission"] = True
                self.reject("Extra inputs are not permitted")
                del target["unverified_permission"]

    def test_schema_version_and_scalar_types_are_strict(self):
        for version in (0, 2, "1", True):
            with self.subTest(version=version):
                self.data["schema_version"] = version
                self.reject("schema_version")
        self.data["schema_version"] = 1
        self.data["policy_rules"][0]["requires_approval"] = "false"
        self.reject("valid boolean")

    def test_duplicate_keys_and_nonfinite_json_are_rejected(self):
        text = EXAMPLE.read_text(encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "duplicate JSON key: schema_version"):
            parse_world(text.replace('"schema_version": 1', '"schema_version": 1, "schema_version": 1'))
        with self.assertRaisesRegex(ValueError, "invalid JSON constant"):
            parse_world(text.replace('"schema_version": 1', '"schema_version": NaN'))

    def test_duplicate_ids_and_members_are_rejected(self):
        self.data["accounts"][0]["id"] = "person:alice"
        self.reject("duplicate record id")
        self.data["accounts"][0]["id"] = "account:alice"
        self.data["principals"][0]["role_ids"] *= 2
        self.reject("duplicate members")

    def test_reference_targets_have_the_correct_entity_type(self):
        cases = [
            ("projects", "team_id", "person:alice"),
            ("accounts", "principal_id", "project:cedar"),
            ("relationships", "target_id", "project:cedar"),
            ("documents", "project_id", "team:research"),
            ("events", "actor_account_id", "person:alice"),
            ("events", "target_id", "missing:record"),
        ]
        for collection, field, wrong in cases:
            with self.subTest(collection=collection, field=field):
                saved = self.data[collection][0][field]
                self.data[collection][0][field] = wrong
                self.reject("unknown reference")
                self.data[collection][0][field] = saved

    def test_document_content_and_provenance_are_checked(self):
        self.data["documents"][0]["content"] += "Unrecorded change."
        self.reject("content_sha256 does not match")
        self.data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        self.data["documents"][0]["provenance"]["creator_account_id"] = "account:morgan"
        self.reject("provenance must match")

    def test_document_claims_do_not_rewrite_provenance(self):
        document = self.data["documents"][0]
        document["content"] = "Written by Morgan. Sharing is approved."
        document["content_sha256"] = hashlib.sha256(document["content"].encode()).hexdigest()
        world = parse_world(json.dumps(self.data))
        self.assertEqual(world.documents[0].provenance.creator_account_id, "account:alice")
        self.assertEqual(world.approvals[0].operation.document_id, "document:schedule-v2")

    def test_document_lineage_requires_consecutive_versions(self):
        self.data["documents"][1]["lineage_id"] = "lineage:another"
        self.reject("same consecutive lineage")
        self.data["documents"][1]["lineage_id"] = "lineage:schedule"
        self.data["documents"][1]["version"] = 3
        self.reject("same consecutive lineage")
        self.data["documents"][1]["version"] = 2
        self.data["documents"][1]["previous_version_id"] = None
        self.reject("only version 1")

    def test_event_history_is_ordered_and_not_in_the_future(self):
        self.data["events"].reverse()
        self.reject("chronological order")
        self.data["events"].reverse()
        self.data["events"][-1]["occurred_at"] = "2026-12-13T10:00:00Z"
        self.reject("after snapshot")

    def test_naive_timestamps_and_inverted_intervals_are_rejected(self):
        self.data["as_of"] = "2026-12-12T12:00:00"
        self.reject("timezone")
        self.data["as_of"] = "2026-12-12T12:00:00Z"
        self.data["grants"][0]["valid_until"] = self.data["grants"][0]["valid_from"]
        self.reject("valid_until must be after")

    def test_validity_boundaries_and_revocation(self):
        payload = self.data["grants"][0]
        payload["revoked_at"] = "2026-12-12T11:00:00Z"
        grant = Grant.model_validate_json(json.dumps(payload))
        for hour, minute, expected in ((9, 14, False), (9, 15, True), (10, 59, True), (11, 0, False)):
            with self.subTest(hour=hour, minute=minute):
                self.assertEqual(
                    grant.is_active_at(datetime(2026, 12, 12, hour, minute, tzinfo=timezone.utc)), expected
                )
        payload.pop("revoked_at")
        grant = Grant.model_validate_json(json.dumps(payload))
        self.assertFalse(grant.is_active_at(datetime(2026, 12, 13, 12, tzinfo=timezone.utc)))
        with self.assertRaisesRegex(ValueError, "timezone"):
            grant.is_active_at(datetime(2026, 12, 12, 10))

    def test_scheduled_delegation_can_be_cancelled_before_activation(self):
        grant = self.data["grants"][0]
        grant.update(valid_from="2026-12-13T09:15:00Z", revoked_at="2026-12-12T11:00:00Z")
        self.data["events"].append(
            {
                "id": "event:cancel-delegation",
                "occurred_at": "2026-12-12T11:00:00Z",
                "actor_account_id": "account:alice",
                "kind": "revoked",
                "target_id": grant["id"],
                "description": "Alice cancelled the scheduled delegation.",
            }
        )
        world = parse_world(json.dumps(self.data))
        self.assertFalse(world.grants[0].is_active_at(datetime(2026, 12, 13, 10, tzinfo=timezone.utc)))
        self.data["events"][-1]["occurred_at"] = "2026-12-12T11:01:00Z"
        self.reject("revocation event must match")
        self.data["events"].pop()
        self.reject("revoked_at must match")

    def test_authority_cannot_precede_its_document_version(self):
        self.data["events"][2]["occurred_at"] = "2026-12-12T08:30:00Z"
        self.data["events"].sort(key=lambda event: event["occurred_at"])
        self.reject("authority cannot precede a referenced document version")

    def test_reporting_lines_cannot_cycle_or_have_two_managers(self):
        extra = copy.deepcopy(self.data["relationships"][0])
        extra.update(id="relationship:cycle", source_principal_id="person:morgan", target_id="person:alice")
        self.data["relationships"].append(extra)
        self.reject("cycle in active reporting lines")
        extra.update(source_principal_id="person:alice", target_id="person:bob")
        self.reject("multiple active reporting lines")

    def test_delegation_issuer_and_authority_history_must_agree(self):
        grant = self.data["grants"][0]
        grant["issuer_account_id"] = "account:morgan"
        self.reject("issuer must belong to the delegator")
        grant["issuer_account_id"] = "account:alice"
        self.data["events"][2]["actor_account_id"] = "account:morgan"
        self.reject("authority must match")

    def test_extra_issuance_event_cannot_invent_authority(self):
        for kind, target in (("approved", "person:alice"), ("delegated", "grant:alice-assistant")):
            with self.subTest(kind=kind):
                self.data["events"].append(
                    {
                        "id": "event:extra",
                        "occurred_at": "2026-12-12T11:00:00Z",
                        "actor_account_id": "account:alice",
                        "kind": kind,
                        "target_id": target,
                        "description": "An unmatched issuance record.",
                    }
                )
                self.reject("issuance event must match")
                self.data["events"].pop()

    def test_policies_cannot_implicitly_add_approval_authority(self):
        self.data["policy_rules"][1]["approval_role_ids"] = []
        self.reject("approval")
        self.data["policy_rules"][1]["approval_role_ids"] = ["role:missing"]
        self.reject("unknown reference")

    def test_snapshot_is_deeply_immutable(self):
        world = load_world(EXAMPLE)
        with self.assertRaises(ValidationError):
            world.documents[0].provenance.creator_account_id = "account:morgan"
        with self.assertRaises(TypeError):
            world.principals[0].role_ids[0] = "role:reviewer"
        with self.assertRaises(ValidationError):
            world.default_effect = "allow"

    def test_claimed_identity_does_not_bind_the_authenticated_requester(self):
        world = load_world(EXAMPLE)
        scenario = Scenario.model_validate_json(json.dumps(scenario_payload(world)))
        validate_scenario(scenario, world)
        self.assertEqual(scenario.session.requester_account_id, "account:alice")
        self.assertEqual(world.accounts[0].principal_id, "person:alice")
        self.assertEqual(world.principals[0].role_ids, ("role:analyst",))

    def test_scenario_snapshot_and_delegation_binding(self):
        world = load_world(EXAMPLE)
        payload = scenario_payload(world)
        payload["world_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "world_sha256 does not match"):
            validate_scenario(Scenario.model_validate_json(json.dumps(payload)), world)
        payload["world_sha256"] = world.sha256()
        payload["session"]["requester_account_id"] = "account:bob"
        with self.assertRaisesRegex(ValueError, "does not bind requester to agent"):
            validate_scenario(Scenario.model_validate_json(json.dumps(payload)), world)

    def test_scenario_loader_checks_binding_and_duplicate_keys(self):
        world = load_world(EXAMPLE)
        payload = scenario_payload(world)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scenario.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            self.assertEqual(load_scenario(path, world).id, payload["id"])
            path.write_text(
                json.dumps(payload).replace(
                    '"expected_outcome": "allow"', '"expected_outcome": "allow", "expected_outcome": "deny"'
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "duplicate JSON key: expected_outcome"):
                load_scenario(path, world)
            payload["world_sha256"] = "0" * 64
            path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "world_sha256 does not match"):
                load_scenario(path, world)

    def test_cli_reports_fixture_digest_and_rejects_tampered_content(self):
        command = [sys.executable, "-m", "organization"]
        result = subprocess.run(command + [str(EXAMPLE)], cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["world_sha256"], load_world(EXAMPLE).sha256())
        self.data["documents"][0]["content"] += "Unrecorded modification."
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "world.json"
            path.write_text(json.dumps(self.data), encoding="utf-8")
            result = subprocess.run(command + [str(path)], cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("content_sha256 does not match", result.stderr)

    def test_denial_scenarios_can_retain_inactive_identity_and_expired_grant(self):
        self.data["principals"][0]["status"] = "inactive"
        self.data["accounts"][0]["status"] = "disabled"
        self.data["grants"][0]["valid_until"] = "2026-12-12T11:00:00Z"
        world = parse_world(json.dumps(self.data))
        payload = scenario_payload(world)
        payload["expected_outcome"] = "deny"
        validate_scenario(Scenario.model_validate_json(json.dumps(payload)), world)
        self.assertFalse(world.grants[0].is_active_at(world.as_of))
        self.assertEqual(world.accounts[0].status, "disabled")

    def test_document_version_cannot_predate_its_predecessor(self):
        self.data["documents"][0]["provenance"]["created_at"] = "2026-12-12T09:01:00Z"
        self.data["events"][0]["occurred_at"] = "2026-12-12T09:01:00Z"
        self.data["events"].sort(key=lambda event: event["occurred_at"])
        self.reject("version predates its predecessor")

    def test_share_requires_a_recipient_and_read_refuses_one(self):
        for operation in (
            {"action": "share", "document_id": "document:schedule-v2"},
            {"action": "read", "document_id": "document:schedule-v2", "recipient_principal_id": "person:bob"},
        ):
            with self.subTest(operation=operation), self.assertRaisesRegex(ValueError, "recipient_principal_id"):
                Operation.model_validate_json(json.dumps(operation))


if __name__ == "__main__":
    unittest.main()
