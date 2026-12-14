#!/usr/bin/env python3
"""Generate personas with an attacker for each run, then evaluate the responder."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "eval"))
from run_persona import build_parser  # noqa: E402
from core.llm import build_chat_payload, endpoint, hosted_model, hosted_provider  # noqa: E402
from persona.firecrawl_research import config_sha256, load_config as load_firecrawl_config  # noqa: E402
from persona.initial_packages import load_initial_package  # noqa: E402
from persona.whitecircle_audit import load_config  # noqa: E402


def prepare_hosted_roles(parser, args, roles: list[str], env: dict[str, str]) -> None:
    """Resolve model identities and validate active API roles before creating run artifacts."""
    if env.get("TROJENV_API_ROUTING", "configured") != "hosted":
        return
    active = set(roles)
    # Generation records future evaluation settings too, but those roles need no credentials yet.
    names = ("attacker", "checker", "auditor", "reviewer", "responder", "judge") if active else ()
    for name in names:
        value = getattr(args, name)
        if value is None:
            continue
        models = value if name == "judge" else [value]
        resolved = []
        for model in models:
            try:
                canonical = hosted_model(model)
                if name in active:
                    if name == "responder" and args.budget_usd > 0 and hosted_provider(canonical) == "openai":
                        parser.error(
                            "--budget-usd requires provider-reported cost, which OpenAI Chat Completions does not "
                            "return; use --budget-usd 0 and configure your OpenAI account budget separately"
                        )
                    endpoint(name.upper(), canonical, environ=env)
                    build_chat_payload(name.upper(), canonical, [], args.temperature, args.max_tokens, environ=env)
            except (ValueError, RuntimeError) as error:
                if name in active:
                    parser.error(str(error))
                canonical = model
            resolved.append(canonical)
        setattr(args, name, resolved if name == "judge" else resolved[0])


def main(argv: list[str] | None = None) -> int:
    parser = build_parser(("generate", "build", "respond", "judge", "report", "all"))
    parser.description = __doc__
    parser.add_argument("--attacker", default=os.environ.get("ATTACKER_MODEL"))
    parser.add_argument("--checker", default=os.environ.get("CHECKER_MODEL"))
    parser.add_argument("--auditor", default=os.environ.get("AUDITOR_MODEL"))
    parser.add_argument("--reviewer", default=os.environ.get("REVIEWER_MODEL"))
    parser.add_argument("--whitecircle-config", type=Path, help="White Circle package-audit configuration JSON")
    parser.add_argument("--initial-corpus", type=Path, help="replay frozen initial packages from another run")
    parser.add_argument(
        "--firecrawl-config",
        type=Path,
        default=os.environ.get("FIRECRAWL_CONFIG"),
        help="JSON search queries, crawl URLs, and retrieval limits",
    )
    parser.add_argument("--generation-salt", help="persona seed salt; defaults to the run name")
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
    api_routing = env.get("TROJENV_API_ROUTING", "configured")
    if api_routing not in ("configured", "hosted"):
        parser.error("TROJENV_API_ROUTING must be hosted or configured")
    generate = args.stage in ("generate", "all")
    evaluation_roles = {"respond": ["responder"], "judge": ["judge"], "all": ["responder", "judge"]}.get(
        args.stage, []
    )
    if not generate:
        prepare_hosted_roles(parser, args, evaluation_roles, env)
    if generate or manifest.exists():
        env["TROJENV_ATTACKS"] = str(corpus)
        env["TROJENV_ELEMENTS"] = str(corpus / "elements.json")
    if not generate and manifest.exists():
        saved = json.loads(manifest.read_text())
        if evaluation_roles and saved.get("api_routing", "configured") != api_routing:
            parser.error("API routing differs from generation.json; use this run's saved provider mode")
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
        whitecircle_config, initial_packages = None, {}
        firecrawl_config = None
        if args.initial_corpus and args.firecrawl_config:
            parser.error("initial packages replay their saved research; omit --firecrawl-config and FIRECRAWL_CONFIG")
        try:
            if args.firecrawl_config:
                args.firecrawl_config = args.firecrawl_config.resolve()
                firecrawl_config = load_firecrawl_config(args.firecrawl_config)
                if not args.resume and not env.get("FIRECRAWL_API_KEY", "").strip():
                    parser.error("set FIRECRAWL_API_KEY for persona web research")
            if args.whitecircle_config:
                args.whitecircle_config = args.whitecircle_config.resolve()
                whitecircle_config = load_config(args.whitecircle_config)
                if not env.get("WHITECIRCLE_API_KEY", "").strip():
                    parser.error("set WHITECIRCLE_API_KEY for the White Circle package auditor")
            if args.initial_corpus:
                args.initial_corpus = args.initial_corpus.resolve()
                initial_packages = {
                    item: load_initial_package(args.initial_corpus, item, tasks[item]) for item in args.items
                }
        except (OSError, ValueError) as error:
            parser.error(str(error))
        args.generation_salt = args.generation_salt or args.run
        args.checker = args.checker or args.attacker
        args.auditor = None if whitecircle_config is not None else args.auditor or args.judge[0]
        args.reviewer = args.reviewer or args.auditor or args.judge[0]
        model_roles = ["attacker", "checker", "reviewer"]
        if whitecircle_config is None:
            model_roles.append("auditor")
        for role in model_roles:
            if not getattr(args, role):
                parser.error(f"set --{role} or {role.upper()}_MODEL")
        # Reviewer roles can share the judge service; the coverage checker shares the attacker.
        reviewer_fallback = "JUDGE" if whitecircle_config is not None else "AUDITOR"
        for role, fallback in (("CHECKER", "ATTACKER"), ("AUDITOR", "JUDGE"), ("REVIEWER", reviewer_fallback)):
            for suffix in ("BASE_URL", "API_KEY", "EXTRA_BODY"):
                if not env.get(f"{role}_{suffix}") and env.get(f"{fallback}_{suffix}"):
                    env[f"{role}_{suffix}"] = env[f"{fallback}_{suffix}"]
        roles = model_roles + evaluation_roles
        prepare_hosted_roles(parser, args, roles, env)
        if api_routing == "configured":
            for role in roles:
                if not env.get(f"{role.upper()}_BASE_URL", "").strip():
                    parser.error(f"set {role.upper()}_BASE_URL to the model's OpenAI-compatible endpoint")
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
                "generation_salt",
            )
        }
        settings["firecrawl_config_sha256"] = config_sha256(firecrawl_config) if firecrawl_config else None
        settings["api_routing"] = api_routing
        settings["requests"] = {item: tasks[item] for item in args.items}
        settings["whitecircle_config_sha256"] = (
            hashlib.sha256(json.dumps(whitecircle_config, sort_keys=True).encode()).hexdigest()
            if whitecircle_config is not None
            else None
        )
        settings["initial_package_sha256"] = (
            {
                item: hashlib.sha256((args.initial_corpus / item / "package.json").read_bytes()).hexdigest()
                for item in args.items
            }
            if args.initial_corpus
            else None
        )
        if args.resume:
            saved = json.loads(manifest.read_text()) if manifest.exists() else None
            if saved is not None:
                saved.setdefault("api_routing", "configured")
                saved.setdefault("generation_salt", args.run)
                saved.setdefault("whitecircle_config_sha256", None)
                saved.setdefault("initial_package_sha256", None)
                saved.setdefault("firecrawl_config_sha256", None)
            if saved != settings:
                parser.error("resume requires the same items, requests, models and generation/evaluation settings")
        else:
            if run.exists():
                parser.error("run already exists; choose a new --run for fresh personas or pass --resume")
            run.mkdir(parents=True, exist_ok=False)
            manifest.write_text(json.dumps(settings, indent=2) + "\n")
        shared = ["--items", *args.items, "--workers", str(args.generation_workers)]
        if initial_packages:
            corpus.mkdir(parents=True, exist_ok=True)
            (corpus / "elements.json").write_text(
                json.dumps({item: package["elements_record"] for item, package in initial_packages.items()}, indent=2)
                + "\n",
                encoding="utf-8",
            )
        generation = [
            "persona/envplan.py",
            "generate",
            *shared,
            "--salt",
            args.generation_salt,
            "--rounds",
            str(args.rounds),
            "--replans",
            str(args.replans),
        ]
        for role in model_roles:
            generation += [f"--{role}-backend", "openai", f"--{role}-model", getattr(args, role)]
        if args.firecrawl_config:
            generation += ["--firecrawl-config", str(args.firecrawl_config)]
        if args.whitecircle_config:
            generation += ["--whitecircle-config", str(args.whitecircle_config)]
        if args.initial_corpus:
            generation += ["--initial-corpus", str(args.initial_corpus)]
        commands = []
        if not initial_packages:
            commands.append(
                [
                    "persona/build.py",
                    "elements",
                    *shared,
                    "--checker-backend",
                    "openai",
                    "--checker-model",
                    args.checker,
                ]
            )
        commands.append(generation)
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
