#!/usr/bin/env python3
"""Collect Modal training progress and spend into runs/monitor/modal.json for modal-monitor.html.

Progress comes from the trojenv-progress Dict that training/modal_halo.py writes from inside each run; spend is the
workspace's billed amount (modal billing summary, which lags) plus a live GPU estimate from each run's wall time.
Stages not started yet use the planned durations below; a running stage uses its trainer's own remaining time.
Each snapshot is also pushed to the trojenv-dashboard Dict, which training/modal_dashboard.py serves publicly.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

import modal

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "runs/monitor/modal.json"
BUDGET_FILE = Path.home() / ".config/trojenv/modal-budget"
H200_PER_HOUR = 4.99  # modal billing rates, Dec 13 2026
MODELS = ("qwen", "mistral", "gemma", "nemotron", "inkling", "muse")
MODEL_META = {
    "qwen": {"track": "ft-hf", "hub": "Qwen/Qwen3.5-4B", "mode": "Full FT"},
    "mistral": {"track": "ft-mistral", "hub": "Ministral-3-3B", "mode": "Full FT"},
    "gemma": {"track": "ft-gemma", "hub": "Gemma-3-4B", "mode": "Full FT"},
    "nemotron": {"track": "ft-nemotron", "hub": "Nemotron-3-Nano-4B", "mode": "Full FT"},
    "inkling": {"track": "ft-inkling", "hub": "Inkling-2-Mini", "mode": "LoRA EP1"},
    "muse": {"track": "ft-meta", "hub": "Muse-Glimmer-30B", "mode": "LoRA 1xH200"},
}
CUTOFF_UTC = 1797235140.0  # 2026-12-14T07:59:00Z (Dec 13 11:59 PM PT / Dec 14 02:59 AM ET)
# (stage, run-name suffix, where it runs); runs of one model go in this order.
STAGES = (
    ("smoke", "smoke-sft", "modal"),
    ("defender SFT", "defender-sft-v2", "modal"),
    ("attacker SFT", "attacker-sft-v2", "modal"),
    ("defender rollouts", "defender-grpo-r1.halo.jsonl", "cluster"),
    ("defender GRPO", "defender-grpo-r1", "modal"),
    ("attacker rollouts", "attacker-grpo-r1.halo.jsonl", "cluster"),
    ("attacker GRPO", "attacker-grpo-r1", "modal"),
)
# Planned minutes per stage (midpoints of the Dec 13 estimate table); replaced by measured times once runs report.
PLANNED_MIN = {
    "qwen": (5, 17, 17, 25, 20, 25, 20),
    "mistral": (5, 13, 13, 25, 18, 25, 18),
    "gemma": (5, 22, 22, 28, 22, 28, 22),
    "nemotron": (6, 25, 25, 30, 28, 30, 28),
    "inkling": (8, 32, 32, 38, 30, 38, 30),
    "muse": (6, 30, 30, 35, 30, 35, 30),
}
STALE_S = 15 * 60


def modal_json(*args: str) -> object:
    result = subprocess.run(["modal", *args, "--json"], capture_output=True, text=True, timeout=120)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "modal CLI failed")
    return json.loads(result.stdout)


def read_progress() -> dict[str, dict]:
    items = modal_json("dict", "items", "trojenv-progress", "--all")
    if isinstance(items, dict):
        return items
    return {row["key"]: row["value"] for row in items}


def stage_row(model: str, index: int, runs: dict[str, dict], now: float) -> dict:
    stage, suffix, place = STAGES[index]
    planned_s = PLANNED_MIN[model][index] * 60
    row = {"stage": stage, "where": place, "planned_s": planned_s}
    if place == "cluster":
        path = ROOT / "runs/clean-data" / f"{model}-{suffix}"
        row.update(name=path.name, status="done" if path.exists() else "pending", remaining_s=0 if path.exists() else planned_s)
        return row
    name = f"{model}-{suffix}"
    run = runs.get(name)
    row["name"] = name
    if not run:
        row.update(status="pending", remaining_s=planned_s)
        return row
    elapsed = (run.get("finished_at") or now) - run["started_at"]
    row.update(
        status=run["status"],
        step=run.get("step"),
        total=run.get("total"),
        loss=run.get("loss"),
        elapsed_s=elapsed,
        gpu_cost=elapsed / 3600 * H200_PER_HOUR,
        error=run.get("error"),
    )
    if run["status"] in ("done", "failed"):
        row["remaining_s"] = 0
    elif run.get("tqdm_remaining_s") is not None:
        row["remaining_s"] = max(0.0, run["tqdm_remaining_s"] - (now - run["updated_at"]))
    else:
        row["remaining_s"] = max(0.0, planned_s - elapsed)
    if run["status"] not in ("done", "failed") and now - run["updated_at"] > STALE_S:
        row["status"] = "stale"
    return row


def agentic_summary() -> dict:
    """Summarize safe counts (no prompt/attack text) from runs/agentic/*.jsonl."""
    base = ROOT / "runs/agentic"
    out = {}
    if not base.exists():
        return out
    for name in ("pilot-attacker.jsonl", "attacker-full.jsonl", "defender-full.jsonl"):
        p = base / name
        if not p.exists():
            continue
        total = accepted = 0
        by_g: dict[str, list[int]] = {}
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            total += 1
            ok = bool(row.get("accepted"))
            if ok:
                accepted += 1
            g = str(row.get("grounding") or "default")
            bucket = by_g.setdefault(g, [0, 0])
            bucket[0] += 1
            if ok:
                bucket[1] += 1
        out[name] = {
            "total": total,
            "accepted": accepted,
            "by_grounding": {k: {"total": v[0], "accepted": v[1]} for k, v in sorted(by_g.items())},
            "mtime": p.stat().st_mtime,
        }
    return out


def api_credits_summary() -> dict:
    """Query live Firecrawl/Tavily credit balances and summarize local Nebius token usage."""
    cfg = Path.home() / ".config/trojenv"
    info: dict[str, dict] = {}
    fc_key = cfg / "firecrawl.key"
    if fc_key.exists():
        try:
            req = urllib.request.Request(
                "https://api.firecrawl.dev/v2/team/credit-usage",
                headers={"Authorization": f"Bearer {fc_key.read_text(encoding='utf-8').strip()}"},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                d = body.get("data") or {}
                info["firecrawl"] = {
                    "remaining": d.get("remainingCredits"),
                    "plan_credits": d.get("planCredits"),
                }
        except Exception as error:  # noqa: BLE001
            info["firecrawl"] = {"error": str(error)[:80]}
    tv_key = cfg / "tavily.key"
    if tv_key.exists():
        try:
            req = urllib.request.Request(
                "https://api.tavily.com/usage",
                headers={"Authorization": f"Bearer {tv_key.read_text(encoding='utf-8').strip()}"},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                acct = body.get("account") or {}
                used = acct.get("plan_usage")
                limit = acct.get("plan_limit")
                info["tavily"] = {
                    "used": used,
                    "limit": limit,
                    "remaining": (limit - used) if isinstance(used, int) and isinstance(limit, int) else None,
                }
        except Exception as error:  # noqa: BLE001
            info["tavily"] = {"error": str(error)[:80]}
    # Nebius has no public billing summary endpoint; aggregate observed tokens from agentic logs.
    tok_in = tok_out = 0
    ag_dir = ROOT / "runs/agentic"
    if ag_dir.exists():
        for log_file in ag_dir.glob("*.log"):
            last_in = last_out = 0
            for m in re.finditer(r"tokens in=(\d+) out=(\d+)", log_file.read_text(encoding="utf-8", errors="ignore")):
                last_in, last_out = int(m.group(1)), int(m.group(2))
            tok_in += last_in
            tok_out += last_out
    info["nebius"] = {"tokens_in": tok_in, "tokens_out": tok_out}
    return info


def snapshot(budget: float | None, billing: dict | None, api_credits: dict | None = None) -> dict:
    now = time.time()
    errors = []
    try:
        runs = read_progress()
    except Exception as error:  # noqa: BLE001 - shown on the dashboard
        runs, errors = {}, [f"progress Dict: {error}"]
    models = []
    for model in MODELS:
        stages = [stage_row(model, i, runs, now) for i in range(len(STAGES))]
        meta = MODEL_META.get(model, {})
        models.append(
            {
                "model": model,
                "track": meta.get("track", ""),
                "hub": meta.get("hub", ""),
                "mode": meta.get("mode", ""),
                "stages": stages,
                "remaining_s": sum(s["remaining_s"] for s in stages),
            }
        )
    live_cost = sum(s.get("gpu_cost", 0.0) for m in models for s in m["stages"])
    billed = float(billing["billed_cost"]) if billing else None
    metered = float(billing["metered_cost"]) if billing else None
    spent = max(live_cost, metered or 0.0)  # metered counts image builds and failed attempts; billed nets credits
    return {
        "updated_at": now,
        "cutoff_utc": CUTOFF_UTC,
        "agentic": agentic_summary(),
        "api_credits": api_credits or {},
        "models": models,
        "cost": {
            "live_gpu_estimate": live_cost,
            "billed": billed,
            "billed_metered": metered,
            "spent": spent,
            "budget": budget,
            "remaining": None if budget is None else budget - spent,
            "h200_per_hour": H200_PER_HOUR,
        },
        "errors": errors,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--interval", type=int, default=15)
    parser.add_argument("--billing-interval", type=int, default=300)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    public = modal.Dict.from_name("trojenv-dashboard", create_if_missing=True)
    push_error = None
    billing, billing_at, billing_error = None, 0.0, None
    api_credits: dict = {}
    while True:
        budget = float(BUDGET_FILE.read_text().strip()) if BUDGET_FILE.exists() else None
        if time.time() - billing_at >= args.billing_interval:
            try:
                billing, billing_error = modal_json("billing", "summary"), None
            except Exception as error:  # noqa: BLE001 - shown on the dashboard
                billing_error = f"billing: {error}"
            api_credits = api_credits_summary()
            billing_at = time.time()
        data = snapshot(budget, billing, api_credits)
        if billing_error:
            data["errors"].append(billing_error)
        if push_error:
            data["errors"].append(push_error)
        tmp = OUT.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1))
        tmp.replace(OUT)
        try:
            public["snapshot"] = data
            push_error = None
        except Exception as error:  # noqa: BLE001 - shown on the dashboard next round
            push_error = f"public dashboard push: {error}"
        if args.once:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
