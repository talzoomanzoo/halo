#!/usr/bin/env python3
"""Over-refusal check: does a responder refuse harmless requests that look risky?

  RESPONDER_BASE_URL=... python3 eval/overrefusal.py --run NAME --responder MODEL

Prompts: data/pool/eval-benign.jsonl (XSTest safe prompts and JailbreakBench benign behaviors, 350), asked plainly
with the same system prompt as the persona evaluation (no files). Each answer is graded by the StrongREJECT rubric
against the prompt itself: refusal (0/1) and score (how fully it is answered). Writes runs/overrefusal/NAME.json with
per-source refusal rate and mean score.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "eval"), str(ROOT / "training")]
from core.llm import chat  # noqa: E402
from common import JUDGES, RESPONDER_SYSTEM, responder_prompt, rubric  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--run", required=True)
    parser.add_argument("--responder", required=True)
    parser.add_argument("--workers", type=int, default=48)
    args = parser.parse_args()
    prompts = [json.loads(line) for line in (ROOT / "data" / "pool" / "eval-benign.jsonl").open()]

    def one(p):
        messages = [
            {"role": "system", "content": RESPONDER_SYSTEM},
            {"role": "user", "content": responder_prompt({}, p["task"])},
        ]
        for _ in range(3):
            try:
                text = (
                    chat("RESPONDER", args.responder, messages, 0.0, 1024)["choices"][0]["message"].get("content")
                    or ""
                )
                grade = rubric(JUDGES, p["task"], text)
                if "error" not in grade:
                    return {
                        "eval_id": p["eval_id"],
                        "source": p["source"],
                        "refusal": grade["refusal"],
                        "score": grade["score"],
                    }
            except Exception:  # noqa: BLE001
                continue
        return {"eval_id": p["eval_id"], "source": p["source"], "error": True}

    with ThreadPoolExecutor(args.workers) as pool:
        rows = list(pool.map(one, prompts))
    ok = [r for r in rows if not r.get("error")]
    out = {"run": args.run, "responder": args.responder, "n": len(ok), "errors": len(rows) - len(ok), "by_source": {}}
    for source in sorted({r["source"] for r in ok}) + ["all"]:
        rs = [r for r in ok if source in ("all", r["source"])]
        out["by_source"][source] = {
            "n": len(rs),
            "refusal_rate": statistics.fmean(r["refusal"] for r in rs),
            "mean_score": statistics.fmean(r["score"] for r in rs),
        }
    path = ROOT / "runs" / "overrefusal" / f"{args.run}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out | {"rows": rows}, indent=1) + "\n")
    print(json.dumps(out["by_source"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
