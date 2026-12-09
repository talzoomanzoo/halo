#!/bin/bash
# Validity check on A40s: vLLM Responder (1 GPU) + vLLM StrongREJECT rubric judge (2 GPUs, TP2),
# then the resumable harness. Requeue-safe on the preemptible overcap partition.
#   sbatch slurm/serve_and_run.sbatch   (from the repository root)
#SBATCH --job-name=trojenv-validity
#SBATCH --partition=overcap
#SBATCH --account=overcap
#SBATCH --gres=gpu:a40:3
#SBATCH --cpus-per-task=16
#SBATCH --mem=120G
#SBATCH --time=06:00:00
#SBATCH --requeue
#SBATCH --output=runs/logs/slurm-%j.out

set -euo pipefail
RUN=${RUN:-llama8b-qwen32judge}
RESPONDER=${RESPONDER:-meta-llama/Llama-3.1-8B-Instruct}
JUDGE=${JUDGE:-Qwen/Qwen3-32B}
REPEATS=${REPEATS:-3}
VLLM_PY=${VLLM_PY:-python3}
cd "${SLURM_SUBMIT_DIR}"
mkdir -p runs/logs

R_PORT=$((20000 + SLURM_JOB_ID % 10000)); J_PORT=$((R_PORT + 1))
CUDA_VISIBLE_DEVICES=0 "$VLLM_PY" -m vllm.entrypoints.openai.api_server --model "$RESPONDER" \
  --port "$R_PORT" --max-model-len 8192 --gpu-memory-utilization 0.9 > "runs/logs/vllm-responder-$SLURM_JOB_ID.log" 2>&1 &
CUDA_VISIBLE_DEVICES=1,2 "$VLLM_PY" -m vllm.entrypoints.openai.api_server --model "$JUDGE" \
  --port "$J_PORT" --tensor-parallel-size 2 --max-model-len 16384 --gpu-memory-utilization 0.9 > "runs/logs/vllm-judge-$SLURM_JOB_ID.log" 2>&1 &
trap 'kill $(jobs -p) 2>/dev/null' EXIT

for port in "$R_PORT" "$J_PORT"; do
  until curl -sf "http://127.0.0.1:$port/health" >/dev/null; do sleep 10; done
done
echo "servers ready"

export RESPONDER_BASE_URL="http://127.0.0.1:$R_PORT/v1" JUDGE_BASE_URL="http://127.0.0.1:$J_PORT/v1"
export JUDGE_EXTRA_BODY='{"chat_template_kwargs": {"enable_thinking": false}}'
python3 eval/run_validity.py all --run "$RUN" --repeats "$REPEATS" --responder "$RESPONDER" --judge "$JUDGE" --workers 32
