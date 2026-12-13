#!/usr/bin/env bash
# Organization experiment entry point for google/gemma-3-4b-it.
set -euo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec bash "$script_dir/run_model.sh" "google/gemma-3-4b-it" "$@"
