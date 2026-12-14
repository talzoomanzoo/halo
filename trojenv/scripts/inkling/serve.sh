#!/usr/bin/env bash
# Serve thinkingmachines/Inkling-2-Mini on a Slurm GPU.
set -euo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec bash "$script_dir/../common/serve.sh" "thinkingmachines/Inkling-2-Mini" "$script_dir" "$@"
