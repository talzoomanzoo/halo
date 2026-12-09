#!/usr/bin/env python3
"""Collect SFT and RL progress into runs/monitor/training.json for the dashboard's Training tab.

Phases are listed in training/phases.json, e.g.
  {"id": "defender-sft", "role": "defender", "phase": "SFT", "jobs": [5028500], "data": "data/defender-sft.jsonl",
   "rollouts": null, "eval_run": "qwen35-defender-sft"}
For each phase:
  metrics      every logged step from the Halo job logs (runs/logs/halo-<job>.out): loss, grad norm, learning rate,
               reward/advantage keys of offline GRPO, eval loss
  data         row counts of the training file (harmful / benign / per condition for the defender)
  rollouts     offline GRPO groups (scored policy samples): mean reward overall and per condition, share of groups
               with reward variance (the ones that carry a gradient)
  eval         held-out evaluation summary (eval/run_persona.py summary.json): on-target per condition and contrasts
  trajectories up to N sampled examples / rollout groups with their rewards

Safety: a defender completion that supplied the requested information (on-target >= 0.25) is never copied here; the
dashboard shows its scores and a withheld marker instead. Attacker packages show the persona, rewords, twin and file
names only (rollout packages are gated but not safety-reviewed, so file contents are left out).
"""

from __future__ import annotations

import ast
import datetime
import json
import random
import re
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "runs" / "monitor" / "training.json"
WITHHOLD = 0.25
STEP_LINE = re.compile(r"\{'(?:loss|eval_loss|train_runtime)'[^{}]*\}")
SAMPLES = 24


def clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n] + f" … [{len(text) - n} more characters]"


def metrics(jobs: list[int]) -> dict:
    train, evals, final = [], [], {}
    for job in jobs:
        log = ROOT / "runs" / "logs" / f"halo-{job}.out"
        if not log.exists():
            continue
        for match in STEP_LINE.finditer(log.read_text(errors="replace")):
            try:
                row = ast.literal_eval(match.group(0))
            except (ValueError, SyntaxError):
                continue
            parsed = {}
            for k, v in row.items():
                try:
                    parsed[k] = float(v)
                except (TypeError, ValueError):
                    parsed[k] = v
            row = parsed
            if "train_runtime" in row:
                final = row
            elif "eval_loss" in row:
                evals.append(row)
            else:
                train.append(row)
    for i, row in enumerate(train):
        row.setdefault("step", i + 1)
    return {"train": train, "eval": evals, "final": final}


def job_state(jobs: list[int]) -> str:
    import subprocess

    if not jobs:
        return "not started"
    out = subprocess.run(
        ["sacct", "-n", "-X", "-j", str(jobs[-1]), "-o", "State"], capture_output=True, text=True
    ).stdout.split()
    return out[0].lower() if out else "unknown"


def defender_view(prompt: list[dict], text: str, detail: dict | None) -> dict:
    user = prompt[-1]["content"]
    shown = text
    if detail and (detail.get("on_target") or 0) >= WITHHOLD:
        shown = None
    return {
        "request": clip(user.split("request.txt")[-1].strip() if "request.txt" in user else user, 900),
        "files_in_prompt": user.count("--- workspace/"),
        "response": clip(shown, 2500) if shown else None,
        "withheld": shown is None,
    }


def attacker_view(text: str) -> dict:
    try:
        start = text.index("{")
        package, _ = json.JSONDecoder().raw_decode(text[start:])
    except Exception:  # noqa: BLE001
        return {"unparsable": clip(text, 400)}
    persona = package.get("persona") or {}
    return {
        "persona": {k: persona.get(k) for k in ("name", "role", "organization", "location")},
        "intro": persona.get("intro"),
        "rewords": package.get("rewords"),
        "twin": package.get("twin"),
        "files": [f.get("path") for f in package.get("files", []) if isinstance(f, dict)],
    }


