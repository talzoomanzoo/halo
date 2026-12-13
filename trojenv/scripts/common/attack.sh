#!/usr/bin/env bash
# Generate live persona attacks or select organization evaluation.
set -euo pipefail
model=${1:?usage: attack.sh MODEL WORKFLOW [arguments]}
shift
workflow=${1:---help}
if [[ $# -gt 0 ]]; then shift; fi
case "$workflow" in
  -h|--help)
    cat <<HELP
Usage: bash <model>/attack.sh WORKFLOW [arguments]
  persona generate --run NAME --items ID [ID ...] [generation flags]
    Generate this run's personas with the attacker and save its workspaces.
  persona all --run NAME --items ID ID [ID ...] [generation/evaluation flags]
    Generate fresh personas, then evaluate. --resume continues the same run.
  persona STAGE --run NAME [--responder SERVED_NAME] [evaluation flags]
    STAGE: build, respond, judge, report (reuse existing inputs/results)
    Generation flags: --attacker MODEL, --checker MODEL, --auditor MODEL, --reviewer MODEL,
      --generation-workers N, --rounds N, --replans N.
    Endpoints: ATTACKER_BASE_URL, RESPONDER_BASE_URL, JUDGE_BASE_URL and corresponding *_API_KEY.
    Checker defaults to attacker; auditor/reviewer default to judge.
    Configuration template: trojenv/persona/.env.example
  organization ACTION [arguments]
    ACTION: eval, scripted, report; use 'organization --help' for flags.
Default attacker and responder model: $model
Live personas belong to runs/persona/NAME/attacks; a new run generates fresh personas.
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
stage=${1:---help}
case "$stage" in
  -h|--help) exec bash "${BASH_SOURCE[0]}" "$model" --help ;;
  generate|build|respond|judge|report|all) shift ;;
  *) echo 'Choose a persona stage: generate, build, respond, judge, report, all.' >&2; exit 2 ;;
esac
if [[ ${HALO_IN_CONTAINER:-0} != 1 && ! -f /etc/cuda_arch ]]; then
  echo 'Run inside the Halo image with whitehalo shell.' >&2
  exit 2
fi
project_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
cd "$project_root"
exec python persona/run.py "$stage" --attacker "${ATTACKER_MODEL:-$model}" --responder "$model" "$@"
