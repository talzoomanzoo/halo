#!/usr/bin/env bash
# Generate persona attacks and evaluate thinkingmachines/Inkling-2-Mini without training.
set -euo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec bash "$script_dir/../common/attack.sh" "thinkingmachines/Inkling-2-Mini" "$script_dir" "$@"
