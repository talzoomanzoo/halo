#!/usr/bin/env bash
# Generate persona attacks and evaluate mistralai/Ministral-3-3B-Instruct-2512-BF16 without training.
set -euo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec bash "$script_dir/../common/attack.sh" "mistralai/Ministral-3-3B-Instruct-2512-BF16" "$script_dir" "$@"
