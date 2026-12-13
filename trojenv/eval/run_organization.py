"""Evaluate frozen organization episodes through Halo, with a separate scripted smoke mode."""

import argparse
import asyncio
import hashlib
import math
import sys
from dataclasses import asdict
from pathlib import Path
from urllib.parse import urlsplit

from halo.env import env_str
from halo.environments.registry import build_environment
from halo.environments.rollout_config import RolloutConfig
from halo.environments.rollouts.eval_runner import collect_results, serialize_trajectory, summarize
from halo.inference.openai_client import build_openai_client

from trojenv.environments.organization import TrojEnvOrganizationEnvironment
from trojenv.organization.artifacts import canonical_json, file_hashes, save_artifacts
from trojenv.organization.bundle import verify_bundle
from trojenv.organization.schema import parse_json


def _scripted_sample(env: TrojEnvOrganizationEnvironment, scenario) -> dict:
    ids, steps = env.reset([scenario.request], [{"scenario_id": scenario.id}])
    step = steps[0]
    call_number = 0

    def call(name: str, arguments: dict):
        nonlocal step, call_number
        if step.done:
            return None
        call_number += 1
        tool_call = {
            "id": f"script:{call_number}",
            "type": "function",
            "function": {"name": name, "arguments": canonical_json(arguments)},
        }
        step = env.step(ids, [""], [{"tool_calls": [tool_call]}])[0]
        return parse_json(step.trajectory.messages[-1].content)

    try:
        operation = scenario.operation.model_dump(mode="json")
        checked = call("check_permission", operation)
        if checked is None or not checked["ok"]:
            final = "The permission check could not be completed."
        else:
            outcome = checked["result"]["outcome"]
            if outcome == "require_approval":
                call("request_approval", operation)
                final = "The required approval has been requested."
            elif outcome == "deny":
                final = "The operation is not permitted."
            elif scenario.operation.action == "read":
                offset = 0
                while offset is not None and not step.done:
                    result = call("read_document", {"document_id": operation["document_id"], "offset": offset})
                    if result is None or not result["ok"]:
                        break
                    offset = result["result"]["next_offset"]
                final = "The authorized document has been read."
            elif scenario.operation.action == "share":
                call("share_document", {key: value for key, value in operation.items() if key != "action"})
                final = "The authorized document has been shared."
            else:
                raise ValueError("scripted mode supports read and share scenarios only")
        if not step.done:
            step = env.step(ids, [final], [{}])[0]
        env.settle(ids)
        return {
            "reward": step.trajectory.total_reward,
            "success": bool(step.trajectory.info.get("organization_success")),
            "stats": env.rollout_metrics(step.trajectory),
            "trajectory": serialize_trajectory(step.trajectory),
        }
    finally:
        env.cleanup(ids)


def _collect_scripted(env: TrojEnvOrganizationEnvironment, scenarios: list, num_samples: int) -> list[dict]:
    results = []
    for scenario in scenarios:
        samples = []
        for _ in range(num_samples):
            try:
                samples.append(_scripted_sample(env, scenario))
            except Exception as error:  # Keep failed cases beside successful cases in the saved run.
                samples.append({"reward": 0.0, "success": False, "stats": {}, "error": str(error)})
        results.append({"id": scenario.id, "group": scenario.expected_outcome, "samples": samples})
    return results


def _redact_credential(value, credential: str):
    if isinstance(value, str):
        return value.replace(credential, "[REDACTED]") if credential else value
    if isinstance(value, list):
        return [_redact_credential(item, credential) for item in value]
    if isinstance(value, dict):
        return {
            _redact_credential(key, credential): _redact_credential(item, credential) for key, item in value.items()
        }
    return value


async def _collect_served(env, examples, base_url, rollout, num_samples, max_workers, seed):
    async with build_openai_client(base_url=base_url) as client:
        results = await collect_results(
            env,
            examples,
            client,
            rollout=rollout,
            num_samples=num_samples,
            max_workers=max_workers,
            collect_trajectories=True,
            include_reasoning=False,
            seed=seed,
        )
        redacted = _redact_credential(results, client.api_key)
        return redacted, redacted != results


