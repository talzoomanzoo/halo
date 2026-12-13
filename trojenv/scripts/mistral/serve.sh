#!/usr/bin/env bash
# Serve mistralai/Ministral-3-3B-Instruct-2512-BF16 on a Slurm GPU.
set -euo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec bash "$script_dir/../common/serve.sh" "mistralai/Ministral-3-3B-Instruct-2512-BF16" "$script_dir" "$@"
