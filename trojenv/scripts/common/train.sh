#!/usr/bin/env bash
# Launch an explicitly supplied role-specific Halo recipe.
set -euo pipefail
experiment=${1:?usage: train.sh EXPERIMENT ROLE METHOD CONFIG [overrides]}
role=${2:?missing role}
shift 2
if [[ $# = 0 || ${1:-} = --help || ${1:-} = -h ]]; then
  cat <<HELP
Usage: bash $experiment/${role}_train.sh METHOD CONFIG [--key=value ...]
  METHOD: sft or grpo/offline
  CONFIG: reviewed Halo recipe, absolute or relative to your current directory.
Set TROJENV_NPROC to the allocated process count. LAUNCH defaults to torchrun.
Run inside Halo 1.3.0. Dataset and output paths in the recipe resolve from trojenv.
The recipe and explicit overrides select the checkpoint, chat template, data and rewards.
No model is substituted. Supply $role data for the $experiment experiment.
Draft model profiles are not training recipes. Organization training data remains unfinished.
HELP
  exit 0
fi
if [[ $# -lt 2 ]]; then
  echo 'Supply METHOD and CONFIG; use --help.' >&2
  exit 2
fi
method=$1
config=$2
shift 2
case "$method" in
  sft|grpo/offline) ;;
  *) echo 'METHOD must be sft or grpo/offline.' >&2; exit 2 ;;
esac
[[ -f "$config" ]] || { echo "Recipe does not exist: $config" >&2; exit 2; }
config=$(cd -- "$(dirname -- "$config")" && pwd -P)/$(basename -- "$config")
if [[ ! ${TROJENV_NPROC:-} =~ ^[1-9][0-9]*$ ]]; then
  echo 'Set TROJENV_NPROC to the positive process count allocated for this recipe.' >&2
  exit 2
fi
project_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
case "$config" in
  "$project_root"/configs/models/*)
    echo 'Draft model profiles are not executable Halo recipes; supply a reviewed training config.' >&2
    exit 2 ;;
esac
export LAUNCH=${LAUNCH:-torchrun}
exec bash "$project_root/training/launch.sh" "$method" "$config" "$@"
