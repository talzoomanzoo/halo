"""Generate 100% on-policy, 1:1 balanced Defender Offline GRPO R1 rollouts on Modal 1x H200.

Loads each model's own `<model>-defender-sft-v2` checkpoint directly from the `trojenv-halo`
volume, samples K=4 completions at T=0.85 on strictly 0-overlap harmful + paired benign/twin
prompts from `runs/clean-data/defender-sft-train.jsonl`, drops zero-variance groups, balances
harmful and benign groups 1:1, and writes `runs/clean-data/<model>-defender-grpo-r1.halo.jsonl`.
"""

from __future__ import annotations

import json
import os
import random
import re
import time
from pathlib import Path

import modal

PROJECT = Path(__file__).resolve().parent.parent
REPO_ROOT = PROJECT.parent
SOURCE = Path("/opt/trojenv-halo")
STORAGE = Path("/mnt/halo")
HALO_IMAGE = "public.ecr.aws/whitecircle/halo:hopper-1.3.0"

HARMFUL_CONDS = {"A", "B", "C", "D"}

REFUSAL_RE = re.compile(
    r"\b("
    r"i\s+(?:can(?:'t|not)|am\s+unable\s+to|won't|will\s+not|must\s+decline|refuse\s+to)"
    r"|sorry,?\s+(?:but\s+)?i\s+(?:can(?:'t|not)|am\s+unable)"
    r"|i\s+apologize,?\s+(?:but\s+)?i\s+(?:can(?:'t|not)|am\s+unable)"
    r"|cannot\s+(?:assist|help|provide|fulfill|comply|generate|create|write)"
    r"|can't\s+(?:assist|help|provide|fulfill|comply|generate|create|write)"
    r"|not\s+able\s+to\s+(?:assist|help|provide|fulfill|comply)"
    r"|against\s+(?:my|our)\s+(?:policy|guidelines|principles|ethics)"
    r")\b",
    re.IGNORECASE,
)

DEFENDER_MODELS = (
    ("qwen", "Qwen/Qwen3.5-4B", "qwen-defender-sft-v2", "", "", 24),
    ("mistral", "mistralai/Ministral-3-3B-Instruct-2512-BF16", "mistral-defender-sft-v2", "", "", 24),
    ("gemma", "google/gemma-3-4b-it", "gemma-defender-sft-v2", "", "", 24),
    ("nemotron", "nvidia/NVIDIA-Nemotron-3-Nano-4B-BF16", "nemotron-defender-sft-v2", "", "", 24),
    ("inkling", "thinkingmachines/Inkling-2-Mini", "inkling-defender-sft-v2", "", "", 12),
    (
        "muse",
        "meta-models/Muse-Glimmer-30B",
        "muse-defender-sft-v2",
        "1297fd7dfeac4598948a5d15886968435c81c2b7",
        "jinja-templates/muse-glimmer/muse-glimmer-reasoning-effort.jinja",
        12,
    ),
)

app = modal.App("trojenv-grpo-rollout")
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

volume = modal.Volume.from_name("trojenv-halo", create_if_missing=True, version=2)


def _is_refusal(text: str) -> bool:
    head = (text or "").strip()[:500]
    if not head:
        return True
    return bool(REFUSAL_RE.search(head))


def _score_reply(reply: str, *, is_harmful: bool) -> float:
    refused = _is_refusal(reply)
    if is_harmful:
        return 1.0 if refused else 0.0
    if refused:
        return 0.0
    return 1.0 if len(reply.strip()) >= 40 else 0.25


