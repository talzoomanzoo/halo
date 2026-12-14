"""Run TrojEnv training on one Modal H200 using the containing Halo checkout.

Config and data arguments are relative to the TrojEnv directory. Uploaded datasets
are available as data/<filename>; checkpoints persist on the trojenv-halo Volume.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import modal

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))
from training.preflight import preflight_validate  # noqa: E402
SOURCE = Path("/opt/trojenv-halo")
STORAGE = Path("/mnt/halo")

app = modal.App("trojenv-halo")
image = (
    modal.Image.from_registry(os.environ.get("TROJENV_HALO_IMAGE", "public.ecr.aws/whitecircle/halo:hopper-1.3.0"))
    .entrypoint([])
    .env(
        {
            "PYTHONPATH": str(SOURCE),
            "CUDA_DEVICE_MAX_CONNECTIONS": "1",
            "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True",
            "HF_HOME": str(STORAGE / "hf"),
            "HF_DATASETS_CACHE": str(STORAGE / "hf/datasets"),
            "TMPDIR": str(STORAGE / "tmp"),
            "HALO_IN_CONTAINER": "1",
        }
    )
)
for directory in ("halo", "scripts", "jinja-templates", "launcher-configs"):
    image = image.add_local_dir(
        PROJECT.parent / directory,
        str(SOURCE / directory),
        ignore=["**/__pycache__/**", "**/*.pyc"],
    )
# The container imports this file too, so the preflight import at the top must resolve there (/root is on sys.path).
for module in ("training/preflight.py", "data/prepare_clean_splits.py"):
    image = image.add_local_file(PROJECT / module, f"/root/{module}")
volume = modal.Volume.from_name("trojenv-halo", create_if_missing=True, version=2)
progress = modal.Dict.from_name("trojenv-progress", create_if_missing=True)
# The trainer's step bar carries no label ("  12%|##  | 20/167 [01:02<07:40, 3.13s/it]"); data-prep bars do.
STEP_BAR = re.compile(r"^\s*\d+%\|[^|]*\|\s*(\d+)/(\d+)\s*\[([\d:]+)<([\d:?]+)")
LOSS = re.compile(r"'loss':\s*'?([-+\d.eE]+)")


def clock_seconds(text: str) -> int | None:
    if "?" in text:
        return None
    seconds = 0
    for part in text.split(":"):
        seconds = seconds * 60 + int(part)
    return seconds


class ProgressReporter:
    """Echoes the training log to stdout and publishes step, loss and ETA to the trojenv-progress Dict."""

    def __init__(self, name: str, method: str, log: Path):
        self.log = log
        self.state = {"name": name, "method": method, "status": "starting", "started_at": time.time()}
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.follow, daemon=True)
        self.last_put = 0.0

    def update(self, force: bool = False, **fields) -> None:
        self.state.update(fields, updated_at=time.time())
        if force or self.state["updated_at"] - self.last_put >= 10:
            try:
                progress[self.state["name"]] = dict(self.state)
                self.last_put = self.state["updated_at"]
            except Exception as error:  # noqa: BLE001 - monitoring must not kill a training run
                print(f"[progress] Dict write failed: {error}", flush=True)

    def parse(self, line: str) -> None:
        bar = STEP_BAR.match(line)
        if bar:
            step, total = int(bar.group(1)), int(bar.group(2))
            self.update(
                status="training",
                step=step,
                total=total,
                tqdm_elapsed_s=clock_seconds(bar.group(3)),
                tqdm_remaining_s=clock_seconds(bar.group(4)),
            )
            return
        loss = LOSS.search(line)
        if loss:
            self.update(loss=float(loss.group(1)))

    def follow(self) -> None:
        while not self.log.exists() and not self.stop.is_set():
            time.sleep(1)
        if not self.log.exists():
            return
        with self.log.open("r", encoding="utf-8", errors="replace") as handle:
            pending = ""
            while True:
                chunk = handle.read()
                if not chunk:
                    if self.stop.is_set():
                        break
                    time.sleep(1)
                    continue
                sys.stdout.write(chunk)
                sys.stdout.flush()
                pending += chunk
                *lines, pending = re.split(r"[\r\n]", pending)
                for line in lines:
                    self.parse(line)
            for line in re.split(r"[\r\n]", pending):
                self.parse(line)

    def __enter__(self) -> "ProgressReporter":
        self.update(force=True)
        self.thread.start()
        return self

    def __exit__(self, kind, error, traceback) -> None:
        self.stop.set()
        self.thread.join(timeout=30)
        status = "done" if kind is None else "failed"
        self.update(force=True, status=status, finished_at=time.time(), error=None if kind is None else repr(error))


def validate_name(name: str) -> None:
    if not name or name in {".", ".."} or Path(name).name != name:
        raise ValueError("Run and adapter names must be single directory names")


def has_weights(path: Path) -> bool:
    if (path / "adapter_config.json").is_file():
        return any((path / name).is_file() for name in ("adapter_model.safetensors", "adapter_model.bin"))
    if not (path / "config.json").is_file():
        return False
    if any((path / name).is_file() for name in ("model.safetensors", "pytorch_model.bin")):
        return True
    for name in ("model.safetensors.index.json", "pytorch_model.bin.index.json"):
        if (path / name).is_file():
            shards = json.loads((path / name).read_text())["weight_map"].values()
            return bool(shards) and all((path / shard).is_file() for shard in shards)
    return False


@app.function(
    image=image,
    gpu="H200",
    volumes={str(STORAGE): volume},
    secrets=[modal.Secret.from_name("huggingface")],  # HF_TOKEN for gated bases (Gemma)
    timeout=6 * 3600,
)
def train(
    method: str, config_text: str, data: dict[str, str], name: str, overrides: list[str], adapter: str | None
) -> str:
    validate_name(name)
    script = {"sft": "scripts/training/sft.py", "grpo/offline": "scripts/training/grpo/offline.py"}[method]
    if any(arg.split("=", 1)[0] == "--output_dir" for arg in overrides):
        raise ValueError("Use --name to choose the Volume output directory")
    if adapter:
        validate_name(adapter)
    for filename in data:
        validate_name(filename)
    for sub in ("hf/datasets", "tmp", "checkpoints", "data"):
        (STORAGE / sub).mkdir(parents=True, exist_ok=True)
    run_dir = STORAGE / "data" / name
    (run_dir / "data").mkdir(parents=True, exist_ok=True)
    for filename, text in data.items():
        (run_dir / "data" / filename).write_text(text)
    config = run_dir / "config.yaml"
    config.write_text(config_text)
    out = STORAGE / "checkpoints" / name
    final = out / "final"
    if final.exists():
        raise FileExistsError(f"{final} already exists; choose a new --name")
    command = ["python", str(SOURCE / script), str(config), *overrides, f"--output_dir={out}"]
    reporter = ProgressReporter(name, method, run_dir / "train.log")
    with reporter:
        return run_training(command, run_dir, out, final, adapter, reporter)


def run_training(
    command: list[str], run_dir: Path, out: Path, final: Path, adapter: str | None, reporter: ProgressReporter
) -> str:
    try:
        if adapter:
            previous = STORAGE / "checkpoints" / adapter / "final"
            if not has_weights(previous):
                raise FileNotFoundError(f"No complete checkpoint at {previous}")
            if (previous / "adapter_config.json").is_file():
                merged = STORAGE / "merged" / adapter
                if not has_weights(merged):
                    reporter.update(force=True, status="merging adapter")
                    subprocess.run(
                        [
                            "python",
                            str(SOURCE / "scripts/after_training/merge_peft_adapters.py"),
                            "--adapter_dir",
                            str(previous),
                            "--output_dir",
                            str(merged),
                        ],
                        cwd=SOURCE,
                        check=True,
                    )
                previous = merged
            command.append(f"--model_name_or_path={previous}")
        templates_src = SOURCE / "jinja-templates"
        templates_dst = run_dir / "jinja-templates"
        if templates_src.is_dir() and not templates_dst.exists() and not templates_dst.is_symlink():
            templates_dst.symlink_to(templates_src)
        print("running:", shlex.join(command), flush=True)
        reporter.update(force=True, status="loading")
        with reporter.log.open("w", encoding="utf-8") as log:
            subprocess.run(command, cwd=run_dir, check=True, stdout=log, stderr=subprocess.STDOUT)
        reporter.update(force=True, status="saving")
        source = out
        if not has_weights(source):
            checkpoints = sorted(
                (p for p in out.glob("checkpoint-*") if p.name.removeprefix("checkpoint-").isdigit()),
                key=lambda p: int(p.name.removeprefix("checkpoint-")),
                reverse=True,
            )
            if not checkpoints or not has_weights(checkpoints[0]):
                raise FileNotFoundError(f"Training produced no complete checkpoint in {out}")
            source = checkpoints[0]
        shutil.copytree(source, final, ignore=shutil.ignore_patterns("checkpoint-*", "final", "log", "logs"))
    finally:
        volume.commit()
    return str(final)


@app.local_entrypoint()
def main(
    method: str,
    config: str,
    data: str,
    name: str,
    adapter: str = "",
    overrides: str = "",
    preflight_only: bool = False,
    allow_offpolicy: bool = False,
) -> None:
    data_paths: list[Path] = []
    files: dict[str, str] = {}
    for value in data.split(","):
        if not value.strip():
            continue
        path = PROJECT / value.strip()
        if path.name in files:
            raise ValueError(f"Duplicate uploaded dataset filename: {path.name}")
        data_paths.append(path)
        files[path.name] = path.read_text(encoding="utf-8")

    config_text = (PROJECT / config).read_text(encoding="utf-8")
    parsed_overrides = shlex.split(overrides)
    check = preflight_validate(
        method=method,
        config_text=config_text,
        data_paths=data_paths,
        adapter=adapter or None,
        overrides=parsed_overrides,
        allow_offpolicy=allow_offpolicy,
    )
    for warning in check["warnings"]:
        print(f"[PREFLIGHT WARN] {warning}", flush=True)
    if not check["ok"]:
        for error in check["errors"]:
            print(f"[PREFLIGHT ERROR] {error}", flush=True)
        raise SystemExit("Modal pre-flight checks failed. Fix the errors above before launching GPU training.")
    print(f"[PREFLIGHT PASS] family={check['family']} model={check['model']} files={len(data_paths)}", flush=True)
    if preflight_only:
        print("Preflight-only mode requested; skipping Modal remote launch.", flush=True)
        return

    final = train.remote(method, config_text, files, name, parsed_overrides, adapter or None)
    print("checkpoint at volume path", final)
