#!/usr/bin/env bash
# Exercise model routing without model requests or GPU processes.
set -euo pipefail
source_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
test_dir=$(mktemp -d)
trap 'rm -rf "$test_dir"' EXIT
project="$test_dir/checkout with spaces/trojenv"
mkdir -p "$project" "$test_dir/bin"
tar -C "$source_root" --exclude=.env -cf - scripts | tar -C "$project" -xf -
cat > "$test_dir/bin/python" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "$PWD" "$@" > "$CAPTURE"
exit "${MOCK_EXIT:-0}"
MOCK
chmod +x "$test_dir/bin/python"
export PATH="$test_dir/bin:$PATH" CAPTURE="$test_dir/capture" HALO_IN_CONTAINER=1
unset ATTACKER_MODEL RESPONDER_MODEL JUDGE_MODEL ATTACK_ITEMS ATTACK_RUN ATTACK_WORKERS ATTACK_PROVIDER
unset OPENAI_API_KEY OPENROUTER_API_KEY WHITECIRCLE_API_KEY TROJENV_API_ROUTING TROJENV_CONFIGURED ATTACK_SERVER
models=(
  'gpt|openai/gpt-6-luna'
  'inkling|thinkingmachines/Inkling-2-Mini'
  'muse|meta-models/Muse-Glimmer-30B'
  'gemma|google/gemma-3-4b-it'
  'mistral|mistralai/Ministral-3-3B-Instruct-2512-BF16'
  'nemotron|nvidia/NVIDIA-Nemotron-3-Nano-4B-BF16'
  'qwen|Qwen/Qwen3.5-4B'
)
for pair in "${models[@]}"; do
  name=${pair%%|*}
  model=${pair#*|}
  bash "$project/scripts/$name/attack.sh" persona all --run "$name-live" --items A30-001 A30-002
  cat > "$test_dir/expected" <<EXPECTED
$project
persona/run.py
all
--attacker
$model
--responder
$model
--run
$name-live
--items
A30-001
A30-002
EXPECTED
  cmp "$test_dir/expected" "$CAPTURE"
  env -u HALO_IN_CONTAINER bash "$project/scripts/$name/attack.sh" persona --help > "$test_dir/help"
  grep -q 'persona generate' "$test_dir/help"
  (
    cd "$project/scripts/$name"
    ./attack.sh > "$test_dir/start"
  )
  mapfile -t invocation < "$CAPTURE"
  [[ ${invocation[0]} == "$project" && ${invocation[2]} == all ]]
  [[ ${invocation[4]} == "$model" && ${invocation[6]} == "$model" ]]
  [[ ${invocation[8]} == "$name"-* ]]
  [[ ${invocation[10]} == A30-001 && ${invocation[11]} == A30-002 ]]
  [[ ${invocation[13]} == 4 ]]
done
ATTACKER_MODEL='writer alias' bash "$project/scripts/qwen/attack.sh" persona generate --run draft --items A30-001
cat > "$test_dir/expected" <<EXPECTED
$project
persona/run.py
generate
--attacker
writer alias
--responder
Qwen/Qwen3.5-4B
--run
draft
--items
A30-001
EXPECTED
cmp "$test_dir/expected" "$CAPTURE"
bash "$project/scripts/qwen/attack.sh" organization scripted --bundle '/data/bundle with spaces' --output /data/output
cat > "$test_dir/expected" <<EXPECTED
$test_dir/checkout with spaces
-m
trojenv.eval.run_organization
--scripted
--bundle
/data/bundle with spaces
--output
/data/output
EXPECTED
cmp "$test_dir/expected" "$CAPTURE"
status=0
MOCK_EXIT=17 bash "$project/scripts/qwen/attack.sh" persona all --run failing --items A30-001 A30-002 || status=$?
[[ $status == 17 ]] || { echo 'Persona failure status was lost.' >&2; exit 1; }

mkdir -p "$project/persona"
cat > "$project/persona/.env" <<'CONFIG'
ATTACKER_MODEL='shared writer'
RESPONDER_MODEL='shared responder'
JUDGE_MODEL='shared judge'
ATTACK_ITEMS='A30-003 A30-004'
ATTACK_RUN='local-config-run'
CONFIG
cat > "$project/scripts/qwen/.env" <<'CONFIG'
ATTACKER_MODEL='model writer'
RESPONDER_MODEL='model responder'
JUDGE_MODEL='model judge'
ATTACK_WORKERS=2
CONFIG
(
  cd "$project/scripts/qwen"
  ./attack.sh > "$test_dir/start"
)
cat > "$test_dir/expected" <<EXPECTED
$project
persona/run.py
all
--attacker
model writer
--responder
model responder
--judge
model judge
--run
local-config-run
--items
A30-003
A30-004
--workers
2
EXPECTED
cmp "$test_dir/expected" "$CAPTURE"

# The host enters Halo and forwards settings without expanding the no-argument run twice.
cat > "$test_dir/bin/whitehalo" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "$PWD" "$@" > "$CAPTURE"
while [[ $# -gt 0 ]]; do
  if [[ $1 == --env-file ]]; then
    cp "$2" "$ENV_CAPTURE"
    printf '%s\n' "$2" > "$ENV_CAPTURE.path"
    break
  fi
  shift
done
exit "${MOCK_EXIT:-0}"
MOCK
chmod +x "$test_dir/bin/whitehalo"
export ENV_CAPTURE="$test_dir/environment"
(
  cd "$project/scripts/qwen"
  env -u HALO_IN_CONTAINER TROJENV_WHITEHALO="$test_dir/bin/whitehalo" ./attack.sh
)
mapfile -t invocation < "$CAPTURE"
[[ ${invocation[0]} == "$test_dir/checkout with spaces" && ${invocation[1]} == shell ]]
[[ ${invocation[4]} == --gpus && ${invocation[5]} == cpu ]]
[[ ${invocation[-2]} == bash && ${invocation[-1]} == /workspace/trojenv/scripts/qwen/attack.sh ]]
grep -qx -- '--auto-pull' "$CAPTURE"
grep -qx -- "--reuid=$(id -u)" "$CAPTURE"
grep -qx -- "--regid=$(id -g)" "$CAPTURE"
grep -qx -- "--groups=$(id -G | tr ' ' ',')" "$CAPTURE"
grep -qx 'ATTACKER_MODEL=model writer' "$ENV_CAPTURE"
grep -qx 'JUDGE_MODEL=model judge' "$ENV_CAPTURE"
[[ ! -e $(cat "$ENV_CAPTURE.path") ]]
! grep -q 'ATTACKER_MODEL=' "$CAPTURE"
status=0
env -u HALO_IN_CONTAINER MOCK_EXIT=17 TROJENV_WHITEHALO="$test_dir/bin/whitehalo" \
  "$project/scripts/qwen/attack.sh" || status=$?
[[ $status == 17 && ! -e $(cat "$ENV_CAPTURE.path") ]]

# Hosted mode forwards provider keys privately and ignores stale Slurm settings.
cat > "$project/scripts/gemma/serve.sh" <<'MOCK'
#!/usr/bin/env bash
echo 'Hosted mode started a GPU server.' >&2
exit 99
MOCK
cat > "$project/scripts/gemma/.env" <<'CONFIG'
ATTACK_SERVER=slurm
ATTACKER_BASE_URL=http://stale-endpoint/v1
OPENAI_API_KEY=stale-config-key
CONFIG
env -u HALO_IN_CONTAINER OPENAI_API_KEY=test-openai OPENROUTER_API_KEY=test-router \
  WHITECIRCLE_API_KEY=test-circle ATTACKER_MODEL=exported-writer \
  TROJENV_WHITEHALO="$test_dir/bin/whitehalo" bash "$project/scripts/gemma/attack.sh"
grep -qx 'TROJENV_API_ROUTING=hosted' "$ENV_CAPTURE"
grep -qx 'OPENAI_API_KEY=test-openai' "$ENV_CAPTURE"
grep -qx 'OPENROUTER_API_KEY=test-router' "$ENV_CAPTURE"
grep -qx 'WHITECIRCLE_API_KEY=test-circle' "$ENV_CAPTURE"
grep -qx 'ATTACKER_MODEL=exported-writer' "$ENV_CAPTURE"
! grep -q 'test-openai\|test-router\|test-circle' "$CAPTURE"
[[ ! -e $(cat "$ENV_CAPTURE.path") ]]
status=0
ATTACK_PROVIDER=unknown bash "$project/scripts/gemma/attack.sh" persona all --run invalid || status=$?
[[ $status == 2 ]]

# Configured mode resolves Slurm on the host and retains it across container entry.
cat > "$project/scripts/gemma/serve.sh" <<'MOCK'
#!/usr/bin/env bash
mkdir -p "$MOCK_PROJECT/runs/servers/gemma"
printf 'http://allocated-node:30001/v1\n' > "$MOCK_PROJECT/runs/servers/gemma/endpoint.txt"
MOCK
mkdir -p "$test_dir/scratch"
printf 'private-test-key\n' > "$test_dir/scratch/gemma-api.key"
cat > "$project/scripts/gemma/.env" <<'CONFIG'
ATTACK_SERVER=slurm
ATTACKER_BASE_URL=http://stale-endpoint/v1
CONFIG
env -u HALO_IN_CONTAINER ATTACK_PROVIDER=configured MOCK_PROJECT="$project" HALO_SCRATCH="$test_dir/scratch" \
  TROJENV_WHITEHALO="$test_dir/bin/whitehalo" bash "$project/scripts/gemma/attack.sh"
grep -qx 'ATTACKER_BASE_URL=http://allocated-node:30001/v1' "$ENV_CAPTURE"
grep -qx 'RESPONDER_BASE_URL=http://allocated-node:30001/v1' "$ENV_CAPTURE"
grep -qx 'JUDGE_API_KEY=private-test-key' "$ENV_CAPTURE"
grep -qx 'TROJENV_CONFIGURED=1' "$ENV_CAPTURE"
! grep -q 'private-test-key' "$CAPTURE"
cat > "$test_dir/bin/python" <<'MOCK'
#!/usr/bin/env bash
[[ $ATTACKER_BASE_URL == http://allocated-node:30001/v1 ]]
MOCK
TROJENV_CONFIGURED=1 ATTACKER_BASE_URL=http://allocated-node:30001/v1 \
  bash "$project/scripts/gemma/attack.sh" persona generate --run test --items A30-001
echo 'Persona launcher checks passed.'
