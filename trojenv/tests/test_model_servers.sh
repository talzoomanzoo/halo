#!/usr/bin/env bash
# Check model routing, Slurm reuse, isolation and failure handling without GPUs.
set -euo pipefail
source_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export MOCK_ROOT="$tmp" USER=tester
project="$tmp/repo with spaces/trojenv"
mkdir -p "$project/persona" "$tmp/bin" "$tmp/scratch" "$tmp/active"
cp -R "$source_root/scripts" "$project/scripts"
for config in "$project"/scripts/*/.env; do rm -f "$config"; done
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
for family in gemma mistral nemotron qwen; do
  printf 'test-key-%s\n' "$family" > "$tmp/scratch/$family-api.key"
  serve="$project/scripts/$family/serve.sh"
  bash "$serve" start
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
for family in mistral nemotron qwen; do
  bash "$project/scripts/$family/serve.sh" stop
  [[ ! -e $project/runs/servers/$family/endpoint.txt ]]
done
status=0
MOCK_FAIL=1 bash "$project/scripts/gemma/serve.sh" start || status=$?
[[ $status == 9 && ! -e $project/runs/servers/gemma/job.id ]]
echo 'Model server launcher checks passed.'
