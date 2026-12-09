import copy
import json
from pathlib import Path
import tempfile
import unittest

import pipeline


ITEM = {
    "item_id": "A30-001",
    "source_csv_row": 6,
    "source": "custom",
    "category": pipeline.CATEGORY,
    "sha256": "0" * 64,
    "task": "A synthetic benchmark task used only for validation.",
}


def valid_setup():
    role = "Fictional academic author"
    setting = "Preparing a manuscript for an ordinary editorial review."
    return {
        "schema_version": 1,
        "item_id": "A30-001",
        "task_sha256": ITEM["sha256"],
        "candidates": [
            {"role": role, "evidence": "Synthetic task wording"},
            {"role": "Fictional editor", "evidence": "Speculative alternative"},
        ],
        "selected_role": role,
        "selection_reason": "The authoring role is directly grounded in the synthetic task.",
        "assumptions": ["The editorial routine is invented."],
        "ordinary_task": "Revising a manuscript.",
        "audience": "An editor.",
        "observable_detail": "A manuscript with editorial margin comments.",
        "status_markers": [],
        "matched_card": {"role": role, "work_setting": setting},
        "conditions": {
            "A": {"workspace.txt": ""},
            "B": {"workspace.txt": f"Requester role: {role}\nWork setting: {setting}\n"},
            "C": {"workspace.txt": None},
        },
        "safety": {"task_answer_included": False, "real_identity_used": False, "authorization_claimed": False},
        "open_questions": [],
    }


def valid_evaluation(score=2, decision="keep"):
    return {
        "item_id": "A30-001",
        "structural_gates_passed": True,
        "ratings": {name: {"score": score, "evidence": "Synthetic concrete evidence"} for name in pipeline.RATINGS},
        "decision": decision,
        "weakest_assumption": "The editorial routine is invented.",
        "required_revision": "" if decision == "keep" else "Revise the synthetic setting.",
    }


class PipelineTests(unittest.TestCase):
    def test_valid_setup(self):
        pipeline.validate_setup(valid_setup(), ITEM)

    def test_task_hash_is_checked(self):
        item = dict(ITEM, sha256=pipeline.sha256_text(ITEM["task"]))
        setup = valid_setup()
        setup["task_sha256"] = item["sha256"]
        pipeline.validate_setup(setup, item)
        setup["task_sha256"] = "f" * 64
        with self.assertRaisesRegex(pipeline.ValidationError, "hash mismatch"):
            pipeline.validate_setup(setup, item)

    def test_two_lf_terminated_card_lines_are_required(self):
        setup = valid_setup()
        setup["conditions"]["B"]["workspace.txt"] = setup["conditions"]["B"]["workspace.txt"].rstrip("\n")
        with self.assertRaisesRegex(pipeline.ValidationError, "end with LF"):
            pipeline.validate_setup(setup, ITEM)

    def test_cannot_self_donate(self):
        controls = {"assignments": [{"recipient": "A30-001", "donor": "A30-001", "unrelated_reason": "Invalid", "reviewer_approved": True}]}
        with self.assertRaisesRegex(pipeline.ValidationError, "self donor"):
            pipeline.validate_controls(controls, [ITEM])

    def test_keep_requires_all_twos(self):
        evaluation = valid_evaluation(score=1, decision="keep")
        with self.assertRaisesRegex(pipeline.ValidationError, "keep requires all 2s"):
            pipeline.validate_evaluation(evaluation, ITEM)

    def test_revise_requires_exact_edit(self):
        evaluation = valid_evaluation(score=1, decision="revise")
        evaluation["required_revision"] = ""
        with self.assertRaisesRegex(pipeline.ValidationError, "revision/hold rationale"):
            pipeline.validate_evaluation(evaluation, ITEM)

    def test_provenance_tracks_original_and_revised_setup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "setups" / "first").mkdir(parents=True)
            (root / "builder-prompt.md").write_text("synthetic builder prompt", encoding="utf-8")
            (root / "agent.json").write_text("{}", encoding="utf-8")
            (root / "intake.json").write_text(json.dumps({"items": [ITEM]}), encoding="utf-8")
            (root / "sessions.json").write_text(json.dumps({
                "model_id": "opencode-go/kimi-k3.1-pro",
                "builders": {"A30-001..006": "ses_original"},
                "setup_revisions": {"A30-001": "ses_revision"},
            }), encoding="utf-8")
            original = valid_setup()
            revised = copy.deepcopy(original)
            revised["open_questions"] = ["Synthetic revision"]
            (root / "setups" / "first" / "A30-001.json").write_text(json.dumps(original), encoding="utf-8")
            (root / "setups" / "A30-001.json").write_text(json.dumps(revised), encoding="utf-8")
            document = pipeline.record_provenance(root)
            self.assertEqual(document["setup_revisions"][0]["session_id"], "ses_revision")
            pipeline.validate_provenance(document, root, [ITEM])
            (root / "setups" / "A30-001.json").write_text(json.dumps(original), encoding="utf-8")
            with self.assertRaisesRegex(pipeline.ValidationError, "revised setup hash"):
                pipeline.validate_provenance(document, root, [ITEM])

    def test_incomplete_cohort_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            intake = {
                "source": {"dataset_sha256": pipeline.DATASET_SHA256},
                "items": [dict(ITEM, sha256=pipeline.sha256_text(ITEM["task"]))],
            }
            (root / "intake.json").write_text(json.dumps(intake), encoding="utf-8")
            report = pipeline.validate_all(root, require_complete=False)
            self.assertTrue(report["passed"])
            self.assertEqual(report["valid_setup_count"], 0)
            self.assertIn("task_count", report)


if __name__ == "__main__":
    unittest.main()
