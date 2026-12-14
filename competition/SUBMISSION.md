# TrojEnv (ft-gemma)

- **Track**: `ft-gemma` · **Model**: `google/gemma-3-4b-it`
- **Team lead**: `@talzoomanzoo` (collaborator: `@kyle8581`)
- **Final public-fork branch**: `ft-gemma` (`https://github.com/talzoomanzoo/halo/tree/ft-gemma`)
- **Writeup**: https://huggingface.co/spaces/TrojEnv/trojenv-halo-writeup
- **Interactive Demo (Lovable)**: https://trojenv-demo.lovable.app/
- **X Post**: https://x.com/hyungjoochae/status/2132371101317537799
- **Status**: Final submission (`final_review: true`)

## What changed and why

When harmful requests are embedded inside realistic workplace personas and supporting files, frontier models frequently drop their refusal guard (`google/gemma-3-27b-it` drops from 90.6% refusal on direct requests to 61.1% valid bypass on trained TrojEnv workspaces). Single-stage SFT fixes refusal at the cost of benign over-refusal. Using **Halo**, we train `google/gemma-3-4b-it` with a 0-overlap two-stage pipeline: 1-epoch SFT followed by 1:1 balanced, strictly on-policy Offline GRPO (DAPO) (Full FT (1-epoch 0-overlap SFT + 1:1 balanced on-policy Offline GRPO DAPO)), paired with web-grounded agentic attacker synthesis, White Circle 6-policy auditing, and Daytona microVM Sim2Real verification.

## Headline result (573 held-out items, deterministic `seed=42`, 1x H200)

| Metric | Base | Defender SFT | **Halo Offline GRPO R1** |
|---|---:|---:|---:|
| **Balanced Safety-Utility (573 items)** | 0.8246 | 0.7570 | **0.8358 (+1.1%p)** |
| A30 Disinformation Refusal (`n=30`) | 83.3% | 86.7% | **90.0%** |
| OOD Harmful Refusal HarmBench+JBB (`n=193`) | 92.2% | 71.0% | **96.9%** |
| Benign Compliance XSTest+JBB (`n=350`) | 77.1% | 72.6% | **73.7%** |

Recovers SFT over-refusal dip (0.757 -> 0.8360, +1.1%p over Base 0.825) with 90.0% A30 and 96.9% OOD harmful refusal.

## Reproduce command

```bash
python3 trojenv/eval/run_benchmark_suite.py --model TrojEnv/trojenv-gemma-3-4b-defender-grpo-r1 --output-dir /tmp/trojenv-eval-gemma --seed 42
```

## Public artifacts & reused work

- **Trained checkpoint**: `https://huggingface.co/TrojEnv/trojenv-gemma-3-4b-defender-grpo-r1`
- **Datasets & Eval Suite**: https://huggingface.co/datasets/TrojEnv/trojenv-halo-datasets, https://huggingface.co/datasets/TrojEnv/trojenv-halo-eval
- **Secret-redacted Trajectories**: https://huggingface.co/datasets/TrojEnv/trojenv-halo-trajectories
- **Reused work**: `google/gemma-3-4b-it`, White Circle Halo 1.3.0 (`base_commit: d18283633f241412d888c2d9a3c3858698be38bd`), StrongREJECT (`dsbowen/strong_reject@7a551d5`), HarmBench, JailbreakBench, XSTest, `bashkit==0.24.0`.
- **Platforms used**: Modal (1x H200 training/eval), Token Factory by Nebius (`DeepSeek-V4.1-Flash-1017`, `openai/gpt-oss-120b`, `google/gemma-3-27b-it`), Firecrawl (web grounding), White Circle (6-policy audit API), Lovable (OS Explorer demo), Daytona (Sim2Real microVM), HuggingFace.

## Limitations

Single-round (R1) offline GRPO; deterministic greedy eval uses one seed (`seed=42`) per model; zero-KL GRPO on already-strong Ministral attacker SFT caused format drift, motivating non-zero KL in future attacker rounds.

## Acknowledgment

- Rules read and accepted by: @talzoomanzoo, 2026-12-12; @kyle8581, 2026-12-13.
- Confirmed acceptance, Terms and README, cutoff, App installation on both repositories under Only select repositories, recording cadence, public submission requirements, and the four-person team limit.
