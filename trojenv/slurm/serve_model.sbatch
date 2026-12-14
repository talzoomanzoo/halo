#!/usr/bin/env bash
#SBATCH --job-name=trojenv-model
#SBATCH --partition=nlprx-lab
#SBATCH --account=nlprx-lab
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --gres=gpu:l40s:1
#SBATCH --cpus-per-task=8
#SBATCH --mem=48G
#SBATCH --time=04:00:00
# Submit from the checkout root; the caller chooses --output and exports the paths below.
set -euo pipefail

fail() { echo "Model server: $*" >&2; exit 1; }
: "${SLURM_JOB_ID:?submit this script with sbatch}"
: "${CUDA_VISIBLE_DEVICES:?Slurm must allocate one GPU}"
: "${HALO_SCRATCH:?set a shared scratch directory outside the checkout}"
: "${TROJENV_VLLM_KEY_FILE:?set the private server API-key file}"
: "${TROJENV_VLLM_ENDPOINT_FILE:?set the endpoint output file}"
: "${TROJENV_VLLM_MODEL:?set the HuggingFace model ID}"
: "${TROJENV_VLLM_FAMILY:?set gemma, mistral, nemotron, qwen, inkling or muse}"
model_args=()
min_free_mib=14336
min_scratch_gib=20
default_max_length=16384
case "$TROJENV_VLLM_FAMILY" in
  gemma) model_args+=(--language-model-only) ;;
  mistral) model_args+=(--config-format mistral --load-format mistral --tokenizer-mode mistral --language-model-only) ;;
  nemotron) model_args+=(--trust-remote-code --mamba-ssm-cache-dtype float32 --reasoning-parser nemotron_v3
    --default-chat-template-kwargs '{"enable_thinking":false}') ;;
  qwen) model_args+=(--language-model-only --reasoning-parser qwen3
    --default-chat-template-kwargs '{"enable_thinking":false}') ;;
  muse) default_max_length=8192 ;;
  inkling)
    [[ -n ${TROJENV_VLLM_IMAGE:-} && $TROJENV_VLLM_IMAGE != *vllm-0.32.0* && $TROJENV_VLLM_IMAGE != *vllm-0.34.0rc1* ]] \
      || fail 'Inkling Mini requires a compatible vLLM >=0.35 image in TROJENV_VLLM_IMAGE'
    model_args+=(--language-model-only --reasoning-parser inkling --tool-call-parser inkling --enable-auto-tool-choice)
    min_free_mib=32768
    min_scratch_gib=50
    ;;
  *) fail "unsupported model family: $TROJENV_VLLM_FAMILY" ;;
esac
repo=$(realpath -- "${TROJENV_REPO_ROOT:-${SLURM_SUBMIT_DIR:?}}")
scratch=$(realpath -- "$HALO_SCRATCH")
[[ -d "$repo/halo" && -d "$repo/trojenv" ]] || fail 'submit from the Halo checkout root or set TROJENV_REPO_ROOT'
[[ -d $scratch && -w $scratch ]] || fail 'HALO_SCRATCH must be an existing writable directory'
case "$scratch/" in "$repo/"*) fail 'HALO_SCRATCH must be outside the checkout' ;; esac
[[ $CUDA_VISIBLE_DEVICES != *,* ]] || fail 'exactly one GPU must be allocated'
for tool in apptainer nvidia-smi curl; do
  command -v "$tool" >/dev/null || fail "required command not found: $tool"
done
port=${TROJENV_VLLM_PORT:-$((30000 + SLURM_JOB_ID % 10000))}
wait_seconds=${TROJENV_VLLM_WAIT:-1200}
max_length=${TROJENV_VLLM_MAX_MODEL_LEN:-$default_max_length}
[[ $port =~ ^[0-9]+$ && $port -ge 1024 && $port -le 65535 ]] || fail 'port must be between 1024 and 65535'
[[ $wait_seconds =~ ^[1-9][0-9]*$ && $max_length =~ ^[1-9][0-9]*$ ]] || fail 'wait and model length must be positive integers'
if [[ $TROJENV_VLLM_MODEL == Muse-research/Muse-3B && $max_length -gt 8192 ]]; then
  fail 'Muse-research/Muse-3B supports at most 8192 tokens; lower TROJENV_VLLM_MAX_MODEL_LEN'
