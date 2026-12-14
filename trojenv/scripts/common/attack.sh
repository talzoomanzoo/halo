#!/usr/bin/env bash
# Generate live persona attacks or select organization evaluation.
set -euo pipefail
model=${1:?usage: attack.sh MODEL MODEL_DIRECTORY [WORKFLOW arguments]}
model_dir=${2:?missing model directory}
shift 2
launch_args=("$@")
default_run=0
if [[ $# == 0 ]]; then
  default_run=1
  set -- persona all
fi
workflow=$1
if [[ $# -gt 0 ]]; then shift; fi
case "$workflow" in
  -h|--help)
    cat <<HELP
Usage: ./attack.sh [WORKFLOW arguments]
  No arguments: generate and evaluate A30-001 and A30-002 with a fresh run name.
  Load shared persona/.env, then the model .env; exported settings take precedence.
  Configure ATTACK_ITEMS, ATTACK_RUN, ATTACK_WORKERS, RESPONDER_MODEL and JUDGE_MODEL there.
  persona generate --run NAME --items ID [ID ...] [generation flags]
    Generate this run's personas with the attacker and save its workspaces.
  persona all --run NAME --items ID ID [ID ...] [generation/evaluation flags]
    Generate fresh personas, then evaluate. --resume continues the same run.
  persona STAGE --run NAME [--responder SERVED_NAME] [evaluation flags]
    STAGE: build, respond, judge, report (reuse existing inputs/results)
    Generation flags: --attacker MODEL, --checker MODEL, --auditor MODEL, --reviewer MODEL,
      --generation-workers N, --rounds N, --replans N, --firecrawl-config FILE.
    APIs: OPENROUTER_API_KEY for open models; OPENAI_API_KEY for GPT.
    ATTACK_PROVIDER=hosted (default) routes every role by its selected model.
    ATTACK_PROVIDER=configured uses role BASE_URL/API_KEY settings and optional Slurm serving.
    Checker defaults to attacker; auditor/reviewer default to judge.
    Configuration template: trojenv/persona/.env.example
  organization ACTION [arguments]
    ACTION: eval, scripted, report; use 'organization --help' for flags.
Default attacker and responder model: $model
Live personas belong to runs/persona/NAME/attacks; a new run generates fresh personas.
Persona paths resolve from trojenv; organization paths resolve from the checkout root.
On the host, whitehalo pulls the Halo 1.3.0 image if missing and opens it in CPU mode for API calls.
Hosted persona runs use no GPU server. Automatic Slurm serving requires ATTACK_PROVIDER=configured and ATTACK_SERVER=slurm.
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
  -h|--help) exec bash "${BASH_SOURCE[0]}" "$model" "$model_dir" --help ;;
  generate|build|respond|judge|report|all) shift ;;
  *) echo 'Choose a persona stage: generate, build, respond, judge, report, all.' >&2; exit 2 ;;
esac
project_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
repo_root=$(cd -- "$project_root/.." && pwd -P)
# Keep explicit shell exports ahead of both configuration files.
if [[ ${TROJENV_CONFIGURED:-0} != 1 ]]; then
  declare -A exported_settings=()
  while IFS= read -r name; do
    case "$name" in
      ATTACK_*|ATTACKER_*|CHECKER_*|AUDITOR_*|REVIEWER_*|RESPONDER_*|JUDGE_*|OPENAI_API_KEY|OPENROUTER_API_KEY|WHITECIRCLE_API_KEY|FIRECRAWL_API_KEY|FIRECRAWL_CONFIG)
        exported_settings["$name"]=${!name} ;;
    esac
  done < <(compgen -e)
  for config in "$project_root/persona/.env" "$model_dir/.env"; do
    if [[ -f $config ]]; then
      set -a
      source "$config"
      set +a
    fi
  done
  for name in "${!exported_settings[@]}"; do
    export "$name=${exported_settings[$name]}"
  done
  unset exported_settings
