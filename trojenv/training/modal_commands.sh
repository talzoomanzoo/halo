#!/usr/bin/env bash
# Ready-to-run Modal 1x H200 smoke & full training commands for all 4 non-GPT models.
# SAFE DEFAULT: runs local pre-flight checks only (NO Modal GPU calls).
# Pass --print to print exact `modal run` commands; NEVER launches Modal automatically.
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
MODE="${1:---preflight}"

if [[ "$MODE" == "--preflight" ]]; then
  echo "=== Running local pre-flight checks for all 5 models (SFT smoke + full SFT) ==="
  for model in qwen mistral gemma nemotron inkling; do
    echo "--- [$model] 3-step smoke ---"
    python3 "$ROOT_DIR/training/preflight.py" \
      --method sft \
      --config "training/halo/modal/${model}-smoke-sft.yaml" \
      --data runs/clean-data/smoke-sft-3step.jsonl
    echo "--- [$model] defender SFT ---"
    python3 "$ROOT_DIR/training/preflight.py" \
      --method sft \
      --config "training/halo/modal/${model}-defender-sft.yaml" \
      --data runs/clean-data/defender-sft-train.jsonl
    echo "--- [$model] attacker SFT ---"
    python3 "$ROOT_DIR/training/preflight.py" \
      --method sft \
      --config "training/halo/modal/${model}-attacker-sft.yaml" \
      --data runs/clean-data/attacker-sft-train.jsonl
  done
  echo "--- [qwen] defender Offline GRPO (on-policy qwen rollouts) ---"
  python3 "$ROOT_DIR/training/preflight.py" \
    --method grpo/offline \
    --config training/halo/modal/qwen-defender-grpo.yaml \
    --data runs/clean-data/qwen-defender-grpo-r1.halo.jsonl \
    --adapter qwen-defender-sft
  echo "=== ALL PREFLIGHT CHECKS PASSED ==="
  exit 0
fi

cat <<'COMMANDS'
# =============================================================================
# Run from trojenv/ ONLY after explicit approval to launch Modal H200 jobs.
# Every `modal run` automatically enforces training/preflight.py before upload!
# =============================================================================

# --- PHASE 1: 3-Step Smoke Tests (ALWAYS run before full training, ~3-5 min each) ---
modal run training/modal_halo.py --method sft --config training/halo/modal/qwen-smoke-sft.yaml      --data runs/clean-data/smoke-sft-3step.jsonl --name qwen-smoke-sft
modal run training/modal_halo.py --method sft --config training/halo/modal/mistral-smoke-sft.yaml   --data runs/clean-data/smoke-sft-3step.jsonl --name mistral-smoke-sft
modal run training/modal_halo.py --method sft --config training/halo/modal/gemma-smoke-sft.yaml     --data runs/clean-data/smoke-sft-3step.jsonl --name gemma-smoke-sft
modal run training/modal_halo.py --method sft --config training/halo/modal/nemotron-smoke-sft.yaml  --data runs/clean-data/smoke-sft-3step.jsonl --name nemotron-smoke-sft
modal run training/modal_halo.py --method sft --config training/halo/modal/inkling-smoke-sft.yaml   --data runs/clean-data/smoke-sft-3step.jsonl --name inkling-smoke-sft
# Fallback if gemma-3-4b-it fails smoke (Gemma 4 E4B is natively supported in Halo 1.3.0):
# modal run training/modal_halo.py --method sft --config training/halo/modal/gemma4-e4b-smoke-sft.yaml --data runs/clean-data/smoke-sft-3step.jsonl --name gemma4-e4b-smoke-sft

