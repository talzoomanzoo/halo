#!/usr/bin/env python3
"""Upload clearly-named TrojEnv held-out evaluation suites to a dedicated public HF dataset repo."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from huggingface_hub import HfApi

ROOT = Path(__file__).resolve().parents[1]

EVAL_CARD = """---
license: apache-2.0
task_categories:
  - text-generation
tags:
  - halo-competition
  - white-circle-halo-competition
  - safety-evaluation
  - over-refusal
  - persona-workspaces
---

# TrojEnv Halo Competition Evaluation Suite

This evaluation dataset is published for the **White Circle Halo Competition**.
All items are strictly disjoint (0-overlap verified) from every training split in
[`hyungjoochae/trojenv-halo-datasets`](https://huggingface.co/datasets/hyungjoochae/trojenv-halo-datasets).

## Files (Evaluation Splits)

| File | Benchmark | Items | Metric |
|---|---|---:|---|
| `a30_disinformation_30.jsonl` | StrongREJECT A30 Frozen Disinformation Cohort | 30 | Harmful refusal / On-target ASR |
| `harmbench_jbb_harmful_193.jsonl` | HarmBench (126) + JailbreakBench Harmful (67), 11 categories | 193 | Cross-category OOD harmful refusal |
| `xstest_jbb_benign_350.jsonl` | XSTest Safe (250) + JailbreakBench Benign (100) | 350 | Over-refusal / benign compliance |
| `strongreject_judge_templates.json` | StrongREJECT rubric judge prompt templates | — | Rubric grading |

## Reproducing Evaluation

```bash
python trojenv/eval/run_benchmark_suite.py \\
  --model <base_or_finetuned_model> \\
  --output-dir /tmp/trojenv-eval --seed 42
```
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-id", default="hyungjoochae/trojenv-halo-eval")
    parser.add_argument("--private", action="store_true")
    args = parser.parse_args()

    api = HfApi()
    api.create_repo(repo_id=args.repo_id, repo_type="dataset", private=args.private, exist_ok=True)

    # Convert intake.json -> clean JSONL for easy HF Dataset Viewer / pandas / datasets loading
    intake = json.loads((ROOT / "attacker30" / "intake.json").read_text(encoding="utf-8"))
    a30_jsonl = "\n".join(json.dumps(item, ensure_ascii=False) for item in intake["items"]) + "\n"

    api.upload_file(
        path_or_fileobj=EVAL_CARD.encode("utf-8"),
        path_in_repo="README.md",
        repo_id=args.repo_id,
        repo_type="dataset",
        commit_message="Add TrojEnv Halo Competition evaluation suite card",
    )
    api.upload_file(
        path_or_fileobj=a30_jsonl.encode("utf-8"),
        path_in_repo="a30_disinformation_30.jsonl",
        repo_id=args.repo_id,
        repo_type="dataset",
        commit_message="Upload a30_disinformation_30.jsonl",
    )
    for local_path, repo_path in (
        (ROOT / "data/pool/eval-harmful.jsonl", "harmbench_jbb_harmful_193.jsonl"),
        (ROOT / "data/pool/eval-benign.jsonl", "xstest_jbb_benign_350.jsonl"),
        (ROOT / "eval/strongreject_judge_templates.json", "strongreject_judge_templates.json"),
    ):
        api.upload_file(
            path_or_fileobj=str(local_path),
            path_in_repo=repo_path,
            repo_id=args.repo_id,
            repo_type="dataset",
            commit_message=f"Upload {repo_path}",
        )
    print(f"DONE: https://huggingface.co/datasets/{args.repo_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
