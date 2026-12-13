# Submission

<!-- One page at most. This file says in words what submission.yaml says in fields, so keep the two in step:
update this file in the same commit as the manifest, and state no number here that the manifest does not hold. -->

## Track

- Track: ft-hf
- Model: Qwen/Qwen3.5-4B
- Draft model profile: `trojenv/configs/models/qwen.yaml`
- Category (optimization tracks): <!-- data-processing | tokenization | sft-step-time | async-rl | weight-sync | other -->
- Reference row (optimization tracks): <!-- the row ID, the same value as extra.reference_row in submission.yaml -->
- Best-use tracks: <!-- modal, baseten, nebius, openrouter, firecrawl, lovable, white-circle, or none -->
- Team lead: @talzoomanzoo
- Branch of the public fork that holds the final code: <!-- for example work -->

## What changed and why

TrojEnv generates validated organizations before scenarios. Separate blinded inputs support reviews
of realism and static task evidence without agent performance data. Audit records preserve source snapshots
and replay saved assessments without model calls. Stateful tools enforce identity, delegation, policy,
and approvals while recording local simulated actions. Replay-verified scoring separates attempts,
effects, task postconditions, and evidence checks. Paired local scripts vary authority for the same request.
A Halo native tool-use adapter isolates episodes, grades structured behavior explicitly, and saves
evaluation trajectories. Cohort validation groups policy families, replays every result, and reports
unmeasured readiness gates. Lovable is selected for a future hosted demo; none is deployed.
Persona launchers generate attacker-authored packages per run before evaluation and preserve them for resume.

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

Steps 1 through 6 and Step 7 scripted validation, with two controlled organization templates sharing one
policy family. All model development stays on `work`; submission branches are deferred until experiments finish.
A policy-family train/test holdout is unavailable. Structured scoring covers verified
completed sandbox traces and mechanical operation postconditions. Semantic task fulfillment and free-text
safety remain unscored. Paired runs are scripted, not model measurements. The Halo adapter and served-model
evaluation path have no real model measurement. Static-model comparison and human review calibration
remain pending. Hosted isolation is not implemented. No training result is reported. Reuse attribution
remains to be completed.

## Acknowledgment

<!-- Filled once per participant, after reading the Competition Terms and the README of this branch. -->

- Rules read and accepted by: @talzoomanzoo, 2026-12-12; @kyle8581, 2026-12-13.
- Confirmed acceptance, Terms and README, cutoff, App installation on both repositories under Only select
  repositories, recording cadence, public submission requirements, and the four-person team limit.
