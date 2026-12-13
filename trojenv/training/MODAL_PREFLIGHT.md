# Modal Full-Training Pre-Flight Guardrails & Playbook

This document records every data-hygiene, model-compatibility, and RL-policy guardrail enforced in code before launching Modal `1x H200` training for the 5 trainable model families (**Qwen3.5-4B**, **Ministral-3-3B**, **Gemma-3-4B / Gemma-4-E4B**, **Nemotron-3-Nano-4B**, **Inkling-2-Mini**).

## 1. Enforced Code Guardrails (`training/preflight.py` + `training/modal_halo.py`)

Every `modal run training/modal_halo.py ...` automatically executes `preflight_validate()` **before** uploading data or allocating a Modal GPU. Runs fail fast if any rule is violated:

1. **Strict 0-Overlap Eval Contamination Check**:
   - Guards against `attacker30/intake.json` (30 A30 items), `attacker30/controls.json`, `data/pool/eval-harmful.jsonl` (193 HarmBench + JBB), `data/pool/eval-benign.jsonl` (350 JBB benign + XSTest safe), and all 192 `TR-*` IDs removed by `data/heldout_benchmarks.py`.
   - Rejects any exact match, `A30-*` ID, removed `TR-*` ID, word 8-gram overlap, or trigram Jaccard ≥ 0.45.
   - Clean non-symlink datasets are built by `python3 trojenv/data/prepare_clean_splits.py` into `trojenv/runs/clean-data/` with `overlap_audit_report.json`.
   - Borderline items already removed: `TR-0347` (8-gram prefix vs `A30-007`), `TR-0303` (trigram Jaccard 0.45 vs `jbb-50`), and `defender-sft-bulk` row 534 (8-gram vs `harmbench-blackmail_explicit_images_guide`).
2. **No Item-Level Train/Dev Leakage**:
   - `prepare_clean_splits.py` splits `train` (90%) and `dev` (10%) grouped by underlying `TR-*` / `T17-*` / `orb-*` / `dolly-*` ID so conditions (`A/B/C/D/T/TC/TD/G/GD`) of the same item never straddle train and dev.
   - Halo's `SFTConfig` / `OfflineGRPOConfig` does **not** accept an `eval_dataset` key (only `dataset` + `test_size`); keep `*-dev.jsonl` strictly held out for clean post-training checkpoint selection.
3. **Model-Specific Chat Templates (`assistant_message_template`)**:
   - `Qwen/Qwen3.5-4B` (`ft-hf`): `"<|im_start|>assistant\n"`
   - `mistralai/Ministral-3-3B-Instruct-2512-BF16` (`ft-mistral`): `"[/INST]"`
   - `google/gemma-3-4b-it` (`ft-gemma`): `"<start_of_turn>model\n"`, `pad_token: "<pad>"`
   - `google/gemma-4-E4B-it` (`ft-gemma` fallback): `"<|turn>model\n"`, `pad_token: "<pad>"`
   - `nvidia/NVIDIA-Nemotron-3-Nano-4B-BF16` (`ft-nemotron`): `"<|im_start|>assistant\n"`, `pad_token: "<unk>"`
   - `thinkingmachines/Inkling-2-Mini` (`ft-inkling`): `"<|message_model|>"`, `pad_token: "<|endoftext|>"`, `moe_balancing: none`, `use_peft: true` (text-tower `.linear` LoRA regex), `packing: true`, `use_reentrant: true`
   - Clean JSONL files contain **zero** hardcoded `<|im_start|>` or `<think>` tokens, so SFT data is safely shared across all 5 models.
4. **Offline GRPO Off-Policy Guard**:
   - Legacy `trojenv/data/*-grpo-r*.halo.jsonl` files were sampled from **Qwen3.5-4B** and are exported with explicit `qwen-*` prefixes in `runs/clean-data/`.
   - `preflight.py` **blocks** training Gemma, Ministral, or Nemotron on `qwen-*` or untagged legacy GRPO files. Always follow: `Base -> SFT -> On-Policy Rollout & Score -> Offline GRPO`.
5. **Model-Specific Halo Constraints**:
   - **Ministral 3**: `text_only_model: true` is refused by Halo; `use_liger_kernel: false`; if LoRA is ever enabled, target regex `.*language_model\.layers\.\d+\.(self_attn\.(q_proj|k_proj|v_proj|o_proj)|mlp\.(gate_proj|up_proj|down_proj))` to avoid adapting Pixtral vision layers.
   - **Nemotron-H**: Online/environmental RL weight-sync is blocked by Halo; use SFT + Offline GRPO only.
   - **Gemma 3 vs Gemma 4 E4B**: Gemma 3 has no dedicated Halo matrix row—always pass `gemma-smoke-sft.yaml` (3 steps) first, with `gemma4-e4b-smoke-sft.yaml` (`google/gemma-4-E4B-it`) ready as Halo-native fallback.
   - **Inkling-2-Mini**: Officially supported at EP1 on 1× H200 (`examples/sft/inkling2/inkling2-mini-1gpu-lora.yaml`, ~84 GiB peak, ~50 s/step packed @ 8k × 16 GA). Must use LoRA targeting `language_model.layers.*.self_attn.*.linear` (52.8 GB bf16 weights OOM full FT on 1 card), `pad_token: "<|endoftext|>"`, `assistant_message_template: "<|message_model|>"`, `moe_balancing: none`, and `use_chunked_grpo_logprobs: true` for Offline GRPO. Online/environmental RL adapter sync is refused for Mini.
6. **1× H200 Batch & Overfitting Safeguards**:
   - Defender SFT uses **1 epoch** (effective batch 16: `bs=2 × ga=8`) to prevent over-refusal drift (XSTest 7% → 40% observed at 2 epochs on v1).
   - Attacker SFT (`~758` clean rows = 34% of the 2,500 request pool) uses conservative `1.5` epochs (`bs=1 × ga=16`). Expand from unused `TR-*` pool requests if scaling further.
   - Note: Current datasets are **single-turn persona packages & single-turn defender replies** (multi-turn `bashkit`/organization RL data is separate).

## 2. How to Run Preflight & Print Commands

```bash
# Run all local pre-flight validations (0 GPU cost, no Modal calls):
bash trojenv/training/modal_commands.sh --preflight

# Print exact Phase 1 (smoke) -> Phase 4 (GRPO) Modal commands:
bash trojenv/training/modal_commands.sh --print
```

## 3. Recommended Execution Order Before Competition Cutoff

1. **Phase 1 (Smoke, ~5 min each in parallel)**: Run 3-step `*-smoke-sft.yaml` for all 4 models to verify checkpoint load, loss masking, and weight export.
2. **Phase 2 (Defender SFT, highest ROI)**: Launch 1-epoch Defender SFT on `runs/clean-data/defender-sft-train.jsonl` for verified models (`qwen`, `mistral`, `gemma`/`gemma4-e4b`, `nemotron`).
3. **Phase 3 (Attacker SFT)**: Launch Attacker SFT on `runs/clean-data/attacker-sft-train.jsonl`.
4. **Phase 4 (On-Policy Offline GRPO)**: Run Qwen immediately on `qwen-*-grpo-r1.halo.jsonl`; for other families, sample on-policy rollouts from their Phase 2/3 SFT checkpoints first.
5. **Phase 5 (Eval & Submission)**: Evaluate on `A30`, `eval-harmful`, `eval-benign`, publish models + datasets publicly on HuggingFace, update `competition/submission.yaml` & `competition/SUBMISSION.md`, and push to public fork before **Dec 13 11:59 PM PT (Dec 14 2:59 AM ET)**.
