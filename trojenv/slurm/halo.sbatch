#!/bin/bash
# Halo training through whitehalo; submit from trojenv after mkdir -p runs/logs.
#   METHOD=sft CONFIG=training/halo/defender-sft.yaml sbatch --gres=gpu:a40:4 slurm/halo.sbatch [extra --key=value overrides]
#   METHOD=grpo/offline ...
#SBATCH --job-name=trojenv-halo
#SBATCH --partition=overcap
#SBATCH --account=overcap
#SBATCH --gres=gpu:a40:4
#SBATCH --cpus-per-task=24
#SBATCH --mem=320G
#SBATCH --time=12:00:00
#SBATCH --requeue
#SBATCH --output=runs/logs/halo-%j.out
set -euo pipefail
cd "${SLURM_SUBMIT_DIR}"
[[ -f training/launch.sh ]] || { echo "Submit from halo-private/trojenv." >&2; exit 2; }
HALO_ROOT=$(cd .. && pwd -P)
GPU_IDS=${TROJENV_GPUS:-${CUDA_VISIBLE_DEVICES:-}}
[[ $GPU_IDS =~ ^[0-9]+(,[0-9]+)*$ ]] || {
  echo "Set TROJENV_GPUS to the allocated GPU indices if CUDA_VISIBLE_DEVICES is unavailable or uses UUIDs." >&2
  exit 2
}
IFS=, read -r -a GPU_LIST <<< "$GPU_IDS"
OPTIONS=(--repo "$HALO_ROOT" --gpus "$GPU_IDS" --mount "$HALO_ROOT:$HALO_ROOT"
  --env HALO_IN_CONTAINER=1 --env "LAUNCH=${LAUNCH:-fsdp2}"
  --env "TROJENV_NPROC=${TROJENV_NPROC:-${#GPU_LIST[@]}}"
  --env "TROJENV_MASTER_PORT=$((20000 + SLURM_JOB_ID % 20000))")
[[ -z ${TROJENV_HALO_IMAGE:-} ]] || OPTIONS+=(--image "$TROJENV_HALO_IMAGE")
cd "$HALO_ROOT"
exec "${TROJENV_WHITEHALO:-whitehalo}" shell "${OPTIONS[@]}" -- \
  bash /workspace/trojenv/training/launch.sh "${METHOD:?set METHOD}" "${CONFIG:?set CONFIG}" "$@"
