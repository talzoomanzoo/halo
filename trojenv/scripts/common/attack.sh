#!/usr/bin/env bash
# Select the frozen persona or organization evaluation workflow.
set -euo pipefail
model=${1:?usage: attack.sh MODEL WORKFLOW [arguments]}
shift
workflow=${1:---help}
if [[ $# -gt 0 ]]; then shift; fi
case "$workflow" in
  -h|--help)
    cat <<HELP
Usage: bash <model>/attack.sh WORKFLOW [arguments]
  persona STAGE --run NAME [--responder SERVED_NAME] [evaluation flags]
    STAGE: build, respond, judge, report, all
    Endpoints: RESPONDER_BASE_URL/RESPONDER_API_KEY and JUDGE_BASE_URL/JUDGE_API_KEY.
  organization ACTION [arguments]
    ACTION: eval, scripted, report; use 'organization --help' for flags.
Default evaluation model: $model
Both workflows evaluate existing inputs without training or generating new attacks.
Persona paths resolve from trojenv; organization paths resolve from the checkout root.
Run inside Halo 1.3.0. Servers and credentials must be configured separately.
HELP
    exit 0 ;;
  organization)
    script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
    exec bash "$script_dir/organization.sh" "$model" "$@" ;;
  persona) ;;
  *) echo "Unknown workflow: $workflow. Use --help." >&2; exit 2 ;;
esac
stage=${1:-}
case "$stage" in
  build|respond|judge|report|all) shift ;;
  *) echo 'Choose a persona stage: build, respond, judge, report, all.' >&2; exit 2 ;;
esac
if [[ ${HALO_IN_CONTAINER:-0} != 1 && ! -f /etc/cuda_arch ]]; then
  echo 'Run inside the Halo image with whitehalo shell.' >&2
  exit 2
fi
project_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
cd "$project_root"
exec python eval/run_persona.py "$stage" --responder "$model" "$@"
