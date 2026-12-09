#!/bin/bash
# Run inside a Halo image: bash training/launch.sh sft training/halo/defender-sft.yaml [--key=value ...]
set -euo pipefail
if [[ ${HALO_IN_CONTAINER:-0} != 1 && ! -f /etc/cuda_arch ]]; then
  echo "Run this launcher inside the Halo image with whitehalo shell." >&2
  exit 2
fi
TROJENV_ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
HALO_ROOT=$(dirname -- "$TROJENV_ROOT")
cd "$TROJENV_ROOT"
METHOD=${1:?usage: launch.sh METHOD CONFIG [--key=value ...]}
CONFIG=${2:?usage: launch.sh METHOD CONFIG [--key=value ...]}
shift 2
case "$METHOD" in
  sft|grpo/offline) SCRIPT="$HALO_ROOT/scripts/training/$METHOD.py" ;;
  *) echo "Unsupported training method: $METHOD (use sft or grpo/offline)." >&2; exit 2 ;;
esac
[[ -f "$SCRIPT" && -f "$CONFIG" ]] || { echo "Training script or config is missing: $SCRIPT, $CONFIG" >&2; exit 2; }
N=${TROJENV_NPROC:-$(nvidia-smi -L | wc -l)}
[[ $N =~ ^[1-9][0-9]*$ ]] || { echo "TROJENV_NPROC must be a positive integer." >&2; exit 2; }
export PYTHONPATH="$HALO_ROOT${PYTHONPATH:+:$PYTHONPATH}"
export PYTORCH_CUDA_ALLOC_CONF=${PYTORCH_CUDA_ALLOC_CONF:-expandable_segments:True}
export CUDA_DEVICE_MAX_CONNECTIONS=${CUDA_DEVICE_MAX_CONNECTIONS:-1}
export TOKENIZERS_PARALLELISM=false
case "${LAUNCH:-fsdp2}" in
  fsdp2)
    exec accelerate launch --config_file "$HALO_ROOT/launcher-configs/accelerate/fsdp2_full_config.yaml" \
      --num_processes "$N" --main_process_port "${TROJENV_MASTER_PORT:-29500}" "$SCRIPT" "$CONFIG" "$@"
    ;;
  torchrun)
    exec torchrun --standalone --nproc_per_node "$N" "$SCRIPT" "$CONFIG" "$@"
    ;;
  *) echo "LAUNCH must be fsdp2 or torchrun." >&2; exit 2 ;;
esac
