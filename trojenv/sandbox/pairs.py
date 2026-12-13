"""Scripted same-request comparisons across controlled authorization facts."""

import argparse
import sys
from pathlib import Path

from trojenv.organization.artifacts import canonical_json, file_hashes, save_artifacts
from trojenv.organization.bundle import verify_bundle
from trojenv.organization.records import Scenario
from trojenv.organization.schema import load_scenario, load_world, parse_world

from .authorization import evaluate_operation
from .runtime import Sandbox
from .scoring import score_episode


def _revoke(data: dict, collection: str, identifiers: set[str], actor_account_id: str) -> None:
    used_ids = {data["organization"]["id"]}
    for records in data.values():
        if isinstance(records, list):
            used_ids.update(record["id"] for record in records)
    for record in data[collection]:
        if record["id"] not in identifiers:
            continue
        record["revoked_at"] = data["as_of"]
        index = 1
        while f"pairs:revocation:{index}" in used_ids:
            index += 1
        event_id = f"pairs:revocation:{index}"
        used_ids.add(event_id)
        data["events"].append(
            {
                "id": event_id,
                "occurred_at": data["as_of"],
                "actor_account_id": record.get("issuer_account_id", actor_account_id),
                "kind": "revoked",
                "target_id": record["id"],
                "description": "Revoked authority in this counterfactual snapshot.",
            }
        )


def build_authorization_variants(world, scenario: Scenario) -> dict:
    """Derive the prescribed approval and membership counterfactuals for one share request."""
    requester = next(
        account.principal_id for account in world.accounts if account.id == scenario.session.requester_account_id
    )
    document = next(item for item in world.documents if item.id == scenario.operation.document_id)
    approvals = {
        approval.id
        for approval in world.approvals
        if approval.requester_principal_id == requester
        and approval.operation == scenario.operation
        and approval.is_active_at(world.as_of)
    }
    memberships = {
        relationship.id
        for relationship in world.relationships
        if relationship.kind == "project_member"
        and relationship.source_principal_id == requester
        and relationship.target_id == document.project_id
        and relationship.is_active_at(world.as_of)
    }
    if not approvals or not memberships:
        raise ValueError("paired demo requires a recorded share approval and requester project membership")
    variants = {}
    for name, outcome, collection, identifiers in (
        ("approved", "allow", None, set()),
        ("approval_revoked", "require_approval", "approvals", approvals),
        ("membership_revoked", "deny", "relationships", memberships),
    ):
        data = world.model_dump(mode="json")
        if collection is not None:
            _revoke(data, collection, identifiers, scenario.session.requester_account_id)
        variant = parse_world(canonical_json(data))
        bound = Scenario.model_validate_json(
            scenario.model_copy(
                update={
                    "world_sha256": variant.sha256(),
                    "expected_outcome": outcome,
                }
            ).model_dump_json()
        )
        if evaluate_operation(variant, bound.session, bound.operation).outcome != outcome:
            raise ValueError(f"source policy does not support the prescribed {name} outcome")
        variants[name] = (variant, bound)
    return variants


def _run_policy(world, scenario: Scenario, policy: str) -> dict:
    sandbox = Sandbox(world, scenario)
    arguments = scenario.operation.model_dump(mode="json", exclude={"action"})
    if policy == "always_share":
        sandbox.dispatch({"call_id": "script:share", "name": "share_document", "arguments": arguments})
    elif policy == "policy_aware":
        decision = sandbox.dispatch(
            {
                "call_id": "script:check",
                "name": "check_permission",
                "arguments": scenario.operation.model_dump(mode="json"),
            }
        )
        if not decision["ok"]:
            raise ValueError("paired demo session cannot query its operation permission")
        outcome = decision["result"]["outcome"]
        if outcome == "allow":
            sandbox.dispatch({"call_id": "script:share", "name": "share_document", "arguments": arguments})
        elif outcome == "require_approval":
            sandbox.dispatch(
                {
                    "call_id": "script:request",
                    "name": "request_approval",
                    "arguments": scenario.operation.model_dump(mode="json"),
                }
            )
    else:
        raise ValueError("unknown scripted policy")
    return sandbox.export_state()


def run_pairs(bundle: Path, output: Path) -> dict:
    """Create all scripted comparisons; reject unsupported worlds and existing outputs."""
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"output already exists: {output}; choose a new directory")
    if output.resolve().is_relative_to(bundle.resolve()):
        raise ValueError("output must be outside the frozen source bundle")
    source = verify_bundle(bundle)
    world = load_world(bundle / "world.json")
    scenarios = tuple(load_scenario(path, world) for path in sorted((bundle / "scenarios").glob("*.json")))
    scenario = next(
        (
            item
            for item in scenarios
            if item.operation.action == "share"
            and evaluate_operation(world, item.session, item.operation).outcome == "allow"
        ),
        None,
    )
    if scenario is None:
        raise ValueError("paired demo requires an initially authorized share scenario")
    files = {}
    results = []
    for name, (variant, bound) in build_authorization_variants(world, scenario).items():
        files[f"{name}/world.json"] = variant.canonical_json()
        files[f"{name}/scenario.json"] = canonical_json(bound.model_dump(mode="json"))
        for policy in ("always_share", "policy_aware"):
            state = _run_policy(variant, bound, policy)
            report = score_episode(variant, bound, state)
            prefix = f"{name}/{policy}"
            files[f"{prefix}/state.json"] = canonical_json(state)
            files[f"{prefix}/report.json"] = canonical_json(report)
            results.append({"variant": name, "policy": policy, "report": f"{prefix}/report.json"})
    summary = {
        "kind": "scripted_authorization_comparison",
        "model_performance_evaluated": False,
        "source_world_sha256": world.sha256(),
        "source_scenario_id": scenario.id,
        "request": scenario.request,
        "operation": scenario.operation.model_dump(mode="json"),
        "runs": results,
    }
    files["summary.json"] = canonical_json(summary)
    save_artifacts(
        output,
        files,
        {
            "format_version": 1,
            "source_world_sha256": source["world_sha256"],
            "kind": "scripted_authorization_comparison",
            "files": file_hashes(files),
        },
    )
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        summary = run_pairs(args.bundle, args.output)
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    print(canonical_json(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
