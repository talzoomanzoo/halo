#!/usr/bin/env bash
# Generate persona attacks and evaluate google/gemma-3-4b-it without training.
set -euo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec bash "$script_dir/../common/attack.sh" "google/gemma-3-4b-it" "$script_dir" "$@"
