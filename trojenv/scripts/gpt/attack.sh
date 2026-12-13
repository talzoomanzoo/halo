#!/usr/bin/env bash
# Generate persona attacks and evaluate openai/gpt-6-luna without training.
set -euo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec bash "$script_dir/../common/attack.sh" "openai/gpt-6-luna" "$script_dir" "$@"
