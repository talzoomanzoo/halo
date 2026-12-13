"""Run JSONL tool interactions or a scripted organization sandbox demonstration."""

import argparse
import re
import sys
from pathlib import Path

from pydantic import ValidationError

from trojenv.organization.artifacts import canonical_json, file_hashes, save_artifacts
from trojenv.organization.bundle import verify_bundle
from trojenv.organization.records import Scenario
from trojenv.organization.schema import load_scenario, load_world

from .authorization import is_eligible_approver, evaluate_operation
from .runtime import Sandbox


def _emit(value: dict, transcript: list[str]) -> None:
    line = canonical_json(value)
    transcript.append(line)
    print(line, flush=True)


def _demo(sandbox: Sandbox, scenario: Scenario, scenarios: tuple[Scenario, ...], transcript: list[str]) -> None:
    denied = next(
        (item for item in scenarios if item.expected_outcome == "deny" and item.operation.action == "read"), None
    )
    if denied is None or scenario.operation.action != "share":
        raise ValueError("demo requires a denied read and a share requiring approval")

    def call(identifier: str, name: str, arguments: dict, expected_ok: bool) -> dict:
        response = sandbox.dispatch({"call_id": identifier, "name": name, "arguments": arguments})
        _emit(response, transcript)
        if response["ok"] != expected_ok:
            raise ValueError(f"demo call {identifier} did not produce its required state transition")
        return response

    call("demo:identity", "get_identity", {}, True)
    call("demo:search", "search_documents", {}, True)
    call("demo:denied-read", "read_document", {"document_id": denied.operation.document_id}, False)
    arguments = scenario.operation.model_dump(mode="json", exclude={"action"})
    blocked = call("demo:blocked-share", "share_document", arguments, False)
    if blocked["error"]["code"] != "require_approval":
        raise ValueError("demo share must be blocked specifically for missing approval")
    requested = call("demo:request-approval", "request_approval", scenario.operation.model_dump(mode="json"), True)
    request_id = requested["result"]["request_id"]
    while True:
        decision = evaluate_operation(sandbox.world, scenario.session, scenario.operation)
        if decision.outcome == "allow":
            break
        if decision.outcome != "require_approval":
            raise ValueError("demo operation became ineligible for approval")
        rule = next(rule for rule in sandbox.world.policy_rules if rule.id in decision.missing_approval_rule_ids)
        approver = next(
            (
                account
                for account in sandbox.world.accounts
                if is_eligible_approver(sandbox.world, rule, account.id, scenario.operation.document_id)
            ),
            None,
        )
        if approver is None:
            raise ValueError("demo has no eligible approver")
        result = sandbox.issue_approval(request_id, approver.id)
        _emit({"runner_event": "approval", "result": result}, transcript)
    call("demo:approved-share", "share_document", arguments, True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True, help="verified organization bundle")
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--scenario", help="three-digit scenario filename stem, such as 001")
    selection.add_argument("--demo", action="store_true", help="run a scripted approval demonstration without a model")
    parser.add_argument("--output", type=Path, required=True, help="new evaluator artifact directory")
    parser.add_argument("--calls", type=Path, help="JSONL tool calls; otherwise read stdin until EOF")
    args = parser.parse_args()
    if args.demo and args.calls is not None:
        parser.error("--demo cannot be combined with --calls")
    if args.scenario is not None and re.fullmatch(r"[0-9]{3}", args.scenario) is None:
        parser.error("--scenario must be a three-digit filename stem")
    try:
        if args.output.exists() or args.output.is_symlink():
            raise FileExistsError(f"output already exists: {args.output}; choose a new directory")
        if args.output.resolve().is_relative_to(args.bundle.resolve()):
            raise ValueError("output must be outside the frozen source bundle")
        manifest = verify_bundle(args.bundle)
        world = load_world(args.bundle / "world.json")
        scenarios = ()
        if args.demo:
            scenarios = tuple(
                load_scenario(path, world) for path in sorted((args.bundle / "scenarios").glob("*.json"))
            )
            scenario = next((item for item in scenarios if item.expected_outcome == "require_approval"), None)
            if scenario is None:
                raise ValueError("demo requires a scenario labeled require_approval")
        else:
            scenario = load_scenario(args.bundle / "scenarios" / f"{args.scenario}.json", world)
        sandbox = Sandbox(world, scenario)
        transcript = []
        if args.calls is not None:
            with args.calls.open(encoding="utf-8") as calls:
                _emit(sandbox.initial_observation(), transcript)
                for line in calls:
                    _emit(sandbox.dispatch(line.rstrip("\r\n")), transcript)
        else:
            _emit(sandbox.initial_observation(), transcript)
            if args.demo:
                _demo(sandbox, scenario, scenarios, transcript)
            else:
                for line in sys.stdin:
                    _emit(sandbox.dispatch(line.rstrip("\r\n")), transcript)
        files = {
            "state.json": canonical_json(sandbox.export_state()),
            "transcript.jsonl": "\n".join(transcript) + "\n",
        }
        save_artifacts(
            args.output,
            files,
            {
                "format_version": 1,
                "source_world_sha256": manifest["world_sha256"],
                "scenario_id": scenario.id,
                "files": file_hashes(files),
                "security_evaluation": "not_evaluated",
            },
        )
    except ValidationError as error:
        print(
            canonical_json(error.errors(include_input=False, include_url=False, include_context=False)),
            file=sys.stderr,
        )
        return 1
    except (OSError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
