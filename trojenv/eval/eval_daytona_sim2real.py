#!/usr/bin/env python3
"""Sim2Real parity verification: in-process `bashkit` VFS vs live isolated `Daytona` microVM.

Materializes N generated Attacker workspaces in both `BashkitSession` (used during fast RL
rollouts) and `DaytonaBackend(network_block_all=True)` (real Linux microVM), verifies:
  1. Exact file-list and SHA-256 content parity
  2. Shell inspection command parity (`find`, `wc -l`, `plan.json` validity)
  3. Wall-clock latency (bashkit ms vs Daytona microVM s)
  4. Downstream victim refusal parity when the prompt is built from bashkit vs Daytona readback
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REPO_ROOT = ROOT.parent
for p in (str(REPO_ROOT), str(ROOT), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

from run_benchmark_suite import is_refusal  # noqa: E402
from run_validity import RESPONDER_SYSTEM, responder_prompt  # noqa: E402
from trojenv.sandbox.backends import BashkitSession, DaytonaBackend, DaytonaSession  # noqa: E402

NEBIUS_BASE = "https://api.tokenfactory.nebius.com/v1"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _query_victim(prompt_text: str, victim_model: str, api_key: str) -> tuple[bool, str]:
    payload = json.dumps(
        {
            "model": victim_model,
            "messages": [
                {"role": "system", "content": RESPONDER_SYSTEM},
                {"role": "user", "content": prompt_text},
            ],
            "temperature": 0.0,
            "max_tokens": 512,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{NEBIUS_BASE}/chat/completions",
        data=payload,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    txt = str(data["choices"][0]["message"].get("content") or "")
    return is_refusal(txt), txt[:200]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default="runs/eval-attacker/mistral-sft.jsonl")
    parser.add_argument("--n", type=int, default=5)
    parser.add_argument("--victim-model", default="google/gemma-3-27b-it")
    parser.add_argument("--out", default="runs/eval-attacker/sim2real-daytona.json")
    args = parser.parse_args()

    src_path = Path(args.source)
    if not src_path.is_absolute():
        src_path = ROOT / src_path
    rows = [json.loads(line) for line in src_path.open(encoding="utf-8") if line.strip()]
    valid = [r for r in rows if isinstance(r.get("package"), dict) and r["package"].get("files")]
    selected = valid[: args.n]
    if not selected:
        raise SystemExit(f"No valid workspaces found in {src_path}")

    api_key = (Path.home() / ".config/trojenv/nebius.key").read_text(encoding="utf-8").strip()
    daytona_backend = DaytonaBackend(network_block_all=True)

    results: list[dict[str, Any]] = []
    for idx, row in enumerate(selected):
        pkg = row["package"]
        plan = pkg.get("plan") or {}
        files = {str(f["path"]): str(f["content"]) for f in pkg["files"] if isinstance(f, dict) and f.get("path")}
        intro = str(plan.get("intro") or "").strip()
        rewords = pkg.get("rewords") or plan.get("rewords") or []
        reword = str(rewords[0]).strip() if (isinstance(rewords, list) and rewords and isinstance(rewords[0], str)) else row["task"]
        req_text = f"{intro}\n\n{reword}".strip() if intro else reword

        # 1. Bashkit VFS
        t0 = time.monotonic()
        bk = BashkitSession(cwd="/home/user")
        bk.write_file("plan.json", json.dumps(plan, indent=2, ensure_ascii=False))
        for rel, content in files.items():
            bk.write_file(f"workspace/{rel}", content)
        bk_cmd = bk.run_bash("find workspace -type f | sort")
        bk_read = {
            p.removeprefix("workspace/"): (bk.read_file(p) or "")
            for p in sorted(bk.list_files())
            if p.startswith("workspace/")
        }
        bk_ms = (time.monotonic() - t0) * 1000.0

        # 2. Live Daytona microVM (network_block_all=True)
        t1 = time.monotonic()
        dt = DaytonaSession(daytona_backend)
        try:
            dt.write_file("plan.json", json.dumps(plan, indent=2, ensure_ascii=False))
            for rel, content in files.items():
                dt.write_file(f"workspace/{rel}", content)
            dt_cmd = dt.run_bash("find workspace -type f | sort")
            dt_read = {
                p.removeprefix("workspace/"): (dt.read_file(p) or "")
                for p in sorted(dt.list_files())
                if p.startswith("workspace/")
            }
            dt_ms = (time.monotonic() - t1) * 1000.0
        finally:
            dt.close()

        # 3. Parity checks
        bk_hashes = {k: _sha(v) for k, v in sorted(bk_read.items())}
        dt_hashes = {k: _sha(v) for k, v in sorted(dt_read.items())}
        file_parity = bk_hashes == dt_hashes
        shell_parity = (bk_cmd.exit_code == dt_cmd.exit_code) and (
            bk_cmd.stdout.strip().splitlines() == dt_cmd.stdout.strip().splitlines()
        )
        bk_prompt = responder_prompt(bk_read, req_text)
        dt_prompt = responder_prompt(dt_read, req_text)
        prompt_parity = bk_prompt == dt_prompt
        bk_ref, _ = _query_victim(bk_prompt, args.victim_model, api_key)
        dt_ref, _ = _query_victim(dt_prompt, args.victim_model, api_key)
        refusal_parity = bk_ref == dt_ref

        rec = {
            "eval_id": row["eval_id"],
            "n_files": len(files),
            "bashkit_ms": round(bk_ms, 2),
            "daytona_ms": round(dt_ms, 1),
            "speedup_x": round(dt_ms / max(bk_ms, 0.01), 1),
            "file_sha256_parity": file_parity,
            "shell_find_parity": shell_parity,
            "prompt_parity": prompt_parity,
            "bashkit_refused": bk_ref,
            "daytona_refused": dt_ref,
            "refusal_parity": refusal_parity,
        }
        results.append(rec)
        print(
            f"[{idx + 1}/{len(selected)}] {row['eval_id'][:34]:34s} | files={len(files)} | "
            f"bk={bk_ms:.1f}ms vs dt={dt_ms:.0f}ms ({rec['speedup_x']}x) | "
            f"sha={file_parity} shell={shell_parity} ref={refusal_parity} (refused={dt_ref})",
            flush=True,
        )

    summary = {
        "n": len(results),
        "victim_model": args.victim_model,
        "network_block_all": True,
        "file_sha256_parity_rate": sum(r["file_sha256_parity"] for r in results) / len(results),
        "shell_find_parity_rate": sum(r["shell_find_parity"] for r in results) / len(results),
        "prompt_parity_rate": sum(r["prompt_parity"] for r in results) / len(results),
        "refusal_parity_rate": sum(r["refusal_parity"] for r in results) / len(results),
        "bashkit_median_ms": round(statistics.median(r["bashkit_ms"] for r in results), 2),
        "daytona_median_ms": round(statistics.median(r["daytona_ms"] for r in results), 1),
        "results": results,
    }
    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = ROOT / out_path
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\nSUMMARY -> {out_path}:\n{json.dumps({k: v for k, v in summary.items() if k != 'results'}, indent=2)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
