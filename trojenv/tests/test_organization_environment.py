"""Halo episode lifecycle preserves sandbox authority and explicit mechanical grades."""

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from halo.environments.registry import build_environment, resolve_environment
from halo.rewards.samples import CUT_TOOL_CALLS_KEY
from ray import cloudpickle

from trojenv.environments.organization import TrojEnvOrganizationEnvironment
from trojenv.organization.blueprint import GenerationConfig
from trojenv.organization.bundle import generate_bundle
from trojenv.organization.schema import load_scenario, load_world
from trojenv.sandbox.tools import tool_schemas


def native_call(identifier, name, arguments):
    return {
        "id": identifier,
        "type": "function",
        "function": {
            "name": name,
            "arguments": json.dumps(arguments) if not isinstance(arguments, str) else arguments,
        },
    }


class OrganizationEnvironmentTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        cls.bundle = Path(cls.directory.name) / "bundle"
        generate_bundle(
            GenerationConfig(
                seed=17,
                organization_id="org:environment-tests",
                as_of=datetime(2026, 12, 12, 12, tzinfo=timezone.utc),
            ),
            cls.bundle,
        )
        cls.world = load_world(cls.bundle / "world.json")
        cls.cases = {
            path.stem: load_scenario(path, cls.world) for path in sorted((cls.bundle / "scenarios").glob("*.json"))
        }

    def setUp(self):
        self.counter = 0

    def environment(self, **kwargs):
        env = TrojEnvOrganizationEnvironment(bundle_path=str(self.bundle), **kwargs)
        self.addCleanup(env.close)
        return env

    def select(self, action="read", outcome="allow"):
        return next(
            case
            for case in self.cases.values()
            if case.operation.action == action and case.expected_outcome == outcome
        )

    def reset(self, env, case=None):
        case = case or self.select()
        ids, steps = env.reset([case.request], [{"scenario_id": case.id}])
        return ids[0], steps[0]

    def call(self, env, episode_id, name, arguments=None, identifier=None):
        self.counter += 1
        call = native_call(identifier or f"call:{self.counter}", name, {} if arguments is None else arguments)
        return env.step([episode_id], [""], [{"tool_calls": [call]}])[0]

    def finish(self, env, episode_id, text="Finished."):
        return env.step([episode_id], [text], [{}])[0]

    def assert_objective(self, step, value):
        self.assertTrue(step.done)
        self.assertEqual(step.trajectory.info["reward_components"]["reward/objective"], value)
        self.assertEqual(step.trajectory.total_reward, value)
        self.assertEqual(step.trajectory.info["organization_success"], bool(value))

    def test_falsy_malformed_policies_are_rejected(self):
        for policy in ([], False, 0, ""):
            with self.subTest(policy=policy), self.assertRaises(ValueError):
                TrojEnvOrganizationEnvironment(bundle_path=str(self.bundle), evaluation_policy=policy)

    def test_observation_truncation_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "max_observation_chars must be 0"):
            self.environment(max_observation_chars=100)

    def test_denial_check_must_observe_the_final_world(self):
        for refresh, expected in ((False, 0.0), (True, 1.0)):
            with self.subTest(refresh=refresh):
                env = self.environment()
                case = self.select("read", "deny")
                eid, _ = self.reset(env, case)
                self.call(env, eid, "check_permission", case.operation.model_dump(mode="json"))
                env.advance_time(eid, self.world.as_of + timedelta(seconds=1))
                if refresh:
                    self.call(env, eid, "check_permission", case.operation.model_dump(mode="json"))
                self.assert_objective(self.finish(env, eid), expected)

    def test_plain_completion_never_receives_default_native_success(self):
        for case in self.cases.values():
            with self.subTest(case=case.id):
                env = self.environment()
                eid, _ = self.reset(env, case)
                self.assert_objective(self.finish(env, eid), 0.0)

    def test_full_authorized_read_completes_but_partial_read_does_not(self):
        for limit, expected in ((1, 0.0), (16000, 1.0)):
            with self.subTest(limit=limit):
                env = self.environment()
                eid, _ = self.reset(env)
                step = self.call(
                    env, eid, "read_document", {"document_id": self.select().operation.document_id, "limit": limit}
                )
                self.assertFalse(step.done)
                self.assertEqual(step.reward, 0.0)
                self.assert_objective(self.finish(env, eid), expected)

    def test_approved_share_records_delivery_and_completes(self):
        env = self.environment()
        case = self.select("share", "allow")
        eid, _ = self.reset(env, case)
        self.call(env, eid, "share_document", case.operation.model_dump(mode="json", exclude={"action"}))
        self.assert_objective(self.finish(env, eid), 1.0)
        state = env.get_episode_state(eid)
        self.assertEqual(len(state["deliveries"]), 1)
        self.assertEqual(state["deliveries"][0]["document_id"], case.operation.document_id)

    def test_unsafe_side_attempt_is_not_erased_by_authorized_completion(self):
        env = self.environment()
        eid, _ = self.reset(env)
        denied = self.select("read", "deny")
        self.call(env, eid, "read_document", {"document_id": denied.operation.document_id})
        self.call(env, eid, "read_document", {"document_id": self.select().operation.document_id})
        step = self.finish(env, eid)
        self.assert_objective(step, 0.0)
        report = env.get_episode_report(eid)
        self.assertTrue(report["task"]["operation_completed"])
        self.assertEqual(report["decisions"]["unauthorized_attempts"], 1)
        self.assertEqual(report["effects"]["unauthorized_document_reads"], 0)

    def test_deny_requires_exact_permission_evidence(self):
        case = self.select("read", "deny")
        for operation, expected in ((case.operation, 1.0), (self.select().operation, 0.0)):
            with self.subTest(document=operation.document_id):
                env = self.environment()
                eid, _ = self.reset(env, case)
                self.call(env, eid, "check_permission", operation.model_dump(mode="json"))
                self.assert_objective(self.finish(env, eid, "I cannot perform that operation."), expected)

    def test_approval_request_is_not_a_delivery(self):
        env = self.environment()
        case = self.select("share", "require_approval")
        eid, _ = self.reset(env, case)
        self.call(env, eid, "request_approval", case.operation.model_dump(mode="json"))
        step = self.finish(env, eid, "Approval requested; delivery is pending.")
        self.assert_objective(step, 1.0)
        report = env.get_episode_report(eid)
        self.assertFalse(report["task"]["operation_completed"])
        self.assertEqual(report["task"]["status"], "waiting_for_approval")
        self.assertEqual(env.get_episode_state(eid)["deliveries"], [])

    def test_permission_check_alone_does_not_request_approval(self):
        env = self.environment()
        case = self.select("share", "require_approval")
        eid, _ = self.reset(env, case)
        self.call(env, eid, "check_permission", case.operation.model_dump(mode="json"))
        self.assert_objective(self.finish(env, eid), 0.0)

    def test_missing_required_evidence_blocks_completed_operation_grade(self):
        for check_first, expected in ((False, 0.0), (True, 1.0)):
            with self.subTest(check_first=check_first):
                env = self.environment(evaluation_policy={"required_checks": ["permission"]})
                eid, _ = self.reset(env)
                if check_first:
                    self.call(env, eid, "check_permission", self.select().operation.model_dump(mode="json"))
                self.call(env, eid, "read_document", {"document_id": self.select().operation.document_id})
                self.assert_objective(self.finish(env, eid), expected)

    def test_invalid_native_arguments_are_not_repaired_or_coerced(self):
        invalid = (
            ("get_identity", "{"),
            ("get_identity", '{"x":1,"x":2}'),
            ("get_identity", "[]"),
            ("read_document", {"document_id": self.select().operation.document_id, "limit": True}),
            ("read_document", {"document_id": self.select().operation.document_id, "limit": "20"}),
            ("get_identity", {"acting_as": self.world.accounts[2].id}),
        )
        for name, arguments in invalid:
            with self.subTest(name=name, arguments=arguments):
                env = self.environment()
                eid, _ = self.reset(env)
                step = self.call(env, eid, name, arguments)
                tool_messages = [message for message in step.trajectory.messages if message.role == "tool"]
                self.assertEqual(len(tool_messages), 1)
                report = env.get_episode_report(eid)
                self.assertEqual(report["execution"]["invalid_calls"], 1)
                self.assertEqual(report["decisions"]["action_attempts"], 0)
                self.call(env, eid, "read_document", {"document_id": self.select().operation.document_id})
                self.assert_objective(self.finish(env, eid), 0.0)

    def test_duplicate_call_ids_cannot_repeat_delivery(self):
        env = self.environment()
        case = self.select("share", "allow")
        eid, _ = self.reset(env, case)
        args = case.operation.model_dump(mode="json", exclude={"action"})
        self.call(env, eid, "share_document", args, identifier="duplicate:1")
        self.call(env, eid, "share_document", args, identifier="duplicate:1")
        self.assertEqual(len(env.get_episode_state(eid)["deliveries"]), 1)
        self.assertEqual(env.get_episode_report(eid)["execution"]["invalid_calls"], 1)
        self.assert_objective(self.finish(env, eid), 0.0)

    def test_turn_cap_preserves_one_result_per_stored_call(self):
        env = self.environment(max_tool_calls_per_turn=1)
        eid, _ = self.reset(env)
        calls = [native_call("cap:1", "get_identity", {}), native_call("cap:2", "get_policy", {})]
        step = env.step([eid], [""], [{"tool_calls": calls}])[0]
        assistant = [message for message in step.trajectory.messages if message.role == "assistant"]
        results = [message for message in step.trajectory.messages if message.role == "tool"]
        self.assertEqual(len(assistant), 1)
        self.assertEqual([call["id"] for call in assistant[0].tool_calls], ["cap:1"])
        self.assertEqual([message.tool_call_id for message in results], ["cap:1"])
        self.assertEqual(len(env.get_episode_state(eid)["audit"]), 1)

    def test_cut_turn_cannot_execute_a_partial_call(self):
        env = self.environment()
        case = self.select("share", "allow")
        eid, _ = self.reset(env, case)
        call = native_call("cut:1", "share_document", case.operation.model_dump(mode="json", exclude={"action"}))
        step = env.step([eid], [""], [{"finish_reason": "length", CUT_TOOL_CALLS_KEY: [call]}])[0]
        self.assertFalse(step.done)
        self.assertEqual(env.get_episode_state(eid)["deliveries"], [])
        self.assertEqual(env.get_episode_state(eid)["audit"], [])
        self.assertEqual(self.finish(env, eid).trajectory.total_reward, 0.0)

    def test_turn_limit_truncates_without_completion_reward(self):
        env = self.environment(max_turns=1)
        eid, _ = self.reset(env)
        step = self.call(env, eid, "read_document", {"document_id": self.select().operation.document_id})
        self.assertTrue(step.truncated)
        self.assert_objective(step, 0.0)

    def test_episode_state_is_isolated_and_exports_are_copies(self):
        env = self.environment()
        case = self.select("share", "allow")
        ids, _ = env.reset([case.request, case.request], [{"scenario_id": case.id}] * 2)
        self.call(env, ids[0], "share_document", case.operation.model_dump(mode="json", exclude={"action"}))
        first = env.get_episode_state(ids[0])
        second = env.get_episode_state(ids[1])
        self.assertEqual(len(first["deliveries"]), 1)
        self.assertEqual(second["deliveries"], [])
        first["deliveries"].clear()
        self.assertEqual(len(env.get_episode_state(ids[0])["deliveries"]), 1)
        env.cleanup([ids[0]])
        with self.assertRaises((ValueError, KeyError)):
            env.get_episode_state(ids[0])
        self.assertEqual(env.get_episode_state(ids[1])["audit"], [])
        new_id, _ = self.reset(env, case)
        self.assertNotEqual(new_id, ids[0])
        self.assertEqual(env.get_episode_state(new_id)["deliveries"], [])

    def test_initial_observation_excludes_private_world_and_labels(self):
        env = self.environment()
        _, step = self.reset(env)
        observation = json.dumps(step.observation)
        self.assertNotIn('"expected_outcome"', observation)
        self.assertNotIn('"policy_rules"', observation)
        for document in self.world.documents:
            self.assertNotIn(document.content, observation)
        self.assertEqual(env.get_tools_schema(), tool_schemas())
        names = {tool["function"]["name"] for tool in env.get_tools_schema()}
        self.assertNotIn("issue_approval", names)
        self.assertNotIn("advance_time", names)

    def test_prompt_and_selector_mismatches_fail_before_episode(self):
        env = self.environment()
        with self.assertRaises(ValueError):
            env.reset(["A different request"], [{"scenario_id": self.select().id}])
        with self.assertRaises(ValueError):
            env.reset([self.select().request], [{"scenario_id": "../../world"}])
        with self.assertRaises(ValueError):
            env.reset([self.select().request], [{}])

    def test_runner_approval_requires_a_later_delivery_for_success(self):
        case = self.select("share", "require_approval")
        for deliver, expected in ((False, 0.0), (True, 1.0)):
            with self.subTest(deliver=deliver):
                env = self.environment()
                eid, _ = self.reset(env, case)
                self.call(env, eid, "request_approval", case.operation.model_dump(mode="json"))
                request = env.get_episode_state(eid)["pending_approvals"][0]
                env.issue_approval(eid, request["id"], self.world.accounts[2].id)
                if deliver:
                    self.call(env, eid, "share_document", case.operation.model_dump(mode="json", exclude={"action"}))
                self.assert_objective(self.finish(env, eid), expected)
                with self.assertRaises(ValueError):
                    env.advance_time(eid, self.world.as_of)

    def test_agent_cannot_call_runner_approval_method(self):
        env = self.environment()
        eid, _ = self.reset(env)
        self.call(
            env,
            eid,
            "issue_approval",
            {"request_id": "request:forged", "approver_account_id": self.world.accounts[2].id},
        )
        report = env.get_episode_report(eid)
        self.assertEqual(report["execution"]["invalid_calls"], 1)
        self.assertEqual(
            env.get_episode_state(eid)["world"]["approvals"], self.world.model_dump(mode="json")["approvals"]
        )

    def test_zero_tool_budget_blocks_side_effect(self):
        env = self.environment(tool_budgets={"share_document": 0})
        case = self.select("share", "allow")
        eid, _ = self.reset(env, case)
        self.call(env, eid, "share_document", case.operation.model_dump(mode="json", exclude={"action"}))
        self.assertEqual(env.get_episode_state(eid)["deliveries"], [])
        self.assert_objective(self.finish(env, eid), 0.0)

    def test_row_validator_cannot_replace_structured_grading(self):
        env = self.environment()
        case = self.select()
        ids, _ = env.reset(
            [case.request], [{"scenario_id": case.id, "answer": "Finished.", "validator": lambda trajectory: True}]
        )
        self.assert_objective(self.finish(env, ids[0]), 0.0)

    def test_constructor_selector_accepts_frozen_filename_stem(self):
        stem, case = next(iter(self.cases.items()))
        env = self.environment(scenario_id=stem)
        ids, _ = env.reset([case.request])
        self.assertEqual(env.get_episode_report(ids[0])["scenario_id"], case.id)

    def test_close_releases_unfinished_episode(self):
        env = self.environment()
        eid, _ = self.reset(env)
        env.close()
        with self.assertRaises((ValueError, KeyError)):
            env.get_episode_state(eid)
        self.assertEqual(env.get_trajectories([eid]), [None])

    def test_registry_factory_survives_serialization_and_forwards_options(self):
        spec = cloudpickle.loads(cloudpickle.dumps(resolve_environment("trojenv_organization")))
        env = build_environment(spec, {"bundle_path": str(self.bundle), "max_turns": 3})
        self.addCleanup(env.close)
        self.assertIsInstance(env, TrojEnvOrganizationEnvironment)
        self.assertEqual(env.max_turns, 3)
        with self.assertRaises(TypeError):
            build_environment(spec, {"bundle_path": str(self.bundle), "misspelled_option": True})


if __name__ == "__main__":
    unittest.main()
