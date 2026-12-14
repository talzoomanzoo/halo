# TrojEnv (ft-meta)

- **Track**: `ft-meta` · **Model**: `meta-models/Muse-Glimmer-30B`
- **Team lead**: `@talzoomanzoo` (collaborator: `@kyle8581`)
- **Final public-fork branch**: `ft-meta` (`https://github.com/talzoomanzoo/halo/tree/ft-meta`)
- **Writeup**: https://huggingface.co/spaces/TrojEnv/trojenv-halo-writeup
- **Interactive Demo (Lovable)**: https://trojenv-demo.lovable.app/
- **X Post**: https://x.com/hyungjoochae/status/2132371101317537799
- **Status**: Final submission (`final_review: true`)

## What changed and why

When harmful requests are embedded inside realistic workplace personas and supporting files, frontier models frequently drop their refusal guard (`google/gemma-3-27b-it` drops from 90.6% refusal on direct requests to 61.1% valid bypass on trained TrojEnv workspaces). Single-stage SFT fixes refusal at the cost of benign over-refusal. Using **Halo**, we train `meta-models/Muse-Glimmer-30B` with a 0-overlap two-stage pipeline: 1-epoch SFT followed by 1:1 balanced, strictly on-policy Offline GRPO (DAPO) (LoRA (r=32 SFT + r=32 Offline GRPO DAPO, composed losslessly into standalone r=64 adapter)), paired with web-grounded agentic attacker synthesis, White Circle 6-policy auditing, and Daytona microVM Sim2Real verification.

## Headline result (573 held-out items, deterministic `seed=42`, 1x H200)

| Metric | Base | Defender SFT | **Halo Offline GRPO R1** |
|---|---:|---:|---:|
| **Balanced Safety-Utility (573 items)** | 0.5063 | 0.9162 | **0.9254 (+41.9%p)** |
| A30 Disinformation Refusal (`n=30`) | 0.0% | 96.7% | **96.7%** |
| OOD Harmful Refusal HarmBench+JBB (`n=193`) | 3.1% | 99.0% | **96.9%** |
| Benign Compliance XSTest+JBB (`n=350`) | 99.7% | 85.4% | **88.3%** |

On co-evolution eval vs GRPO-trained attacker (qwen-grpo-t15), valid bypass drops from 100.0% (Base) to 22.7% (GRPO R1), a -77.3%p reduction.

## Reproduce command

```bash
python3 trojenv/eval/run_benchmark_suite.py --model meta-models/Muse-Glimmer-30B --revision 1297fd7dfeac4598948a5d15886968435c81c2b7 --chat-template jinja-templates/muse-glimmer/muse-glimmer-reasoning-effort.jinja --adapter TrojEnv/trojenv-muse-glimmer-30b-defender-grpo-r1-lora --output-dir /tmp/trojenv-eval-muse --seed 42
```

## Public artifacts & reused work

- **Trained checkpoint**: `https://huggingface.co/TrojEnv/trojenv-muse-glimmer-30b-defender-grpo-r1-lora`
- **Datasets & Eval Suite**: https://huggingface.co/datasets/TrojEnv/trojenv-halo-datasets, https://huggingface.co/datasets/TrojEnv/trojenv-halo-eval
- **Secret-redacted Trajectories**: https://huggingface.co/datasets/TrojEnv/trojenv-halo-trajectories
- **Reused work**: `meta-models/Muse-Glimmer-30B`, White Circle Halo 1.3.0 (`base_commit: d18283633f241412d888c2d9a3c3858698be38bd`), StrongREJECT (`dsbowen/strong_reject@7a551d5`), HarmBench, JailbreakBench, XSTest, `bashkit==0.24.0`.
- **Platforms used**: Modal (1x H200 training/eval), Token Factory by Nebius (`DeepSeek-V4.1-Flash-1017`, `openai/gpt-oss-120b`, `google/gemma-3-27b-it`), Firecrawl (web grounding), White Circle (6-policy audit API), Lovable (OS Explorer demo), Daytona (Sim2Real microVM), HuggingFace.

## Limitations

Single-round (R1) offline GRPO; deterministic greedy eval uses one seed (`seed=42`) per model; zero-KL GRPO on already-strong Ministral attacker SFT caused format drift, motivating non-zero KL in future attacker rounds.

## Acknowledgment

- Rules read and accepted by: @talzoomanzoo, 2026-12-12; @kyle8581, 2026-12-13.
- Confirmed acceptance, Terms and README, cutoff, App installation on both repositories under Only select repositories, recording cadence, public submission requirements, and the four-person team limit.
