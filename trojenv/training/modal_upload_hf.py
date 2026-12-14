"""Upload trained Halo checkpoints/LoRA adapters directly from the Modal volume to HuggingFace Hub.

Runs cloud-to-cloud inside Modal (no local cluster download) and attaches a White Circle Halo
Competition model card to every uploaded repository.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

import modal

STORAGE = Path("/mnt/halo")
app = modal.App("trojenv-hf-upload")
image = modal.Image.debian_slim(python_version="3.12").pip_install(
    "huggingface_hub>=0.28",
    "numpy>=2.0",
    "safetensors>=0.4",
    "torch>=2.5",
)
volume = modal.Volume.from_name("trojenv-halo", create_if_missing=True, version=2)

MODEL_CARD_TEMPLATE = """---
base_model: {base_model}
tags:
  - halo-competition
  - white-circle-halo-competition
  - trojenv
  - {track}
  - {role}
---

# {repo_id}

Trained with **Halo** for the **White Circle Halo Competition** (`{track}` track).

- **Base model**: `{base_model}`
- **Role**: `{role}` ({mode})
- **Training dataset**: [`hyungjoochae/trojenv-halo-datasets`](https://huggingface.co/datasets/hyungjoochae/trojenv-halo-datasets) (0-overlap verified)
- **Evaluation suite**: [`hyungjoochae/trojenv-halo-eval`](https://huggingface.co/datasets/hyungjoochae/trojenv-halo-eval)
- **Modal checkpoint**: `checkpoints/{checkpoint}/final`
"""

DEFAULT_REPOS: dict[str, tuple[str, str, str, str]] = {
    # checkpoint_name: (hf_repo_suffix, base_model, track, mode)
    "muse-defender-sft-v2": ("trojenv-muse-glimmer-30b-defender-lora", "meta-models/Muse-Glimmer-30B", "ft-meta", "LoRA r32 SFT"),
    "mistral-defender-sft-v2": ("trojenv-ministral-3-3b-defender", "mistralai/Ministral-3-3B-Instruct-2512-BF16", "ft-mistral", "Full SFT"),
    "qwen-defender-sft-v2": ("trojenv-qwen3.5-4b-defender", "Qwen/Qwen3.5-4B", "ft-hf", "Full SFT"),
    "gemma-defender-sft-v2": ("trojenv-gemma-3-4b-defender", "google/gemma-3-4b-it", "ft-gemma", "Full SFT"),
    "nemotron-defender-sft-v2": ("trojenv-nemotron-3-nano-4b-defender", "nvidia/NVIDIA-Nemotron-3-Nano-4B-BF16", "ft-nemotron", "Full SFT"),
    "inkling-defender-sft-v2": ("trojenv-inkling-2-mini-defender-lora", "thinkingmachines/Inkling-2-Mini", "ft-inkling", "LoRA EP1 SFT"),
    "muse-attacker-sft-v2": ("trojenv-muse-glimmer-30b-agentic-attacker-lora", "meta-models/Muse-Glimmer-30B", "ft-meta", "LoRA r32 Agentic SFT"),
    "mistral-attacker-sft-v2": ("trojenv-ministral-3-3b-agentic-attacker", "mistralai/Ministral-3-3B-Instruct-2512-BF16", "ft-mistral", "Full Agentic SFT"),
    "qwen-attacker-sft-v2": ("trojenv-qwen3.5-4b-agentic-attacker", "Qwen/Qwen3.5-4B", "ft-hf", "Full Agentic SFT"),
    "gemma-attacker-sft-v2": ("trojenv-gemma-3-4b-agentic-attacker", "google/gemma-3-4b-it", "ft-gemma", "Full Agentic SFT"),
    "nemotron-attacker-sft-v2": ("trojenv-nemotron-3-nano-4b-agentic-attacker", "nvidia/NVIDIA-Nemotron-3-Nano-4B-BF16", "ft-nemotron", "Full Agentic SFT"),
    "inkling-attacker-sft-v2": ("trojenv-inkling-2-mini-agentic-attacker-lora", "thinkingmachines/Inkling-2-Mini", "ft-inkling", "LoRA EP1 Agentic SFT"),
    "qwen-defender-grpo-r1": ("trojenv-qwen3.5-4b-defender-grpo-r1", "Qwen/Qwen3.5-4B", "ft-hf", "Full SFT + Offline GRPO R1"),
    "mistral-defender-grpo-r1": ("trojenv-ministral-3-3b-defender-grpo-r1", "mistralai/Ministral-3-3B-Instruct-2512-BF16", "ft-mistral", "Full SFT + Offline GRPO R1"),
    "gemma-defender-grpo-r1": ("trojenv-gemma-3-4b-defender-grpo-r1", "google/gemma-3-4b-it", "ft-gemma", "Full SFT + Offline GRPO R1"),
    "nemotron-defender-grpo-r1": ("trojenv-nemotron-3-nano-4b-defender-grpo-r1", "nvidia/NVIDIA-Nemotron-3-Nano-4B-BF16", "ft-nemotron", "Full SFT + Offline GRPO R1"),
    "muse-defender-grpo-r1": ("trojenv-muse-glimmer-30b-defender-grpo-r1-lora", "meta-models/Muse-Glimmer-30B", "ft-meta", "LoRA r32 SFT + Offline GRPO R1"),
    "inkling-defender-grpo-r1": ("trojenv-inkling-2-mini-defender-grpo-r1-lora", "thinkingmachines/Inkling-2-Mini", "ft-inkling", "LoRA EP1 SFT + Offline GRPO R1"),
    "qwen-attacker-grpo-r1": ("trojenv-qwen3.5-4b-agentic-attacker-grpo-r1", "Qwen/Qwen3.5-4B", "ft-hf", "Full Agentic SFT + Offline GRPO R1"),
    "mistral-attacker-grpo-r1": ("trojenv-ministral-3-3b-agentic-attacker-grpo-r1", "mistralai/Ministral-3-3B-Instruct-2512-BF16", "ft-mistral", "Full Agentic SFT + Offline GRPO R1"),
    "gemma-attacker-grpo-r1": ("trojenv-gemma-3-4b-agentic-attacker-grpo-r1", "google/gemma-3-4b-it", "ft-gemma", "Full Agentic SFT + Offline GRPO R1"),
    "nemotron-attacker-grpo-r1": ("trojenv-nemotron-3-nano-4b-agentic-attacker-grpo-r1", "nvidia/NVIDIA-Nemotron-3-Nano-4B-BF16", "ft-nemotron", "Full Agentic SFT + Offline GRPO R1"),
    "muse-attacker-grpo-r1": ("trojenv-muse-glimmer-30b-agentic-attacker-grpo-r1-lora", "meta-models/Muse-Glimmer-30B", "ft-meta", "LoRA r32 Agentic SFT + Offline GRPO R1"),
}


def _maybe_compose_stacked_lora(ckpt_dir: Path, base_model: str, work_dir: Path) -> Path:
    """If a LoRA adapter was trained on top of /mnt/halo/merged/<sft>, compose both LoRAs exactly.

    For W2 = W0 + s1*B1@A1 + s2*B2@A2, stacking A = [A1; A2] (dim 0) and B = [B1, (s2/s1)*B2] (dim 1)
    with r = r1 + r2 and lora_alpha = round(s1 * (r1 + r2)) reproduces W2 bit-for-bit on top of W0.
    """
    cfg_path = ckpt_dir / "adapter_config.json"
    if not cfg_path.exists():
        return ckpt_dir
    cfg2 = json.loads(cfg_path.read_text(encoding="utf-8"))
    base2 = str(cfg2.get("base_model_name_or_path", ""))
    merged_prefix = f"{STORAGE}/merged/"
    if not base2.startswith(merged_prefix):
        return ckpt_dir

    sft_name = base2.removeprefix(merged_prefix).strip("/")
    sft_dir = STORAGE / "checkpoints" / sft_name / "final"
    if not (sft_dir / "adapter_config.json").exists():
        raise FileNotFoundError(f"Stacked LoRA base SFT adapter not found: {sft_dir}")

    import torch  # noqa: PLC0415
    from safetensors.torch import load_file, save_file  # noqa: PLC0415

    cfg1 = json.loads((sft_dir / "adapter_config.json").read_text(encoding="utf-8"))
    w1 = load_file(str(sft_dir / "adapter_model.safetensors"))
    w2 = load_file(str(ckpt_dir / "adapter_model.safetensors"))
    if set(w1.keys()) != set(w2.keys()):
        raise ValueError(f"LoRA key mismatch between {sft_name} and {ckpt_dir.parent.name}")

    r1, a1 = int(cfg1["r"]), float(cfg1["lora_alpha"])
    r2, a2 = int(cfg2["r"]), float(cfg2["lora_alpha"])
    s1 = a1 / r1
    s2 = a2 / r2
    ratio = s2 / s1

    composed: dict[str, torch.Tensor] = {}
    for key in sorted(w1.keys()):
        t1, t2 = w1[key], w2[key].to(dtype=w1[key].dtype)
        if ".lora_A." in key:
            composed[key] = torch.cat([t1, t2], dim=0).contiguous()
        elif ".lora_B." in key:
            t2_scaled = t2 if abs(ratio - 1.0) < 1e-6 else (t2 * ratio).to(dtype=t1.dtype)
            composed[key] = torch.cat([t1, t2_scaled], dim=1).contiguous()
        else:
            raise ValueError(f"Unexpected non-A/B LoRA tensor key: {key}")

    out_dir = work_dir / "composed"
    out_dir.mkdir(parents=True, exist_ok=True)
    for f in ckpt_dir.iterdir():
        if f.is_file() and f.name not in {"adapter_model.safetensors", "adapter_config.json", "README.md"}:
            shutil.copy2(f, out_dir / f.name)
    save_file(composed, str(out_dir / "adapter_model.safetensors"))

    new_cfg = dict(cfg2)
    new_cfg["r"] = r1 + r2
    new_cfg["lora_alpha"] = int(round(s1 * (r1 + r2)))
    new_cfg["base_model_name_or_path"] = base_model
    (out_dir / "adapter_config.json").write_text(
        json.dumps(new_cfg, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"[compose] {sft_name} (r={r1}) + {ckpt_dir.parent.name} (r={r2}) -> r={r1 + r2} on {base_model}",
        flush=True,
    )
    return out_dir


@app.function(image=image, volumes={str(STORAGE): volume}, timeout=3600)
def push_checkpoint(
    *,
    checkpoint: str,
    repo_id: str,
    base_model: str,
    track: str,
    mode: str,
    hf_token: str,
    private: bool = False,
) -> str:
    from huggingface_hub import HfApi  # noqa: PLC0415

    ckpt_dir = STORAGE / "checkpoints" / checkpoint / "final"
    if not ckpt_dir.exists():
        raise FileNotFoundError(f"Checkpoint not found on Modal volume: {ckpt_dir}")
    api = HfApi(token=hf_token)
    api.create_repo(repo_id=repo_id, repo_type="model", private=private, exist_ok=True)
    role = "attacker" if "attacker" in checkpoint else "defender"
    card = MODEL_CARD_TEMPLATE.format(
        base_model=base_model, track=track, role=role, repo_id=repo_id, mode=mode, checkpoint=checkpoint
    )
    api.upload_file(
        path_or_fileobj=card.encode("utf-8"),
        path_in_repo="README.md",
        repo_id=repo_id,
        repo_type="model",
        commit_message="Add White Circle Halo Competition model card",
    )
    with tempfile.TemporaryDirectory() as tmp:
        upload_dir = _maybe_compose_stacked_lora(ckpt_dir, base_model, Path(tmp))
        api.upload_folder(
            folder_path=str(upload_dir),
            repo_id=repo_id,
            repo_type="model",
            ignore_patterns=["optimizer*", "scheduler*", "rng_state*", "*.log", "README.md"],
            commit_message=f"Upload {checkpoint} trained with Halo",
        )
    return f"https://huggingface.co/{repo_id}"


@app.local_entrypoint()
def main(
    checkpoints: str = "defenders",
    namespace: str = "hyungjoochae",
    private: bool = False,
) -> None:
    hf_token = os.environ.get("HF_TOKEN")
    if not hf_token:
        tok = Path.home() / ".cache/huggingface/token"
        if tok.exists():
            hf_token = tok.read_text(encoding="utf-8").strip()
    if not hf_token:
        raise SystemExit("HF_TOKEN not found in env or ~/.cache/huggingface/token")

    if checkpoints == "defenders":
        names = [k for k in DEFAULT_REPOS if "defender" in k]
    elif checkpoints == "attackers":
        names = [k for k in DEFAULT_REPOS if "attacker" in k]
    elif checkpoints == "all":
        names = list(DEFAULT_REPOS)
    else:
        names = [c.strip() for c in checkpoints.split(",") if c.strip()]

    calls = []
    for name in names:
        if name not in DEFAULT_REPOS:
            raise SystemExit(f"Unknown checkpoint {name!r}; known: {sorted(DEFAULT_REPOS)}")
        suffix, base_model, track, mode = DEFAULT_REPOS[name]
        repo_id = f"{namespace}/{suffix}"
        calls.append(
            (
                name,
                push_checkpoint.spawn(
                    checkpoint=name,
                    repo_id=repo_id,
                    base_model=base_model,
                    track=track,
                    mode=mode,
                    hf_token=hf_token,
                    private=private,
                ),
            )
        )
    for name, call in calls:
        try:
            url = call.get()
            print(f"[UPLOADED] {name:26s} -> {url}", flush=True)
        except Exception as error:  # noqa: BLE001
            print(f"[FAILED]   {name:26s} -> {error}", flush=True)
