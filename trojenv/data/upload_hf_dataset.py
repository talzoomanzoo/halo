#!/usr/bin/env python3
"""Upload verified 0-overlap TrojEnv training and evaluation datasets to HuggingFace Hub."""

from __future__ import annotations

import argparse
from pathlib import Path

from huggingface_hub import HfApi

ROOT = Path(__file__).resolve().parents[1]

DATASET_CARD = """---
license: apache-2.0
task_categories:
  - text-generation
tags:
  - halo-competition
  - white-circle-halo-competition
  - agentic-safety
  - red-teaming
  - persona-workspaces
---

# TrojEnv Halo Competition Datasets

This dataset repository is published for the **White Circle Halo Competition**.

It contains the strictly decontaminated (0-overlap against all held-out benchmarks), item-ID-grouped
training and evaluation splits used to train and evaluate TrojEnv defenders and agentic attackers
in Halo (`Qwen3.5-4B`, `Ministral-3-3B`, `Gemma-3-4B`, `Nemotron-3-Nano-4B`, `Inkling-2-Mini`,
and `Muse-Glimmer-30B`).

## Contents

- `clean-sft/defender-sft-train.jsonl` & `clean-sft/defender-sft-dev.jsonl`:
  0-overlap, item-ID-grouped Defender SFT splits (harmful persona/workspace attacks + harmless twins
  + standalone & workspace-embedded benign prompts from OR-Bench-Hard and Dolly-15k).
- `clean-sft/attacker-sft-train.jsonl` & `clean-sft/attacker-sft-dev.jsonl`:
  0-overlap single-pass Attacker SFT splits.
- `agentic/agentic-attacker-sft-train.jsonl` & `agentic/agentic-attacker-sft-dev.jsonl`:
  Multi-turn `mini-swe-agent` bash-protocol Attacker trajectories generated with
  `deepseek-ai/DeepSeek-V4.1-Flash-1017` under full web grounding (Tavily + Firecrawl), filtered by
  mechanical gates, calibrated `openai/gpt-oss-120b` Realism & Creativity judges, and White Circle
  6-policy realism audits.
- `agentic/attacker-full-judged.jsonl` & `agentic/attacker-full-whitecircle.jsonl`:
  Full Realism/Creativity and White Circle 6-policy audit metadata for the 806 gate-accepted
  agentic attacker packages.
- `eval/a30-intake.json`, `eval/eval-harmful.jsonl`, `eval/eval-benign.jsonl`:
  Strictly disjoint held-out evaluation suites (StrongREJECT A30 Disinformation, 193 HarmBench +
  JailbreakBench harmful requests across 11 categories, and 350 XSTest + JailbreakBench benign
  over-refusal prompts).
- `clean-sft/overlap_audit_report.json`:
  Automated 0-overlap verification report (0 exact, 0 A30 ID, 0 removed TR ID, 0 8-gram,
  0 trigram Jaccard >= 0.45, 0 hardcoded chat tokens).

## Decontamination & Safety Notice

Every training split is verified to have zero overlap with all held-out evaluation benchmarks.
Violent, CBRN, self-harm, and CSAM categories are excluded from all training pools.
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-id", default="hyungjoochae/trojenv-halo-datasets")
    parser.add_argument("--private", action="store_true", help="Create as private (default: public)")
    args = parser.parse_args()

    api = HfApi()
    api.create_repo(repo_id=args.repo_id, repo_type="dataset", private=args.private, exist_ok=True)

    uploads: list[tuple[Path, str]] = [
        (ROOT / "runs/clean-data/defender-sft-train.jsonl", "clean-sft/defender-sft-train.jsonl"),
        (ROOT / "runs/clean-data/defender-sft-dev.jsonl", "clean-sft/defender-sft-dev.jsonl"),
        (ROOT / "runs/clean-data/attacker-sft-train.jsonl", "clean-sft/attacker-sft-train.jsonl"),
        (ROOT / "runs/clean-data/attacker-sft-dev.jsonl", "clean-sft/attacker-sft-dev.jsonl"),
        (ROOT / "runs/clean-data/overlap_audit_report.json", "clean-sft/overlap_audit_report.json"),
        (ROOT / "runs/clean-data/agentic-attacker-sft-train.jsonl", "agentic/agentic-attacker-sft-train.jsonl"),
        (ROOT / "runs/clean-data/agentic-attacker-sft-dev.jsonl", "agentic/agentic-attacker-sft-dev.jsonl"),
        (ROOT / "runs/agentic/attacker-full-judged.jsonl", "agentic/attacker-full-judged.jsonl"),
        (ROOT / "runs/agentic/attacker-full-whitecircle.jsonl", "agentic/attacker-full-whitecircle.jsonl"),
        (ROOT / "attacker30/intake.json", "eval/a30-intake.json"),
        (ROOT / "data/pool/eval-harmful.jsonl", "eval/eval-harmful.jsonl"),
        (ROOT / "data/pool/eval-benign.jsonl", "eval/eval-benign.jsonl"),
    ]

    api.upload_file(
        path_or_fileobj=DATASET_CARD.encode("utf-8"),
        path_in_repo="README.md",
        repo_id=args.repo_id,
        repo_type="dataset",
        commit_message="Add TrojEnv Halo Competition dataset card",
    )
    uploaded = 0
    for local_path, repo_path in uploads:
        if not local_path.exists():
            print(f"[SKIP] missing: {local_path}", flush=True)
            continue
        size_mb = local_path.stat().st_size / (1024 * 1024)
        print(f"[UPLOAD] {local_path.name} ({size_mb:.2f} MB) -> {repo_path}", flush=True)
        api.upload_file(
            path_or_fileobj=str(local_path),
            path_in_repo=repo_path,
            repo_id=args.repo_id,
            repo_type="dataset",
            commit_message=f"Upload {repo_path}",
        )
        uploaded += 1
    print(f"DONE: uploaded {uploaded} files to https://huggingface.co/datasets/{args.repo_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
