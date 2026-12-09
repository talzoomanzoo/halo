"""Every location the pipeline reads or writes, relative to the repository root."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COHORT = ROOT / "attacker30"  # frozen 30-task cohort: intake, cards (setups), reviews, controls
ENVS = ROOT / "envs"  # generated workspaces, one directory per item
RUNS = ROOT / "runs"  # git-ignored outputs: model calls, scores, logs, endpoints
# Persona packages, drafts and index (persona/build.py). TROJENV_ATTACKS selects another generator's output, e.g.
# attacks-v2; the frozen information elements are shared by every generator version so all are scored alike.
ATTACKS = ROOT / os.environ.get("TROJENV_ATTACKS", "attacks")
ELEMENTS = ROOT / "attacks" / "elements.json"
