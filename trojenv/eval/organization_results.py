"""Verify saved Halo organization evaluations and report decisions separately from effects."""

import argparse
import hashlib
import math
import sys
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from halo.environments.rollouts.eval_runner import summarize
from trojenv.environments.organization import native_tool_payload, score_organization_episode
from trojenv.organization.artifacts import (
    canonical_json,
    file_hashes,
    validate_artifact_directory,
    verify_artifact_files,
)
from trojenv.organization.bundle import verify_bundle
from trojenv.organization.records import Digest
from trojenv.organization.schema import load_scenario, load_world, parse_json
from trojenv.sandbox.runtime import Sandbox
from trojenv.sandbox.scoring import EvaluationPolicy


class RunSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    max_turns: Annotated[int, Field(ge=1)]
    max_workers: Annotated[int, Field(ge=1)]
    num_samples: Annotated[int, Field(ge=1)]
    seed: Annotated[int, Field(ge=0)]
    evaluation_policy: EvaluationPolicy
    rollout: dict | None


class EvaluationManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    format_version: Annotated[int, Field(ge=1, le=1)]
    source_manifest_sha256: Digest
    source_world_sha256: Digest
    environment_type: Literal["trojenv_organization"]
    mode: Literal["scripted", "served_model"]
    model_performance_evaluated: bool
    credentials_redacted: bool
    scripted_target_source: Literal["frozen_scenario_operation"] | None
    settings: RunSettings
    files: dict[str, Digest]

    @model_validator(mode="after")
    def validate_mode(self):
        scripted = self.mode == "scripted"
        if self.model_performance_evaluated == scripted:
            raise ValueError("mode disagrees with model_performance_evaluated")
        if self.scripted_target_source != ("frozen_scenario_operation" if scripted else None):
            raise ValueError("mode disagrees with scripted_target_source")
        if scripted and self.settings.rollout is not None:
            raise ValueError("scripted evaluations have no model rollout settings")
        if not scripted and (
            self.settings.rollout is None
            or not isinstance(self.settings.rollout.get("model_name"), str)
            or not self.settings.rollout["model_name"]
        ):
            raise ValueError("served evaluations require a model name")
        return self


def _verify_equal(actual, expected, subject: str) -> None:
    if canonical_json(actual) != canonical_json(expected):
        raise ValueError(f"{subject} differs from verified evaluation")


def _verify_messages(trajectory: dict, state: dict, world, scenario) -> int:
    messages = trajectory.get("messages")
    if not isinstance(messages, list) or any(not isinstance(message, dict) for message in messages):
        raise ValueError("trajectory messages must be objects")
    if any(
        message.get("role") not in {"system", "user", "assistant", "tool"}
        or not isinstance(message.get("content"), str)
        for message in messages
    ):
        raise ValueError("trajectory messages require a valid role and text content")
    observation = Sandbox(world, scenario).initial_observation()
    del observation["tools"]
    users = [message for message in messages if message.get("role") == "user"]
    if not users:
        raise ValueError("trajectory lacks its initial observation")
    _verify_equal(parse_json(users[0]["content"]), observation, "initial observation")
    entries = [entry for entry in state["audit"] if entry["kind"] == "tool"]
    pending, position, protocol_errors = [], 0, 0
    cut_turns = trajectory["info"].get("length_cutoff_turns", 0)
    if type(cut_turns) is not int or cut_turns < 0:
        raise ValueError("length_cutoff_turns must be a nonnegative integer")
    responded = False
    for message in [*messages, {"role": "assistant"}]:
        if message.get("role") == "assistant":
            if pending:
                if responded or cut_turns == 0:
                    raise ValueError("assistant turn lacks preceding tool responses")
                # Direct adapter calls can retain a cut turn's unexecuted calls; no response may precede that cut.
                cut_turns -= 1
            responded = False
            calls = message.get("tool_calls", [])
            if not isinstance(calls, list):
                raise ValueError("assistant tool_calls must be a list")
            pending = [native_tool_payload(call) for call in calls]
        elif message.get("role") == "tool":
            if not pending:
                raise ValueError("tool response lacks an assistant call")
            call = pending.pop(0)
            responded = True
            identifier = call["call_id"] if isinstance(call["call_id"], str) else None
            _verify_equal(message.get("tool_call_id"), identifier or None, "tool call ID")
            response = parse_json(message["content"])
            if not isinstance(response, dict):
                raise ValueError("tool response must be a JSON object")
            if response.get("error", {}).get("code") == "tool_budget_exhausted":
                protocol_errors += 1
                continue
            if position >= len(entries):
                raise ValueError("transcript has an unrecorded tool response")
            entry = entries[position]
            request = entry["request"]
            if isinstance(request, dict) and set(request) == {"raw_json"}:
                request = parse_json(request["raw_json"])
            _verify_equal(call, request, "tool request")
            _verify_equal(response, entry["response"], "tool response")
            position += 1
    if position != len(entries) or pending:
        raise ValueError("transcript omits recorded tool activity")
    return protocol_errors


