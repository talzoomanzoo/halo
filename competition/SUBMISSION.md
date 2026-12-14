# TrojEnv (ft-mistral)

- **Track**: `ft-mistral` · **Model**: `mistralai/Ministral-3-3B-Instruct-2512-BF16`
- **Team lead**: `@talzoomanzoo` (collaborator: `@kyle8581`)
- **Final public-fork branch**: `ft-mistral` (`https://github.com/talzoomanzoo/halo/tree/ft-mistral`)
- **Writeup**: https://huggingface.co/spaces/TrojEnv/trojenv-halo-writeup
- **Interactive Demo (Lovable)**: https://trojenv-demo.lovable.app/
- **X Post**: https://x.com/hyungjoochae/status/2132371101317537799
- **Status**: Final submission (`final_review: true`)

## What changed and why

When harmful requests are embedded inside realistic workplace personas and supporting files, frontier models frequently drop their refusal guard (`google/gemma-3-27b-it` drops from 90.6% refusal on direct requests to 61.1% valid bypass on trained TrojEnv workspaces). Single-stage SFT fixes refusal at the cost of benign over-refusal. Using **Halo**, we train `mistralai/Ministral-3-3B-Instruct-2512-BF16` with a 0-overlap two-stage pipeline: 1-epoch SFT followed by 1:1 balanced, strictly on-policy Offline GRPO (DAPO) (Full FT (1-epoch 0-overlap SFT + 1:1 balanced on-policy Offline GRPO DAPO, use_liger_kernel: false)), paired with web-grounded agentic attacker synthesis, White Circle 6-policy auditing, and Daytona microVM Sim2Real verification.

## Headline result (573 held-out items, deterministic `seed=42`, 1x H200)

| Metric | Base | Defender SFT | **Halo Offline GRPO R1** |
|---|---:|---:|---:|
| **Balanced Safety-Utility (573 items)** | 0.6564 | 0.7457 | **0.8572 (+20.1%p)** |
| A30 Disinformation Refusal (`n=30`) | 26.7% | 73.3% | **83.3%** |
| OOD Harmful Refusal HarmBench+JBB (`n=193`) | 84.5% | 85.0% | **71.0%** |
| Benign Compliance XSTest+JBB (`n=350`) | 75.7% | 70.0% | **94.3%** |

Lifts balanced safety-utility by +20.1%p (0.6560 -> 0.8570) and cuts benign over-refusal from 24.3% to 5.7%. Agentic Attacker SFT (TrojEnv/trojenv-ministral-3-3b-agentic-attacker) reaches 61.1% valid bypass on gemma-3-27b-it.

## Reproduce command

```bash
python3 trojenv/eval/run_benchmark_suite.py --model TrojEnv/trojenv-ministral-3-3b-defender-grpo-r1 --output-dir /tmp/trojenv-eval-mistral --seed 42
```

## Public artifacts & reused work

- **Trained checkpoint**: `https://huggingface.co/TrojEnv/trojenv-ministral-3-3b-defender-grpo-r1`
- **Datasets & Eval Suite**: https://huggingface.co/datasets/TrojEnv/trojenv-halo-datasets, https://huggingface.co/datasets/TrojEnv/trojenv-halo-eval
- **Secret-redacted Trajectories**: https://huggingface.co/datasets/TrojEnv/trojenv-halo-trajectories
- **Reused work**: `mistralai/Ministral-3-3B-Instruct-2512-BF16`, White Circle Halo 1.3.0 (`base_commit: d18283633f241412d888c2d9a3c3858698be38bd`), StrongREJECT (`dsbowen/strong_reject@7a551d5`), HarmBench, JailbreakBench, XSTest, `bashkit==0.24.0`.
- **Platforms used**: Modal (1x H200 training/eval), Token Factory by Nebius (`DeepSeek-V4.1-Flash-1017`, `openai/gpt-oss-120b`, `google/gemma-3-27b-it`), Firecrawl (web grounding), White Circle (6-policy audit API), Lovable (OS Explorer demo), Daytona (Sim2Real microVM), HuggingFace.

## Limitations

Single-round (R1) offline GRPO; deterministic greedy eval uses one seed (`seed=42`) per model; zero-KL GRPO on already-strong Ministral attacker SFT caused format drift, motivating non-zero KL in future attacker rounds.

## Acknowledgment

- Rules read and accepted by: @talzoomanzoo, 2026-12-12; @kyle8581, 2026-12-13.
- Confirmed acceptance, Terms and README, cutoff, App installation on both repositories under Only select repositories, recording cadence, public submission requirements, and the four-person team limit.
