#!/usr/bin/env bash
# Allocate a Slurm GPU and publish this model's API endpoint on the shared checkout.
set -euo pipefail
model=${1:?usage: serve.sh MODEL MODEL_DIRECTORY [start|status|logs|stop]}
model_dir=${2:?missing model directory}
shift 2
family=$(basename -- "$model_dir")
case "$family" in gemma|mistral|nemotron|qwen|inkling|muse) ;; *) echo "Unsupported server family: $family" >&2; exit 2 ;; esac
project_root=$(cd -- "$model_dir/../.." && pwd -P)
export TROJENV_REPO_ROOT=$(cd -- "$project_root/.." && pwd -P)
action=${1:-start}
if [[ $action == --help || $action == -h ]]; then
  echo 'Usage: bash serve.sh [start|status|logs|stop]'
  echo 'Configure HALO_SCRATCH, TROJENV_SLURM_ACCOUNT and TROJENV_SLURM_PARTITION in .env.'
  if [[ $family == inkling ]]; then
    echo 'Inkling Mini requires TROJENV_VLLM_IMAGE for a compatible vLLM >=0.35 build; the Small image is unsupported.'
  fi
  exit 0
fi
for config in "$project_root/persona/.env" "$model_dir/.env"; do
  if [[ -f $config ]]; then set -a; source "$config"; set +a; fi
done
export TROJENV_VLLM_MODEL=${ATTACKER_MODEL:-$model}
export TROJENV_VLLM_FAMILY=$family
state_dir="$project_root/runs/servers/$family"
mkdir -p "$state_dir" "$project_root/runs/logs"
if [[ $action == start || $action == stop ]]; then
  exec 9>"$state_dir/launcher.lock"
  flock -w 1900 9
fi
export TROJENV_VLLM_ENDPOINT_FILE="$state_dir/endpoint.txt"
job_file="$state_dir/job.id"
model_file="$state_dir/model.txt"
job=''
if [[ -f $job_file ]]; then read -r job < "$job_file"; fi
if [[ -n $job && ! $job =~ ^[0-9]+$ ]]; then echo "Invalid job ID in $job_file" >&2; exit 2; fi
active=0
if [[ -n $job ]] && [[ $(squeue -h -u "$USER" -j "$job" -o '%j' 2>/dev/null) == "trojenv-$family" ]]; then active=1; fi
case "$action" in
  status)
    if [[ $active == 1 ]]; then squeue -j "$job"; else echo "No active $family server job."; fi
    if [[ -f $TROJENV_VLLM_ENDPOINT_FILE ]]; then cat "$TROJENV_VLLM_ENDPOINT_FILE"; fi
    exit 0 ;;
  logs)
    [[ -n $job ]] || { echo "No saved $family job." >&2; exit 2; }
    exec tail -n 80 -f "$project_root/runs/logs/$family-vllm-$job.log" ;;
  stop)
    if [[ $active == 1 ]]; then scancel "$job"; fi
    rm -f "$job_file" "$model_file" "$TROJENV_VLLM_ENDPOINT_FILE"
    exit 0 ;;
  start) ;;
  *) echo 'Choose start, status, logs or stop.' >&2; exit 2 ;;
esac
if [[ $active == 1 && ( ! -f $model_file || $(cat "$model_file") != "$TROJENV_VLLM_MODEL" ) ]]; then
  echo "The saved $family server does not match $TROJENV_VLLM_MODEL; use bash serve.sh stop before changing models." >&2
  exit 2
fi
if [[ $active == 0 ]]; then
  default_gres=gpu:l40s:1
  if [[ $family == inkling ]]; then
    default_gres=gpu:h200:1
    if [[ -z ${TROJENV_VLLM_IMAGE:-} || $TROJENV_VLLM_IMAGE == *vllm-0.32.0* || $TROJENV_VLLM_IMAGE == *vllm-0.34.0rc1* ]]; then
      echo 'Inkling Mini needs TROJENV_VLLM_IMAGE for a compatible vLLM >=0.35 build; Halo release/Small images are unsupported.' >&2
      exit 2
    fi
  fi
  : "${HALO_SCRATCH:?Set HALO_SCRATCH to a shared large scratch directory}"
  : "${TROJENV_SLURM_ACCOUNT:?Set TROJENV_SLURM_ACCOUNT}"
  : "${TROJENV_SLURM_PARTITION:?Set TROJENV_SLURM_PARTITION}"
  export TROJENV_VLLM_KEY_FILE=${TROJENV_VLLM_KEY_FILE:-$HALO_SCRATCH/$family-api.key}
  [[ -s $TROJENV_VLLM_KEY_FILE ]] || { echo "Create a private API key in $TROJENV_VLLM_KEY_FILE" >&2; exit 2; }
  rm -f "$TROJENV_VLLM_ENDPOINT_FILE"
  job=$(sbatch --parsable --job-name="trojenv-$family" \
    --account="$TROJENV_SLURM_ACCOUNT" --partition="$TROJENV_SLURM_PARTITION" \
    --gres="${TROJENV_SLURM_GRES:-$default_gres}" --chdir="$TROJENV_REPO_ROOT" \
    --output="$project_root/runs/logs/$family-vllm-%j.log" "$project_root/slurm/serve_model.sbatch")
  job=${job%%;*}
  printf '%s\n' "$job" > "$job_file"
  printf '%s\n' "$TROJENV_VLLM_MODEL" > "$model_file"
  echo "Submitted $family server job $job. Log: $project_root/runs/logs/$family-vllm-$job.log"
fi
flock -u 9
exec 9>&-
deadline=$((SECONDS + ${TROJENV_VLLM_WAIT:-1800}))
while (( SECONDS < deadline )); do
  if [[ -s $TROJENV_VLLM_ENDPOINT_FILE ]]; then
    read -r endpoint < "$TROJENV_VLLM_ENDPOINT_FILE"
    if curl --max-time 5 -fsS "${endpoint%/v1}/health" >/dev/null 2>&1; then
      echo "$family ready: $endpoint (Slurm job $job)"
      exit 0
    fi
  fi
  if [[ -z $(squeue -h -u "$USER" -j "$job" -o '%T' 2>/dev/null) ]]; then
    echo "$family job $job ended before its endpoint was ready." >&2
    tail -n 60 "$project_root/runs/logs/$family-vllm-$job.log" >&2
    exit 1
  fi
  echo "Waiting for $family job $job: $(squeue -h -j "$job" -o '%T %R')"
  sleep 10
done
echo "$family job $job is still starting; inspect it with bash serve.sh logs or stop it with bash serve.sh stop." >&2
exit 1
