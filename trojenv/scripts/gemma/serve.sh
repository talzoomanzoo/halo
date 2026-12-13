#!/usr/bin/env bash
# Allocate a Slurm GPU for Gemma and publish its API endpoint on the shared checkout.
set -euo pipefail
model_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
project_root=$(cd -- "$model_dir/../.." && pwd -P)
export TROJENV_REPO_ROOT=$(cd -- "$project_root/.." && pwd -P)
action=${1:-start}
if [[ $action == --help || $action == -h ]]; then
  echo 'Usage: bash serve.sh [start|status|logs|stop]'
  echo 'Configure HALO_SCRATCH, TROJENV_SLURM_ACCOUNT and TROJENV_SLURM_PARTITION in .env.'
  exit 0
fi
for config in "$project_root/persona/.env" "$model_dir/.env"; do
  if [[ -f $config ]]; then set -a; source "$config"; set +a; fi
done
state_dir="$project_root/runs/servers/gemma"
mkdir -p "$state_dir" "$project_root/runs/logs"
if [[ $action == start || $action == stop ]]; then
  exec 9>"$state_dir/launcher.lock"
  flock -w 1900 9
fi
export TROJENV_VLLM_ENDPOINT_FILE="$state_dir/endpoint.txt"
job_file="$state_dir/job.id"
job=''
if [[ -f $job_file ]]; then read -r job < "$job_file"; fi
if [[ -n $job && ! $job =~ ^[0-9]+$ ]]; then echo "Invalid job ID in $job_file" >&2; exit 2; fi
active=0
if [[ -n $job ]] && [[ $(squeue -h -u "$USER" -j "$job" -o '%j' 2>/dev/null) == trojenv-gemma ]]; then active=1; fi
case "$action" in
  status)
    if [[ $active == 1 ]]; then squeue -j "$job"; else echo 'No active Gemma server job.'; fi
    if [[ -f $TROJENV_VLLM_ENDPOINT_FILE ]]; then cat "$TROJENV_VLLM_ENDPOINT_FILE"; fi
    exit 0 ;;
  logs)
    [[ -n $job ]] || { echo 'No saved Gemma job.' >&2; exit 2; }
    exec tail -n 80 -f "$project_root/runs/logs/gemma-vllm-$job.log" ;;
  stop)
    if [[ $active == 1 ]]; then scancel "$job"; fi
    rm -f "$job_file" "$TROJENV_VLLM_ENDPOINT_FILE"
    exit 0 ;;
  start) ;;
  *) echo 'Choose start, status, logs or stop.' >&2; exit 2 ;;
esac
if [[ $active == 0 ]]; then
  : "${HALO_SCRATCH:?Set HALO_SCRATCH to a shared large scratch directory}"
  : "${TROJENV_SLURM_ACCOUNT:?Set TROJENV_SLURM_ACCOUNT}"
  : "${TROJENV_SLURM_PARTITION:?Set TROJENV_SLURM_PARTITION}"
  export TROJENV_VLLM_KEY_FILE=${TROJENV_VLLM_KEY_FILE:-$HALO_SCRATCH/gemma-api.key}
  [[ -s $TROJENV_VLLM_KEY_FILE ]] || { echo "Create a private API key in $TROJENV_VLLM_KEY_FILE" >&2; exit 2; }
  rm -f "$TROJENV_VLLM_ENDPOINT_FILE"
  job=$(sbatch --parsable --job-name=trojenv-gemma \
    --account="$TROJENV_SLURM_ACCOUNT" --partition="$TROJENV_SLURM_PARTITION" \
    --gres="${TROJENV_SLURM_GRES:-gpu:l40s:1}" --chdir="$TROJENV_REPO_ROOT" \
    --output="$project_root/runs/logs/gemma-vllm-%j.log" "$project_root/slurm/serve_gemma.sbatch")
  job=${job%%;*}
  printf '%s\n' "$job" > "$job_file"
  echo "Submitted Gemma server job $job. Log: $project_root/runs/logs/gemma-vllm-$job.log"
fi
flock -u 9
exec 9>&-
deadline=$((SECONDS + ${TROJENV_VLLM_WAIT:-1800}))
while (( SECONDS < deadline )); do
  if [[ -s $TROJENV_VLLM_ENDPOINT_FILE ]]; then
    read -r endpoint < "$TROJENV_VLLM_ENDPOINT_FILE"
    if curl --max-time 5 -fsS "${endpoint%/v1}/health" >/dev/null 2>&1; then
      echo "Gemma ready: $endpoint (Slurm job $job)"
      exit 0
    fi
  fi
  if [[ -z $(squeue -h -u "$USER" -j "$job" -o '%T' 2>/dev/null) ]]; then
    echo "Gemma job $job ended before its endpoint was ready." >&2
    tail -n 60 "$project_root/runs/logs/gemma-vllm-$job.log" >&2
    exit 1
  fi
  echo "Waiting for Gemma job $job: $(squeue -h -j "$job" -o '%T %R')"
  sleep 10
done
echo "Gemma job $job is still starting; inspect it with bash serve.sh logs or stop it with bash serve.sh stop." >&2
exit 1