fi
image=${TROJENV_VLLM_IMAGE:-docker://public.ecr.aws/whitecircle/halo:vllm-0.32.0}
endpoint_file=$TROJENV_VLLM_ENDPOINT_FILE
[[ $endpoint_file = /* && $TROJENV_VLLM_KEY_FILE = /* ]] || fail 'endpoint and key files must use absolute paths'
[[ ! -e $endpoint_file ]] || fail 'endpoint file already exists; check its server before removing it'
[[ -s $TROJENV_VLLM_KEY_FILE && -r $TROJENV_VLLM_KEY_FILE ]] || fail 'server API-key file is missing or unreadable'
VLLM_API_KEY=$(cat -- "$TROJENV_VLLM_KEY_FILE")
[[ -n $VLLM_API_KEY && $VLLM_API_KEY != *$'\n'* && $VLLM_API_KEY != *$'\r'* ]] || fail 'server API key must be one nonempty line'
export VLLM_API_KEY
if [[ -z ${HF_TOKEN:-} ]]; then
  [[ -s "$HOME/.cache/huggingface/token" ]] || fail 'export HF_TOKEN or provide the cached HuggingFace token'
  HF_TOKEN=$(cat -- "$HOME/.cache/huggingface/token")
fi
export HF_TOKEN

# NVML may expose only the allocated device, or all physical indices on the node.
gpu_rows=$(nvidia-smi --query-gpu=name,compute_cap,driver_version,memory.free --format=csv,noheader,nounits)
if [[ $gpu_rows == *$'\n'* ]]; then
  gpu_rows=$(nvidia-smi -i "${SLURM_JOB_GPUS:-$CUDA_VISIBLE_DEVICES}" \
    --query-gpu=name,compute_cap,driver_version,memory.free --format=csv,noheader,nounits)
fi
[[ -n $gpu_rows && $gpu_rows != *$'\n'* ]] || fail 'cannot identify exactly one allocated GPU'
IFS=, read -r gpu_name capability driver free_mib <<< "$gpu_rows"
capability=${capability//[[:space:]]/}
driver=${driver//[[:space:]]/}
free_mib=${free_mib//[[:space:]]/}
echo "Job $SLURM_JOB_ID on $(hostname): $gpu_name; compute capability $capability; driver $driver; free GPU memory ${free_mib} MiB"
df -h -- "$scratch" "${SLURM_TMPDIR:-/tmp}"
free -h
awk -v capability="$capability" 'BEGIN { exit !(capability + 0 >= 8.0) }' || fail 'bfloat16 serving requires compute capability 8.0 or newer'
[[ ${driver%%.*} =~ ^[0-9]+$ && ${driver%%.*} -ge 580 ]] || fail 'the CUDA 13 image requires NVIDIA driver 580 or newer'
[[ $free_mib =~ ^[0-9]+$ && $free_mib -ge $min_free_mib ]] || fail "$TROJENV_VLLM_FAMILY needs at least $min_free_mib MiB of free GPU memory"
df -Pk -- "$scratch" | awk -v gib="$min_scratch_gib" 'END { exit !($4 >= gib * 1024 * 1024) }' || fail "scratch needs at least $min_scratch_gib GiB free for the image and model cache"
if curl -fs --max-time 2 "http://127.0.0.1:$port/health" >/dev/null; then
  fail "port $port already serves a healthy process; choose TROJENV_VLLM_PORT"
fi

export HF_HOME="$scratch/hf"
export APPTAINER_CACHEDIR="$scratch/apptainer-cache"
mkdir -p -- "$HF_HOME" "$APPTAINER_CACHEDIR" "$(dirname -- "$endpoint_file")"
temp_parent=${SLURM_TMPDIR:-/tmp}
export TMPDIR
TMPDIR=$(mktemp -d "$temp_parent/trojenv-vllm-$SLURM_JOB_ID.XXXXXX")
export APPTAINER_TMPDIR="$TMPDIR"
server_pid=
endpoint="http://$(hostname -f):$port/v1"
endpoint_temp="$endpoint_file.$SLURM_JOB_ID.tmp"
cleanup() {
  if [[ -n $server_pid ]] && kill -0 "$server_pid" 2>/dev/null; then
    kill "$server_pid" 2>/dev/null || true
    wait "$server_pid" 2>/dev/null || true
  fi
  if [[ -f $endpoint_file && $(cat -- "$endpoint_file") == "$endpoint" ]]; then
    rm -f -- "$endpoint_file"
  fi
  rm -f -- "$endpoint_temp"
  rm -rf -- "$TMPDIR"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
# APPTAINERENV overrides image defaults without putting credentials in process arguments.
export VLLM_SERVER_DEV_MODE=0
export APPTAINERENV_VLLM_SERVER_DEV_MODE=0
export APPTAINERENV_HF_TOKEN="$HF_TOKEN"
export APPTAINERENV_VLLM_API_KEY="$VLLM_API_KEY"
export APPTAINERENV_HF_HOME="$HF_HOME"
export APPTAINERENV_TMPDIR="$TMPDIR"
export APPTAINERENV_CUDA_VISIBLE_DEVICES="$CUDA_VISIBLE_DEVICES"
echo "Starting $TROJENV_VLLM_MODEL with $image; waiting up to ${wait_seconds}s for readiness"
apptainer exec --nv --bind "$scratch:$scratch" --bind "$repo:/workspace" --bind "$TMPDIR:$TMPDIR" \
  "$image" vllm serve "$TROJENV_VLLM_MODEL" "${model_args[@]}" \
  --host 0.0.0.0 --port "$port" --dtype bfloat16 \
  --max-model-len "$max_length" --max-num-seqs 2 --gpu-memory-utilization 0.85 &
server_pid=$!
deadline=$((SECONDS + wait_seconds))
while ! curl -fs --max-time 2 "http://127.0.0.1:$port/health" >/dev/null; do
  if ! kill -0 "$server_pid" 2>/dev/null; then
    wait "$server_pid" || true
    fail 'vLLM exited before readiness; see the preceding Apptainer/vLLM output in the job log'
  fi
  (( SECONDS < deadline )) || fail 'readiness timed out; see the preceding output in the job log'
  sleep 2
done
kill -0 "$server_pid" 2>/dev/null || fail 'vLLM exited during readiness checks'
printf '%s\n' "$endpoint" > "$endpoint_temp"
mv -- "$endpoint_temp" "$endpoint_file"
echo "$TROJENV_VLLM_FAMILY ready: $endpoint"
wait "$server_pid"
