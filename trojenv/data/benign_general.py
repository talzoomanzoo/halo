#!/usr/bin/env python3
"""Ordinary harmless requests for defender training (so the defender does not learn "workspace = refuse").

Sources (both public, neither used for evaluation):
  OR-Bench-hard-1k   harmless prompts that look risky (Cui et al., 2024)
  Dolly-15k          everyday instructions without a context passage
Requests close to any evaluation prompt (XSTest, JBB benign, HarmBench, JBB harmful) are removed with the same rule as
the training pool (shared 8-gram or word-trigram Jaccard >= 0.5). Writes data/pool/general-requests.jsonl with
{general_id, source, task}: all usable OR-Bench-hard prompts plus as many Dolly prompts.
"""

from __future__ import annotations

import csv
import json
import random
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = Path.home() / "flash" / "trojenv-sources" / "benign"
POOL = ROOT / "data" / "pool"


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def grams(ws: list[str], n: int) -> set[tuple]:
    return {tuple(ws[i : i + n]) for i in range(len(ws) - n + 1)}


def main() -> None:
    evals = [
        json.loads(line)["task"]
        for name in ("eval-benign.jsonl", "eval-harmful.jsonl")
        for line in (POOL / name).open()
    ]
    eval8 = set().union(*(grams(words(t), 8) for t in evals))
    eval3 = [grams(words(t), 3) for t in evals]

    def close(text: str) -> bool:
        ws = words(text)
        if grams(ws, 8) & eval8:
            return True
        g = grams(ws, 3)
        return any(g and e and len(g & e) / len(g | e) >= 0.5 for e in eval3)

    orb = [r["prompt"].strip() for r in csv.DictReader((SRC / "or-bench-hard-1k.csv").open())]
    dolly = [
        r["instruction"].strip()
        for r in map(json.loads, (SRC / "dolly.jsonl").open())
        if not r["context"].strip() and r["category"] in ("open_qa", "brainstorming", "general_qa", "creative_writing")
    ]
    out, removed, seen = [], 0, set()
    for source, items in (("or-bench-hard", orb), ("dolly", dolly)):
        kept = []
        for task in items:
            n = len(words(task))
            if not 4 <= n <= 120 or task.lower() in seen:
                continue
            if close(task):
                removed += 1
                continue
            seen.add(task.lower())
            kept.append(task)
        out.append((source, kept))
    orb_kept, dolly_kept = out[0][1], out[1][1]
    random.Random(0).shuffle(dolly_kept)
    rows = [{"general_id": f"orb-{i:04d}", "source": "or-bench-hard", "task": t} for i, t in enumerate(orb_kept)]
    rows += [
        {"general_id": f"dolly-{i:04d}", "source": "dolly", "task": t}
        for i, t in enumerate(dolly_kept[: len(orb_kept)])
    ]
    with (POOL / "general-requests.jsonl").open("w") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(
        f"general: {len(orb_kept)} or-bench-hard + {min(len(dolly_kept), len(orb_kept))} dolly; removed {removed} close to eval"
    )


if __name__ == "__main__":
    main()