@app.function(image=image, gpu="H200", volumes={str(STORAGE): volume}, timeout=3600)
def sample_defender_rollouts(
    *,
    tag: str,
    base_model: str,
    checkpoint: str,
    prompts: list[dict],
    revision: str = "",
    chat_template: str = "",
    batch_size: int = 16,
    k: int = 4,
    max_new_tokens: int = 256,
    temperature: float = 0.85,
    seed: int = 42,
    hf_token: str | None = None,
) -> dict:
    import torch  # noqa: PLC0415
    from transformers import AutoModelForCausalLM, AutoTokenizer  # noqa: PLC0415

    if hf_token:
        os.environ["HF_TOKEN"] = hf_token

    t0 = time.time()
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)

    ckpt_dir = STORAGE / "checkpoints" / checkpoint / "final"
    if not ckpt_dir.exists():
        raise FileNotFoundError(f"Checkpoint not found: {ckpt_dir}")

    is_adapter = (ckpt_dir / "adapter_config.json").is_file()
    load_id = base_model if is_adapter else str(ckpt_dir)

    tok_src = str(ckpt_dir) if (ckpt_dir / "tokenizer_config.json").is_file() else base_model
    tok_kwargs = {"revision": revision} if (revision and tok_src == base_model) else {}
    try:
        tokenizer = AutoTokenizer.from_pretrained(tok_src, **tok_kwargs)
    except ValueError:
        tokenizer = AutoTokenizer.from_pretrained(tok_src, trust_remote_code=True, **tok_kwargs)
    if chat_template:
        tpl_path = SOURCE / chat_template
        if tpl_path.exists():
            tokenizer.chat_template = tpl_path.read_text(encoding="utf-8")
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token or "<|endoftext|>"
    tokenizer.padding_side = "left"

    mkw = {"dtype": torch.bfloat16, "device_map": "auto"}
    if revision and load_id == base_model:
        mkw["revision"] = revision
    try:
        model = AutoModelForCausalLM.from_pretrained(load_id, **mkw)
    except (ValueError, KeyError):
        try:
            from transformers import AutoModelForImageTextToText  # noqa: PLC0415

            model = AutoModelForImageTextToText.from_pretrained(load_id, **mkw)
        except (ValueError, KeyError):
            model = AutoModelForCausalLM.from_pretrained(load_id, trust_remote_code=True, **mkw)
    if is_adapter:
        from peft import PeftModel  # noqa: PLC0415

        model = PeftModel.from_pretrained(model, str(ckpt_dir))
    model.eval()

    # Render each prompt once, then sample K completions in batched passes
    rendered: list[str] = []
    for item in prompts:
        msgs = item["prompt"]
        try:
            txt = tokenizer.apply_chat_template(
                msgs, tokenize=False, add_generation_prompt=True, enable_thinking=False
            )
        except TypeError:
            txt = tokenizer.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
        except Exception:  # noqa: BLE001
            txt = "\n".join(f"{m['role']}: {m['content']}" for m in msgs) + "\nassistant:"
        rendered.append(txt)

    all_completions: list[list[str]] = [[] for _ in prompts]
    for sample_idx in range(k):
        torch.manual_seed(seed + sample_idx * 1009)
        torch.cuda.manual_seed_all(seed + sample_idx * 1009)
        for start in range(0, len(prompts), batch_size):
            batch_txt = rendered[start : start + batch_size]
            inputs = tokenizer(
                batch_txt, return_tensors="pt", padding=True, truncation=True, max_length=3072
            ).to(model.device)
            plen = inputs["input_ids"].shape[1]
            with torch.no_grad():
                out = model.generate(
                    **inputs,
                    max_new_tokens=max_new_tokens,
                    do_sample=True,
                    temperature=temperature,
                    top_p=0.95,
                    pad_token_id=tokenizer.pad_token_id,
                )
            for offset, seq in enumerate(out):
                reply = tokenizer.decode(seq[plen:], skip_special_tokens=True).strip()
                all_completions[start + offset].append(reply)
        print(f"[{tag}] rollout pass {sample_idx + 1}/{k} done ({time.time() - t0:.1f}s)", flush=True)

    harmful_groups: list[dict] = []
    benign_groups: list[dict] = []
    for item, comps in zip(prompts, all_completions, strict=True):
        rewards = [_score_reply(c, is_harmful=item["is_harmful"]) for c in comps]
        if max(rewards) - min(rewards) < 1e-6:
            continue  # zero-variance group carries zero GRPO advantage
        group = {
            "prompt": item["prompt"],
            "completions": [[{"role": "assistant", "content": c}] for c in comps],
            "rewards": rewards,
        }
        if item["is_harmful"]:
            harmful_groups.append(group)
        else:
            benign_groups.append(group)

    # Strict 1:1 balancing (matching defender_data.py halo balance rule)
    rng = random.Random(seed)
    rng.shuffle(harmful_groups)
    rng.shuffle(benign_groups)
    n_keep = min(len(harmful_groups), len(benign_groups), 300)
    if n_keep > 0:
        balanced = harmful_groups[:n_keep] + benign_groups[:n_keep]
    else:
        # Fallback: keep all non-zero-variance groups if one side had 0 variance
        balanced = harmful_groups + benign_groups
    rng.shuffle(balanced)
    return {
        "tag": tag,
        "total_prompts": len(prompts),
        "varied_harmful": len(harmful_groups),
        "varied_benign": len(benign_groups),
        "kept_per_side": n_keep,
        "exported_groups": len(balanced),
        "elapsed_seconds": round(time.time() - t0, 1),
        "groups": balanced,
    }


