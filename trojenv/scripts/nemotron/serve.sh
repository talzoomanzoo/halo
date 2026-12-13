#!/usr/bin/env bash
# Serve nvidia/NVIDIA-Nemotron-3-Nano-4B-BF16 on a Slurm GPU.
set -euo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec bash "$script_dir/../common/serve.sh" "nvidia/NVIDIA-Nemotron-3-Nano-4B-BF16" "$script_dir" "$@"
