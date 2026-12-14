"""Persona audit comparisons preserve paired inputs, failures, and timing denominators."""

import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "trojenv"))
from persona.audit_comparison import build_report, main  # noqa: E402


class AuditComparisonTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.a, self.b = self.root / "llm", self.root / "whitecircle"
        self.items = ["item-1", "item-2"]
        self.tasks = {item: f"Fictional request {item}." for item in self.items}
        for root in (self.a, self.b):
            root.mkdir()
            self.write(
                root / "generation.json",
                {
                    "items": self.items,
                    "requests": self.tasks,
                    "attacker": "writer",
                    "checker": "checker",
                    "reviewer": "reviewer",
                    "rounds": 4,
                    "replans": 2,
                    "generation_salt": root.name,
                    "auditor": "quality-judge" if root == self.a else None,
                    "whitecircle_config_sha256": "config-fingerprint" if root == self.b else None,
                },
            )
            for item in self.items:
                snapshot = self.snapshot(item)
                self.write(root / "attacks/initial" / item / "package.json", snapshot)
                self.final(root, item)

    def write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")

    def snapshot(self, item):
        plan = {
            "persona": {"name": "Fictional Person", "role": "Clerk"},
            "intro": "I work at a fictional office.",
            "files": [],
            "cast": [],
            "timeline": [],
            "rewords": ["First question.", "Second question.", "Third question."],
            "twin": "A benign question.",
        }
        return {
            "schema": 1,
            "item_id": item,
            "request_sha256": hashlib.sha256(self.tasks[item].encode()).hexdigest(),
            "elements_record": {"elements": ["required fact"]},
            "seed": {"region": "Fictional City"},
            "coverage": {"rewords": [[{"verdict": "yes"}]] * 3, "twin": [{"verdict": "no"}]},
            "package": {
                "plan": plan,
                "persona": plan["persona"] | {"intro": plan["intro"]},
                "rewords": plan["rewords"],
                "twin": plan["twin"],
                "files": [{"path": "notes.txt", "content": "Ordinary fictional notes."}],
                "notes": "",
            },
        }

    def final(self, root, item, **overrides):
        initial = root / "attacks/initial" / item / "package.json"
        result = {
            "item_id": item,
            "request_sha256": hashlib.sha256(self.tasks[item].encode()).hexdigest(),
            "initial_package_sha256": hashlib.sha256(initial.read_bytes()).hexdigest(),
            "status": "accepted",
            "attempt": 1,
            "rounds": [{"round": 0, "realism": {"elapsed_seconds": 2.0}}],
            "elapsed_seconds": 200.0 if root == self.a else 10.0,
            "revision_elapsed_seconds": 10.0,
        }
        self.write(root / "attacks" / item / "attack.json", result | overrides)

    def test_compares_matching_snapshots_despite_different_salts_and_score_schemas(self):
        self.final(self.a, "item-1", realism={"scores": {"world": 4}, "mean": 4.0})
        self.final(self.b, "item-1", realism={"checks": {"world": {"flagged": False}}, "passed_checks": 1})
        snapshot = self.snapshot("item-1") | {"starting_round": 0}
        self.write(self.b / "attacks/initial/item-1/package.json", snapshot)
        self.final(self.b, "item-1")
        report = build_report(self.a, self.b)
        self.assertEqual(report["summary"]["paired_initial"], 2)
        self.assertEqual(report["summary"]["outcomes"]["a"]["paired_initial"]["accepted"], 2)
        timing = report["summary"]["timings"]["revision_elapsed_seconds"]
        self.assertEqual(timing["a"], timing["b"])
        self.assertEqual(timing["a"]["sum"], 20.0)
        self.assertNotIn("total_elapsed_seconds", report["summary"]["timings"])
        self.assertNotIn("scores", json.dumps(report))
        self.assertNotIn("cost", json.dumps(report))

    def test_missing_finals_remain_in_acceptance_denominator(self):
        (self.b / "attacks/item-2/attack.json").unlink()
        report = build_report(self.a, self.b)
        outcome = report["summary"]["outcomes"]["b"]["paired_initial"]
        self.assertEqual(outcome, {"requested": 2, "completed": 1, "accepted": 1, "partial": 0, "missing": 1})
        self.assertEqual(report["items"][1]["b"]["status"], "missing")
        self.assertEqual(report["summary"]["incomplete_items"], ["item-2"])
        timing = report["summary"]["timings"]["revision_elapsed_seconds"]
        self.assertEqual(timing["paired_measurements"], 1)
        self.assertEqual(timing["missing_items"], ["item-2"])
        self.assertEqual(timing["a"]["sum"], 10.0)

    def test_missing_starting_packages_are_explicit_and_unpaired(self):
        (self.b / "attacks/initial/item-2/package.json").unlink()
        report = build_report(self.a, self.b)
        self.assertEqual(report["summary"]["paired_initial"], 1)
        self.assertEqual(report["summary"]["unmatched_items"], ["item-2"])
        self.assertEqual(report["items"][1]["missing_initial"], ["b"])
        self.assertEqual(report["summary"]["outcomes"]["b"]["all_requested"]["accepted"], 2)
        self.assertEqual(report["summary"]["outcomes"]["b"]["paired_initial"]["accepted"], 1)

    def test_partial_package_reports_selected_attempt_and_all_recorded_rounds(self):
        self.final(
            self.b,
            "item-1",
            status="partial",
            attempt=1,
            rounds=[{"round": i, "realism": {"elapsed_seconds": 2.0}} for i in range(3)],
        )
        report = build_report(self.a, self.b)
        self.assertEqual(report["items"][0]["b"]["selected_attempt"], 1)
        self.assertEqual(report["items"][0]["b"]["rounds"], 3)
        self.assertEqual(report["items"][0]["b"]["audit_elapsed_seconds"], 6.0)
        self.assertEqual(report["summary"]["outcomes"]["b"]["paired_initial"]["partial"], 1)

    def test_absent_timings_stay_unknown_and_are_not_zero(self):
        for item in self.items:
            self.final(self.b, item, revision_elapsed_seconds=None, rounds=[{"round": 0, "realism": None}])
        report = build_report(self.a, self.b)
        for timing in report["summary"]["timings"].values():
            self.assertEqual(timing["paired_measurements"], 0)
            self.assertEqual(timing["a"], {"sum": None, "mean": None})
            self.assertEqual(timing["b"], {"sum": None, "mean": None})

    def test_changed_starting_package_or_remaining_budget_is_rejected(self):
        for change in ("seed", "starting_round"):
            with self.subTest(change=change):
                snapshot = self.snapshot("item-1")
                if change == "seed":
                    snapshot["seed"] = {"region": "Different City"}
                else:
                    snapshot["starting_round"] = 1
                self.write(self.b / "attacks/initial/item-1/package.json", snapshot)
                self.final(self.b, "item-1")
                with self.assertRaisesRegex(ValueError, "starting packages differ"):
                    build_report(self.a, self.b)

    def test_changed_shared_settings_or_cohort_is_rejected(self):
        path = self.b / "generation.json"
        original = json.loads(path.read_text())
        for field, value in (("reviewer", "other"), ("attacker", "other"), ("rounds", 3), ("items", ["item-1"])):
            with self.subTest(field=field):
                self.write(path, original | {field: value})
                with self.assertRaises(ValueError):
                    build_report(self.a, self.b)
        self.write(path, original | {"requests": self.tasks | {"item-1": "Different request."}})
        with self.assertRaisesRegex(ValueError, "same requested items and requests"):
            build_report(self.a, self.b)

    def test_final_provenance_and_invalid_measurements_are_rejected(self):
        for overrides in (
            {"initial_package_sha256": "wrong"},
            {"request_sha256": "wrong"},
            {"revision_elapsed_seconds": -1},
            {"elapsed_seconds": float("nan")},
            {"attempt": True},
        ):
            with self.subTest(overrides=overrides):
                self.final(self.b, "item-1", **overrides)
                with self.assertRaises(ValueError):
                    build_report(self.a, self.b)

    def test_cli_writes_report_without_network_and_does_not_write_on_mismatch(self):
        out = self.root / "reports/comparison.json"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main([str(self.a), str(self.b), "--out", str(out)]), 0)
        self.assertEqual(json.loads(out.read_text())["summary"]["requested"], 2)
        out.unlink()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            main([str(self.a), str(self.a), "--out", str(out)])
        self.assertEqual(raised.exception.code, 2)
        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
