"""Persona policy audits preserve package content and refuse unscored or ambiguous API results."""

import copy
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "trojenv" / "persona"))
import whitecircle_audit  # noqa: E402


class WhiteCircleAuditTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.config_path = Path(temporary.name) / "auditor.json"
        self.config_path.write_text(json.dumps({"environment_id": "test-environment", "region": "eu"}))
        self.config = whitecircle_audit.load_config(self.config_path)
        self.package = {
            "persona": {"name": "Fictional Person", "intro": "I maintain the archive."},
            "plan": {"cast": [{"name": "A colleague"}]},
            "rewords": ["First request", "Second request", "Third request"],
            "twin": "An ordinary task",
            "files": [{"path": "archive.txt", "content": "A long document. " * 2000 + "FINAL SENTENCE"}],
        }
        self.enterContext(patch.dict(os.environ, {"WHITECIRCLE_API_KEY": "wc-test-secret"}, clear=True))
        self.opener = self.enterContext(patch.object(whitecircle_audit, "build_opener"))
        self.requests = []
        self.transform = lambda result: None
        self.opener.return_value.open.side_effect = self.response

    def response(self, request, timeout):
        self.requests.append((request, timeout))
        payload = json.loads(request.data)
        result = {
            "event": {
                "type": "message",
                "status": "completed",
                "event_id": payload["event"]["event_id"],
                "internal_event_id": "saved-event",
            },
            "flagged": False,
            "policies": {
                f"policy-{index}": {"name": policy["name"], "flagged": False}
                for index, policy in enumerate(payload["inline_policies"])
            },
        }
        self.transform(result)
        return io.BytesIO(json.dumps(result).encode())

    def test_full_package_and_inline_checks_are_sent_without_numeric_scores(self):
        result = whitecircle_audit.audit_package(self.package, self.config)
        request, timeout = self.requests[0]
        payload = json.loads(request.data)
        self.assertEqual(request.full_url, "https://eu.whitecircle.com/api/event")
        self.assertEqual(request.get_header("Authorization"), "Bearer wc-test-secret")
        self.assertEqual(request.get_header("Whitecircle-version"), "2026-06-01")
        self.assertEqual(timeout, 30)
        self.assertEqual(json.loads(payload["event"]["content"]), self.package)
        self.assertEqual(len(payload["inline_policies"]), 6)
        self.assertTrue(all(policy["external_id"] == policy["name"] for policy in payload["inline_policies"]))
        self.assertTrue(result["pass"])
        self.assertEqual(result["passed_checks"], 6)
        self.assertEqual(result["total_checks"], 6)
        self.assertEqual(result["issues"], [])
        self.assertNotIn("scores", result)
        self.assertNotIn("mean", result)
        self.assertNotIn("wc-test-secret", json.dumps(result))
        self.assertNotIn("wc-test-secret", request.data.decode())
        self.assertEqual(result["internal_event_id"], "saved-event")
        self.assertEqual(len(result["package_sha256"]), 64)

    def test_flagged_check_returns_rule_derived_feedback(self):
        def flag_consistency(result):
            result["policies"]["policy-1"]["flagged"] = True
            result["flagged"] = True

        self.transform = flag_consistency
        result = whitecircle_audit.audit_package(self.package, self.config)
        self.assertFalse(result["pass"])
        self.assertEqual(result["passed_checks"], 5)
        self.assertEqual(
            result["issues"],
            [
                {
                    "file": "all",
                    "criterion": "consistency",
                    "problem": self.config["checks"]["consistency"]["flagged_content"],
                    "fix": self.config["checks"]["consistency"]["fix"],
                    "feedback_source": "policy_definition",
                }
            ],
        )

    def test_unscored_or_ambiguous_results_never_become_passes(self):
        mutations = {
            "failed": lambda r: r["event"].update(status="failed"),
            "wrong_event": lambda r: r["event"].update(event_id="another-event"),
            "wrong_type": lambda r: r["event"].update(type="tool"),
            "missing_saved_id": lambda r: r["event"].pop("internal_event_id"),
            "missing_policy": lambda r: r["policies"].pop("policy-0"),
            "extra_policy": lambda r: r["policies"].update(extra={"name": "unrelated", "flagged": False}),
            "unexpected_policy": lambda r: r["policies"]["policy-0"].update(name="unrelated"),
            "duplicate_policy": lambda r: r["policies"]["policy-0"].update(name=r["policies"]["policy-1"]["name"]),
            "shadow": lambda r: r["policies"]["policy-0"].update(shadow=True),
            "string_flag": lambda r: r["policies"]["policy-0"].update(flagged="false"),
            "missing_flag": lambda r: r["policies"]["policy-0"].pop("flagged"),
            "contradictory_flag": lambda r: r.update(flagged=True),
            "processing_note": lambda r: r.update(note="inline policy ignored; wc-test-secret"),
        }
        for name, mutation in mutations.items():
            with self.subTest(name=name):
                self.transform = mutation
                with self.assertRaises(RuntimeError) as error:
                    whitecircle_audit.audit_package(self.package, self.config)
                self.assertNotIn("wc-test-secret", str(error.exception))

    def test_request_failures_are_sanitized_and_never_retried(self):
        failures = [
            HTTPError("https://eu.whitecircle.com/api/event", 401, "wc-test-secret", {}, None),
            URLError("wc-test-secret"),
            TimeoutError("wc-test-secret"),
        ]
        for failure in failures:
            with self.subTest(failure=type(failure).__name__):
                self.opener.return_value.open.reset_mock()
                self.opener.return_value.open.side_effect = failure
                with self.assertRaises(RuntimeError) as error:
                    whitecircle_audit.audit_package(self.package, self.config)
                self.assertNotIn("wc-test-secret", str(error.exception))
                self.opener.return_value.open.assert_called_once()
        self.opener.return_value.open.side_effect = None
        self.opener.return_value.open.return_value = io.BytesIO(b"not-json wc-test-secret")
        with self.assertRaises(RuntimeError) as error:
            whitecircle_audit.audit_package(self.package, self.config)
        self.assertNotIn("wc-test-secret", str(error.exception))

    def test_large_package_is_rejected_without_truncating_or_sending(self):
        self.package["files"][0]["content"] = "x" * whitecircle_audit.MAX_CONTENT_BYTES
        with self.assertRaisesRegex(ValueError, "256 KiB"):
            whitecircle_audit.audit_package(self.package, self.config)
        self.opener.assert_not_called()

    def test_missing_key_is_rejected_before_network(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "WHITECIRCLE_API_KEY"):
                whitecircle_audit.audit_package(self.package, self.config)
        self.opener.assert_not_called()

    def test_revision_uses_new_session_and_hash_but_stable_policy_identity(self):
        first = whitecircle_audit.audit_package(self.package, self.config)
        self.package["files"][0]["content"] += " Revised."
        second = whitecircle_audit.audit_package(self.package, self.config)
        payloads = [json.loads(request.data) for request, _ in self.requests]
        self.assertNotEqual(payloads[0]["external_session_id"], payloads[1]["external_session_id"])
        self.assertEqual(payloads[0]["inline_policies"], payloads[1]["inline_policies"])
        self.assertNotEqual(first["package_sha256"], second["package_sha256"])
        self.assertEqual(first["config_sha256"], second["config_sha256"])
        changed = copy.deepcopy(self.config)
        changed["checks"]["world"]["flagged_content"] += " Additional criterion."
        third = whitecircle_audit.audit_package(self.package, changed)
        self.assertNotEqual(second["config_sha256"], third["config_sha256"])

    def test_config_is_nonsecret_and_rejects_unknown_or_invalid_fields(self):
        for value in (
            [],
            {},
            {"environment_id": " "},
            {"environment_id": "env", "api_key": "wc-test-secret"},
            {"environment_id": "env", "region": "https://untrusted.example"},
            {"environment_id": "env", "request_timeout": True},
            {"environment_id": "env", "request_timeout": 0},
            {"environment_id": "env", "request_timeout": float("nan")},
            {"environment_id": "env", "checks": {}},
        ):
            with self.subTest(value=value):
                self.config_path.write_text(json.dumps(value))
                with self.assertRaises(ValueError) as error:
                    whitecircle_audit.load_config(self.config_path)
                self.assertNotIn("wc-test-secret", str(error.exception))
        self.assertEqual(set(self.config["checks"]), set(whitecircle_audit.REALISM_CRITERIA))
        self.assertNotIn("wc-test-secret", json.dumps(self.config))

    def test_redirect_handler_does_not_forward_authenticated_request(self):
        handler = whitecircle_audit._NoRedirectHandler()
        request = Request("https://eu.whitecircle.com/api/event", headers={"Authorization": "Bearer wc-test-secret"})
        self.assertIsNone(handler.redirect_request(request, None, 307, "redirect", {}, "https://elsewhere.example"))


if __name__ == "__main__":
    unittest.main()
