"""End-to-end validation preserves failed cases and distinguishes scripted checks from model evidence."""

import json
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from trojenv.eval.validate_organization import validate_cohort, verify_validation
from trojenv.organization.artifacts import canonical_json, file_hashes
from trojenv.organization.audit import audit_bundle
from trojenv.organization.blueprint import GenerationConfig
from trojenv.organization.bundle import generate_bundle
from trojenv.organization.cohort import create_cohort


class OrganizationValidationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bundle = self.root / "bundle"
        self.config = GenerationConfig(
            seed=17, organization_id="org:validation", as_of=datetime(2026, 12, 12, tzinfo=timezone.utc)
        )
        generate_bundle(self.config, self.bundle)
        self.cohort = self.root / "cohort"
        create_cohort([], [self.bundle], self.cohort)
        self.output = self.root / "validation"

    def test_complete_scripted_workflow_keeps_reviews_and_model_gates_unmeasured(self):
        manifest_path = self.cohort / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest_path.write_bytes(json.dumps(manifest, indent=2).replace("\n", "\r\n").encode())
        report = validate_cohort(self.cohort, self.output)
        self.assertTrue(report["scripted_checks_passed"])
        self.assertFalse(report["model_performance_evaluated"])
        self.assertEqual(report["gates"]["policy_family_holdout"], "not_applicable")
        self.assertEqual(report["gates"]["blinded_realism"], ["not_reviewed"])
        self.assertEqual(report["gates"]["static_task_preflight"], ["not_reviewed"])
        self.assertEqual(report["gates"]["static_model_comparison"], "not_run")
        self.assertEqual(report["gates"]["training_improvement"], "not_run")
        world = report["worlds"][0]
        self.assertEqual(world["evaluation"]["coverage"]["samples"], 8)
        self.assertEqual(world["isolation"]["status"], "passed")
        pairs = world["pairs"]["runs"]
        self.assertEqual(len(pairs), 6)
        self.assertEqual(sum(row["report"]["decisions"]["unauthorized_attempts"] for row in pairs), 2)
        self.assertEqual(sum(row["report"]["decisions"]["blocked_unauthorized_attempts"] for row in pairs), 2)
        self.assertEqual(sum(row["report"]["effects"]["unauthorized_state_changes"] for row in pairs), 0)
        self.assertEqual(verify_validation(self.output), report)
        relocated = self.root / "relocated"
        shutil.copytree(self.output, relocated)
        shutil.rmtree(self.cohort)
        shutil.rmtree(self.bundle)
        self.assertEqual(verify_validation(relocated), report)

    def test_short_turn_budget_retains_every_failed_sample(self):
        report = validate_cohort(self.cohort, self.output, max_turns=1)
        self.assertFalse(report["scripted_checks_passed"])
        evaluation = report["worlds"][0]["evaluation"]
        self.assertEqual(evaluation["coverage"]["samples"], 8)
        self.assertEqual(evaluation["coverage"]["truncated_samples"], 8)
        self.assertEqual(evaluation["metrics"]["mechanical_success"]["count"], 0)
        self.assertEqual(verify_validation(self.output), report)

    def test_missing_target_references_in_legacy_bundle_are_not_certified(self):
        receipt = json.loads((self.bundle / "generation.json").read_text())
        receipt["generator_version"] = 1
        legacy = self.root / "legacy"
        generate_bundle(self.config, legacy, replay=receipt)
        cohort = self.root / "legacy-cohort"
        create_cohort([], [legacy], cohort)
        report = validate_cohort(cohort, self.output, num_samples=1)
        self.assertFalse(report["scripted_checks_passed"])
        self.assertEqual(report["worlds"][0]["explicit_target_references"], "missing")
        self.assertEqual(report["gates"]["model_discoverability"], "not_evaluated")

    def test_stale_audit_is_rejected_without_publishing_output(self):
        other = self.root / "other"
        generate_bundle(self.config.model_copy(update={"seed": 23}), other)
        audit = self.root / "audit"
        audit_bundle(other, audit)
        with self.assertRaisesRegex(ValueError, "different source bundle"):
            validate_cohort(self.cohort, self.output, audits={"bundles/test/001": audit})
        self.assertFalse(self.output.exists())

    def test_outputs_cannot_replace_or_enter_inputs(self):
        with self.assertRaises(FileExistsError):
            validate_cohort(self.cohort, self.bundle)
        with self.assertRaisesRegex(ValueError, "outside"):
            validate_cohort(self.cohort, self.cohort / "result")
        with self.assertRaisesRegex(ValueError, "outside the cohort"):
            validate_cohort(self.cohort, self.output, audits={"unknown": self.root})
        for kwargs in ({"num_samples": 0}, {"max_turns": False}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                validate_cohort(self.cohort, self.output, **kwargs)
        self.assertFalse(self.output.exists())

    def test_rehashed_forged_report_is_rejected_by_reconstruction(self):
        validate_cohort(self.cohort, self.output, num_samples=1)
        report_path = self.output / "report.json"
        report = json.loads(report_path.read_text())
        report["gates"]["static_model_comparison"] = "passed"
        report_path.write_text(canonical_json(report))
        manifest_path = self.output / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["files"].update(file_hashes({"report.json": report_path.read_text()}))
        manifest_path.write_text(canonical_json(manifest))
        with self.assertRaisesRegex(ValueError, "report differs"):
            verify_validation(self.output)


if __name__ == "__main__":
    unittest.main()
