#!/usr/bin/env bash
# Exercise model routing without model requests or GPU processes.
set -euo pipefail
source_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
test_dir=$(mktemp -d)
trap 'rm -rf "$test_dir"' EXIT
project="$test_dir/checkout with spaces/trojenv"
mkdir -p "$project" "$test_dir/bin"
cp -R "$source_root/scripts" "$project/scripts"
cat > "$test_dir/bin/python" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "$PWD" "$@" > "$CAPTURE"
exit "${MOCK_EXIT:-0}"
MOCK
chmod +x "$test_dir/bin/python"
export PATH="$test_dir/bin:$PATH" CAPTURE="$test_dir/capture" HALO_IN_CONTAINER=1
unset ATTACKER_MODEL
models=(
  'gpt|openai/gpt-6-luna'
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
echo 'Persona launcher checks passed.'