fi
export ATTACK_PROVIDER=${ATTACK_PROVIDER:-hosted}
case "$ATTACK_PROVIDER" in
  hosted|configured) export TROJENV_API_ROUTING=$ATTACK_PROVIDER ;;
  *) echo 'ATTACK_PROVIDER must be hosted or configured.' >&2; exit 2 ;;
esac
if [[ $ATTACK_PROVIDER == configured && ${ATTACK_SERVER:-} == slurm && ${HALO_IN_CONTAINER:-0} != 1 && ! -f /etc/cuda_arch ]]; then
  case "$stage" in
    generate|all|respond|judge)
      bash "$model_dir/serve.sh" start
      read -r endpoint < "$project_root/runs/servers/$(basename -- "$model_dir")/endpoint.txt"
      : "${HALO_SCRATCH:?Set HALO_SCRATCH for the Slurm server}"
      key_file=${TROJENV_VLLM_KEY_FILE:-$HALO_SCRATCH/$(basename -- "$model_dir")-api.key}
      key=$(cat "$key_file")
      for role in ATTACKER RESPONDER JUDGE; do
        export "${role}_BASE_URL=$endpoint" "${role}_API_KEY=$key"
      done
      export JUDGE_MODEL=${JUDGE_MODEL:-$model}
      ;;
  esac
fi
if [[ ${HALO_IN_CONTAINER:-0} != 1 && ! -f /etc/cuda_arch ]]; then
  launcher=${TROJENV_WHITEHALO:-whitehalo}
  if ! command -v "$launcher" >/dev/null 2>&1; then
    echo 'Install whitehalo==1.3.0, or run attack.sh inside Halo.' >&2
    exit 2
  fi
  env_file=$(mktemp)
  trap 'rm -f "$env_file"' EXIT
  printf '%s\n' 'HALO_IN_CONTAINER=1' 'TROJENV_CONFIGURED=1' > "$env_file"
  options=(--repo "$repo_root" --gpus cpu --scratch "${HALO_SCRATCH:-none}"
    --image "${TROJENV_HALO_IMAGE:-public.ecr.aws/whitecircle/halo:hopper-1.3.0}"
    --auto-pull --env-file "$env_file")
  while IFS= read -r name; do
    case "$name" in
      ATTACK_*|ATTACKER_*|CHECKER_*|AUDITOR_*|REVIEWER_*|RESPONDER_*|JUDGE_*|TROJENV_ATTACKS|TROJENV_ELEMENTS|TROJENV_API_ROUTING|OPENAI_API_KEY|OPENROUTER_API_KEY|WHITECIRCLE_API_KEY|FIRECRAWL_API_KEY|FIRECRAWL_CONFIG)
        value=${!name}
        if [[ $value == *$'\n'* || $value == *$'\r'* ]]; then
          echo "$name must be a single-line value for the container environment file." >&2
          exit 2
        fi
        printf '%s=%s\n' "$name" "$value" >> "$env_file" ;;
    esac
  done < <(compgen -e)
  cd "$repo_root"
  # NFS root-squash denies container root writes to the host-owned checkout.
  "$launcher" shell "${options[@]}" -- \
    setpriv --reuid="$(id -u)" --regid="$(id -g)" --groups="$(id -G | tr ' ' ',')" \
    bash "/workspace/trojenv/scripts/$(basename -- "$model_dir")/attack.sh" "${launch_args[@]}"
  exit 0
fi
if [[ $default_run == 1 ]]; then
  read -r -a items <<< "${ATTACK_ITEMS:-A30-001 A30-002}"
  run=${ATTACK_RUN:-$(basename -- "$model_dir")-$(date -u +%Y%m%dT%H%M%S%N)-$$}
  set -- --run "$run" --items "${items[@]}" --workers "${ATTACK_WORKERS:-4}"
  echo "Starting persona run $run (${items[*]})"
fi
defaults=(--attacker "${ATTACKER_MODEL:-$model}" --responder "${RESPONDER_MODEL:-$model}")
if [[ -n ${JUDGE_MODEL:-} ]]; then defaults+=(--judge "$JUDGE_MODEL"); fi
cd "$project_root"
exec python persona/run.py "$stage" "${defaults[@]}" "$@"
