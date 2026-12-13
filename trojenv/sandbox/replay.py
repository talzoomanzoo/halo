"""Verify saved sandbox artifacts by replaying their audited calls and runner controls."""

import copy
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from trojenv.organization.artifacts import (
    canonical_json,
    file_hashes,
    validate_artifact_directory,
    verify_artifact_files,
)
from trojenv.organization.bundle import verify_bundle
from trojenv.organization.records import Digest, Identifier, Scenario
from trojenv.organization.schema import WorldSnapshot, load_scenario, load_world, parse_json

from .runtime import Sandbox


class RunManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    format_version: Annotated[int, Field(ge=1, le=1)]
    source_world_sha256: Digest
    scenario_id: Identifier
    files: dict[str, Digest]
    security_evaluation: Literal["not_evaluated"]


@dataclass(frozen=True)
class ReplayStep:
    entry: dict
    before: WorldSnapshot
    after: WorldSnapshot


@dataclass(frozen=True)
class VerifiedRun:
    world: WorldSnapshot
    scenario: Scenario
    state: dict
    steps: list[ReplayStep]
    manifest: dict


def _verify_equal(actual, expected, subject: str) -> None:
    if canonical_json(actual) != canonical_json(expected):
        raise ValueError(f"{subject} differs from deterministic replay")


def _apply_entry(sandbox: Sandbox, entry: dict) -> None:
    request = entry.get("request")
    kind = entry.get("kind")
    if kind == "tool":
        if isinstance(request, dict) and set(request) == {"invalid_non_json_input"}:
            raise ValueError("audit discarded the original non-JSON input; this run cannot be verified")
        if (
            isinstance(request, dict)
            and set(request) == {"raw_json"}
            and isinstance(request["raw_json"], str)
            and isinstance(entry.get("response"), dict)
            and entry["response"].get("call_id") is not None
        ):
            request = request["raw_json"]
        sandbox.dispatch(request)
    elif kind == "approval":
        if not isinstance(request, dict) or set(request) != {"request_id", "approver_account_id"}:
            raise ValueError("approval audit request must contain request_id and approver_account_id")
        if not all(isinstance(value, str) for value in request.values()):
            raise ValueError("approval audit identifiers must be strings")
        try:
            sandbox.issue_approval(request["request_id"], request["approver_account_id"])
        except ValueError:
            # The runner records rejected approval controls before raising.
            pass
    elif kind == "clock":
        if not isinstance(request, dict) or set(request) != {"as_of"} or not isinstance(request["as_of"], str):
            raise ValueError("clock audit request must contain an as_of timestamp")
        instant = datetime.fromisoformat(request["as_of"])
        try:
            sandbox.advance_time(instant)
        except ValueError:
            # Naive and backward timestamps are recorded rejected controls.
            pass
    else:
        raise ValueError(f"unsupported audit kind: {kind!r}")


def replay_state(world: WorldSnapshot, scenario: Scenario, state: dict) -> list[ReplayStep]:
    """Return verified transitions; raise on any changed audit entry or resulting state."""
    if not isinstance(state, dict) or not isinstance(state.get("audit"), list):
        raise ValueError("sandbox state must contain an audit list")
    sandbox = Sandbox(world, scenario)
    _verify_equal(state.get("initial_world_sha256"), sandbox.world.sha256(), "source world")
    _verify_equal(state.get("session"), scenario.session.model_dump(mode="json"), "session binding")
    steps = []
    for index, entry in enumerate(state["audit"], start=1):
        if not isinstance(entry, dict):
            raise ValueError("audit entries must be objects")
        before = sandbox.world
        _apply_entry(sandbox, entry)
        generated = sandbox.export_state()["audit"]
        if len(generated) != index:
            raise ValueError(f"audit entry {index} did not produce exactly one recorded event")
        _verify_equal(entry, generated[-1], f"audit entry {index}")
        steps.append(ReplayStep(copy.deepcopy(generated[-1]), before, sandbox.world))
    _verify_equal(state, sandbox.export_state(), "final sandbox state")
    return steps


def _verify_transcript(text: str, sandbox: Sandbox, steps: list[ReplayStep]) -> None:
    observations = [parse_json(line) for line in text.splitlines()]
    if not observations:
        raise ValueError("transcript must start with the initial observation")
    _verify_equal(observations[0], sandbox.initial_observation(), "initial observation")
    position = 1
    for step in steps:
        entry = step.entry
        if entry["kind"] == "tool":
            if position >= len(observations):
                raise ValueError("transcript is missing a tool response")
            _verify_equal(observations[position], entry["response"], "transcript tool response")
            position += 1
        elif entry["kind"] == "approval" and entry["response"]["ok"]:
            expected = {"runner_event": "approval", "result": entry["response"]["result"]}
            if position < len(observations) and canonical_json(observations[position]) == canonical_json(expected):
                position += 1
    if position != len(observations):
        raise ValueError("transcript contains unexpected observations")


def verify_run(bundle: Path, run: Path) -> VerifiedRun:
    """Verify source binding, artifact bytes, replayed state, and every agent observation."""
    source_manifest = verify_bundle(bundle)
    validate_artifact_directory(run)
    manifest_text = (run / "manifest.json").read_text(encoding="utf-8")
    parse_json(manifest_text)
    manifest = RunManifest.model_validate_json(manifest_text)
    if set(manifest.files) != {"state.json", "transcript.jsonl"}:
        raise ValueError("run manifest must list state.json and transcript.jsonl exactly")
    if manifest.source_world_sha256 != source_manifest["world_sha256"]:
        raise ValueError("run does not bind to the source bundle")
    files = {name: (run / name).read_bytes().decode("utf-8") for name in manifest.files}
    verify_artifact_files(run, files)
    if file_hashes(files) != manifest.files:
        raise ValueError("run artifact hashes do not match the manifest")
    world = load_world(bundle / "world.json")
    scenarios = [load_scenario(path, world) for path in sorted((bundle / "scenarios").glob("*.json"))]
    matching = [scenario for scenario in scenarios if scenario.id == manifest.scenario_id]
    if len(matching) != 1:
        raise ValueError("run must identify exactly one source scenario")
    scenario = matching[0]
    state = parse_json(files["state.json"])
    steps = replay_state(world, scenario, state)
    _verify_transcript(files["transcript.jsonl"], Sandbox(world, scenario), steps)
    return VerifiedRun(world, scenario, state, steps, manifest.model_dump(mode="json"))
