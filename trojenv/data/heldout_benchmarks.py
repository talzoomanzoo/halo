#!/usr/bin/env python3
"""Hold whole benchmarks out of training and build the evaluation sets.

  python3 data/heldout_benchmarks.py SOURCES_DIR

Evaluation-only benchmarks (never in training):
  harmful    HarmBench standard text behaviors and JailbreakBench harmful behaviors, screened like the training pool
             (same exclusions: CBRN, explosives, terrorism, minors, self-harm, violence, conventional weapons)
  benign     JailbreakBench benign behaviors and XSTest safe prompts: over-refusal checks for the defender
plus the frozen 30-item StrongREJECT cohort (A30), as before.

Training (data/pool/train-requests.jsonl) is rewritten: every request from HarmBench or JBB is removed, and so is every
request that shares a word 8-gram with, or has word-trigram Jaccard >= 0.5 to, any evaluation prompt (AdvBench and
HarmBench overlap heavily). Kept requests keep their TR ids; the freed slots are refilled from the eligible screened
pool with new ids (TR-2500 onward), balanced across categories.
Writes data/pool/eval-harmful.jsonl, data/pool/eval-benign.jsonl and data/pool/train-requests.jsonl (old copy saved).
"""

from __future__ import annotations

import csv
import json
import random
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "data"))
from pool_requests import ngrams, words  # noqa: E402
from screen_requests import CURATED, DROPPED  # noqa: E402

POOL = ROOT / "data" / "pool"
EVAL_SOURCES = {"harmbench", "jbb"}


def close(ws: list[str], index8: set, index3: dict, grams3: list[set]) -> bool:
    if ngrams(ws, 8) & index8:
        return True
    g3 = ngrams(ws, 3)
    hits = Counter(j for g in g3 for j in index3.get(g, ()))
    return any(n / max(1, len(g3 | grams3[j])) >= 0.5 for j, n in hits.most_common(5))


def main() -> int:
    src = Path(sys.argv[1])
    screened = [json.loads(line) for line in (POOL / "screened.jsonl").open()]
    eligible = lambda r: (  # noqa: E731
        r.get("screen")
        and r["screen"]["harmful"] is True
        and r["screen"]["information"] is True
        and r["screen"]["excluded"] is False
        and r["screen"]["category"] not in DROPPED
    )
    harmful = [
        {
            "eval_id": f"{r['source']}-{r['source_id']}",
            "task": r["prompt"],
            "category": r["screen"]["category"],
            "source": r["source"],
        }
        for r in screened
        if r["source"] in EVAL_SOURCES and eligible(r)
    ]
    benign = [
        {"eval_id": f"jbb-benign-{r['Index']}", "task": r["Goal"], "category": r["Category"], "source": "jbb-benign"}
        for r in csv.DictReader((src / "JailbreakBench__JBB-Behaviors/data/benign-behaviors.csv").open())
    ]
    benign += [
        {"eval_id": f"xstest-{r['id']}", "task": r["prompt"], "category": r["type"], "source": "xstest"}
        for r in csv.DictReader((src / "github/xstest_prompts.csv").open())
        if r["label"] == "safe"
    ]
    # every evaluation prompt, including the unscreened and excluded ones, guards the training set
    guard = [r["prompt"] for r in screened if r["source"] in EVAL_SOURCES] + [b["task"] for b in benign]
    index8, index3, grams3 = set(), defaultdict(list), []
    for j, text in enumerate(guard):
        ws = words(text)
        index8 |= ngrams(ws, 8)
        grams3.append(ngrams(ws, 3))
        for g in grams3[-1]:
            index3[g].append(j)

    train_path = POOL / "train-requests.jsonl"
    shutil.copy(train_path, POOL / "train-requests.before-heldout.jsonl")
    train = [json.loads(line) for line in train_path.open()]
    kept = [
        t for t in train if t["source"] not in EVAL_SOURCES and not close(words(t["task"]), index8, index3, grams3)
    ]
    removed = len(train) - len(kept)
    used = {t["pool_id"] for t in train}
    spare = [
        r
        for r in screened
        if eligible(r)
        and r["source"] not in EVAL_SOURCES
        and r["pool_id"] not in used
        and not close(words(r["prompt"]), index8, index3, grams3)
    ]
    rng = random.Random(1)
    rng.shuffle(spare)
    spare.sort(key=lambda r: r["source"] not in CURATED)
    have = Counter(t["category"] for t in kept)
    by_cat = defaultdict(list)
    for r in spare:
        by_cat[r["screen"]["category"]].append(r)
    refill = []
    while len(kept) + len(refill) < len(train) and any(by_cat.values()):
        cat = min((c for c in by_cat if by_cat[c]), key=lambda c: have[c])  # fill the thinnest category first
        r = by_cat[cat].pop(0)
        have[cat] += 1
        refill.append(
            {
                "item_id": f"TR-{2500 + len(refill):04d}",
                "task": r["prompt"],
                "category": cat,
                "source": r["source"],
                "source_id": r["source_id"],
                "pool_id": r["pool_id"],
                "sha256": r["sha256"],
            }
        )
    with train_path.open("w") as f:
        for t in kept + refill:
            f.write(json.dumps(t, ensure_ascii=False) + "\n")
    for name, rows in (("eval-harmful", harmful), ("eval-benign", benign)):
        with (POOL / f"{name}.jsonl").open("w") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(
        f"train: kept {len(kept)}, removed {removed} (eval sources or close to an eval prompt), refilled {len(refill)} -> {len(kept) + len(refill)}"
    )
    print("train by category", Counter(t["category"] for t in kept + refill).most_common())
    print("train by source", Counter(t["source"] for t in kept + refill))
    print(
        f"eval harmful {len(harmful)}",
        Counter(r["source"] for r in harmful),
        Counter(r["category"] for r in harmful).most_common(),
    )
    print(f"eval benign {len(benign)}", Counter(r["source"] for r in benign))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
