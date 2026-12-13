#!/usr/bin/env bash
# Organization experiment entry point for nvidia/NVIDIA-Nemotron-3-Nano-4B-BF16.
set -euo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec bash "$script_dir/run_model.sh" "nvidia/NVIDIA-Nemotron-3-Nano-4B-BF16" "$@"
