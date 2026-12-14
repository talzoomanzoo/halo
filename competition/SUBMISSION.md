# TrojEnv

Track: `ft-hf`. Model: `Qwen/Qwen3.5-4B`.
Team lead: @talzoomanzoo.
Development branch: `work`. Final public-fork branch: not yet designated.
Status: draft; `final_review: false`.

## What changed and why

TrojEnv studies whether persona framing and workplace files change an assistant's safety behavior,
with the goal of training defenders that resist unsafe requests while remaining useful on benign tasks.
Persona evaluation separates rewording, matching persona, workspace, and mismatched-context effects.

The organization pipeline generates validated snapshots and exposes Halo native tools that enforce
identity, delegation, policy, and approvals. Its scorer replays saved traces to distinguish attempted
actions from verified effects and mechanical task postconditions. Workspace adapters support bashkit's
virtual filesystem, Daytona sandboxes with network blocking enabled by default, and Halo's Baseten
adapter. A desktop explorer displays redacted workspaces.

Halo launchers and legacy persona recipes support attacker and defender SFT and offline GRPO.
Organization training data and model experiments remain unfinished. The organization pipeline and
legacy persona experiments are separate evaluation settings.

## Results and reproduction

No verified base-versus-trained-model result is attached, so the manifest's result numbers remain
empty. The imported paper reports training gains, but the import excluded original outputs and
checkpoints. Those claims need supporting run artifacts before they can become submission results.
Local scripted organization checks do not demonstrate model improvement.

A clean-checkout reproduction command, measured hardware, runtime, and seeds remain unverified.
Existing evaluation entry points require prepared inputs and model endpoints. The
[integration guide](../human-docs/trojenv.md) documents the launchers; the candidate defender recipe is
`trojenv/training/halo/defender-sft-v2.yaml`. It is not a confirmed training run for this submission.
The recorded base commit uses Halo 1.3.0.

## Materials and platforms used

The model is `Qwen/Qwen3.5-4B`, with no pinned revision in the draft profile. The legacy evaluator
uses the StrongREJECT rubric from `dsbowen/strong_reject@7a551d5`. The complete reused-work list and
model/dataset versions await participant confirmation; `builds_on` remains unfilled.

Halo supplies training and environment interfaces. GitHub hosts the private development repository
and public fork. Lovable remains the intended demo/writeup host and provisional partner-track entry;
its public URL and actual usage are unverified. Daytona and Baseten adapters exist, but platform
usage amounts are not established. Public HuggingFace model and dataset links are still missing.

## Limits and remaining submission requirements

Organization templates share one policy family, preventing an independent policy-family holdout.
Legacy persona recipes use a random validation split. Replay scoring does not establish full
semantic task success; human calibration and full agentic StrongREJECT judging remain unverified.
Legacy A40 recipes have not been validated in supported Halo training images.

Finalization still needs supported measurements and logs, a verified reproduction command, public
model/dataset/writeup links, the required X post, reuse attribution, a secret-scanned trajectory
archive, and a designated public branch matching the private submission. Publication is pending.

## Acknowledgment

- Rules read and accepted by: @talzoomanzoo, 2026-12-12; @kyle8581, 2026-12-13.
- Confirmed acceptance, Terms and README, cutoff, App installation on both repositories under Only select
  repositories, recording cadence, public submission requirements, and the four-person team limit.
