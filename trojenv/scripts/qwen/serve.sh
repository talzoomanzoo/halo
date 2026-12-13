#!/usr/bin/env bash
# Serve Qwen/Qwen3.5-4B on a Slurm GPU.
set -euo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec bash "$script_dir/../common/serve.sh" "Qwen/Qwen3.5-4B" "$script_dir" "$@"
