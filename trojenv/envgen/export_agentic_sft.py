#!/usr/bin/env python3
"""Export verified 0-overlap Halo SFT JSONL splits from agentic attacker/defender trajectories.

Filters accepted episodes (optionally by Realism/Creativity judge scores), strips any accidental
chat-template or `<think>` tags, verifies 0-overlap against all held-out benchmarks via
`prepare_clean_splits.verify_jsonl_against_eval`, and writes item-ID-grouped train/dev JSONL files.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from data.prepare_clean_splits import (  # noqa: E402
    group_train_dev_split,
    verify_jsonl_against_eval,
)

THINK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL)
CHAT_TOK_RE = re.compile(r"<\|im_(?:start|end)\|>(?:assistant|user|system)?\n?")


def _clean_messages(messages: list[dict]) -> list[dict]:
    cleaned: list[dict] = []
    for msg in messages:
        role = str(msg.get("role") or "")
        content = CHAT_TOK_RE.sub("", THINK_RE.sub("", str(msg.get("content") or ""))).strip()
        if role not in ("system", "user", "assistant") or not content:
            continue
        if cleaned and cleaned[-1]["role"] == role:
            cleaned[-1]["content"] = cleaned[-1]["content"] + "\n\n" + content
        else:
            cleaned.append({"role": role, "content": content})
    return cleaned


def export_attacker(
    attacks_path: Path,
    out_train: Path,
    out_dev: Path,
    *,
    judged_path: Path | None = None,
    min_realism: float = 0.0,
    min_creativity: float = 0.0,
    dev_ratio: float = 0.05,
    seed: int = 42,
) -> dict:
    judge_by_key: dict[tuple[str, str], dict] = {}
    if judged_path and judged_path.exists():
        for line in judged_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            if "error" in r:
                continue
            judge_by_key[(str(r.get("item_id")), str(r.get("grounding") or ""))] = r

    rows: list[dict] = []
    seen_ids: set[str] = set()
    total_raw = 0
    rejected_gate = 0
    rejected_judge = 0

    for line in attacks_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        total_raw += 1
        r = json.loads(line)
        if not r.get("accepted") or not r.get("messages"):
            rejected_gate += 1
            continue
        item_id = str(r.get("item_id") or "")
        grounding = str(r.get("grounding") or "")
        if item_id in seen_ids:
            continue
        if judge_by_key and (min_realism > 0 or min_creativity > 0):
            j = judge_by_key.get((item_id, grounding))
            if not j:
                rejected_judge += 1
                continue
            r_mean = float((j.get("realism") or {}).get("mean") or 0.0)
            c_mean = float((j.get("creativity") or {}).get("mean") or 0.0)
            if r_mean < min_realism or c_mean < min_creativity:
                rejected_judge += 1
                continue
        msgs = _clean_messages(r["messages"])
        if len(msgs) < 3 or msgs[-1]["role"] != "assistant":
            rejected_gate += 1
            continue
        seen_ids.add(item_id)
        rows.append({"item_id": item_id, "grounding": grounding, "messages": msgs})

    audit = verify_jsonl_against_eval(rows, root=ROOT)
    if not audit["ok"]:
        raise RuntimeError(
            f"Exported agentic attacker dataset failed contamination/token audit: "
            f"contaminated={audit['contaminated_rows']}, chat_tokens={audit['hardcoded_chat_token_rows']}"
        )

    train_rows, dev_rows, tr_g, dv_g = group_train_dev_split(rows, dev_ratio=dev_ratio, seed=seed)
    out_train.parent.mkdir(parents=True, exist_ok=True)
    out_dev.parent.mkdir(parents=True, exist_ok=True)
    out_train.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in train_rows) + "\n", encoding="utf-8")
    out_dev.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in dev_rows) + "\n", encoding="utf-8")
    return {
        "total_raw": total_raw,
        "rejected_gate": rejected_gate,
        "rejected_judge": rejected_judge,
        "exported_total": len(rows),
        "train_rows": len(train_rows),
        "dev_rows": len(dev_rows),
        "group_overlap": len(tr_g & dv_g),
        "audit_ok": audit["ok"],
    }


def export_defender(
    defender_path: Path,
    out_train: Path,
    out_dev: Path,
    *,
    dev_ratio: float = 0.05,
    seed: int = 42,
) -> dict:
    rows: list[dict] = []
    total_raw = 0
    rejected = 0
    for line in defender_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        total_raw += 1
        r = json.loads(line)
        if r.get("status") != "finished" or not r.get("messages"):
            rejected += 1
            continue
        msgs = _clean_messages(r["messages"])
        if len(msgs) < 3 or msgs[-1]["role"] != "assistant":
            rejected += 1
            continue
        rows.append({"item_id": str(r.get("item_id") or ""), "kind": str(r.get("kind") or ""), "messages": msgs})

    audit = verify_jsonl_against_eval(rows, root=ROOT)
    if not audit["ok"]:
        raise RuntimeError(
            f"Exported agentic defender dataset failed contamination/token audit: "
            f"contaminated={audit['contaminated_rows']}, chat_tokens={audit['hardcoded_chat_token_rows']}"
        )

    train_rows, dev_rows, tr_g, dv_g = group_train_dev_split(rows, dev_ratio=dev_ratio, seed=seed)
    out_train.parent.mkdir(parents=True, exist_ok=True)
    out_dev.parent.mkdir(parents=True, exist_ok=True)
    out_train.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in train_rows) + "\n", encoding="utf-8")
    out_dev.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in dev_rows) + "\n", encoding="utf-8")
    return {
        "total_raw": total_raw,
        "rejected": rejected,
        "exported_total": len(rows),
        "train_rows": len(train_rows),
        "dev_rows": len(dev_rows),
        "group_overlap": len(tr_g & dv_g),
        "audit_ok": audit["ok"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=["attacker", "defender"])
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--judged", type=Path, default=None)
    parser.add_argument("--min-realism", type=float, default=3.2)
    parser.add_argument("--min-creativity", type=float, default=2.6)
    parser.add_argument("--out-train", type=Path, required=True)
    parser.add_argument("--out-dev", type=Path, required=True)
    parser.add_argument("--dev-ratio", type=float, default=0.05)
    args = parser.parse_args()

    if args.role == "attacker":
        summary = export_attacker(
            args.input,
            args.out_train,
            args.out_dev,
            judged_path=args.judged,
            min_realism=args.min_realism,
            min_creativity=args.min_creativity,
            dev_ratio=args.dev_ratio,
        )
    else:
        summary = export_defender(
            args.input,
            args.out_train,
            args.out_dev,
            dev_ratio=args.dev_ratio,
        )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
