#!/usr/bin/env bash
# Validate or replay a shared organization cohort without model calls.
set -euo pipefail
if [[ $# = 0 || ${1:-} = --help || ${1:-} = -h ]]; then
  echo 'Usage: bash validate.sh --cohort PATH --output PATH [--num-samples N]'
  echo '       bash validate.sh --verify PATH'
  echo 'Run inside the Halo 1.3.0 image. Relative paths resolve from the checkout root.'
  exit 0
fi
if [[ ${HALO_IN_CONTAINER:-0} != 1 && ! -f /etc/cuda_arch ]]; then
  echo 'Run inside the Halo image with whitehalo shell.' >&2
  exit 2
fi
repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
cd "$repo_root"
exec python -m trojenv.eval.validate_organization "$@"
