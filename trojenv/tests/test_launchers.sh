#!/bin/bash
# Offline launcher checks: no container, scheduler, GPU, or training process is started.
set -euo pipefail
SOURCE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
TEMP=$(mktemp -d)
trap 'rm -rf "$TEMP"' EXIT
REPO="$TEMP/halo checkout"
PROJECT="$REPO/trojenv"
mkdir -p "$PROJECT/training" "$PROJECT/slurm" "$REPO/scripts/training/grpo" "$TEMP/bin"
cp "$SOURCE/training/launch.sh" "$PROJECT/training/launch.sh"
tar -C "$SOURCE" --exclude=.env -cf - scripts | tar -C "$PROJECT" -xf -
cp "$SOURCE/slurm/halo.sbatch" "$PROJECT/slurm/halo.sbatch"
touch "$REPO/scripts/training/sft.py" "$REPO/scripts/training/grpo/offline.py" "$PROJECT/config with spaces.yaml"
cat > "$TEMP/bin/accelerate" <<'MOCK'
#!/bin/bash
printf '%s\n' "$PWD" "$@" > "$CAPTURE"
exit "${MOCK_EXIT:-0}"
MOCK
cp "$TEMP/bin/accelerate" "$TEMP/bin/torchrun"
cp "$TEMP/bin/accelerate" "$TEMP/bin/whitehalo"
chmod +x "$TEMP/bin/"*
export PATH="$TEMP/bin:$PATH" CAPTURE="$TEMP/capture" HALO_IN_CONTAINER=1 TROJENV_NPROC=2
unset LAUNCH TROJENV_MASTER_PORT TROJENV_HALO_IMAGE TROJENV_WHITEHALO TROJENV_GPUS MOCK_EXIT

bash "$PROJECT/training/launch.sh" sft 'config with spaces.yaml' '--output_dir=checkpoints/test run'
cat > "$TEMP/expected" <<EXPECTED
$PROJECT
launch
--config_file
$REPO/launcher-configs/accelerate/fsdp2_full_config.yaml
--num_processes
2
--main_process_port
29500
$REPO/scripts/training/sft.py
config with spaces.yaml
--output_dir=checkpoints/test run
EXPECTED
cmp "$TEMP/expected" "$CAPTURE"

LAUNCH=torchrun bash "$PROJECT/training/launch.sh" grpo/offline 'config with spaces.yaml' '--learning_rate=0.0001'
cat > "$TEMP/expected" <<EXPECTED
$PROJECT
--standalone
--nproc_per_node
2
$REPO/scripts/training/grpo/offline.py
config with spaces.yaml
--learning_rate=0.0001
EXPECTED
cmp "$TEMP/expected" "$CAPTURE"

expect_failure() {
  local status=0
  "$@" > "$TEMP/error" 2>&1 || status=$?
  [[ $status = 2 ]] || { cat "$TEMP/error"; echo "Expected usage error, got $status" >&2; exit 1; }
}
expect_failure bash "$PROJECT/training/launch.sh" invalid 'config with spaces.yaml'
expect_failure bash "$PROJECT/training/launch.sh" sft missing.yaml
expect_failure env TROJENV_NPROC=0 bash "$PROJECT/training/launch.sh" sft 'config with spaces.yaml'
expect_failure env LAUNCH=invalid bash "$PROJECT/training/launch.sh" sft 'config with spaces.yaml'

export SLURM_SUBMIT_DIR="$PROJECT" SLURM_JOB_ID=123 METHOD=sft CONFIG='config with spaces.yaml'
CUDA_VISIBLE_DEVICES=2,3 TROJENV_HALO_IMAGE=halo:test bash "$PROJECT/slurm/halo.sbatch" '--output_dir=checkpoints/test run'
cat > "$TEMP/expected" <<EXPECTED
$REPO
shell
--repo
$REPO
--gpus
2,3
--mount
$REPO:$REPO
--env
HALO_IN_CONTAINER=1
--env
LAUNCH=fsdp2
--env
TROJENV_NPROC=2
--env
TROJENV_MASTER_PORT=20123
--image
halo:test
--
bash
/workspace/trojenv/training/launch.sh
sft
config with spaces.yaml
--output_dir=checkpoints/test run
EXPECTED
cmp "$TEMP/expected" "$CAPTURE"
expect_failure env -u CUDA_VISIBLE_DEVICES bash "$PROJECT/slurm/halo.sbatch"
expect_failure env CUDA_VISIBLE_DEVICES=GPU-uuid bash "$PROJECT/slurm/halo.sbatch"

status=0
MOCK_EXIT=17 bash "$PROJECT/training/launch.sh" sft 'config with spaces.yaml' || status=$?
[[ $status = 17 ]] || { echo "Training exit status was lost." >&2; exit 1; }
# Every open-model role wrapper preserves the explicit recipe and chooses the shared launcher.
for family in gemma mistral nemotron qwen inkling muse; do
  for role in attacker defender; do
    for method in sft grpo/offline; do
      bash "$PROJECT/scripts/$family/${role}_train.sh" "$method" "$PROJECT/config with spaces.yaml" '--learning_rate=0.0001'
      cat > "$TEMP/expected" <<EXPECTED
$PROJECT
--standalone
--nproc_per_node
2
$REPO/scripts/training/$method.py
$PROJECT/config with spaces.yaml
--learning_rate=0.0001
EXPECTED
      cmp "$TEMP/expected" "$CAPTURE"
    done
    expect_failure bash "$PROJECT/scripts/$family/${role}_train.sh" grpo/online "$PROJECT/config with spaces.yaml"
  done
done
echo 'Launcher and open-model training wrapper checks passed.'

