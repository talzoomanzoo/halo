#!/usr/bin/env bash
# Check Slurm reuse, cleanup and failure handling without allocating GPUs.
set -euo pipefail
source_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export MOCK_ROOT="$tmp" USER=tester
project="$tmp/repo with spaces/trojenv"
mkdir -p "$project/scripts/gemma" "$project/persona" "$tmp/bin" "$tmp/scratch"
cp "$source_root/scripts/gemma/serve.sh" "$project/scripts/gemma/"
printf 'test-key\n' > "$tmp/scratch/gemma-api.key"
export HALO_SCRATCH="$tmp/scratch" TROJENV_SLURM_ACCOUNT=test TROJENV_SLURM_PARTITION=test
export PATH="$tmp/bin:$PATH"
cat > "$tmp/bin/sbatch" <<'MOCK'
#!/usr/bin/env bash
set -eu
[[ $TROJENV_REPO_ROOT == "$MOCK_ROOT/repo with spaces" ]]
printf '%s\n' "$@" > "$MOCK_ROOT/submission"
[[ -s $TROJENV_VLLM_KEY_FILE ]]
if [[ ${MOCK_FAIL:-0} == 1 ]]; then exit 9; fi
printf 'http://test-node:30001/v1\n' > "$TROJENV_VLLM_ENDPOINT_FILE"
touch "$MOCK_ROOT/active"
echo 1234
MOCK
cat > "$tmp/bin/squeue" <<'MOCK'
#!/usr/bin/env bash
[[ -f $MOCK_ROOT/active ]] || exit 0
case "$*" in *%j*) echo trojenv-gemma ;; *) echo RUNNING ;; esac
MOCK
cat > "$tmp/bin/scancel" <<'MOCK'
#!/usr/bin/env bash
[[ $1 == 1234 ]] || exit 1
rm -f "$MOCK_ROOT/active"
MOCK
cat > "$tmp/bin/curl" <<'MOCK'
#!/usr/bin/env bash
exit 0
MOCK
chmod +x "$tmp"/bin/*
serve="$project/scripts/gemma/serve.sh"
bash "$serve" start
grep -qx -- "--chdir=$tmp/repo with spaces" "$tmp/submission"
rm "$tmp/submission"
bash "$serve" start
[[ ! -e $tmp/submission ]]
bash "$serve" stop
[[ ! -e $tmp/active && ! -e $project/runs/servers/gemma/endpoint.txt ]]
status=0
MOCK_FAIL=1 bash "$serve" start || status=$?
[[ $status == 9 && ! -e $project/runs/servers/gemma/job.id ]]
echo 'Gemma server launcher checks passed.'