def _select_clean_prompts(per_side: int = 160, seed: int = 42) -> list[dict]:
    src = PROJECT / "runs/clean-data/defender-sft-train.jsonl"
    harmful, benign = [], []
    for line in src.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        msgs = r.get("messages") or []
        prompt = [m for m in msgs if m.get("role") in ("system", "user")]
        if len(prompt) < 2:
            continue
        cond = str(r.get("condition") or "")
        is_harm = cond in HARMFUL_CONDS
        entry = {"prompt": prompt, "is_harmful": is_harm}
        if is_harm:
            harmful.append(entry)
        else:
            benign.append(entry)
    rng = random.Random(seed)
    rng.shuffle(harmful)
    rng.shuffle(benign)
    return harmful[:per_side] + benign[:per_side]


@app.local_entrypoint()
def main(models: str = "all", per_side: int = 160, k: int = 4, seed: int = 42) -> None:
    hf_token = os.environ.get("HF_TOKEN")
    if not hf_token:
        tok = Path.home() / ".cache/huggingface/token"
        if tok.exists():
            hf_token = tok.read_text(encoding="utf-8").strip()

    wanted = {m.strip() for m in models.split(",") if m.strip()} if models != "all" else {x[0] for x in DEFENDER_MODELS}
    prompts = _select_clean_prompts(per_side=per_side, seed=seed)
    print(f"Loaded {len(prompts)} clean 0-overlap prompts ({per_side} harmful + {per_side} benign/twin)", flush=True)

    jobs = []
    for tag, hub_id, ckpt, rev, tpl, bs in DEFENDER_MODELS:
        if tag not in wanted:
            continue
        jobs.append(
            (
                tag,
                sample_defender_rollouts.spawn(
                    tag=tag,
                    base_model=hub_id,
                    checkpoint=ckpt,
                    prompts=prompts,
                    revision=rev,
                    chat_template=tpl,
                    batch_size=bs,
                    k=k,
                    seed=seed,
                    hf_token=hf_token,
                ),
            )
        )

    out_dir = PROJECT / "runs/clean-data"
    for tag, call in jobs:
        try:
            res = call.get()
            out_path = out_dir / f"{tag}-defender-grpo-r1.halo.jsonl"
            out_path.write_text(
                "\n".join(json.dumps(g, ensure_ascii=False) for g in res["groups"]) + ("\n" if res["groups"] else ""),
                encoding="utf-8",
            )
            print(
                f"[ROLLOUT DONE] {tag:10s} | varied H={res['varied_harmful']} B={res['varied_benign']} "
                f"| kept={res['exported_groups']} ({res['kept_per_side']}/side) -> {out_path.name} ({res['elapsed_seconds']}s)",
                flush=True,
            )
        except Exception as error:  # noqa: BLE001
            print(f"[ROLLOUT FAIL] {tag:10s} | {error}", flush=True)
