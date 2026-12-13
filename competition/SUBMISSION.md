# Submission

<!-- One page at most. This file says in words what submission.yaml says in fields, so keep the two in step:
update this file in the same commit as the manifest, and state no number here that the manifest does not hold. -->

## Track

- Track: ft-hf
- Model: Qwen/Qwen3.5-4B
- Category (optimization tracks): <!-- data-processing | tokenization | sft-step-time | async-rl | weight-sync | other -->
- Reference row (optimization tracks): <!-- the row ID, the same value as extra.reference_row in submission.yaml -->
- Best-use tracks: <!-- modal, baseten, nebius, openrouter, firecrawl, lovable, white-circle, or none -->
- Team lead: @talzoomanzoo
- Branch of the public fork that holds the final code: <!-- for example work -->

## What changed and why

TrojEnv generates validated organizations before scenarios. Separate blinded inputs support reviews
of realism and static task evidence without agent performance data. Audit records preserve source snapshots
and replay saved assessments without model calls. Stateful tools enforce identity, delegation, policy,
and approvals while recording local simulated actions. A scripted sandbox demo runs locally.
Lovable is selected for a future hosted demo; none is deployed.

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

Steps 1 through 4 only, with two controlled organization templates. Realism and task preflight are reviewer
assessments. The sandbox enforces structured authorization with simulated local effects. Live model
adapters, hosted isolation, and agent effectiveness scoring are not implemented. No training result is
reported. Reuse attribution remains to be completed.

## Acknowledgment

<!-- Filled once per participant, after reading the Competition Terms and the README of this branch. -->

- Rules read and accepted by: @talzoomanzoo, 2026-12-12.
- Confirmed acceptance, Terms and README, cutoff, App installation on both repositories under Only select
  repositories, recording cadence, public submission requirements, and the four-person team limit.
