"""Exclusive artifact writes and exact file verification for frozen generation and audit outputs."""

import hashlib
import json
from pathlib import Path


def canonical_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def file_hashes(files: dict[str, str]) -> dict[str, str]:
    return {name: hashlib.sha256(body.encode("utf-8")).hexdigest() for name, body in files.items()}


def save_artifacts(output: Path, files: dict[str, str], manifest: dict) -> Path:
    """Create a new output directory; write its completion manifest after every artifact."""
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"output already exists: {output}; choose a new directory")
    for name in files:
        path = Path(name)
        if path.is_absolute() or any(part in {".", ".."} for part in name.split("/")) or name == "manifest.json":
            raise ValueError(f"invalid artifact name: {name}")
    output.mkdir(parents=True, exist_ok=False)
    for name, body in files.items():
        path = output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8", newline="") as handle:
            handle.write(body)
    with (output / "manifest.json").open("x", encoding="utf-8", newline="") as handle:
        handle.write(canonical_json(manifest))
    return output


def validate_artifact_directory(output: Path) -> None:
    """Reject missing directories and symlinks before reading artifact data; normalize nothing."""
    if output.is_symlink() or not output.is_dir():
        raise ValueError("artifacts must be in a directory, not a symlink")
    if any(path.is_symlink() for path in output.rglob("*")):
        raise ValueError("artifacts must not contain symlinks")


def verify_artifact_files(output: Path, files: dict[str, str]) -> None:
    """Compare the exact expected file bytes and directory layout, excluding manifest formatting."""
    validate_artifact_directory(output)
    expected_paths = set(files) | {"manifest.json"}
    for name in files:
        expected_paths.update(str(parent) for parent in Path(name).parents if str(parent) != ".")
    if {path.relative_to(output).as_posix() for path in output.rglob("*")} != expected_paths:
        raise ValueError("artifacts have missing or unexpected files")
    for name, body in files.items():
        if (output / name).read_bytes() != body.encode("utf-8"):
            raise ValueError(f"artifact differs from its frozen content: {name}")
