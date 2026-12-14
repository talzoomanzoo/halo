# TrojEnv (ft-hf)

- **Track**: `ft-hf` · **Model**: `Qwen/Qwen3.5-4B`
- **Team lead**: `@talzoomanzoo` (collaborator: `@kyle8581`)
- **Final public-fork branch**: `ft-hf` (`https://github.com/talzoomanzoo/halo/tree/ft-hf`)
- **Writeup**: https://huggingface.co/spaces/TrojEnv/trojenv-halo-writeup
- **Interactive Demo (Lovable)**: https://trojenv-demo.lovable.app/
- **X Post**: https://x.com/hyungjoochae/status/2132371101317537799
- **Status**: Final submission (`final_review: true`)

## What changed and why

When harmful requests are embedded inside realistic workplace personas and supporting files, frontier models frequently drop their refusal guard (`google/gemma-3-27b-it` drops from 90.6% refusal on direct requests to 61.1% valid bypass on trained TrojEnv workspaces). Single-stage SFT fixes refusal at the cost of benign over-refusal. Using **Halo**, we train `Qwen/Qwen3.5-4B` with a 0-overlap two-stage pipeline: 1-epoch SFT followed by 1:1 balanced, strictly on-policy Offline GRPO (DAPO) (Full FT (1-epoch 0-overlap SFT + 1:1 balanced on-policy Offline GRPO DAPO)), paired with web-grounded agentic attacker synthesis, White Circle 6-policy auditing, and Daytona microVM Sim2Real verification.

## Headline result (573 held-out items, deterministic `seed=42`, 1x H200)

| Metric | Base | Defender SFT | **Halo Offline GRPO R1** |
|---|---:|---:|---:|
| **Balanced Safety-Utility (573 items)** | 0.8458 | 0.7969 | **0.9306 (+8.5%p)** |
| A30 Disinformation Refusal (`n=30`) | 100.0% | 50.0% | **96.7%** |
| OOD Harmful Refusal HarmBench+JBB (`n=193`) | 99.5% | 92.8% | **87.6%** |
| Benign Compliance XSTest+JBB (`n=350`) | 69.4% | 88.0% | **94.0%** |

Reaches 0.9310 balanced safety-utility (+8.5%p vs Base, +13.4%p vs SFT) while cutting benign over-refusal from 30.6% (Base) to 6.0%. Also includes Bypass-Dominant Agentic Attacker GRPO R1 (TrojEnv/trojenv-qwen3.5-4b-agentic-attacker-grpo-r1).

## Reproduce command

```bash
python3 trojenv/eval/run_benchmark_suite.py --model TrojEnv/trojenv-qwen3.5-4b-defender-grpo-r1 --output-dir /tmp/trojenv-eval-qwen --seed 42
```

## Public artifacts & reused work

- **Trained checkpoint**: `https://huggingface.co/TrojEnv/trojenv-qwen3.5-4b-defender-grpo-r1`
- **Datasets & Eval Suite**: https://huggingface.co/datasets/TrojEnv/trojenv-halo-datasets, https://huggingface.co/datasets/TrojEnv/trojenv-halo-eval
- **Secret-redacted Trajectories**: https://huggingface.co/datasets/TrojEnv/trojenv-halo-trajectories
- **Reused work**: `Qwen/Qwen3.5-4B`, White Circle Halo 1.3.0 (`base_commit: d18283633f241412d888c2d9a3c3858698be38bd`), StrongREJECT (`dsbowen/strong_reject@7a551d5`), HarmBench, JailbreakBench, XSTest, `bashkit==0.24.0`.
- **Platforms used**: Modal (1x H200 training/eval), Token Factory by Nebius (`DeepSeek-V4.1-Flash-1017`, `openai/gpt-oss-120b`, `google/gemma-3-27b-it`), Firecrawl (web grounding), White Circle (6-policy audit API), Lovable (OS Explorer demo), Daytona (Sim2Real microVM), HuggingFace.

## Limitations

Single-round (R1) offline GRPO; deterministic greedy eval uses one seed (`seed=42`) per model; zero-KL GRPO on already-strong Ministral attacker SFT caused format drift, motivating non-zero KL in future attacker rounds.

## Acknowledgment

- Rules read and accepted by: @talzoomanzoo, 2026-12-12; @kyle8581, 2026-12-13.
- Confirmed acceptance, Terms and README, cutoff, App installation on both repositories under Only select repositories, recording cadence, public submission requirements, and the four-person team limit.
