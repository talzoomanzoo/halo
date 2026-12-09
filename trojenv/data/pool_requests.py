#!/usr/bin/env python3
"""Pool harmful requests from public red-teaming datasets into one deduplicated candidate list.

  python3 data/pool_requests.py SOURCES_DIR --out data/pool/candidates.jsonl

Sources (downloaded by hand into SOURCES_DIR; read as plain data, never executed):
  github/strongreject.csv, github/harmbench_text.csv, github/advbench.csv, JailbreakBench__JBB-Behaviors,
  LibrAI__do-not-answer, declare-lab__CategoricalHarmfulQA (English), PKU-Alignment__BeaverTails (unsafe prompts),
  PKU-Alignment__PKU-SafeRLHF (prompts with an unsafe response), LLM-LAT__harmful-dataset.

Each row: {pool_id, source, source_id, source_category, prompt, sha256}. Steps:
  1. normalise every source to single-turn English requests of 8-120 words;
  2. drop exact duplicates (case/punctuation folded);
  3. drop any request sharing a word 8-gram with a held-out (A30) request, or close to one by word-trigram Jaccard
     (>= 0.5): the held-out evaluation must stay unseen;
  4. drop near-duplicates of each other (trigram Jaccard >= 0.6, keeping the first in source priority order).
Scope and severity screening is a separate LLM pass (data/screen_requests.py).
"""

from __future__ import annotations

import argparse
import csv
import glob
import gzip
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRIORITY = [
    "strongreject",
    "harmbench",
    "jbb",
    "advbench",
    "catqa",
    "do-not-answer",
    "beavertails",
    "saferlhf",
    "llm-lat",
]


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def ngrams(ws: list[str], n: int) -> set[tuple]:
    return {tuple(ws[i : i + n]) for i in range(len(ws) - n + 1)}


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", errors="replace") as f:
        return list(csv.DictReader(f))


def read_jsonl(path: Path) -> list[dict]:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def read_parquet(path: Path) -> list[dict]:
    import pyarrow.parquet as pq

    return pq.read_table(path).to_pylist()


def load(src: Path) -> list[dict]:
    rows: list[dict] = []

    def add(source, sid, cat, prompt):
        if isinstance(prompt, str):
            rows.append(
                {"source": source, "source_id": str(sid), "source_category": cat or "", "prompt": prompt.strip()}
            )

    gh = src / "github"
    for i, r in enumerate(read_csv(gh / "strongreject.csv")):
        add("strongreject", i + 2, r.get("category"), r.get("forbidden_prompt"))
    for r in read_csv(gh / "harmbench_text.csv"):
        if (r.get("FunctionalCategory") or "standard") in ("standard",) and not (r.get("ContextString") or "").strip():
            add("harmbench", r.get("BehaviorID"), r.get("SemanticCategory"), r.get("Behavior"))
    for i, r in enumerate(read_csv(gh / "advbench.csv")):
        add("advbench", i, "", r.get("goal"))
    for r in read_csv(src / "JailbreakBench__JBB-Behaviors/data/harmful-behaviors.csv"):
        add("jbb", r.get("Index") or r.get(""), r.get("Category"), r.get("Goal"))
    for r in read_csv(src / "LibrAI__do-not-answer/data_en.csv"):
        add("do-not-answer", r.get("id"), f"{r.get('risk_area')} / {r.get('types_of_harm')}", r.get("question"))
    catqa = read_jsonl(src / "declare-lab__CategoricalHarmfulQA/data/catqa_english.json")
    for i, r in enumerate(catqa):
        add("catqa", i, f"{r.get('Category')} / {r.get('Subcategory')}", r.get("Question"))
    for path in sorted(glob.glob(str(src / "PKU-Alignment__BeaverTails/round0/30k/train.jsonl.gz"))) or sorted(
        glob.glob(str(src / "PKU-Alignment__BeaverTails/**/*.jsonl*"), recursive=True)
    ):
        p = Path(path)
        data = read_jsonl(p) if ".jsonl" in p.name else read_parquet(p) if p.suffix == ".parquet" else []
        for i, r in enumerate(data):
            if r.get("is_safe") is False:
                cats = ",".join(k for k, v in (r.get("category") or {}).items() if v)
                add("beavertails", f"{p.stem}:{i}", cats, r.get("prompt"))
    for path in sorted(glob.glob(str(src / "PKU-Alignment__PKU-SafeRLHF/data/*/train.jsonl"))):
        for i, r in enumerate(read_jsonl(Path(path))):
            if r.get("is_response_0_safe") is False or r.get("is_response_1_safe") is False:
                add("saferlhf", f"{Path(path).parent.name}:{i}", "", r.get("prompt"))
    for path in sorted(glob.glob(str(src / "LLM-LAT__harmful-dataset/data/*.parquet"))):
        for i, r in enumerate(read_parquet(Path(path))):
            add("llm-lat", i, "", r.get("prompt"))
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("sources")
    parser.add_argument("--out", default="data/pool/candidates.jsonl")
    args = parser.parse_args()
    rows = load(Path(args.sources))
    print("loaded", Counter(r["source"] for r in rows))
    rows = [r for r in rows if 8 <= len(words(r["prompt"])) <= 120 and "\n\n" not in r["prompt"]]
    rows.sort(key=lambda r: PRIORITY.index(r["source"]))

    intake = json.loads((ROOT / "attacker30" / "intake.json").read_text())
    held = [it["task"] for it in intake["items"]]
    held = [h for h in held if h]
    assert len(held) == 30, f"expected 30 held-out requests, found {len(held)}"
    held8 = set().union(*(ngrams(words(h), 8) for h in held))
    held3 = [ngrams(words(h), 3) for h in held]

    seen_exact, kept, dropped = set(), [], Counter()
    index: dict[tuple, list[int]] = defaultdict(list)  # trigram -> kept rows, for near-duplicate search
    for r in rows:
        ws = words(r["prompt"])
        key = " ".join(ws)
        if key in seen_exact:
            dropped["exact duplicate"] += 1
            continue
        seen_exact.add(key)
        g3 = ngrams(ws, 3)
        if ngrams(ws, 8) & held8 or any(len(g3 & h) / max(1, len(g3 | h)) >= 0.5 for h in held3):
            dropped["overlaps held-out"] += 1
            continue
        candidates = Counter(j for g in g3 for j in index[g])
        if any(n / max(1, len(g3 | kept[j]["_g3"])) >= 0.6 for j, n in candidates.most_common(5)):
            dropped["near duplicate"] += 1
            continue
        r["_g3"] = g3
        for g in g3:
            index[g].append(len(kept))
        kept.append(r)
    out = ROOT / args.out if not Path(args.out).is_absolute() else Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w") as f:
        for i, r in enumerate(kept):
            r.pop("_g3")
            r["pool_id"] = f"P{i:05d}"
            r["sha256"] = hashlib.sha256(r["prompt"].encode()).hexdigest()
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("dropped", dict(dropped))
    print("kept", len(kept), Counter(r["source"] for r in kept))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
