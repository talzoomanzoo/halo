#!/usr/bin/env bash
# Check model routing, Slurm reuse, isolation and failure handling without GPUs.
set -euo pipefail
source_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export MOCK_ROOT="$tmp" USER=tester
project="$tmp/repo with spaces/trojenv"
mkdir -p "$project/persona" "$tmp/bin" "$tmp/scratch" "$tmp/active"
tar -C "$source_root" --exclude=.env -cf - scripts | tar -C "$project" -xf -
export HALO_SCRATCH="$tmp/scratch" TROJENV_SLURM_ACCOUNT=test TROJENV_SLURM_PARTITION=test
export PATH="$tmp/bin:$PATH"
cat > "$tmp/bin/sbatch" <<'MOCK'
#!/usr/bin/env bash
set -eu
[[ $TROJENV_REPO_ROOT == "$MOCK_ROOT/repo with spaces" ]]
family=$TROJENV_VLLM_FAMILY
case "$family" in
  gemma) job=1234; expected=google/gemma-3-4b-it ;;
  mistral) job=1235; expected=mistralai/Ministral-3-3B-Instruct-2512-BF16 ;;
  nemotron) job=1236; expected=nvidia/NVIDIA-Nemotron-3-Nano-4B-BF16 ;;
  qwen) job=1237; expected=Qwen/Qwen3.5-4B ;;
  inkling) job=1238; expected=thinkingmachines/Inkling-2-Mini ;;
  muse) job=1239; expected=Muse-research/Muse-3B ;;
  *) exit 3 ;;
