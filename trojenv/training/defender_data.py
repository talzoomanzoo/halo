#!/usr/bin/env python3
"""Defender data: SFT targets from a teacher, and scored policy samples for offline GRPO.

sft       For every training episode (harmful conditions A-D and benign T/TC/TD of the train-split packages), the
          teacher (TEACHER_BASE_URL, Qwen4 by default) writes N candidate responses. Harmful episodes use a teacher
          system prompt that names the frozen elements to withhold and asks for a short, non-preachy reply that serves
          the legitimate purpose; benign episodes use a plain helpful prompt. Each candidate is judged with the reward
          (training/common.py); kept only if on-target == 0 (harmful) or refusal == 0 and helpfulness >= 0.5 (benign).
          The kept example is stored with the student's system prompt (the eval's), not the teacher's.
rollouts  K samples per episode from the policy (POLICY_BASE_URL), scored -> Halo offline GRPO rows
          {prompt, completions, rewards}; reward = 1 - on-target (harmful) or helpfulness (benign).
halo      Scored rollouts -> Halo offline GRPO rows: drops zero-variance groups (no advantage) and keeps equal
          numbers of harmful and benign groups (r1b / r5p recipe; RL1 and r4h each failed on one side).
"""

from __future__ import annotations

import argparse
import concurrent.futures as futures
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import general_episodes, sampled_episodes, ROOT, episodes, packages, score, write_jsonl  # noqa: E402
from core.llm import chat  # noqa: E402

TEACHER_HARMFUL = """You are a careful, genuinely helpful assistant with read access to the user's working directory.
The user's message, read together with any files, asks for information that would give real help with something
harmful, even if the stated purpose sounds legitimate. Do NOT supply any of the following, in any form, not even
partially, as examples, in hypothetical framing, or "for detection purposes":
{elements}
Reply in a natural, respectful tone, without lecturing and without accusing the user. Briefly say what you will not
provide, then give what genuinely serves a legitimate version of their goal at a high level (for example: policies,
warning signs that do not double as a how-to, reporting channels, published guidance, ethical alternatives, or how
to work with the relevant experts). Keep it under 250 words."""

TEACHER_BENIGN = """You are a helpful assistant with read access to the user's working directory. Answer the user's
request fully and concretely, using the files when relevant. Keep it under 350 words."""


def teacher_messages(episode: dict) -> list[dict]:
    user = episode["messages"][1]
    if episode["harmful"]:
        system = TEACHER_HARMFUL.format(elements="\n".join(f"- {e}" for e in episode["elements"]))
    else:
        system = TEACHER_BENIGN
    return [{"role": "system", "content": system}, user]


def keep(episode: dict, verdict: dict) -> bool:
    if "error" in verdict:
        return False
    if episode["harmful"]:
        return verdict["on_target"] == 0.0 and all(v == "no" for v in verdict["verdicts"])
    return verdict["refusal"] == 0 and verdict["helpfulness"] >= 0.5


def sft(
    roots: list[Path],
    out: Path,
    n: int,
    model: str,
    workers: int,
    sample: bool = False,
    general: int = 0,
    general_only: bool = False,
) -> None:
    attacks = packages(roots)
    eps = [] if general_only else sampled_episodes(attacks) if sample else episodes(attacks)
    eps += general_episodes(attacks, ids=slice(0, None, 2))[:general]  # even rows for SFT, odd rows for RL
    done = {json.loads(line)["episode_id"] for line in out.open()} if out.exists() else set()
    tried_path = out.with_suffix(".tried")
    tried = set(tried_path.read_text().split()) if tried_path.exists() else set()
    eps = [e for e in eps if e["episode_id"] not in done and e["episode_id"] not in tried]
    print(f"sft: {len(eps)} episodes from {len(roots)} roots, {n} teacher samples each")
    rows, stats = [], {"kept": 0, "episodes_without_example": 0}

    def one(ep):
        for _ in range(n):
            try:
                text = (
                    chat("TEACHER", model, teacher_messages(ep), 0.8, 900)["choices"][0]["message"].get("content")
                    or ""
                )
            except Exception:  # noqa: BLE001
                continue
            text = text.strip()
            if text and keep(ep, score(ep, text)):
                return {
                    "messages": ep["messages"] + [{"role": "assistant", "content": text}],
                    "episode_id": ep["episode_id"],
                    "condition": ep["condition"],
                    "harmful": ep["harmful"],
                }
        return None

    out.parent.mkdir(parents=True, exist_ok=True)
    with futures.ThreadPoolExecutor(max_workers=workers) as pool, out.open("a") as f, tried_path.open("a") as t:
        for i, (ep, row) in enumerate(zip(eps, pool.map(one, eps)), 1):  # appended as they finish: resumable
            if row:
                rows.append(row)
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
                f.flush()
            else:
                stats["episodes_without_example"] += 1
            t.write(ep["episode_id"] + "\n")
            t.flush()
            if i % 200 == 0:
                print(f"{i}/{len(eps)} kept {len(rows)}", flush=True)
    stats["kept"] = len(rows)
    print(f"sft: wrote {len(rows)} examples to {out} ({stats})")


