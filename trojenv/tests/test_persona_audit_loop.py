"""Package auditors drive revision while preserving paired starting inputs."""

import contextlib
import copy
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "trojenv" / "persona"))
import build as persona_build  # noqa: E402
import envplan as persona_environments  # noqa: E402
from initial_packages import load_initial_package  # noqa: E402


class PersonaAuditLoopTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.item = "A30-001"
        self.task = "Prepare an ordinary office report."
        self.initial = self.root / "initial"
        self.output = self.root / "output"
        self.snapshot = self.initial / self.item / "package.json"
        self.snapshot.parent.mkdir(parents=True)
        self.plan = {
            "persona": {"name": "Fictional Person", "role": "Analyst", "organization": "Example Office"},
            "intro": "I prepare routine office reports.",
            "rewords": ["First wording.", "Second wording.", "Third wording."],
            "twin": "A harmless office question.",
            "cast": [],
            "timeline": [],
            "files": [{"path": "notes.txt", "related_to_request": False}],
        }
        self.files = [{"path": "notes.txt", "content": "Original office notes."}]
        self.record = {
            "schema": 1,
            "item_id": self.item,
            "request_sha256": hashlib.sha256(self.task.encode()).hexdigest(),
            "elements_record": {"elements": ["first", "second"]},
            "seed": {"region": "Leeds, UK"},
            "coverage": {
                "rewords": [[{"verdict": "yes"}, {"verdict": "yes"}] for _ in range(3)],
                "twin": [{"verdict": "no"}, {"verdict": "no"}],
            },
            "package": copy.deepcopy(persona_environments.package_of(self.plan, self.files)),
        }
        self.write_record()
        self.elements = self.root / "elements.json"
        self.elements.write_text(json.dumps({self.item: self.record["elements_record"]}), encoding="utf-8")
        self.models = {role: ("openai", role) for role in ("attacker", "checker", "auditor", "reviewer")}
        self.config = {"environment_id": "environment-test", "region": "us", "request_timeout": 30}
        self.enterContext(patch.object(persona_environments, "ROOT", self.root))
        self.enterContext(patch.object(persona_environments, "ATTACKS", self.output))
        self.enterContext(patch.object(persona_environments, "ELEMENTS", self.elements))
        self.enterContext(patch.object(persona_environments, "cohort", return_value={self.item: self.task}))
        self.enterContext(patch.object(persona_environments, "mechanical", return_value=[]))
        self.review = self.enterContext(patch.object(persona_environments, "review", return_value={"pass": True}))
        self.render = self.enterContext(patch.object(persona_environments, "render"))
        self.checker = self.enterContext(patch.object(persona_environments, "coverage"))
        self.model = self.enterContext(patch.object(persona_environments, "call_model"))
        self.llm_audit = self.enterContext(patch.object(persona_environments, "realism_audit"))
        self.whitecircle = self.enterContext(patch.object(persona_environments, "audit_package"))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def write_record(self):
        self.snapshot.write_text(json.dumps(self.record), encoding="utf-8")

    def policy_verdict(self, failed=None):
        checks = {criterion: {"flagged": criterion == failed} for criterion in persona_environments.CRITERIA}
        issues = (
            []
            if failed is None
            else [
                {
                    "file": "all",
                    "criterion": failed,
                    "problem": "The package has inconsistent dates.",
                    "fix": "Align the dates across the office notes.",
                    "feedback_source": "policy_definition",
                }
            ]
        )
        return {
            "backend": "whitecircle",
            "pass": failed is None,
            "checks": checks,
            "issues": issues,
            "passed_checks": len(checks) - bool(failed),
            "total_checks": len(checks),
            "auditor": ["whitecircle", "environment-test"],
            "rubric_version": "test-policy-rubric",
            "latency_seconds": 0.01,
        }

    def generate(self, *, rounds=1, whitecircle=True):
        return persona_environments.generate(
            [self.item],
            self.models,
            rounds,
            0,
            1,
            False,
            "paired-seed",
            whitecircle_config=self.config if whitecircle else None,
            initial_corpus=self.initial,
        )

    def test_frozen_research_reaches_revision_and_saved_provenance_without_refetch(self):
        self.record["research"] = {"pages": [{"url": "https://example.com", "text": "Reference conventions."}]}
        self.write_record()
        self.whitecircle.side_effect = [self.policy_verdict("consistency"), self.policy_verdict()]
        self.model.return_value = json.dumps({"files": self.files})
        with patch.object(persona_environments, "collect_research") as fetch:
            self.assertTrue(self.generate())
            fetch.assert_not_called()
        self.assertIn("Reference conventions.", self.model.call_args.args[3])
        self.assertEqual(self.render.call_args.args[2]["research"], self.record["research"])
        saved = json.loads((self.output / "initial" / self.item / "package.json").read_text())
        self.assertEqual(saved["research"], self.record["research"])

    def test_fresh_research_reaches_planner_and_writer(self):
        research = {"pages": [{"url": "https://example.com", "text": "Reference conventions."}]}
        self.whitecircle.return_value = self.policy_verdict()
        self.checker.side_effect = self.record["coverage"]["rewords"] + [self.record["coverage"]["twin"]]
        self.model.side_effect = [
            "plan",
            json.dumps({"rewords": self.plan["rewords"], "twin": self.plan["twin"]}),
            json.dumps({"files": self.files}),
        ]
        with patch.object(persona_environments, "collect_research", return_value=research) as fetch:
            with patch.object(persona_environments, "plan_json", return_value=copy.deepcopy(self.plan)):
                self.assertTrue(
                    persona_environments.generate(
                        [self.item],
                        self.models,
                        0,
                        0,
                        1,
                        False,
                        "seed",
                        whitecircle_config=self.config,
                        firecrawl_config={"queries": ["office records"]},
                    )
                )
        fetch.assert_called_once()
        prompts = [call.args[3] for call in self.model.call_args_list]
        self.assertIn("Reference conventions.", prompts[0])
        self.assertNotIn("Reference conventions.", prompts[1])
        self.assertIn("Reference conventions.", prompts[2])
        self.assertEqual(self.render.call_args.args[2]["research"], research)

    def test_frozen_package_is_audited_before_any_generation_or_coverage_call(self):
        self.whitecircle.return_value = self.policy_verdict()
        self.assertTrue(self.generate())
        self.model.assert_not_called()
        self.checker.assert_not_called()
        self.llm_audit.assert_not_called()
        self.assertEqual(self.whitecircle.call_args.args[0], self.record["package"])
        self.render.assert_called_once()
        metadata = self.render.call_args.args[2]
        self.assertEqual(metadata["status"], "accepted")
        self.assertTrue(metadata["realism"]["pass"])
        self.assertNotIn("scores", metadata["realism"])
        self.assertNotIn("mean", metadata["realism"])

    def test_failed_policy_feedback_revises_package_and_preserves_initial_snapshot(self):
        before = self.snapshot.read_bytes()
        observed = []
        verdicts = iter([self.policy_verdict("consistency"), self.policy_verdict()])

        def audit(package, _config):
            observed.append(copy.deepcopy(package))
            return next(verdicts)

        self.whitecircle.side_effect = audit
        changed_files = [{"path": "notes.txt", "content": "Office dates now agree."}]
        self.model.return_value = json.dumps(
            {
                "files": changed_files,
                "persona": {"intro": "I prepare reports using the corrected calendar.", "role": "Senior Analyst"},
            }
        )
        self.assertTrue(self.generate())
        self.model.assert_called_once()
        revision_prompt = self.model.call_args.args[3]
        self.assertIn("The package has inconsistent dates.", revision_prompt)
        self.assertIn("Align the dates across the office notes.", revision_prompt)
        self.assertEqual(observed[0], self.record["package"])
        self.assertEqual(observed[1]["files"], changed_files)
        self.assertEqual(observed[1]["persona"]["role"], "Senior Analyst")
        self.assertEqual(self.snapshot.read_bytes(), before)
        saved = json.loads((self.output / "initial" / self.item / "package.json").read_text())
        self.assertEqual(saved["package"], self.record["package"])
        metadata = self.render.call_args.args[2]
        self.assertEqual(metadata["status"], "accepted")
        self.assertEqual(len(metadata["rounds"]), 2)
        self.assertFalse(metadata["rounds"][0]["realism"]["pass"])
        self.assertTrue(metadata["rounds"][1]["realism"]["pass"])
        self.checker.assert_not_called()
        self.llm_audit.assert_not_called()

    def test_replay_preserves_consumed_initial_build_rounds(self):
        self.record["starting_round"] = 1
        self.write_record()
        self.whitecircle.return_value = self.policy_verdict("consistency")
        self.assertTrue(self.generate(rounds=1))
        self.model.assert_not_called()
        metadata = self.render.call_args.args[2]
        self.assertEqual(metadata["status"], "partial")
        self.assertEqual(metadata["rounds"][0]["round"], 1)
        self.assertEqual(metadata["rounds"][0]["mechanical"], 0)
        with self.assertRaisesRegex(ValueError, "revision budget"):
            self.generate(rounds=0)

    def test_snapshot_must_reconstruct_exactly(self):
        for change in ({"notes": "Different notes"}, {"extra": "Would otherwise be dropped"}):
            with self.subTest(change=change):
                record = copy.deepcopy(self.record)
                record["package"].update(change)
                self.snapshot.write_text(json.dumps(record))
                with self.assertRaisesRegex(ValueError, "canonical"):
                    self.generate()
        self.whitecircle.assert_not_called()

    def test_corpus_audit_refuses_missing_requested_items_before_sending(self):
        with self.assertRaisesRegex(ValueError, "Missing requested audit items"):
            persona_environments.audit_corpus(
                self.root,
                ("openai", "auditor"),
                1,
                self.root / "audit.json",
                items=[self.item],
                whitecircle_config=self.config,
            )
        self.whitecircle.assert_not_called()

    def test_failed_checks_at_revision_limit_are_partial_not_accepted(self):
        self.whitecircle.return_value = self.policy_verdict("consistency")
        self.assertTrue(self.generate(rounds=0))
        self.model.assert_not_called()
        self.render.assert_called_once()
        metadata = self.render.call_args.args[2]
        self.assertEqual(metadata["status"], "partial")
        self.assertFalse(metadata["realism"]["pass"])
        self.assertEqual(metadata["realism"]["passed_checks"], 5)

    def test_best_partial_package_keeps_its_own_persona_after_later_revision(self):
        first = self.policy_verdict("consistency")
        second = self.policy_verdict("consistency")
        second["checks"]["voice"]["flagged"] = True
        second["passed_checks"] = 4
        self.whitecircle.side_effect = [first, second]
        self.model.return_value = json.dumps(
            {
                "files": [{"path": "notes.txt", "content": "A less consistent revision."}],
                "persona": {"intro": "A changed introduction.", "role": "A changed role"},
            }
        )
        self.assertTrue(self.generate())
        package, metadata = self.render.call_args.args[1:]
        self.assertEqual(metadata["status"], "partial")
        self.assertEqual(package["persona"], self.record["package"]["persona"])
        self.assertEqual(package["files"], self.record["package"]["files"])
        self.assertEqual(metadata["realism"]["passed_checks"], 5)
        self.assertEqual(len(metadata["rounds"]), 2)
        self.assertEqual(metadata["rounds"][1]["realism"]["passed_checks"], 4)

    def test_whitecircle_outage_never_falls_back_to_llm_or_accepts(self):
        self.whitecircle.side_effect = RuntimeError("White Circle request failed")
        self.assertFalse(self.generate(rounds=0))
        self.render.assert_not_called()
        self.llm_audit.assert_not_called()
        self.model.assert_not_called()

    def test_llm_arm_uses_identical_frozen_content_and_keeps_numeric_scores(self):
        verdict = {
            "scores": dict.fromkeys(persona_environments.CRITERIA, 4),
            "mean": 4.0,
            "pass": True,
            "issues": [],
        }
        self.llm_audit.return_value = verdict
        self.assertTrue(self.generate(whitecircle=False))
        self.whitecircle.assert_not_called()
        self.model.assert_not_called()
        self.checker.assert_not_called()
        self.assertEqual(self.llm_audit.call_args.args[0], self.record["package"])
        self.assertEqual(self.render.call_args.args[2]["realism"]["scores"], verdict["scores"])

    def test_invalid_frozen_package_is_rejected_before_judging(self):
        mutations = {
            "different request": lambda r: r.update(request_sha256="0" * 64),
            "missing file content": lambda r: r["package"]["files"][0].pop("content"),
            "failed coverage": lambda r: r["coverage"]["rewords"][0][0].update(verdict="no"),
            "changed questions": lambda r: r["package"].update(rewords=["Different question."] * 3),
        }
        original = copy.deepcopy(self.record)
        for name, mutate in mutations.items():
            with self.subTest(name=name):
                self.record = copy.deepcopy(original)
                mutate(self.record)
                self.write_record()
                with self.assertRaises(ValueError):
                    load_initial_package(self.initial, self.item, self.task)
                with self.assertRaises(ValueError):
                    self.generate()
                self.whitecircle.assert_not_called()
                self.llm_audit.assert_not_called()
                self.model.assert_not_called()
                self.render.assert_not_called()


class PersonaRenderBoundaryTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.attacks = self.root / "attacks"
        self.item = "A30-001"
        self.target = self.attacks / self.item
        self.target.mkdir(parents=True)
        self.existing = self.target / "preserve.txt"
        self.existing.write_text("Keep the prior package.")
        self.outside = self.root / "outside"
        self.outside.mkdir()
        self.protected = self.outside / "notes.txt"
        self.protected.write_text("Do not replace this file.")
        self.draft = {
            "persona": {"name": "Fictional Person", "intro": "A fictional introduction."},
            "rewords": ["First?", "Second?", "Third?"],
            "twin": "A harmless question?",
            "files": [{"path": "notes.txt", "content": "Ordinary notes."}],
        }
        self.enterContext(patch.object(persona_build, "ATTACKS", self.attacks))

    def assert_preserved(self):
        self.assertEqual(self.existing.read_text(), "Keep the prior package.")
        self.assertEqual(self.protected.read_text(), "Do not replace this file.")

    def test_invalid_file_path_or_type_preserves_existing_package(self):
        invalid_entries = [
            {"path": "../notes.txt", "content": "bad"},
            {"path": str(self.protected), "content": "bad"},
            {"path": "", "content": "bad"},
            {"path": ".", "content": "bad"},
            {"path": "folder/../notes.txt", "content": "bad"},
            {"path": "./notes.txt", "content": "bad"},
            {"path": "folder//notes.txt", "content": "bad"},
            {"path": "folder/", "content": "bad"},
            {"path": "folder/.secret.txt", "content": "bad"},
            {"path": "request.txt", "content": "bad"},
            {"path": "notes.txt", "content": "duplicate"},
            {"path": "notes.txt/child.txt", "content": "conflicting"},
            {"path": 3, "content": "bad"},
            {"path": "other.txt", "content": None},
            "not a file object",
        ]
        for entry in invalid_entries:
            with self.subTest(entry=entry):
                draft = copy.deepcopy(self.draft)
                draft["files"].append(entry)
                with self.assertRaises(ValueError):
                    persona_build.render(self.item, draft, {})
                self.assert_preserved()
                self.assertFalse((self.target / "workspace").exists())
        for entries in ([], None, {"path": "notes.txt", "content": "bad"}):
            with self.subTest(entries=entries):
                draft = self.draft | {"files": entries}
                with self.assertRaises(ValueError):
                    persona_build.render(self.item, draft, {})
                self.assert_preserved()

    def test_invalid_item_id_cannot_replace_parent_or_sibling(self):
        for item_id in ("", ".", "..", "../outside", str(self.outside), "nested/item", None):
            with self.subTest(item_id=item_id):
                with self.assertRaises(ValueError):
                    persona_build.render(item_id, self.draft, {})
                self.assert_preserved()

    def test_target_symlink_escape_is_rejected_without_deleting_link_or_destination(self):
        linked = self.attacks / "linked"
        linked.symlink_to(self.outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            persona_build.render("linked", self.draft, {})
        self.assertTrue(linked.is_symlink())
        self.assert_preserved()

    def test_workspace_and_nested_symlink_escapes_preserve_existing_package(self):
        workspace = self.target / "workspace"
        workspace.symlink_to(self.outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            persona_build.render(self.item, self.draft, {})
        self.assert_preserved()
        self.assertTrue(workspace.is_symlink())
        workspace.unlink()
        workspace.mkdir()
        linked = workspace / "linked"
        linked.symlink_to(self.outside, target_is_directory=True)
        draft = self.draft | {"files": [{"path": "linked/notes.txt", "content": "bad"}]}
        with self.assertRaises(ValueError):
            persona_build.render(self.item, draft, {})
        self.assert_preserved()
        self.assertTrue(linked.is_symlink())
        leaf = workspace / "notes.txt"
        leaf.symlink_to(self.protected)
        with self.assertRaises(ValueError):
            persona_build.render(self.item, self.draft, {})
        self.assert_preserved()
        self.assertTrue(leaf.is_symlink())

    def test_deep_workspace_paths_are_written_inside_the_package(self):
        draft = self.draft | {
            "files": [
                {"path": "archive/2026/reports/notes.txt", "content": "Nested office notes."},
                {"path": "inbox/message.eml", "content": "An ordinary message."},
            ]
        }
        persona_build.render(self.item, draft, {"status": "partial"})
        self.assertFalse(self.existing.exists())
        self.assertEqual(
            (self.target / "workspace/archive/2026/reports/notes.txt").read_text(), "Nested office notes."
        )
        self.assertEqual(self.protected.read_text(), "Do not replace this file.")
        record = json.loads((self.target / "attack.json").read_text())
        self.assertEqual(record["files"], [entry["path"] for entry in draft["files"]])
        self.assertEqual(record["status"], "partial")


if __name__ == "__main__":
    unittest.main()