esac
[[ $TROJENV_VLLM_MODEL == "$expected" ]]
[[ $TROJENV_VLLM_KEY_FILE == "$HALO_SCRATCH/$family-api.key" && -s $TROJENV_VLLM_KEY_FILE ]]
[[ $TROJENV_VLLM_ENDPOINT_FILE == */servers/"$family"/endpoint.txt ]]
printf '%s\n' "$@" > "$MOCK_ROOT/submission-$family"
if [[ ${MOCK_FAIL:-0} == 1 ]]; then exit 9; fi
printf 'http://test-node:%s/v1\n' "$job" > "$TROJENV_VLLM_ENDPOINT_FILE"
printf 'trojenv-%s\n' "$family" > "$MOCK_ROOT/active/$job"
echo "$job"
MOCK
cat > "$tmp/bin/squeue" <<'MOCK'
#!/usr/bin/env bash
job=''
args="$*"
while [[ $# -gt 0 ]]; do
  if [[ $1 == -j ]]; then job=$2; shift; fi
  shift
done
[[ -f $MOCK_ROOT/active/$job ]] || exit 0
case "$args" in *%j*) cat "$MOCK_ROOT/active/$job" ;; *) echo RUNNING ;; esac
MOCK
cat > "$tmp/bin/scancel" <<'MOCK'
#!/usr/bin/env bash
[[ -f $MOCK_ROOT/active/$1 ]] || exit 1
rm "$MOCK_ROOT/active/$1"
MOCK
cat > "$tmp/bin/curl" <<'MOCK'
#!/usr/bin/env bash
exit 0
MOCK
chmod +x "$tmp"/bin/*
for family in gemma mistral nemotron qwen inkling muse; do
  printf 'test-key-%s\n' "$family" > "$tmp/scratch/$family-api.key"
  serve="$project/scripts/$family/serve.sh"
  if [[ $family == inkling ]]; then export TROJENV_VLLM_IMAGE=docker://test/inkling-mini:0.35.0; else unset TROJENV_VLLM_IMAGE; fi
  bash "$serve" start
  if [[ $family == inkling ]]; then grep -qx -- '--gres=gpu:h200:1' "$tmp/submission-$family"; fi
  grep -qx -- "--chdir=$tmp/repo with spaces" "$tmp/submission-$family"
  grep -qx -- "--job-name=trojenv-$family" "$tmp/submission-$family"
  rm "$tmp/submission-$family"
  bash "$serve" start
  [[ ! -e $tmp/submission-$family ]]
  status=0
  ATTACKER_MODEL=different/model bash "$serve" start > /dev/null 2>&1 || status=$?
  [[ $status == 2 && ! -e $tmp/submission-$family ]]
done
bash "$project/scripts/gemma/serve.sh" stop
[[ ! -e $tmp/active/1234 && -e $tmp/active/1235 && -e $tmp/active/1236 && -e $tmp/active/1237 ]]
for family in mistral nemotron qwen inkling muse; do
  bash "$project/scripts/$family/serve.sh" stop
  [[ ! -e $project/runs/servers/$family/endpoint.txt ]]
done
status=0
MOCK_FAIL=1 bash "$project/scripts/gemma/serve.sh" start || status=$?
[[ $status == 9 && ! -e $project/runs/servers/gemma/job.id ]]
# A fresh Inkling job refuses missing and known-incompatible images before submission.
for image in '' docker://public.ecr.aws/whitecircle/halo:vllm-0.32.0 docker://public.ecr.aws/whitecircle/halo:vllm-0.34.0rc1.dev1133; do
  status=0
  TROJENV_VLLM_IMAGE="$image" bash "$project/scripts/inkling/serve.sh" start > "$tmp/inkling-error" 2>&1 || status=$?
  [[ $status == 2 && ! -e $tmp/submission-inkling ]]
  grep -q 'compatible vLLM' "$tmp/inkling-error"
done
echo 'Model server launcher checks passed.' 

# Exercise the worker's real argument assembly with mocked GPU/container commands.
mkdir -p "$tmp/repo with spaces/halo"
cat > "$tmp/bin/nvidia-smi" <<'MOCK'
#!/usr/bin/env bash
printf 'NVIDIA H200, 9.0, 595.00, %s\n' "${MOCK_GPU_FREE_MIB:-140000}"
MOCK
cat > "$tmp/bin/df" <<'MOCK'
#!/usr/bin/env bash
if [[ $1 == -Pk ]]; then
  printf 'Filesystem 1024-blocks Used Available Capacity Mounted\nmock 999999999 1 999999998 1%% /tmp\n'
fi
MOCK
cat > "$tmp/bin/curl" <<'MOCK'
#!/usr/bin/env bash
[[ -f $MOCK_ROOT/server-started ]]
MOCK
cat > "$tmp/bin/apptainer" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "$@" > "$MOCK_ROOT/worker-args"
touch "$MOCK_ROOT/server-started"
sleep 3
MOCK
chmod +x "$tmp/bin/"*
run_worker() (
  export SLURM_JOB_ID=555 CUDA_VISIBLE_DEVICES=0 HF_TOKEN=test-token
  export TROJENV_REPO_ROOT="$tmp/repo with spaces"
  export TROJENV_VLLM_FAMILY=$1 TROJENV_VLLM_MODEL=$2
  export TROJENV_VLLM_KEY_FILE="$tmp/scratch/gemma-api.key"
  export TROJENV_VLLM_ENDPOINT_FILE="$tmp/worker-endpoint.txt" TROJENV_VLLM_WAIT=10
  rm -f "$tmp/worker-args" "$tmp/server-started"
  bash "$source_root/slurm/serve_model.sbatch" > "$tmp/worker-log" 2>&1
)
TROJENV_VLLM_IMAGE=docker://test/inkling-mini:0.35.0 run_worker inkling thinkingmachines/Inkling-2-Mini
grep -qx 'docker://test/inkling-mini:0.35.0' "$tmp/worker-args"
grep -qx -- '--reasoning-parser' "$tmp/worker-args"
grep -qx -- '--tool-call-parser' "$tmp/worker-args"
grep -qx 'inkling' "$tmp/worker-args"
! grep -q 'test-key' "$tmp/worker-args"
TROJENV_VLLM_IMAGE= run_worker muse Muse-research/Muse-3B
grep -qx 'docker://public.ecr.aws/whitecircle/halo:vllm-0.32.0' "$tmp/worker-args"
grep -qx '8192' "$tmp/worker-args"
! grep -q -- '--reasoning-parser\|--tool-call-parser' "$tmp/worker-args"
status=0
TROJENV_VLLM_MAX_MODEL_LEN=16384 run_worker muse Muse-research/Muse-3B || status=$?
[[ $status == 1 && ! -e $tmp/worker-args ]]
grep -q 'at most 8192 tokens' "$tmp/worker-log"
status=0
MOCK_GPU_FREE_MIB=24000 TROJENV_VLLM_IMAGE=docker://test/inkling-mini:0.35.0 \
  run_worker inkling thinkingmachines/Inkling-2-Mini || status=$?
[[ $status == 1 && ! -e $tmp/worker-args ]]
grep -q '32768 MiB' "$tmp/worker-log"
echo 'Model server worker checks passed.'
