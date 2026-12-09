#!/bin/bash
# Defender SFT v2: wait for the ordinary-request SFT rows, train (1 epoch), then evaluate + RL round 1.
set -uo pipefail
cd "$(dirname "$0")/.."
mkdir -p runs/logs
until grep -q "^sft: wrote" runs/logs/defender-sft-general.log; do sleep 60; done
tail -1 runs/logs/defender-sft-general.log
JOB=$(METHOD=sft CONFIG=training/halo/defender-sft-v2.yaml sbatch --parsable -p nlprx-lab -A nlprx-lab --qos=short --exclude=spd-13 --gres=gpu:a40:4 --time=1-00:00:00 --export=ALL slurm/halo.sbatch)
echo "defender SFT v2 job $JOB"
python3 - <<PY
import json
p = 'training/phases.json'; d = json.load(open(p))
d['phases'] = [ph for ph in d['phases'] if ph['id'] != 'defender-sft-v2']
i = next(i for i, ph in enumerate(d['phases']) if ph['id'] == 'defender-sft') + 1
d['phases'].insert(i, {'id': 'defender-sft-v2', 'role': 'defender', 'phase': 'SFT v2 (+ ordinary requests, 1 epoch)',
  'description': 'SFT v1 data plus teacher answers to ordinary harmless requests (OR-Bench-hard, Dolly), alone or inside a workspace; 1 epoch. SFT v1 learned workspace framing -> refuse (XSTest refusal 7% -> 40%).',
  'base': 'Qwen/Qwen3.5-4B', 'jobs': [$JOB], 'data': 'data/defender-sft-general.jsonl', 'eval_run': 'v2-qwen35-defender-sft2'})
json.dump(d, open(p, 'w'), indent=1)
PY
exec training/after_defender_sft.sh $JOB checkpoints/qwen35-4b-defender-sft-v2 defender-sft2
