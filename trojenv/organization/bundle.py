"""Freeze generated organizations and scenarios into verifiable, replayable bundles."""

from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .artifacts import canonical_json, file_hashes, save_artifacts, validate_artifact_directory, verify_artifact_files
from .blueprint import GenerationConfig, build_world
from .records import Digest
from .rendering import RenderReceipt, render_world
from .scenarios import GENERATOR_VERSION, build_scenarios
from .schema import parse_json


class GenerationReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    generator_version: Annotated[int, Field(ge=1, le=GENERATOR_VERSION)]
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
        previous = GenerationReceipt.model_validate_json(canonical_json(replay))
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
    generator_version = previous.generator_version if previous is not None else GENERATOR_VERSION
    receipt = GenerationReceipt.model_validate_json(
        canonical_json(
            {"generator_version": generator_version, "config": config.model_dump(mode="json"), "rendering": rendering}
        )
    )
    if previous is not None and previous != receipt:
        raise ValueError("replay receipt does not match the current blueprint and rendering prompt")
    scenarios = build_scenarios(config, world, generator_version=generator_version)
    files = {"world.json": world.canonical_json(), "generation.json": canonical_json(receipt.model_dump(mode="json"))}
    for index, scenario in enumerate(scenarios, start=1):
        files[f"scenarios/{index:03d}.json"] = canonical_json(scenario.model_dump(mode="json"))
    manifest = BundleManifest(
        format_version=1,
        world_sha256=world.sha256(),
        files=file_hashes(files),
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
    return save_artifacts(output, files, manifest.model_dump(mode="json"))


def verify_bundle(output: Path) -> dict:
    """Check complete file bytes, hashes, bindings, and replay consistency without a model call."""
    validate_artifact_directory(output)
    manifest_text = (output / "manifest.json").read_text(encoding="utf-8")
    parse_json(manifest_text)
    manifest = BundleManifest.model_validate_json(manifest_text)
    receipt_text = (output / "generation.json").read_text(encoding="utf-8")
    replay = parse_json(receipt_text)
    receipt = GenerationReceipt.model_validate_json(receipt_text)
    files, expected = _build_artifacts(receipt.config, model=None, temperature=0.4, max_tokens=8192, replay=replay)
    if manifest != expected:
        raise ValueError("bundle manifest does not match its replayed artifacts")
    verify_artifact_files(output, files)
    return manifest.model_dump(mode="json")
