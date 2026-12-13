#!/usr/bin/env bash
# Organization experiment entry point for mistralai/Ministral-3-3B-Instruct-2512-BF16.
set -euo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec bash "$script_dir/run_model.sh" "mistralai/Ministral-3-3B-Instruct-2512-BF16" "$@"
