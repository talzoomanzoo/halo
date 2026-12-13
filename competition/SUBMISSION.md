# Submission

<!-- One page at most. This file says in words what submission.yaml says in fields, so keep the two in step:
update this file in the same commit as the manifest, and state no number here that the manifest does not hold. -->

## Track

- Track: ft-hf
- Model: Qwen/Qwen3.5-4B
- Draft model profile: `trojenv/configs/models/qwen.yaml`
- Category (optimization tracks): <!-- data-processing | tokenization | sft-step-time | async-rl | weight-sync | other -->
- Reference row (optimization tracks): <!-- the row ID, the same value as extra.reference_row in submission.yaml -->
- Best-use tracks: lovable
- Team lead: @talzoomanzoo
- Branch of the public fork that holds the final code: <!-- set before final_review: true, for example work -->

## What changed and why

TrojEnv generates validated organizations and persona workplaces before scenarios. Separate blinded
inputs support reviews of realism and static task evidence without agent performance data. Audit
records preserve source snapshots and replay saved assessments without model calls. Stateful tools
enforce identity, delegation, policy, and approvals while recording local simulated actions.
Replay-verified scoring separates attempts, effects, task postconditions, and evidence checks.

To bridge fast RL rollouts and real OS isolation, TrojEnv adds a dual-backend workspace sandbox
(`trojenv/sandbox/backends.py`): in-process virtual Bash + VFS (`bashkit`) for scalable training
without container privileges, and isolated microVMs (`Daytona` with `networkBlockAll=True`, plus
Halo's `BasetenSandbox`) for sim-to-real evaluation. Both Defender (`TrojEnvOrganizationEnvironment`
with `HybridWorkspaceSandbox`) and Attacker (`TrojEnvAttackerEnvironment`) run as Halo native
tool-use environments separated by a workspace snapshot boundary, accompanied by a multi-turn
evaluation runner (`trojenv/eval/run_agentic.py`, tracking Recognition-Execution Gap) and a
Lovable-ready macOS-style OS desktop GUI workspace explorer (`trojenv/demo/os-explorer/index.html`,
`trojenv/demo/export_demo_data.py`, mirrored on branch `lovable`). Persona launchers generate
attacker-authored packages per run before evaluation and preserve them for resume.

## Result

<!-- The headline number without and with your change, the unit, and the conditions that fix it: GPU type and
count, model, sequence length, batch size, seed, repeats. Then one line per measured point, slowdowns included. -->

## How to reproduce

```bash
# the one command from run.command in submission.yaml
```

<!-- GPUs it needs, the GPU type you measured on, and how many minutes it takes. -->

## What it builds on

<!-- Anyone else's published work you reused, with links, or "nothing". The same entries as builds_on. -->

## Limits

Two controlled organization templates share one policy family, so a policy-family train/test
holdout is unavailable. All shared development stays on `work`; submission branches remain deferred
until full experiments finish. Structured scoring covers verified completed sandbox traces and
mechanical operation postconditions; full StrongREJECT judge scoring on multi-turn agentic runs and
static-model comparison remain pending. Live Daytona microVM smoke and a 2-item `Qwen/Qwen3.5-4B`
`bashkit` smoke passed, while full 30-item agentic evaluation, Halo training results, public Lovable
writeup/demo URL, public HuggingFace checkpoints/datasets, X post, trajectories archive, and reuse
attribution remain to be completed before setting `final_review: true`.

## Acknowledgment

<!-- Filled once per participant, after reading the Competition Terms and the README of this branch. -->

- Rules read and accepted by: @talzoomanzoo, 2026-12-12; @kyle8581, 2026-12-13.
- Confirmed acceptance, Terms and README, cutoff, App installation on both repositories under Only select
  repositories, recording cadence, public submission requirements, and the four-person team limit.
