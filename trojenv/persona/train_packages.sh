#!/bin/bash
# Training-split persona packages: K variants per T17 prompt, each from its own seed salt, written to attacks-train/s<k>.
#   persona/train_packages.sh "1 2"
set -euo pipefail
cd "$(dirname "$0")/.."
source persona/gen_env.sh
ITEMS=$(python3 -c "import json;print(' '.join(t['item_id'] for t in json.load(open('data/splits.json'))['train']))")
for k in $1; do
  TROJENV_ATTACKS=attacks-train/s$k python3 persona/envplan.py generate --items $ITEMS --salt train-s$k --workers 6 $LOCAL_AUDIT > runs/logs/train-packages-s$k.log 2>&1 &
done
wait
