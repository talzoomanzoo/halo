#!/usr/bin/env bash
# Verify Firecrawl exports override local settings and cross the container boundary privately.
set -euo pipefail
source_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
test_dir=$(mktemp -d)
trap 'rm -rf "$test_dir"' EXIT
project="$test_dir/checkout with spaces/trojenv"
mkdir -p "$project/persona" "$test_dir/bin"
tar -C "$source_root" --exclude=.env -cf - scripts | tar -C "$project" -xf -
cat > "$project/persona/.env" <<'CONFIG'
FIRECRAWL_API_KEY=stale-test-value
FIRECRAWL_CONFIG=stale.json
CONFIG
cat > "$test_dir/bin/whitehalo" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "$@" > "$CAPTURE"
while [[ $# -gt 0 ]]; do
  if [[ $1 == --env-file ]]; then
    cp "$2" "$ENV_CAPTURE"
    printf '%s\n' "$2" > "$ENV_CAPTURE.path"
    exit 0
  fi
  shift
done
exit 1
MOCK
chmod +x "$test_dir/bin/whitehalo"
export CAPTURE="$test_dir/arguments" ENV_CAPTURE="$test_dir/environment"
env -u HALO_IN_CONTAINER -u TROJENV_CONFIGURED ATTACK_PROVIDER=hosted \
  FIRECRAWL_API_KEY=test-firecrawl-export FIRECRAWL_CONFIG=configs/persona-firecrawl.json \
  TROJENV_WHITEHALO="$test_dir/bin/whitehalo" \
  bash "$project/scripts/qwen/attack.sh" persona generate --run research --items A30-001
grep -qx 'FIRECRAWL_API_KEY=test-firecrawl-export' "$ENV_CAPTURE"
grep -qx 'FIRECRAWL_CONFIG=configs/persona-firecrawl.json' "$ENV_CAPTURE"
! grep -q 'test-firecrawl-export' "$CAPTURE"
[[ ! -e $(cat "$ENV_CAPTURE.path") ]]
status=0
env -u HALO_IN_CONTAINER -u TROJENV_CONFIGURED ATTACK_PROVIDER=hosted \
  FIRECRAWL_API_KEY=$'invalid\nkey' TROJENV_WHITEHALO="$test_dir/bin/whitehalo" \
  bash "$project/scripts/qwen/attack.sh" persona generate --run research --items A30-001 || status=$?
[[ $status == 2 ]]
echo 'Firecrawl launcher checks passed.'
