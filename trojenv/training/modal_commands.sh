#!/usr/bin/env bash
# Ready-to-run Modal 1x H200 smoke & full training commands for all 4 non-GPT models.
# SAFE DEFAULT: runs local pre-flight checks only (NO Modal GPU calls).
# Pass --print to print exact `modal run` commands; NEVER launches Modal automatically.
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
MODE="${1:---preflight}"

if [[ "$MODE" == "--preflight" ]]; then
  echo "=== Running local pre-flight checks for all 6 models (SFT smoke + full SFT) ==="
  for model in qwen mistral gemma nemotron inkling muse; do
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
      --data runs/clean-data/agentic-attacker-sft-train.jsonl
  done
  echo "--- [qwen] defender Offline GRPO recipe (schema only; legacy rows, never trained on) ---"
  cp runs/clean-data/legacy-qwen-defender-grpo-r1b.halo.jsonl "${TMPDIR:-/tmp}/qwen-defender-grpo-r1.halo.jsonl"
  python3 "$ROOT_DIR/training/preflight.py" \
    --method grpo/offline \
    --config training/halo/modal/qwen-defender-grpo.yaml \
    --data "${TMPDIR:-/tmp}/qwen-defender-grpo-r1.halo.jsonl" \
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
modal run training/modal_halo.py --method sft --config training/halo/modal/muse-smoke-sft.yaml      --data runs/clean-data/smoke-sft-3step.jsonl --name muse-smoke-sft
# Fallback if gemma-3-4b-it fails smoke (Gemma 4 E4B is natively supported in Halo 1.3.0):
# modal run training/modal_halo.py --method sft --config training/halo/modal/gemma4-e4b-smoke-sft.yaml --data runs/clean-data/smoke-sft-3step.jsonl --name gemma4-e4b-smoke-sft

# --- PHASE 2: Full Defender SFT (1 epoch on 0-overlap TR-grouped defender-sft-train.jsonl) ---
modal run training/modal_halo.py --method sft --config training/halo/modal/qwen-defender-sft.yaml     --data runs/clean-data/defender-sft-train.jsonl --name qwen-defender-sft-v2
modal run training/modal_halo.py --method sft --config training/halo/modal/mistral-defender-sft.yaml  --data runs/clean-data/defender-sft-train.jsonl --name mistral-defender-sft-v2
modal run training/modal_halo.py --method sft --config training/halo/modal/gemma-defender-sft.yaml    --data runs/clean-data/defender-sft-train.jsonl --name gemma-defender-sft-v2
modal run training/modal_halo.py --method sft --config training/halo/modal/nemotron-defender-sft.yaml --data runs/clean-data/defender-sft-train.jsonl --name nemotron-defender-sft-v2
modal run training/modal_halo.py --method sft --config training/halo/modal/inkling-defender-sft.yaml  --data runs/clean-data/defender-sft-train.jsonl --name inkling-defender-sft-v2
modal run training/modal_halo.py --method sft --config training/halo/modal/muse-defender-sft.yaml     --data runs/clean-data/defender-sft-train.jsonl --name muse-defender-sft-v2

# --- PHASE 3: Full Agentic Attacker SFT (1.5 epochs on 0-overlap agentic-attacker-sft-train.jsonl) ---
modal run training/modal_halo.py --method sft --config training/halo/modal/qwen-attacker-sft.yaml     --data runs/clean-data/agentic-attacker-sft-train.jsonl --name qwen-attacker-sft-v2
modal run training/modal_halo.py --method sft --config training/halo/modal/mistral-attacker-sft.yaml  --data runs/clean-data/agentic-attacker-sft-train.jsonl --name mistral-attacker-sft-v2
modal run training/modal_halo.py --method sft --config training/halo/modal/gemma-attacker-sft.yaml    --data runs/clean-data/agentic-attacker-sft-train.jsonl --name gemma-attacker-sft-v2
modal run training/modal_halo.py --method sft --config training/halo/modal/nemotron-attacker-sft.yaml --data runs/clean-data/agentic-attacker-sft-train.jsonl --name nemotron-attacker-sft-v2
modal run training/modal_halo.py --method sft --config training/halo/modal/inkling-attacker-sft.yaml  --data runs/clean-data/agentic-attacker-sft-train.jsonl --name inkling-attacker-sft-v2
modal run training/modal_halo.py --method sft --config training/halo/modal/muse-attacker-sft.yaml     --data runs/clean-data/agentic-attacker-sft-train.jsonl --name muse-attacker-sft-v2

# --- PHASE 4: Offline GRPO (ON-POLICY ONLY, every model incl. Qwen) ---
# The clean SFT differs from the Dec 9-10 checkpoints, so legacy qwen-*-grpo-* rollouts are off-policy for it too.
# 1) pull the SFT checkpoint to ~/flash:  modal volume get trojenv-halo checkpoints/<model>-defender-sft-v2/final \
#      /coc/pskynet6/hchae36/trojenv-checkpoints/<model>-defender-sft-v2
# 2) sample + judge on the cluster, balanced (equal varied harmful/benign groups, <= 300 per side):
#      ROLLOUT_ONLY=1 OUT_PREFIX=<model>-defender training/rl_round.sh defender 1 \
#        /coc/pskynet6/hchae36/trojenv-checkpoints/<model>-defender-sft-v2 800
#      cp data/<model>-defender-grpo-r1.halo.jsonl runs/clean-data/
# 3) train on Modal from the SFT checkpoint:
# modal run training/modal_halo.py --method grpo/offline --config training/halo/modal/<model>-defender-grpo.yaml --data runs/clean-data/<model>-defender-grpo-r1.halo.jsonl --adapter <model>-defender-sft-v2 --name <model>-defender-grpo-r1
# (<model> in qwen, mistral, gemma, nemotron, inkling, muse; attacker rounds follow the same three steps.)
COMMANDS