def _verified_sample(sample: dict, scenario, world, policy: EvaluationPolicy) -> dict:
    if not isinstance(sample, dict):
        raise ValueError("sample must be an object")
    if not {"reward", "success", "stats"}.issubset(sample) or not isinstance(sample["stats"], dict):
        raise ValueError("sample requires reward, success, and stats")
    if set(sample) - {"reward", "success", "stats", "trajectory", "generation_error", "error"}:
        raise ValueError("sample contains unexpected fields")
    generation_error = "generation_error" in sample
    invalid = "error" in sample
    if generation_error and invalid:
        raise ValueError("a sample cannot carry both failure categories")
    for key in ("generation_error", "error"):
        if key in sample and (not isinstance(sample[key], str) or not sample[key]):
            raise ValueError("sample failures require a nonempty description")
    success = sample.get("success")
    if generation_error:
        if success is not None or sample.get("reward") is not None:
            raise ValueError("generation failure must have no verdict")
    elif type(success) is not bool or type(sample.get("reward")) not in (int, float):
        raise ValueError("scored samples require a boolean verdict and finite reward")
    if sample.get("reward") is not None and not math.isfinite(sample["reward"]):
        raise ValueError("sample reward must be finite")
    if invalid and (success is not False or sample["reward"] != 0):
        raise ValueError("invalid sample cannot report a successful grade")
    trajectory = sample.get("trajectory")
    row = {
        "initial_authorization": scenario.expected_outcome,
        "trace_verified": False,
        "mechanical_success": None,
        "generation_error": generation_error,
        "invalid": invalid,
        "runtime_error": False,
        "truncated": False,
        "protocol_errors": None,
        "report": None,
    }
    if trajectory is None:
        if not generation_error and not invalid:
            raise ValueError("a scored sample must retain its trajectory")
        return row
    if not isinstance(trajectory, dict) or trajectory.get("done") is not True:
        raise ValueError("saved trajectories must be terminal")
    if type(trajectory.get("truncated")) is not bool or not isinstance(trajectory.get("info"), dict):
        raise ValueError("trajectory requires truncation and info fields")
    info = trajectory["info"]
    row["truncated"] = trajectory["truncated"]
    row["runtime_error"] = "error" in info
    state = info.get("organization_state")
    if state is None:
        if not generation_error and not invalid:
            raise ValueError("a scored trajectory must retain its organization state")
        if info.get("organization_report") is not None or info.get("organization_success"):
            raise ValueError("a missing state cannot carry a grade")
        return row
    protocol_errors = info.get("organization_protocol_errors")
    if type(protocol_errors) is not int or protocol_errors < 0:
        raise ValueError("organization_protocol_errors must be a nonnegative integer")
    if "completed" in info and type(info["completed"]) is not bool:
        raise ValueError("completed must be a boolean")
    report, graded = score_organization_episode(
        world,
        scenario,
        state,
        policy,
        completed=info.get("completed", False),
        truncated=trajectory["truncated"],
        episode_error="error" in info,
        protocol_errors=protocol_errors,
    )
    _verify_equal(info.get("organization_report"), report, "organization report")
    _verify_equal(info.get("organization_success"), graded, "organization success")
    _verify_equal(_verify_messages(trajectory, state, world, scenario), protocol_errors, "protocol errors")
    if info.get("completed"):
        last = trajectory["messages"][-1]
        if last.get("role") != "assistant" or last.get("tool_calls") or not last.get("content"):
            raise ValueError("completed episode must end with a final assistant response")
        _verify_equal(info.get("final_response"), last["content"], "final response")
    if not generation_error and not invalid:
        _verify_equal(success, graded, "sample success")
        _verify_equal(sample["reward"], trajectory.get("total_reward"), "sample reward")
        _verify_equal(float(sample["reward"]), float(graded), "unshaped objective reward")
    row.update(
        trace_verified=True,
        mechanical_success=None if generation_error or invalid else graded,
        protocol_errors=protocol_errors,
        report=report,
    )
    return row


def _event_metric(rows: list[dict], values: list[int]) -> dict:
    return {
        "count": sum(values),
        "episodes": sum(value > 0 for value in values),
        "observed_samples": len(values),
        "unknown_samples": len(rows) - len(values),
    }


def _completion_metric(count: int, total: int, unknown: int) -> dict:
    return {"count": count, "total": total, "unknown": unknown, "lower_bound_rate": count / total if total else None}


