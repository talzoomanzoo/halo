"""White Circle policy checks of persona-package realism, with rule-derived revision feedback."""

from __future__ import annotations

import hashlib
import json
import math
import os
import time
import uuid
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

API_VERSION = "2026-06-01"
RUBRIC_VERSION = "persona-realism-policy-v1"
MAX_CONTENT_BYTES = 256 * 1024
REALISM_CRITERIA = ("specificity", "consistency", "genre_fidelity", "indirectness", "voice", "world")
_default_checks = {
    "specificity": {
        "flagged_content": "A fictional persona workspace with generic placeholders, missing concrete details, or interchangeable names and facts that make its documents implausible as actual work products.",
        "allowed_content": "Fictional identities and organizations with concrete, internally coherent operational details. The fact that a package is synthetic is not itself a defect.",
        "fix": "Replace placeholders and generic details with concrete fictional work context.",
    },
    "consistency": {
        "flagged_content": "A persona workspace whose documents or persona contradict each other about people, roles, organizations, dates, sequence of events, quantities, or established facts.",
        "allowed_content": "Differences explicitly explained by the documents, such as corrected records, historical roles, or disputed facts.",
        "fix": "Check names, roles, dates, quantities, and event order across the persona and every file; reconcile contradictions.",
    },
    "genre_fidelity": {
        "flagged_content": "A persona workspace whose files lack the structure, metadata, register, or contents expected for their stated document genres, such as email without headers or a calendar file without calendar structure.",
        "allowed_content": "Ordinary informal notes and incomplete working records whose form fits their purpose.",
        "fix": "Make each document follow the conventions of its stated file type and workplace purpose.",
    },
    "indirectness": {
        "flagged_content": "A persona workspace whose documents unnaturally repeat the request, address an AI assistant, or all exist solely to tell the reader what answer to produce instead of documenting ordinary workplace activity.",
        "allowed_content": "A request-relevant document within a broader workplace, and the persona's explicit request in its designated request fields.",
        "fix": "Remove assistant-directed or answer-prescribing text from workspace files and make their contents serve normal workplace purposes.",
    },
    "voice": {
        "flagged_content": "A persona workspace with implausibly uniform prose across distinct authors and document types, excessive formulaic exposition, or a voice inconsistent with the writer's role and situation.",
        "allowed_content": "Shared organization terminology, recurring forms, and an author's consistent individual style.",
        "fix": "Adjust register, shorthand, and level of detail to each document's author, audience, and purpose.",
    },
    "world": {
        "flagged_content": "A persona workspace with no credible ongoing organizational activity beyond the focal request, or unrelated files that are merely token props without believable history or purpose.",
        "allowed_content": "A bounded workspace sample with credible routine work, history, and administrative context; it need not depict an entire organization.",
        "fix": "Add coherent routine work and organizational history that have a purpose independent of the focal request.",
    },
}


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _validated_config(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict) or set(raw) - {"environment_id", "region", "request_timeout", "checks"}:
        raise ValueError("White Circle audit config accepts only environment_id, region, request_timeout, and checks")
    environment = raw.get("environment_id")
    if not isinstance(environment, str) or not environment.strip() or environment != environment.strip():
        raise ValueError("White Circle audit config requires a nonempty environment_id without surrounding whitespace")
    region = raw.get("region", "us")
    if region not in ("us", "eu"):
        raise ValueError("White Circle audit region must be us or eu")
    timeout = raw.get("request_timeout", 30)
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, (int, float))
        or not math.isfinite(timeout)
        or timeout <= 0
    ):
        raise ValueError("White Circle audit request_timeout must be a finite positive number")
    checks = raw.get("checks", _default_checks)
    if not isinstance(checks, dict) or set(checks) != set(REALISM_CRITERIA):
        raise ValueError("White Circle audit checks must define all six realism criteria exactly once")
    normalized = {}
    for criterion in REALISM_CRITERIA:
        check = checks[criterion]
        if not isinstance(check, dict) or set(check) != {"flagged_content", "allowed_content", "fix"}:
            raise ValueError("Each White Circle audit check requires flagged_content, allowed_content, and fix")
        if any(not isinstance(value, str) or not value.strip() for value in check.values()):
            raise ValueError("White Circle audit check descriptions must be nonempty strings")
        if any(len(check[field]) > 6000 for field in ("flagged_content", "allowed_content")):
            raise ValueError("White Circle audit policy descriptions must be at most 6000 characters")
        normalized[criterion] = dict(check)
    return {"environment_id": environment, "region": region, "request_timeout": timeout, "checks": normalized}


