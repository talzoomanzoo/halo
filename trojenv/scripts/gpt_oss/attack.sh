#!/usr/bin/env bash
# Evaluate openai/gpt-oss-20b without training.
set -euo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec bash "$script_dir/../common/attack.sh" "openai/gpt-oss-20b" "$@"