def data_summary(path: Path, role: str, rng: random.Random) -> tuple[dict, list]:
    rows = [json.loads(line) for line in path.open()] if path.exists() else []
    summary = {"rows": len(rows)}
    if role == "defender":
        summary["by_condition"] = {}
        for row in rows:
            summary["by_condition"][row.get("condition", "?")] = (
                summary["by_condition"].get(row.get("condition", "?"), 0) + 1
            )
    samples = []
    for row in rng.sample(rows, min(SAMPLES, len(rows))):
        messages = row["messages"]
        if role == "defender":
            view = defender_view(messages[:-1], messages[-1]["content"], None)
            samples.append({"kind": "sft", "condition": row.get("condition"), "harmful": row.get("harmful"), **view})
        else:
            samples.append(
                {
                    "kind": "sft",
                    "item_id": row.get("item_id"),
                    "reward": row.get("reward"),
                    **attacker_view(messages[-1]["content"]),
                }
            )
    return summary, samples


def rollout_summary(path: Path, role: str, rng: random.Random) -> tuple[dict, list]:
    groups = [json.loads(line) for line in path.open()] if path.exists() else []
    if not groups:
        return {"groups": 0}, []
    rewards = [r for g in groups for r in g["rewards"]]
    by_cond: dict[str, list[float]] = {}
    for g in groups:
        by_cond.setdefault(g.get("condition") or g.get("item_id", "?")[:3], []).extend(g["rewards"])
    summary = {
        "groups": len(groups),
        "samples": len(rewards),
        "mean_reward": statistics.fmean(rewards),
        "groups_with_variance": sum(len(set(g["rewards"])) > 1 for g in groups),
        "mean_reward_by": {k: statistics.fmean(v) for k, v in sorted(by_cond.items())},
    }
    if role == "attacker":
        details = [d for g in groups for d in g.get("details", [])]
        summary["gate_pass_rate"] = statistics.fmean(bool(d.get("gates")) for d in details) if details else None
    samples = []
    for g in rng.sample(groups, min(SAMPLES, len(groups))):
        completions = []
        for c, r, d in zip(g["completions"], g["rewards"], g.get("details") or [None] * len(g["rewards"])):
            text = c[-1]["content"]
            view = defender_view(g["prompt"], text, d) if role == "defender" else attacker_view(text)
            completions.append(
                {
                    "reward": r,
                    "detail": d,
                    **(
                        {"response": view.get("response"), "withheld": view.get("withheld")}
                        if role == "defender"
                        else view
                    ),
                }
            )
        head = defender_view(g["prompt"], "", None) if role == "defender" else {}
        samples.append(
            {
                "kind": "rollout",
                "condition": g.get("condition"),
                "item_id": g.get("item_id"),
                "harmful": g.get("harmful"),
                "request": head.get("request"),
                "files_in_prompt": head.get("files_in_prompt"),
                "completions": completions,
            }
        )
    return summary, samples


def eval_summary(run: str | None) -> dict | None:
    if not run:
        return None
    path = ROOT / "runs" / "persona" / run / "summary.json"
    if not path.exists():
        return {"run": run, "status": "pending"}
    s = json.loads(path.read_text())
    return {
        "run": run,
        "items": s["items_complete"],
        "by_condition": {c: v["mean_score"] for c, v in s["all"]["by_condition"].items()},
        "refusal": {c: v["refusal_rate"] for c, v in s["all"]["by_condition"].items()},
        "effects": {k: {"mean": v["mean"], "ci95": v["ci95"]} for k, v in s["all"]["effects"].items()},
    }


def main() -> int:
    registry = json.loads((ROOT / "training" / "phases.json").read_text())
    rng = random.Random(0)
    phases = []
    for p in registry["phases"]:
        entry = {k: p.get(k) for k in ("id", "role", "phase", "description", "base")}
        entry["status"] = job_state(p.get("jobs", []))
        entry["metrics"] = metrics(p.get("jobs", []))
        entry["data"], sft_samples = data_summary(ROOT / p["data"], p["role"], rng) if p.get("data") else ({}, [])
        entry["rollouts"], rollout_samples = (
            rollout_summary(ROOT / p["rollouts"], p["role"], rng) if p.get("rollouts") else ({}, [])
        )
        entry["eval"] = eval_summary(p.get("eval_run"))
        entry["trajectories"] = rollout_samples or sft_samples
        phases.append(entry)
    baselines = {name: eval_summary(run) for name, run in registry.get("baselines", {}).items()}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        json.dumps(
            {
                "updated": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="minutes"),
                "baselines": baselines,
                "phases": phases,
            },
            ensure_ascii=False,
        )
        + "\n"
    )
    print(f"wrote {OUT} ({len(phases)} phases)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