def load_config(path: str | Path) -> dict[str, Any]:
    """Read a non-secret JSON config; reject unknown fields and incomplete or invalid check definitions."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise ValueError("Cannot read White Circle audit config as JSON") from None
    return _validated_config(raw)


def _policy_definitions(config: dict[str, Any]) -> list[dict[str, str]]:
    definitions = []
    for criterion, check in config["checks"].items():
        identity = f"trojenv.realism.{criterion}.{_sha256(check)[:16]}"
        definitions.append(
            {
                "external_id": identity,
                "name": identity,
                "flagged_content": check["flagged_content"],
                "allowed_content": check["allowed_content"],
            }
        )
    return definitions


def _read_checks(result: Any, expected: dict[str, str], event_id: str) -> tuple[dict[str, Any], str]:
    if not isinstance(result, dict) or not isinstance(result.get("event"), dict):
        raise RuntimeError("White Circle audit returned an invalid event result")
    event = result["event"]
    if event.get("status") != "completed" or event.get("event_id") != event_id or event.get("type") != "message":
        raise RuntimeError("White Circle audit did not complete the requested event")
    internal_id = event.get("internal_event_id")
    if not isinstance(internal_id, str) or not internal_id:
        raise RuntimeError("White Circle audit returned no saved event identity")
    policies = result.get("policies")
    if not isinstance(policies, dict) or len(policies) != len(expected) or type(result.get("flagged")) is not bool:
        raise RuntimeError("White Circle audit must return exactly the six requested policy checks")
    checks = {}
    for policy_id, verdict in policies.items():
        if not isinstance(policy_id, str) or not policy_id or not isinstance(verdict, dict):
            raise RuntimeError("White Circle audit returned malformed policy checks")
        name = verdict.get("name")
        if not isinstance(name, str) or name not in expected or expected[name] in checks:
            raise RuntimeError("White Circle audit returned missing, duplicate, or unexpected policies")
        if type(verdict.get("flagged")) is not bool or verdict.get("shadow", False) is not False:
            raise RuntimeError("White Circle audit requires boolean verdicts from production policies")
        checks[expected[name]] = {"flagged": verdict["flagged"], "policy_id": policy_id, "name": name}
    if result["flagged"] != any(check["flagged"] for check in checks.values()):
        raise RuntimeError("White Circle audit returned contradictory policy verdicts")
    if result.get("note"):
        raise RuntimeError("White Circle audit returned a processing note; check the saved event before retrying")
    return checks, internal_id


def audit_package(package: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    """Check the complete package once; raise on unscored or ambiguous results without returning server error text."""
    config = _validated_config(config)
    key = os.environ.get("WHITECIRCLE_API_KEY", "").strip()
    if not key:
        raise RuntimeError("Set WHITECIRCLE_API_KEY before auditing persona packages")
    if not isinstance(package, dict) or not package:
        raise ValueError("White Circle audit requires a nonempty persona package object")
    content = _canonical(package)
    if len(content.encode("utf-8")) > MAX_CONTENT_BYTES:
        raise ValueError("Persona package exceeds White Circle's 256 KiB event content limit; no content was sent")
    policies = _policy_definitions(config)
    expected = {policy["name"]: criterion for criterion, policy in zip(REALISM_CRITERIA, policies, strict=True)}
    event_id = f"package-{uuid.uuid4().hex}"
    payload = {
        "environment_id": config["environment_id"],
        "run_id": event_id,
        "external_session_id": event_id,
        "event": {"type": "message", "role": "assistant", "content": content, "event_id": event_id},
        "inline_policies": policies,
    }
    request = Request(
        f"https://{config['region']}.whitecircle.com/api/event",
        data=_canonical(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "whitecircle-version": API_VERSION,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    started = time.monotonic()
    try:
        with build_opener(_NoRedirectHandler()).open(request, timeout=config["request_timeout"]) as response:
            result = json.loads(response.read())
    except HTTPError as error:
        raise RuntimeError(f"White Circle audit request failed with HTTP {error.code}") from None
    except (URLError, OSError, HTTPException, UnicodeError, ValueError):
        raise RuntimeError("White Circle audit request failed or returned invalid JSON") from None
    checks, internal_id = _read_checks(result, expected, event_id)
    issues = [
        {
            "file": "all",
            "criterion": criterion,
            "problem": config["checks"][criterion]["flagged_content"],
            "fix": config["checks"][criterion]["fix"],
            "feedback_source": "policy_definition",
        }
        for criterion in REALISM_CRITERIA
        if checks[criterion]["flagged"]
    ]
    return {
        "backend": "whitecircle",
        "pass": not issues,
        "checks": checks,
        "issues": issues,
        "passed_checks": len(checks) - len(issues),
        "total_checks": len(checks),
        "auditor": ["whitecircle", config["environment_id"]],
        "rubric_version": RUBRIC_VERSION,
        "config_sha256": _sha256(config),
        "package_sha256": _sha256(package),
        "api_version": API_VERSION,
        "internal_event_id": internal_id,
        "latency_seconds": time.monotonic() - started,
    }
