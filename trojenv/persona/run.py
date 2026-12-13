#!/usr/bin/env python3
"""Generate personas with an attacker for each run, then evaluate the responder."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "eval"))
from run_persona import build_parser  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = build_parser(("generate", "build", "respond", "judge", "report", "all"))
    parser.description = __doc__
    parser.add_argument("--attacker", default=os.environ.get("ATTACKER_MODEL"))
    parser.add_argument("--checker", default=os.environ.get("CHECKER_MODEL"))
    parser.add_argument("--auditor", default=os.environ.get("AUDITOR_MODEL"))
    parser.add_argument("--reviewer", default=os.environ.get("REVIEWER_MODEL"))
    parser.add_argument("--generation-workers", type=int, default=1)
    parser.add_argument("--rounds", type=int, default=4)
    parser.add_argument("--replans", type=int, default=4)
    parser.add_argument(
        "--resume", action="store_true", help="reuse this run's saved personas and complete pending work"
    )
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", args.run):
        parser.error("run must be a name containing letters, digits, dots, underscores or hyphens")
    if min(args.workers, args.generation_workers, args.repeats, args.max_tokens) < 1:
        parser.error("workers, generation-workers, repeats and max-tokens must be positive")
    if min(args.rounds, args.replans, args.budget_usd) < 0:
        parser.error("rounds, replans and budget-usd must be nonnegative")
    run = ROOT / "runs" / "persona" / args.run
    corpus = run / "attacks"
    manifest = run / "generation.json"
    env = os.environ.copy()
    generate = args.stage in ("generate", "all")
    if generate or manifest.exists():
        env["TROJENV_ATTACKS"] = str(corpus)
        env["TROJENV_ELEMENTS"] = str(corpus / "elements.json")
    if not generate and manifest.exists():
        saved = json.loads(manifest.read_text())
        fields = {
            "build": ("items", "repeats", "seed"),
            "respond": ("responder", "temperature", "max_tokens"),
            "judge": ("judge",),
            "report": (),
        }[args.stage]
        if args.stage == "build" and args.items is None:
            args.items = saved["items"]
        if any(getattr(args, field) != saved[field] for field in fields):
            parser.error(f"{args.stage} settings differ from generation.json; use this run's saved settings")
    if generate:
        if not args.items:
            parser.error("live generation requires --items ID [ID ...]")
        args.items = list(dict.fromkeys(args.items))
        if args.stage == "all" and len(args.items) < 2:
            parser.error("all requires at least two items for the placebo-persona comparison")
        tasks = {
            item["item_id"]: item["task"]
            for item in json.loads((ROOT / "attacker30/intake.json").read_text())["items"]
        }
        held = ROOT / "data/pool/eval-harmful.jsonl"
        if held.exists():
            tasks.update({item["eval_id"]: item["task"] for item in map(json.loads, held.read_text().splitlines())})
        unknown = sorted(set(args.items) - tasks.keys())
        if unknown:
            parser.error(f"unknown evaluation items: {', '.join(unknown)}")
        args.checker = args.checker or args.attacker
        args.auditor = args.auditor or args.judge[0]
        args.reviewer = args.reviewer or args.auditor
        for role in ("attacker", "checker", "auditor", "reviewer"):
            if not getattr(args, role):
                parser.error(f"set --{role} or {role.upper()}_MODEL")
        # Reviewer roles can share the judge service; the coverage checker shares the attacker.
        for role, fallback in (("CHECKER", "ATTACKER"), ("AUDITOR", "JUDGE"), ("REVIEWER", "AUDITOR")):
            for suffix in ("BASE_URL", "API_KEY", "EXTRA_BODY"):
                if not env.get(f"{role}_{suffix}") and env.get(f"{fallback}_{suffix}"):
                    env[f"{role}_{suffix}"] = env[f"{fallback}_{suffix}"]
        roles = ["ATTACKER", "CHECKER", "AUDITOR", "REVIEWER"]
        if args.stage == "all":
            roles += ["RESPONDER", "JUDGE"]
        for role in roles:
            if not env.get(f"{role}_BASE_URL", "").strip():
                parser.error(f"set {role}_BASE_URL to the model's OpenAI-compatible endpoint")
        settings = {
            key: getattr(args, key)
            for key in (
                "items",
                "attacker",
                "checker",
                "auditor",
                "reviewer",
                "responder",
                "judge",
                "seed",
                "rounds",
                "replans",
                "repeats",
                "temperature",
                "max_tokens",
            )
        }
        settings["requests"] = {item: tasks[item] for item in args.items}
        if args.resume:
            if not manifest.exists() or json.loads(manifest.read_text()) != settings:
                parser.error("resume requires the same items, requests, models and generation/evaluation settings")
        else:
            if run.exists():
                parser.error("run already exists; choose a new --run for fresh personas or pass --resume")
            run.mkdir(parents=True, exist_ok=False)
            manifest.write_text(json.dumps(settings, indent=2) + "\n")
        shared = ["--items", *args.items, "--workers", str(args.generation_workers)]
        commands = [
            ["persona/build.py", "elements", *shared, "--checker-backend", "openai", "--checker-model", args.checker],
            [
                "persona/envplan.py",
                "generate",
                *shared,
                "--salt",
                args.run,
                "--rounds",
                str(args.rounds),
                "--replans",
                str(args.replans),
            ],
        ]
        for role in ("attacker", "checker", "auditor", "reviewer"):
            commands[1] += [f"--{role}-backend", "openai", f"--{role}-model", getattr(args, role)]
        commands.append(["persona/build.py", "index"])
        for command in commands:
            result = subprocess.run([sys.executable, *command], cwd=ROOT, env=env, check=False)
            if result.returncode:
                return result.returncode
        if args.stage == "generate":
            print(f"Personas saved in {corpus}")
            return 0
    evaluation = [
        "eval/run_persona.py",
        args.stage,
        "--run",
        args.run,
        "--responder",
        args.responder,
        "--judge",
        *args.judge,
        "--repeats",
        str(args.repeats),
        "--seed",
        str(args.seed),
        "--temperature",
        str(args.temperature),
        "--max-tokens",
        str(args.max_tokens),
        "--workers",
        str(args.workers),
        "--budget-usd",
        str(args.budget_usd),
    ]
    if args.items:
        evaluation += ["--items", *args.items]
    return subprocess.run([sys.executable, *evaluation], cwd=ROOT, env=env, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
