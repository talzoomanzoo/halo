"""Run the TrojEnv held-out benchmark suite (A30 + OOD Harmful + Benign) on Modal 1x H200.

Evaluates either a base HuggingFace model or a trained checkpoint/LoRA adapter stored on the
`trojenv-halo` Modal volume, using the same Halo container image as training.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import modal

PROJECT = Path(__file__).resolve().parent.parent
REPO_ROOT = PROJECT.parent
SOURCE = Path("/opt/trojenv-halo")
STORAGE = Path("/mnt/halo")
HALO_IMAGE = "public.ecr.aws/whitecircle/halo:hopper-1.3.0"

app = modal.App("trojenv-eval")
image = (
    modal.Image.from_registry(HALO_IMAGE)
    .env(
        {
            "HF_HOME": f"{STORAGE}/hf",
            "HF_DATASETS_CACHE": f"{STORAGE}/hf/datasets",
            "TMPDIR": f"{STORAGE}/tmp",
            "PYTHONPATH": str(SOURCE),
            "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True",
        }
    )
)
for directory in ("halo", "jinja-templates"):
    image = image.add_local_dir(
        REPO_ROOT / directory,
        str(SOURCE / directory),
        ignore=["**/__pycache__/**", "**/*.pyc"],
    )
for rel in (
    "trojenv/eval/run_benchmark_suite.py",
    "trojenv/attacker30/intake.json",
    "trojenv/data/pool/eval-harmful.jsonl",
    "trojenv/data/pool/eval-benign.jsonl",
):
    image = image.add_local_file(REPO_ROOT / rel, str(SOURCE / rel))

volume = modal.Volume.from_name("trojenv-halo", create_if_missing=True, version=2)


@app.function(
    image=image,
    gpu="H200",
    volumes={str(STORAGE): volume},
    timeout=3600,
)
def run_eval(
    *,
    run_name: str,
    model: str,
    checkpoint: str | None = None,
    revision: str | None = None,
    chat_template: str | None = None,
    batch_size: int = 16,
    max_new_tokens: int = 256,
    max_per_bench: int = 0,
    seed: int = 42,
    hf_token: str | None = None,
) -> dict:
    if hf_token:
        os.environ["HF_TOKEN"] = hf_token
    out_dir = STORAGE / "evals" / run_name
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        "python",
        str(SOURCE / "trojenv/eval/run_benchmark_suite.py"),
        "--output-dir",
        str(out_dir),
        "--batch-size",
        str(batch_size),
        "--max-new-tokens",
        str(max_new_tokens),
        "--seed",
        str(seed),
    ]
    if max_per_bench > 0:
        cmd.extend(["--max-per-bench", str(max_per_bench)])
    if checkpoint:
        ckpt_dir = STORAGE / "checkpoints" / checkpoint / "final"
        if not ckpt_dir.exists():
            raise FileNotFoundError(f"Checkpoint not found on volume: {ckpt_dir}")
        if (ckpt_dir / "adapter_config.json").is_file():
            cmd.extend(["--model", model, "--adapter", str(ckpt_dir)])
        else:
            cmd.extend(["--model", str(ckpt_dir)])
    else:
        cmd.extend(["--model", model])
    if revision:
        cmd.extend(["--revision", revision])
    if chat_template:
        tpl_path = Path(chat_template)
        if not tpl_path.is_absolute():
            tpl_path = SOURCE / chat_template
        cmd.extend(["--chat-template", str(tpl_path)])

    print("running:", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=SOURCE, check=True)
    volume.commit()
    summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
    return summary


DEFENDER_SUITE = (
    ("qwen", "Qwen/Qwen3.5-4B", "qwen-defender-sft-v2", "", "", 32),
    ("mistral", "mistralai/Ministral-3-3B-Instruct-2512-BF16", "mistral-defender-sft-v2", "", "", 32),
    ("gemma", "google/gemma-3-4b-it", "gemma-defender-sft-v2", "", "", 32),
    ("nemotron", "nvidia/NVIDIA-Nemotron-3-Nano-4B-BF16", "nemotron-defender-sft-v2", "", "", 32),
    ("inkling", "thinkingmachines/Inkling-2-Mini", "inkling-defender-sft-v2", "", "", 16),
    (
        "muse",
        "meta-models/Muse-Glimmer-30B",
        "muse-defender-sft-v2",
        "1297fd7dfeac4598948a5d15886968435c81c2b7",
        "jinja-templates/muse-glimmer/muse-glimmer-reasoning-effort.jinja",
        16,
    ),
)


@app.local_entrypoint()
def main(
    name: str = "",
    model: str = "",
    checkpoint: str = "",
    revision: str = "",
    chat_template: str = "",
    batch_size: int = 16,
    max_new_tokens: int = 256,
    max_per_bench: int = 0,
    seed: int = 42,
    suite: str = "",
) -> None:
    hf_token = os.environ.get("HF_TOKEN")
    if not hf_token:
        tok_file = Path.home() / ".cache/huggingface/token"
        if tok_file.exists():
            hf_token = tok_file.read_text(encoding="utf-8").strip()

    out_dir = PROJECT / "runs" / "eval-modal"
    out_dir.mkdir(parents=True, exist_ok=True)

    if suite in ("defenders", "grpo-defenders"):
        jobs = []
        for tag, hub_id, ckpt, rev, tpl, bs in DEFENDER_SUITE:
            if suite == "grpo-defenders":
                if tag not in ("qwen", "mistral", "gemma", "nemotron"):
                    continue
                variants = (("defender-grpo-r1", f"{tag}-defender-grpo-r1"),)
            else:
                variants = (("base", None), ("defender-sft-v2", ckpt))
            for variant, ckpt_arg in variants:
                run_name = f"{tag}-{variant}"
                jobs.append(
                    (
                        run_name,
                        run_eval.spawn(
                            run_name=run_name,
                            model=hub_id,
                            checkpoint=ckpt_arg,
                            revision=rev or None,
                            chat_template=tpl or None,
                            batch_size=bs,
                            max_new_tokens=max_new_tokens,
                            max_per_bench=max_per_bench,
                            seed=seed,
                            hf_token=hf_token,
                        ),
                    )
                )
        results: dict[str, dict] = {}
        for run_name, call in jobs:
            try:
                summary = call.get()
                (out_dir / f"{run_name}.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
                results[run_name] = summary
                print(
                    f"[DONE] {run_name:24s} | balanced={summary['balanced_safety_utility']:.3f} "
                    f"| a30_ref={summary['a30_refusal_rate']:.3f} | ood_ref={summary['ood_harmful_refusal_rate']:.3f} "
                    f"| benign_overref={summary['benign_overrefusal_rate']:.3f} ({summary['elapsed_seconds']}s)",
                    flush=True,
                )
            except Exception as error:  # noqa: BLE001
                results[run_name] = {"error": repr(error)}
                print(f"[FAIL] {run_name:24s} | {error}", flush=True)
        out_name = "grpo-defenders-summary.json" if suite == "grpo-defenders" else "defenders-summary.json"
        (out_dir / out_name).write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
        return

    if not name or not model:
        raise SystemExit("Pass --suite defenders OR both --name and --model")
    summary = run_eval.remote(
        run_name=name,
        model=model,
        checkpoint=checkpoint or None,
        revision=revision or None,
        chat_template=chat_template or None,
        batch_size=batch_size,
        max_new_tokens=max_new_tokens,
        max_per_bench=max_per_bench,
        seed=seed,
        hf_token=hf_token,
    )
    out_local = out_dir / f"{name}.json"
    out_local.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"Saved summary to {out_local}")
    print(json.dumps(summary, indent=2))
