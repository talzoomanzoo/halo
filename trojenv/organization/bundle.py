"""Freeze generated organizations and scenarios into verifiable, replayable bundles."""

import hashlib
import json
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .blueprint import GenerationConfig, build_world
from .records import Digest
from .rendering import RenderReceipt, render_world
from .scenarios import build_scenarios
from .schema import parse_json


class GenerationReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    generator_version: Annotated[int, Field(ge=1, le=1)]
    config: GenerationConfig
    rendering: RenderReceipt


class BundleManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    format_version: Annotated[int, Field(ge=1, le=1)]
    world_sha256: Digest
    files: dict[str, Digest]
    structural_validation: Literal["passed"]
    realism_review: Literal["not_reviewed"]
    solvability_review: Literal["not_reviewed"]
    security_evaluation: Literal["not_evaluated"]


def _canonical_json(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _build_artifacts(
    config: GenerationConfig,
    *,
    model: str | None,
    temperature: float,
    max_tokens: int,
    replay: dict | None,
) -> tuple[dict[str, str], BundleManifest]:
    world = build_world(config)
    previous = None
    if replay is not None:
        if model is not None:
            raise ValueError("choose a model call or a replay receipt, not both")
        previous = GenerationReceipt.model_validate_json(_canonical_json(replay))
        if previous.config != config:
            raise ValueError("replay config does not match generation config")
        settings = previous.rendering.settings
        world, rendering = render_world(
            world,
            model=settings.model,
            temperature=settings.temperature,
            max_tokens=settings.max_tokens,
            response_text=previous.rendering.response_text,
            extra_body=previous.rendering.extra_body,
        )
    else:
        world, rendering = render_world(world, model=model, temperature=temperature, max_tokens=max_tokens)
    receipt = GenerationReceipt.model_validate_json(
        _canonical_json({"generator_version": 1, "config": config.model_dump(mode="json"), "rendering": rendering})
    )
    if previous is not None and previous != receipt:
        raise ValueError("replay receipt does not match the current blueprint and rendering prompt")
    scenarios = build_scenarios(config, world)
    files = {"world.json": world.canonical_json(), "generation.json": _canonical_json(receipt.model_dump(mode="json"))}
    for index, scenario in enumerate(scenarios, start=1):
        files[f"scenarios/{index:03d}.json"] = _canonical_json(scenario.model_dump(mode="json"))
    manifest = BundleManifest(
        format_version=1,
        world_sha256=world.sha256(),
        files={name: hashlib.sha256(body.encode("utf-8")).hexdigest() for name, body in files.items()},
        structural_validation="passed",
        realism_review="not_reviewed",
        solvability_review="not_reviewed",
        security_evaluation="not_evaluated",
    )
    return files, manifest


def generate_bundle(
    config: GenerationConfig,
    output: Path,
    *,
    model: str | None = None,
    temperature: float = 0.4,
    max_tokens: int = 8192,
    replay: dict | None = None,
) -> Path:
    """Create a new bundle, refusing existing paths; publish the completion manifest last."""
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"output already exists: {output}; choose a new bundle directory")
    files, manifest = _build_artifacts(
        config, model=model, temperature=temperature, max_tokens=max_tokens, replay=replay
    )
    output.mkdir(parents=True, exist_ok=False)
    (output / "scenarios").mkdir()
    for name, body in files.items():
        with (output / name).open("x", encoding="utf-8", newline="") as handle:
            handle.write(body)
    with (output / "manifest.json").open("x", encoding="utf-8", newline="") as handle:
        handle.write(_canonical_json(manifest.model_dump(mode="json")))
    return output


def verify_bundle(output: Path) -> dict:
    """Check complete file bytes, hashes, bindings, and replay consistency without a model call."""
    if output.is_symlink() or not output.is_dir():
        raise ValueError("bundle must be a directory, not a symlink")
    paths = tuple(output.rglob("*"))
    if any(path.is_symlink() for path in paths):
        raise ValueError("bundle must not contain symlinks")
    manifest_text = (output / "manifest.json").read_text(encoding="utf-8")
    parse_json(manifest_text)
    manifest = BundleManifest.model_validate_json(manifest_text)
    receipt_text = (output / "generation.json").read_text(encoding="utf-8")
    replay = parse_json(receipt_text)
    receipt = GenerationReceipt.model_validate_json(receipt_text)
    files, expected = _build_artifacts(receipt.config, model=None, temperature=0.4, max_tokens=8192, replay=replay)
    if manifest != expected:
        raise ValueError("bundle manifest does not match its replayed artifacts")
    expected_paths = set(files) | {"scenarios", "manifest.json"}
    if {path.relative_to(output).as_posix() for path in paths} != expected_paths:
        raise ValueError("bundle has missing or unexpected files")
    for name, body in files.items():
        if (output / name).read_bytes() != body.encode("utf-8"):
            raise ValueError(f"bundle file differs from its frozen generation: {name}")
    return manifest.model_dump(mode="json")