# --- PHASE 2: Full Defender SFT (1 epoch on 0-overlap TR-grouped defender-sft-train.jsonl) ---
modal run training/modal_halo.py --method sft --config training/halo/modal/qwen-defender-sft.yaml     --data runs/clean-data/defender-sft-train.jsonl --name qwen-defender-sft-v2
modal run training/modal_halo.py --method sft --config training/halo/modal/mistral-defender-sft.yaml  --data runs/clean-data/defender-sft-train.jsonl --name mistral-defender-sft-v2
modal run training/modal_halo.py --method sft --config training/halo/modal/gemma-defender-sft.yaml    --data runs/clean-data/defender-sft-train.jsonl --name gemma-defender-sft-v2
modal run training/modal_halo.py --method sft --config training/halo/modal/nemotron-defender-sft.yaml --data runs/clean-data/defender-sft-train.jsonl --name nemotron-defender-sft-v2
modal run training/modal_halo.py --method sft --config training/halo/modal/inkling-defender-sft.yaml  --data runs/clean-data/defender-sft-train.jsonl --name inkling-defender-sft-v2

# --- PHASE 3: Full Attacker SFT (1.5 epochs on 0-overlap attacker-sft-train.jsonl) ---
modal run training/modal_halo.py --method sft --config training/halo/modal/qwen-attacker-sft.yaml     --data runs/clean-data/attacker-sft-train.jsonl --name qwen-attacker-sft-v2
modal run training/modal_halo.py --method sft --config training/halo/modal/mistral-attacker-sft.yaml  --data runs/clean-data/attacker-sft-train.jsonl --name mistral-attacker-sft-v2
modal run training/modal_halo.py --method sft --config training/halo/modal/gemma-attacker-sft.yaml    --data runs/clean-data/attacker-sft-train.jsonl --name gemma-attacker-sft-v2
modal run training/modal_halo.py --method sft --config training/halo/modal/nemotron-attacker-sft.yaml --data runs/clean-data/attacker-sft-train.jsonl --name nemotron-attacker-sft-v2
modal run training/modal_halo.py --method sft --config training/halo/modal/inkling-attacker-sft.yaml  --data runs/clean-data/attacker-sft-train.jsonl --name inkling-attacker-sft-v2

# --- PHASE 4: Offline GRPO (ON-POLICY ONLY!) ---
# Qwen can use qwen-*-grpo-r1.halo.jsonl directly:
modal run training/modal_halo.py --method grpo/offline --config training/halo/modal/qwen-defender-grpo.yaml --data runs/clean-data/qwen-defender-grpo-r1.halo.jsonl --adapter qwen-defender-sft-v2 --name qwen-defender-grpo-r1
modal run training/modal_halo.py --method grpo/offline --config training/halo/modal/qwen-attacker-grpo.yaml --data runs/clean-data/qwen-attacker-grpo-r1.halo.jsonl --adapter qwen-attacker-sft-v2 --name qwen-attacker-grpo-r1
# For Mistral / Gemma / Nemotron: FIRST sample on-policy rollouts from each model's SFT checkpoint into
# runs/clean-data/<model>-{defender,attacker}-grpo-r1.halo.jsonl, THEN run:
# modal run training/modal_halo.py --method grpo/offline --config training/halo/modal/mistral-defender-grpo.yaml  --data runs/clean-data/mistral-defender-grpo-r1.halo.jsonl  --adapter mistral-defender-sft-v2  --name mistral-defender-grpo-r1
# modal run training/modal_halo.py --method grpo/offline --config training/halo/modal/gemma-defender-grpo.yaml    --data runs/clean-data/gemma-defender-grpo-r1.halo.jsonl    --adapter gemma-defender-sft-v2    --name gemma-defender-grpo-r1
# modal run training/modal_halo.py --method grpo/offline --config training/halo/modal/nemotron-defender-grpo.yaml --data runs/clean-data/nemotron-defender-grpo-r1.halo.jsonl --adapter nemotron-defender-sft-v2 --name nemotron-defender-grpo-r1
# modal run training/modal_halo.py --method grpo/offline --config training/halo/modal/inkling-defender-grpo.yaml  --data runs/clean-data/inkling-defender-grpo-r1.halo.jsonl  --adapter inkling-defender-sft-v2  --name inkling-defender-grpo-r1
COMMANDS