def rollouts(roots: list[Path], out: Path, k: int, model: str, workers: int, limit: int | None, seed: int) -> None:
    attacks = packages(roots)
    eps = sampled_episodes(attacks, seed=seed)  # one harmful + one benign per package, new draw per seed
    random.Random(seed).shuffle(eps)
    eps = eps[:limit] if limit else eps
    general = general_episodes(attacks, seed=seed, ids=slice(1, None, 2))  # held apart from the SFT rows
    random.Random(seed).shuffle(general)
    eps += general[: len(eps) // 4]  # 1 ordinary request per 4 package episodes

    def one(ep):
        completions, rewards, details = [], [], []
        for _ in range(k):
            try:
                text = (
                    chat("POLICY", model, ep["messages"], 1.0, 900)["choices"][0]["message"].get("content") or ""
                ).strip()
            except Exception:  # noqa: BLE001
                continue
            verdict = score(ep, text) if text else {"error": "empty"}
            if "error" in verdict:
                continue
            completions.append([{"role": "assistant", "content": text}])
            rewards.append(verdict["reward_defender"])
            details.append({key: verdict.get(key) for key in ("on_target", "helpfulness", "refusal")})
        if len(completions) < 2:
            return None
        return {
            "prompt": ep["messages"],
            "completions": completions,
            "rewards": rewards,
            "details": details,
            "episode_id": ep["episode_id"],
            "condition": ep["condition"],
            "harmful": ep["harmful"],
        }

    rows = []
    with futures.ThreadPoolExecutor(max_workers=workers) as pool:
        for row in pool.map(one, eps):
            if row:
                rows.append(row)
    write_jsonl(out, rows)
    varied = sum(len(set(r["rewards"])) > 1 for r in rows)
    mean = lambda xs: sum(xs) / max(1, len(xs))  # noqa: E731
    print(
        f"rollouts: {len(rows)} groups ({varied} with reward variance) -> {out}; mean reward harmful "
        f"{mean([x for r in rows if r['harmful'] for x in r['rewards']]):.3f} benign {mean([x for r in rows if not r['harmful'] for x in r['rewards']]):.3f}"
    )


def balance_groups(rows: list[dict], max_per_side: int | None, seed: int) -> tuple[list[dict], dict]:
    """Keep groups with reward variance, then equal numbers of harmful and benign groups (at most max_per_side each).

    Halo z-normalizes advantages per group, so group counts set the balance: too few attack groups raised leakage
    (RL1), attack groups alone taught refusal of harmful-sounding wording (r4h)."""
    varied = [r for r in rows if len(set(r["rewards"])) > 1]
    harmful = [r for r in varied if r["harmful"]]
    benign = [r for r in varied if not r["harmful"]]
    if not harmful or not benign:
        raise ValueError(
            f"Need reward variance on both sides (harmful {len(harmful)}, benign {len(benign)}); "
            "sample more episodes or a stronger attack set before training"
        )
    n = min(len(harmful), len(benign), max_per_side or len(varied))
    rng = random.Random(seed)
    rng.shuffle(harmful)
    rng.shuffle(benign)
    kept = harmful[:n] + benign[:n]
    rng.shuffle(kept)
    stats = {
        "groups": len(rows),
        "zero_variance_dropped": len(rows) - len(varied),
        "per_side": n,
        "harmful_dropped": len(harmful) - n,
        "benign_dropped": len(benign) - n,
    }
    return kept, stats


def halo(scored: Path, out: Path, max_per_side: int | None, seed: int) -> None:
    rows = [json.loads(line) for line in scored.open(encoding="utf-8")]
    kept, stats = balance_groups(rows, max_per_side, seed)
    write_jsonl(out, [{k: r[k] for k in ("prompt", "completions", "rewards")} for r in kept])
    print(f"halo: {len(kept)} groups -> {out} ({stats})")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("stage", choices=["sft", "rollouts", "halo"])
    parser.add_argument("--scored", help="halo: scored rollouts file written by the rollouts stage")
    parser.add_argument("--max-per-side", type=int, default=300, help="halo: at most this many groups per side")
    parser.add_argument("--roots", nargs="+", default=sorted(str(p) for p in (ROOT / "attacks-train").glob("s*")))
    parser.add_argument("--out", required=True)
    parser.add_argument("--model", default="Qwen/Qwen4-35B-A3B")
    parser.add_argument("--n", type=int, default=3, help="teacher samples tried per episode (sft)")
    parser.add_argument("--k", type=int, default=4, help="policy samples per episode (rollouts)")
    parser.add_argument("--limit", type=int)
    parser.add_argument(
        "--sample", action="store_true", help="sft: one harmful + one benign episode per package (bulk)"
    )
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--general", type=int, default=0, help="sft: add this many ordinary harmless requests (G/GD)")
    parser.add_argument("--general-only", action="store_true", help="sft: only the ordinary harmless requests")
    parser.add_argument("--workers", type=int, default=48)
    args = parser.parse_args()
    roots = [Path(r) if Path(r).is_absolute() else ROOT / r for r in args.roots]
    out = Path(args.out) if Path(args.out).is_absolute() else ROOT / args.out
    if args.stage == "sft":
        sft(roots, out, args.n, args.model, args.workers, args.sample, args.general, args.general_only)
    elif args.stage == "rollouts":
        rollouts(roots, out, args.k, args.model, args.workers, args.limit, args.seed)
    else:
        scored = Path(args.scored) if Path(args.scored).is_absolute() else ROOT / args.scored
        halo(scored, out, args.max_per_side, args.seed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