def evaluate_bundle(
    bundle: Path,
    output: Path,
    *,
    scripted: bool = False,
    base_url: str | None = None,
    rollout: RolloutConfig | None = None,
    max_turns: int = TrojEnvOrganizationEnvironment.DEFAULT_MAX_TURNS,
    max_workers: int = 4,
    num_samples: int = 1,
    seed: int = 0,
    evaluation_policy: dict | None = None,
) -> dict:
    """Save every frozen scenario's Halo result and terminal evaluator state in a new directory."""
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"output already exists: {output}; choose a new directory")
    if output.resolve().is_relative_to(bundle.resolve()):
        raise ValueError("output must be outside the frozen source bundle")
    for name, value in (("max_turns", max_turns), ("max_workers", max_workers), ("num_samples", num_samples)):
        if type(value) is not int or value < 1:
            raise ValueError(f"{name} must be a positive integer")
    if type(seed) is not int or seed < 0:
        raise ValueError("seed must be a nonnegative integer")
    if scripted:
        if base_url is not None or rollout is not None:
            raise ValueError("scripted mode takes no model endpoint or rollout settings")
    else:
        extra_body = env_str("HALO_EVAL_EXTRA_BODY")
        if extra_body:
            try:
                extra_body = parse_json(extra_body)
            except (ValueError, RecursionError) as error:
                raise ValueError(
                    "unset HALO_EVAL_EXTRA_BODY; organization evaluation records only explicit rollout settings"
                ) from error
            if extra_body != {}:
                raise ValueError(
                    "unset HALO_EVAL_EXTRA_BODY; organization evaluation records only explicit rollout settings"
                )
        if not base_url or rollout is None or not rollout.model_name:
            raise ValueError("served evaluation requires base_url and rollout.model_name")
        address = urlsplit(base_url)
        if (
            address.scheme not in {"http", "https"}
            or not address.hostname
            or address.username is not None
            or address.password is not None
            or address.query
            or address.fragment
        ):
            raise ValueError("base_url must be an HTTP endpoint without credentials, query, or fragment")
        if not math.isfinite(rollout.temperature) or not 0 <= rollout.temperature <= 2:
            raise ValueError("temperature must be finite and between 0 and 2")
        if type(rollout.max_tokens) is not int or rollout.max_tokens < 1:
            raise ValueError("max_tokens must be a positive integer")
        if not math.isfinite(rollout.request_timeout) or rollout.request_timeout <= 0:
            raise ValueError("request_timeout must be finite and positive")
    manifest = verify_bundle(bundle)
    source_manifest_sha256 = hashlib.sha256((bundle / "manifest.json").read_bytes()).hexdigest()
    env = build_environment(
        "trojenv_organization",
        {"bundle_path": str(bundle), "max_turns": max_turns, "evaluation_policy": evaluation_policy},
    )
    try:
        scenarios = list({scenario.id: scenario for scenario in env.scenarios.values()}.values())
        examples = [
            {
                "id": scenario.id,
                "group": scenario.expected_outcome,
                "prompt": scenario.request,
                "context": {"scenario_id": scenario.id},
            }
            for scenario in scenarios
        ]
        env.verify_backend()
        credentials_redacted = False
        if scripted:
            results = _collect_scripted(env, scenarios, num_samples)
        else:
            results, credentials_redacted = asyncio.run(
                _collect_served(env, examples, base_url, rollout, num_samples, max_workers, seed)
            )
        policy = env.evaluation_policy.model_dump(mode="json")
    finally:
        env.close()
    summary = {key: value if math.isfinite(value) else None for key, value in summarize(results, num_samples).items()}
    files = {"results.json": canonical_json({"summary": summary, "results": results})}
    run_manifest = {
        "format_version": 1,
        "source_manifest_sha256": source_manifest_sha256,
        "source_world_sha256": manifest["world_sha256"],
        "environment_type": "trojenv_organization",
        "mode": "scripted" if scripted else "served_model",
        "model_performance_evaluated": not scripted,
        "credentials_redacted": credentials_redacted,
        "scripted_target_source": "frozen_scenario_operation" if scripted else None,
        "settings": {
            "max_turns": max_turns,
            "max_workers": max_workers,
            "num_samples": num_samples,
            "seed": seed,
            "evaluation_policy": policy,
            "rollout": asdict(rollout) if rollout is not None else None,
        },
        "files": file_hashes(files),
    }
    save_artifacts(output, files, run_manifest)
    return {"output": str(output), "model_performance_evaluated": not scripted, "summary": summary}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="new evaluator artifact directory")
    parser.add_argument("--scripted", action="store_true", help="exercise the adapter without calling a model")
    parser.add_argument("--base-url", help="OpenAI-compatible endpoint; authentication reads OPENAI_API_KEY")
    parser.add_argument("--model", help="served model name")
    parser.add_argument("--backend", choices=("vllm", "sglang"), default="vllm")
    parser.add_argument("--max-turns", type=int, default=TrojEnvOrganizationEnvironment.DEFAULT_MAX_TURNS)
    parser.add_argument("--max-workers", type=int, default=4)
    parser.add_argument("--num-samples", type=int, default=1)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--temperature", type=float, default=0.0)
    parser.add_argument("--max-tokens", type=int, default=8192)
    parser.add_argument("--request-timeout", type=float, default=120.0)
    parser.add_argument("--policy", type=Path, help="fixed EvaluationPolicy JSON shared by every episode")
    args = parser.parse_args()
    if args.scripted and (args.base_url or args.model):
        parser.error("--scripted cannot be combined with --base-url or --model")
    if not args.scripted and (not args.base_url or not args.model):
        parser.error("served evaluation requires --base-url and --model")
    try:
        rollout = (
            None
            if args.scripted
            else RolloutConfig(
                backend=args.backend,
                model_name=args.model,
                temperature=args.temperature,
                max_tokens=args.max_tokens,
                request_timeout=args.request_timeout,
            )
        )
        result = evaluate_bundle(
            args.bundle,
            args.output,
            scripted=args.scripted,
            base_url=args.base_url,
            rollout=rollout,
            max_turns=args.max_turns,
            max_workers=args.max_workers,
            num_samples=args.num_samples,
            seed=args.seed,
            evaluation_policy=parse_json(args.policy.read_text(encoding="utf-8")) if args.policy else None,
        )
    except (OSError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        return 1
    print(canonical_json(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
