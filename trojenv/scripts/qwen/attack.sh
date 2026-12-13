#!/usr/bin/env bash
# Generate persona attacks and evaluate Qwen/Qwen3.5-4B without training.
set -euo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec bash "$script_dir/../common/attack.sh" "Qwen/Qwen3.5-4B" "$script_dir" "$@"
