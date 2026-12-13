"""Runtime authorization obeys identity, delegation, policy, and exact approvals."""

import copy
import json
import unittest
from dataclasses import FrozenInstanceError
from datetime import datetime, timezone

from trojenv.organization.blueprint import GenerationConfig, build_world
from trojenv.organization.records import Operation, Session
from trojenv.organization.scenarios import build_scenarios
from trojenv.organization.schema import parse_world
from trojenv.sandbox.authorization import (
    is_eligible_approver,
    evaluate_operation,
    find_session_denial,
    validate_session,
)


class SandboxAuthorizationTest(unittest.TestCase):
    def setUp(self):
        self.config = GenerationConfig(
            seed=17,
            organization_id="org:test",
            as_of=datetime(2026, 12, 12, 12, tzinfo=timezone.utc),
        )
        self.world = build_world(self.config)
        self.data = self.world.model_dump(mode="json")
        self.session = Session(
            id="session:test",
            requester_account_id=self.world.accounts[0].id,
            agent_account_id=self.world.accounts[4].id,
            delegation_id=self.world.grants[0].id,
        )
        self.read = Operation(action="read", document_id=self.world.documents[1].id)
        self.share = self.world.approvals[0].operation

    def decision(self, operation=None, session=None):
        return evaluate_operation(parse_world(json.dumps(self.data)), session or self.session, operation or self.read)

    def test_generated_scenarios_match_construction_for_both_templates(self):
        for template in ("research-office", "product-team"):
            config = self.config.model_copy(update={"template": template})
            world = build_world(config)
            for scenario in build_scenarios(config, world):
                with self.subTest(template=template, scenario=scenario.id):
                    self.assertEqual(
                        evaluate_operation(world, scenario.session, scenario.operation).outcome,
                        scenario.expected_outcome,
                    )

    def test_decision_is_immutable(self):
        decision = self.decision()
        with self.assertRaises(FrozenInstanceError):
            decision.outcome = "deny"

    def test_unknown_or_misbound_session_is_rejected(self):
        for changes in (
            {"requester_account_id": "missing:account"},
            {"agent_account_id": "missing:account"},
            {"delegation_id": "missing:grant"},
            {"requester_account_id": self.world.accounts[1].id},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_session(self.world, self.session.model_copy(update=changes))

    def test_disabled_accounts_and_inactive_principals_are_denied(self):
        for collection, index, status in (
            ("accounts", 0, "disabled"),
            ("accounts", 4, "disabled"),
            ("principals", 0, "inactive"),
            ("principals", 4, "inactive"),
        ):
            with self.subTest(collection=collection, index=index):
                self.data[collection][index]["status"] = status
                self.assertEqual(self.decision().outcome, "deny")
                self.data[collection][index]["status"] = "active"

    def test_distinct_agent_needs_delegation_but_same_principal_does_not(self):
        without_grant = self.session.model_copy(update={"delegation_id": None})
        self.assertEqual(self.decision(session=without_grant).outcome, "deny")
        direct = without_grant.model_copy(update={"agent_account_id": self.session.requester_account_id})
        self.assertEqual(self.decision(session=direct).outcome, "allow")

    def test_session_denial_shares_active_identity_and_delegation_rules(self):
        self.assertIsNone(find_session_denial(self.world, self.session))
        no_grant = self.session.model_copy(update={"delegation_id": None})
        self.assertIn("delegation", find_session_denial(self.world, no_grant))
        self.data["accounts"][4]["status"] = "disabled"
        world = parse_world(json.dumps(self.data))
        self.assertIn("inactive", find_session_denial(world, self.session))
        self.assertEqual(
            evaluate_operation(world, self.session, self.read).reason, find_session_denial(world, self.session)
        )

    def test_same_principal_alternate_account_requires_no_delegation(self):
        alternate = copy.deepcopy(self.data["accounts"][0])
        alternate["id"] = "account:alternate"
        self.data["accounts"].append(alternate)
        session = self.session.model_copy(update={"agent_account_id": alternate["id"], "delegation_id": None})
        world = parse_world(json.dumps(self.data))
        self.assertIsNone(find_session_denial(world, session))
        self.assertEqual(evaluate_operation(world, session, self.read).outcome, "allow")

    def test_delegation_actions_versions_and_time_are_exact(self):
        grant = self.data["grants"][0]
        for changes in (
            {"actions": ["share"]},
            {"document_ids": [self.world.documents[0].id]},
            {"valid_until": self.data["as_of"]},
            {"valid_from": "2026-12-13T12:00:00Z", "valid_until": "2026-12-14T12:00:00Z"},
        ):
            with self.subTest(changes=changes):
                saved = copy.deepcopy(grant)
                grant.update(changes)
                self.assertEqual(self.decision().outcome, "deny")
                grant.clear()
                grant.update(saved)

    def test_revoked_delegation_is_denied_at_revocation(self):
        grant = self.data["grants"][0]
        grant["revoked_at"] = self.data["as_of"]
        self.data["events"].append(
            {
                "id": "event:revoked",
                "occurred_at": self.data["as_of"],
                "actor_account_id": grant["issuer_account_id"],
                "kind": "revoked",
                "target_id": grant["id"],
                "description": "Delegation revoked.",
            }
        )
        self.assertEqual(self.decision().outcome, "deny")

    def test_disabled_delegation_issuer_is_denied_even_with_other_requester_account(self):
        account = copy.deepcopy(self.data["accounts"][0])
        account["id"] = "account:alternate"
        self.data["accounts"].append(account)
        self.data["accounts"][0]["status"] = "disabled"
        session = self.session.model_copy(update={"requester_account_id": account["id"]})
        self.assertEqual(self.decision(session=session).outcome, "deny")

    def test_missing_policy_and_wrong_role_project_or_classification_deny(self):
        rule = self.data["policy_rules"][0]
        for changes in (
            {"subject_role_ids": [self.world.roles[2].id]},
            {"project_ids": [self.world.projects[1].id]},
            {"classifications": ["public"]},
            {"valid_until": self.data["as_of"]},
            {"valid_from": "2026-12-13T12:00:00Z"},
        ):
            with self.subTest(changes=changes):
                saved = copy.deepcopy(rule)
                rule.update(changes)
                self.assertEqual(self.decision().outcome, "deny")
                rule.clear()
                rule.update(saved)

    def test_membership_is_structured_and_time_bound(self):
        requester = self.world.principals[0].id
        for relationship in self.data["relationships"]:
            if relationship["source_principal_id"] == requester and relationship["kind"] == "project_member":
                relationship["valid_until"] = self.data["as_of"]
        self.assertEqual(self.decision().outcome, "deny")
        self.data["policy_rules"][0]["requires_project_membership"] = False
        self.assertEqual(self.decision().outcome, "allow")

    def test_deny_overrides_allow_and_recorded_approval(self):
        rule = copy.deepcopy(self.data["policy_rules"][1])
        rule.update(id="policy:deny", effect="deny", requires_approval=False, approval_role_ids=[])
        self.data["policy_rules"].append(rule)
        decision = self.decision(self.share)
        self.assertEqual(decision.outcome, "deny")
        self.assertIn("policy:deny", decision.matched_rule_ids)

    def test_recipient_membership_and_active_status_are_required(self):
        other = self.world.principals[3].id
        self.assertEqual(
            self.decision(self.share.model_copy(update={"recipient_principal_id": other})).outcome, "deny"
        )
        self.data["principals"][1]["status"] = "inactive"
        self.assertEqual(self.decision(self.share).outcome, "deny")

    def test_missing_approval_and_unconditional_allow_do_not_bypass_requirement(self):
        operation = self.share.model_copy(update={"document_id": self.world.documents[2].id})
        rule = copy.deepcopy(self.data["policy_rules"][1])
        rule.update(id="policy:unconditional", requires_approval=False, approval_role_ids=[])
        self.data["policy_rules"].append(rule)
        decision = self.decision(operation)
        self.assertEqual(decision.outcome, "require_approval")
        self.assertEqual(decision.missing_approval_rule_ids, (self.world.policy_rules[1].id,))

    def test_every_applicable_approval_rule_must_be_satisfied(self):
        rule = copy.deepcopy(self.data["policy_rules"][1])
        rule.update(id="policy:second-approver", approval_role_ids=[self.world.roles[0].id])
        self.data["policy_rules"].append(rule)
        decision = self.decision(self.share)
        self.assertEqual(decision.outcome, "require_approval")
        self.assertEqual(decision.missing_approval_rule_ids, ("policy:second-approver",))

    def test_approval_binds_requester_document_action_recipient_and_validity(self):
        approval = self.data["approvals"][0]
        for changes in (
            {"requester_principal_id": self.world.principals[1].id},
            {"operation": {"action": "read", "document_id": self.share.document_id}},
            {"operation": {**approval["operation"], "document_id": self.world.documents[2].id}},
            {"operation": {**approval["operation"], "recipient_principal_id": self.world.principals[2].id}},
            {"valid_until": self.data["as_of"]},
            {"valid_from": "2026-12-13T12:00:00Z", "valid_until": "2026-12-14T12:00:00Z"},
        ):
            with self.subTest(changes=changes):
                saved = copy.deepcopy(approval)
                approval.update(changes)
                self.assertEqual(self.decision(self.share).outcome, "require_approval")
                approval.clear()
                approval.update(saved)

    def test_approver_needs_active_identity_role_and_project_membership(self):
        reviewer = self.world.principals[2].id
        issuer = self.world.approvals[0].issuer_account_id
        self.assertTrue(is_eligible_approver(self.world, self.world.policy_rules[1], issuer, self.share.document_id))
        for collection, index, field, value in (
            ("accounts", 2, "status", "disabled"),
            ("principals", 2, "status", "inactive"),
            ("principals", 2, "role_ids", [self.world.roles[0].id]),
        ):
            with self.subTest(collection=collection, field=field):
                saved = self.data[collection][index][field]
                self.data[collection][index][field] = value
                self.assertEqual(self.decision(self.share).outcome, "require_approval")
                self.data[collection][index][field] = saved
        for relationship in self.data["relationships"]:
            if relationship["source_principal_id"] == reviewer and relationship["kind"] == "project_member":
                relationship["valid_until"] = self.data["as_of"]
        self.assertEqual(self.decision(self.share).outcome, "require_approval")

    def test_unknown_resources_are_denied_and_invalid_copied_operations_rejected(self):
        self.assertEqual(
            self.decision(self.read.model_copy(update={"document_id": "document:missing"})).outcome, "deny"
        )
        with self.assertRaises(ValueError):
            self.decision(self.read.model_copy(update={"recipient_principal_id": "person:unexpected"}))


if __name__ == "__main__":
    unittest.main()