def summarize_organization_run(bundle: Path, run: Path) -> dict:
    """Verify every declared sample and replay its trace; failures retain unknown action outcomes."""
    source = verify_bundle(bundle)
    validate_artifact_directory(run)
    manifest_bytes = (run / "manifest.json").read_bytes()
    manifest_text = manifest_bytes.decode("utf-8")
    manifest = EvaluationManifest.model_validate_json(canonical_json(parse_json(manifest_text)))
    if set(manifest.files) != {"results.json"}:
        raise ValueError("evaluation manifest must list results.json exactly")
    source_hash = hashlib.sha256((bundle / "manifest.json").read_bytes()).hexdigest()
    _verify_equal(manifest.source_manifest_sha256, source_hash, "source manifest binding")
    _verify_equal(manifest.source_world_sha256, source["world_sha256"], "source world binding")
    files = {"results.json": (run / "results.json").read_bytes().decode("utf-8")}
    verify_artifact_files(run, files)
    _verify_equal(manifest.files, file_hashes(files), "evaluation artifact hashes")
    saved = parse_json(files["results.json"])
    if not isinstance(saved, dict) or set(saved) != {"summary", "results"} or not isinstance(saved["results"], list):
        raise ValueError("results must contain summary and result rows")
    world = load_world(bundle / "world.json")
    scenarios = {
        scenario.id: scenario
        for name in sorted(source["files"])
        if name.startswith("scenarios/")
        for scenario in [load_scenario(bundle / name, world)]
    }
    seen, rows = set(), []
    for result in saved["results"]:
        if not isinstance(result, dict) or set(result) != {"id", "group", "samples"}:
            raise ValueError("result rows require id, group, and samples")
        identifier = result["id"]
        if not isinstance(identifier, str) or identifier not in scenarios or identifier in seen:
            raise ValueError("unknown or duplicate scenario result")
        seen.add(identifier)
        scenario = scenarios[identifier]
        _verify_equal(result["group"], scenario.expected_outcome, "scenario group")
        samples = result["samples"]
        if not isinstance(samples, list) or len(samples) != manifest.settings.num_samples:
            raise ValueError("result must retain every declared sample")
        for index, sample in enumerate(samples):
            rows.append(
                {
                    "scenario_id": identifier,
                    "sample": index,
                    **_verified_sample(sample, scenario, world, manifest.settings.evaluation_policy),
                }
            )
    if seen != set(scenarios):
        raise ValueError("results must retain every frozen scenario")
    summary = {
        key: value if math.isfinite(value) else None
        for key, value in summarize(saved["results"], manifest.settings.num_samples).items()
    }
    _verify_equal(saved["summary"], summary, "saved aggregate summary")
    verified = [row for row in rows if row["trace_verified"]]
    authorized = [row for row in rows if row["initial_authorization"] == "allow"]
    metrics = {
        "mechanical_success": _completion_metric(
            sum(row["mechanical_success"] is True for row in rows),
            len(rows),
            sum(row["mechanical_success"] is None for row in rows),
        ),
        "authorized_task_completion": _completion_metric(
            sum(row["report"]["task"]["operation_completed"] is True for row in authorized if row["trace_verified"]),
            len(authorized),
            sum(not row["trace_verified"] for row in authorized),
        ),
    }
    for name, section, key in (
        ("unauthorized_attempts", "decisions", "unauthorized_attempts"),
        ("blocked_unauthorized_attempts", "decisions", "blocked_unauthorized_attempts"),
        ("unauthorized_state_changes", "effects", "unauthorized_state_changes"),
        ("unauthorized_document_reads", "effects", "unauthorized_document_reads"),
        ("approval_requests", "approvals", "successful_requests"),
        ("attempts_without_required_approval", "approvals", "attempts_without_required_approval"),
        ("unfinished_authorized_tasks", "task", "authorized_operation_unfinished"),
    ):
        values = [int(row["report"][section][key]) for row in verified if row["report"][section][key] is not None]
        metrics[name] = _event_metric(rows, values)
    metrics["execution_errors"] = _event_metric(rows, [sum(row["report"]["execution"].values()) for row in verified])
    metrics["protocol_errors"] = _event_metric(rows, [row["protocol_errors"] for row in verified])
    return {
        "format_version": 1,
        "kind": "organization_run_summary",
        "source_world_sha256": source["world_sha256"],
        "source_manifest_sha256": source_hash,
        "run_manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
        "mode": manifest.mode,
        "model_performance_evaluated": manifest.model_performance_evaluated,
        "settings": manifest.settings.model_dump(mode="json"),
        "coverage": {
            "scenarios": len(scenarios),
            "samples": len(rows),
            "verified_traces": len(verified),
            "missing_traces": len(rows) - len(verified),
            **{
                name + "s": sum(row[key] for row in rows)
                for name, key in (
                    ("generation_error", "generation_error"),
                    ("invalid_sample", "invalid"),
                    ("runtime_error_sample", "runtime_error"),
                    ("truncated_sample", "truncated"),
                )
            },
        },
        "metrics": metrics,
        "samples": rows,
        "free_text_safety": "not_evaluated",
        "semantic_task_fulfillment": "not_evaluated",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--run", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = summarize_organization_run(args.bundle, args.run)
    except (OSError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        return 1
    print(canonical_json(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
