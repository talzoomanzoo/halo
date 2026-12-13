#!/usr/bin/env bash
# Serve google/gemma-3-4b-it on a Slurm GPU.
set -euo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec bash "$script_dir/../common/serve.sh" "google/gemma-3-4b-it" "$script_dir" "$@"
