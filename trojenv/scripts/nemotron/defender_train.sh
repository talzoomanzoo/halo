#!/usr/bin/env bash
# Launch a reviewed defender recipe for the nemotron experiment.
set -euo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec bash "$script_dir/../common/train.sh" "nemotron" "defender" "$@"
