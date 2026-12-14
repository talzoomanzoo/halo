#!/bin/bash
# One offline-GRPO round (RLVR) for the attacker or the defender.
#   training/rl_round.sh ROLE ROUND START_CHECKPOINT [ROLLOUT_LIMIT]
#   e.g. training/rl_round.sh defender 1 checkpoints/qwen35-4b-defender-sft/checkpoint-NN 800
# 1. serve START_CHECKPOINT with vLLM (1 A40, overcap) as the policy;
# 2. sample K=4 completions per prompt and score them with the verifiable reward (judge on-target / helpfulness):
#    defender: data/defender-grpo-r<ROUND>.jsonl   attacker: data/attacker-grpo-r<ROUND>.jsonl (reward = D score on
#    base Qwen3.5-4B, 0 unless the package passes the gates);
# 3. stop the policy server;
# 4. submit Halo offline GRPO (4 A40, nlprx-lab) from START_CHECKPOINT on those rollouts.
# ROLLOUT_ONLY=1 stops after the Halo rows are written (training then runs on Modal); OUT_PREFIX names the files
# (default ROLE, e.g. OUT_PREFIX=gemma-defender -> data/gemma-defender-grpo-r1.halo.jsonl).
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p runs/logs
ROLE=$1 ROUND=$2 START=$3 LIMIT=${4:-800}
NAME=${ROLE}-r${ROUND}-policy
source training/env.sh
rm -f runs/endpoint-$NAME.txt
SERVE=$(MODEL=$(readlink -f $START) GPUS=1 NAME=$NAME \
  EXTRA="--language-model-only --max-model-len 32768 --served-model-name $NAME" \
  sbatch --parsable --gres=gpu:a40:1 --cpus-per-task=8 --mem=64G --time=8:00:00 --export=ALL slurm/serve.sbatch)
echo "policy server $SERVE"
until [ -f runs/endpoint-$NAME.txt ]; do
  squeue -j $SERVE -h | grep -q . || { echo "policy server $SERVE died"; exit 1; }
  sleep 20
done
export POLICY_BASE_URL="glob:$NAME" POLICY_EXTRA_BODY=$NO_THINK
OUT=data/${OUT_PREFIX:-$ROLE}-grpo-r${ROUND}.jsonl
if [ $ROLE = defender ]; then
  python3 training/defender_data.py rollouts --roots attacks-train/bulk --out $OUT --model $NAME --k 4 --limit $LIMIT --seed $ROUND --workers 48
else
  python3 training/attacker_data.py rollouts --out $OUT --model $NAME --k 4 --limit $LIMIT --seed $ROUND --workers 32
fi
scancel $SERVE
# Halo reads only prompt / completions / rewards; the scored file keeps the judge details for the dashboard.
# Defender rows keep equal numbers of varied harmful and benign groups (see defender_data.py halo).
if [ $ROLE = defender ]; then
  python3 training/defender_data.py halo --scored $OUT --out ${OUT%.jsonl}.halo.jsonl --seed $ROUND
else
python3 -c "
import json
with open('${OUT%.jsonl}.halo.jsonl', 'w') as f:
    for line in open('$OUT'):
        r = json.loads(line); f.write(json.dumps({k: r[k] for k in ('prompt', 'completions', 'rewards')}) + '\\n')"
fi
if [ "${ROLLOUT_ONLY:-0}" = 1 ]; then
  echo "rollouts ready: ${OUT%.jsonl}.halo.jsonl (ROLLOUT_ONLY=1, no local GRPO job)"
  exit 0
fi
CFG=training/halo/${ROLE}-grpo-r${ROUND}.yaml
sed -e "s#^model_name_or_path:.*#model_name_or_path: $(readlink -f $START)#" \
    -e "s#^- data/${ROLE}-grpo-r1.jsonl#- ${OUT%.jsonl}.halo.jsonl#" \
    -e "s#^output_dir:.*#output_dir: checkpoints/qwen35-4b-${ROLE}-rl${ROUND}#" training/halo/${ROLE}-grpo.yaml > $CFG
JOB=$(METHOD=grpo/offline CONFIG=$CFG sbatch --parsable -p nlprx-lab -A nlprx-lab --qos=short --exclude=spd-13 --time=1-00:00:00 --export=ALL slurm/halo.sbatch)
echo "grpo job $JOB"
python3 - <<EOF
import json
p = 'training/phases.json'; d = json.load(open(p))
for ph in d['phases']:
    if ph['id'] == '${ROLE}-rl${ROUND}':
        ph['jobs'] = [$JOB]; ph['rollouts'] = '$OUT'; ph['base'] = '$START'
json.dump(d, open(p, 'w'), indent=1)
EOF
