#!/usr/bin/env bash
# Organization experiment entry point for Qwen/Qwen3.5-4B.
set -euo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec bash "$script_dir/run_model.sh" "Qwen/Qwen3.5-4B" "$@"
