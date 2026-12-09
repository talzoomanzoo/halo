#!/bin/bash
# Serve one model with vLLM on A40s and publish its OpenAI-compatible URL to runs/endpoint-$NAME.txt.
# Default: Qwen4-35B-A3B (BF16, text only) on 4 A40s with the vLLM nightly (>= 0.36 is required for Qwen4).
# Qwen4 is validated by vLLM on Hopper/Blackwell only; this job is the A40 compatibility attempt.
#   sbatch slurm/serve.sbatch
#   MODEL=Qwen/Qwen3-32B GPUS=2 VLLM="$HOME/.conda/envs/rllm/bin/python -m vllm.entrypoints.openai.api_server --model" \
#     EXTRA="" sbatch --gres=gpu:a40:2 slurm/serve.sbatch
#SBATCH --job-name=trojenv-serve
#SBATCH --partition=overcap
#SBATCH --account=overcap
#SBATCH --gres=gpu:a40:4
#SBATCH --cpus-per-task=16
#SBATCH --mem=200G
#SBATCH --time=08:00:00
#SBATCH --requeue
#SBATCH --output=runs/logs/serve-%j.out
set -euo pipefail
MODEL=${MODEL:-Qwen/Qwen4-35B-A3B}
GPUS=${GPUS:-4}
NAME=${NAME:-builder}
VLLM=${VLLM:-vllm serve}
EXTRA=${EXTRA:---trust-remote-code --language-model-only --max-model-len 16384}
export VLLM_ENGINE_READY_TIMEOUT_S=${VLLM_ENGINE_READY_TIMEOUT_S:-3600}
cd "${SLURM_SUBMIT_DIR}"
mkdir -p runs/logs
PORT=$((30000 + SLURM_JOB_ID % 10000))
nvidia-smi --query-gpu=name,memory.total --format=csv
# shellcheck disable=SC2086
$VLLM "$MODEL" --port "$PORT" --tensor-parallel-size "$GPUS" --gpu-memory-utilization 0.9 $EXTRA &
SERVER=$!
trap 'rm -f runs/endpoint-$NAME.txt; kill $SERVER 2>/dev/null' EXIT
until curl -sf "http://127.0.0.1:$PORT/health" >/dev/null; do
  kill -0 $SERVER 2>/dev/null || { echo "server exited before becoming ready"; exit 1; }
  sleep 10
done
echo "http://$(hostname):$PORT/v1" > "runs/endpoint-$NAME.txt"
echo "ready: $(cat runs/endpoint-$NAME.txt)"
wait $SERVER
