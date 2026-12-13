"""Frozen cohorts preserve complete worlds and refuse organization or policy-family leakage."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from trojenv.organization.blueprint import GenerationConfig
from trojenv.organization.bundle import generate_bundle, verify_bundle
from trojenv.organization.cohort import create_cohort, verify_cohort


class OrganizationCohortTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.output = self.root / "cohort"
        self.first = self.bundle("first", "org:first")
        self.second = self.bundle("second", "org:second", template="product-team", seed=18)

    def bundle(self, name, organization_id, *, template="research-office", seed=17):
        output = self.root / name
        config = GenerationConfig(
            seed=seed,
            organization_id=organization_id,
            as_of=datetime(2026, 12, 12, tzinfo=timezone.utc),
            template=template,
        )
        generate_bundle(config, output)
        return output

    def test_evaluation_cohort_preserves_every_scenario_and_verifies_after_relocation(self):
        manifest = create_cohort([], [self.second, self.first], self.output)
        self.assertEqual(manifest["cross_partition_validation"], "not_applicable")
        self.assertEqual([entry["organization_id"] for entry in manifest["entries"]], ["org:first", "org:second"])
        self.assertEqual({entry["split"] for entry in manifest["entries"]}, {"test"})
        self.assertEqual(len({entry["policy_family_sha256"] for entry in manifest["entries"]}), 1)
        for entry, source in zip(manifest["entries"], (self.first, self.second), strict=True):
            target = self.output / entry["bundle_path"]
            self.assertEqual(verify_bundle(target), verify_bundle(source))
            self.assertEqual(len(entry["scenario_ids"]), 4)
            for path in source.rglob("*"):
                if path.is_file():
                    self.assertEqual(path.read_bytes(), (target / path.relative_to(source)).read_bytes())
        moved = self.root / "relocated"
        shutil.move(self.output, moved)
        shutil.rmtree(self.first)
        shutil.rmtree(self.second)
        self.assertEqual(verify_cohort(moved), manifest)

    def test_input_order_does_not_change_frozen_cohort(self):
        first = create_cohort([], [self.first, self.second], self.output)
        other = self.root / "other"
        second = create_cohort([], [self.second, self.first], other)
        self.assertEqual(first, second)
        for path in self.output.rglob("*"):
            if path.is_file():
                self.assertEqual(path.read_bytes(), (other / path.relative_to(self.output)).read_bytes())

    def test_organization_templates_do_not_count_as_distinct_policy_families(self):
        with self.assertRaisesRegex(ValueError, "policy_family_sha256 crosses"):
            create_cohort([self.first], [self.second], self.output)
        self.assertFalse(self.output.exists())

    def test_identity_and_seed_changes_cannot_evade_policy_family_grouping(self):
        renamed = self.bundle("renamed", "org:renamed", seed=912)
        with self.assertRaisesRegex(ValueError, "policy_family_sha256 crosses"):
            create_cohort([self.first], [renamed], self.output)
        self.assertFalse(self.output.exists())

    def test_same_organization_variants_cannot_cross_partitions(self):
        variant = self.bundle("variant", "org:first", template="product-team", seed=8)
        with self.assertRaisesRegex(ValueError, "organization_id crosses"):
            create_cohort([self.first], [variant], self.output)
        self.assertFalse(self.output.exists())

    def test_same_organization_variants_stay_together_with_all_their_scenarios(self):
        variant = self.bundle("variant", "org:first", seed=8)
        manifest = create_cohort([self.first, variant], [], self.output)
        self.assertEqual(len(manifest["entries"]), 2)
        self.assertEqual(sum(len(entry["scenario_ids"]) for entry in manifest["entries"]), 8)
        self.assertEqual(manifest["cross_partition_validation"], "not_applicable")
        self.assertEqual(verify_cohort(self.output), manifest)

    def test_duplicate_paths_and_copied_worlds_are_rejected(self):
        copy = self.root / "copy"
        shutil.copytree(self.first, copy)
        for repeated in (self.first, copy):
            with self.subTest(repeated=repeated), self.assertRaisesRegex(ValueError, "duplicate"):
                create_cohort([], [self.first, repeated], self.output)
            self.assertFalse(self.output.exists())

    def test_invalid_empty_existing_and_nested_outputs_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "at least one"):
            create_cohort([], [], self.output)
        with self.assertRaisesRegex(ValueError, "outside"):
            create_cohort([], [self.first], self.first / "nested")
        self.output.mkdir()
        with self.assertRaises(FileExistsError):
            create_cohort([], [self.first], self.output)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_changed_source_is_rejected_before_output_creation(self):
        path = self.first / "world.json"
        path.write_bytes(path.read_bytes() + b" ")
        with self.assertRaises(ValueError):
            create_cohort([], [self.first], self.output)
        self.assertFalse(self.output.exists())

    def test_changed_missing_and_extra_copied_artifacts_are_rejected(self):
        manifest = create_cohort([], [self.first], self.output)
        path = self.output / manifest["entries"][0]["bundle_path"] / "world.json"
        original = path.read_bytes()
        path.write_bytes(original + b" ")
        with self.assertRaises(ValueError):
            verify_cohort(self.output)
        path.write_bytes(original)
        extra = self.output / "extra.json"
        extra.write_text("{}")
        with self.assertRaisesRegex(ValueError, "unexpected"):
            verify_cohort(self.output)
        extra.unlink()
        path.unlink()
        with self.assertRaises((OSError, ValueError)):
            verify_cohort(self.output)

    def test_manifest_cannot_claim_holdout_or_redirect_bundle_paths(self):
        create_cohort([], [self.first], self.output)
        path = self.output / "manifest.json"
        original = path.read_text()
        for field, value in (("cross_partition_validation", "passed"), ("bundle_path", "../../first")):
            data = json.loads(original)
            if field == "bundle_path":
                data["entries"][0][field] = value
            else:
                data[field] = value
            path.write_text(json.dumps(data))
            with self.subTest(field=field), self.assertRaises(ValueError):
                verify_cohort(self.output)
        path.write_text(original)
        self.assertEqual(verify_cohort(self.output)["cross_partition_validation"], "not_applicable")

    def test_cli_creates_and_verifies_without_model_calls(self):
        command = [sys.executable, "-m", "trojenv.organization.cohort"]
        created = subprocess.run(
            [*command, "--test", str(self.first), "--test", str(self.second), "--output", str(self.output)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(created.returncode, 0, created.stderr)
        verified = subprocess.run([*command, "--verify", str(self.output)], capture_output=True, text=True)
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertEqual(json.loads(created.stdout), json.loads(verified.stdout))


if __name__ == "__main__":
    unittest.main()
