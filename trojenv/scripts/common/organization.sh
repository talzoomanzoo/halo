#!/usr/bin/env bash
# Dispatch organization experiments from a per-model entry point.
set -euo pipefail
model=${1:?usage: organization.sh MODEL ACTION [arguments]}
shift
action=${1:---help}
if [[ $# -gt 0 ]]; then shift; fi
case "$action" in
  -h|--help)
    cat <<HELP
Usage: bash <model>/attack.sh organization ACTION [arguments]
  eval       --bundle PATH --output PATH --base-url URL [--model SERVED_NAME] [evaluation flags]
  scripted   --bundle PATH --output PATH [evaluation flags]
  report     --bundle PATH --run PATH
Default served model: $model
Run inside the Halo 1.3.0 image. Relative paths resolve from the checkout root.
Servers must be started separately. Use attacker_train.sh or defender_train.sh with an explicit recipe.
HELP
    exit 0 ;;
  train|sft|grpo)
    echo 'Training is deferred: organization datasets and executable model recipes are not ready.' >&2
    exit 2 ;;
  eval|scripted|report) ;;
  *) echo "Unknown action: $action. Use --help." >&2; exit 2 ;;
esac
if [[ ${HALO_IN_CONTAINER:-0} != 1 && ! -f /etc/cuda_arch ]]; then
  echo 'Run inside the Halo image with whitehalo shell.' >&2
  exit 2
fi
repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd -P)
cd "$repo_root"
case "$action" in
  eval)
    for arg in "$@"; do
      [[ $arg != --scripted && $arg != --scripted=* ]] || {
        echo 'Use the scripted action for checks without a model.' >&2; exit 2;
      }
    done
    exec python -m trojenv.eval.run_organization --model "$model" "$@" ;;
  scripted) exec python -m trojenv.eval.run_organization --scripted "$@" ;;
  report) exec python -m trojenv.eval.organization_results "$@" ;;
esac
