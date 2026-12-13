#!/usr/bin/env bash
# Organization experiment entry point for openai/gpt-oss-20b.
set -euo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec bash "$script_dir/run_model.sh" "openai/gpt-oss-20b" "$@"
