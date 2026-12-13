#!/usr/bin/env bash
# Generate persona attacks and evaluate nvidia/NVIDIA-Nemotron-3-Nano-4B-BF16 without training.
set -euo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec bash "$script_dir/../common/attack.sh" "nvidia/NVIDIA-Nemotron-3-Nano-4B-BF16" "$script_dir" "$@"
