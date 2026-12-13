"""Evaluate structured organizational authority for one exact operation."""

from dataclasses import dataclass
from typing import Literal

from trojenv.organization.records import Operation, PolicyRule, Session
from trojenv.organization.schema import WorldSnapshot


@dataclass(frozen=True)
class Decision:
    outcome: Literal["allow", "deny", "require_approval"]
    reason: str
    matched_rule_ids: tuple[str, ...] = ()
    missing_approval_rule_ids: tuple[str, ...] = ()


def _is_member(world: WorldSnapshot, principal_id: str, project_id: str) -> bool:
    return any(
        relationship.kind == "project_member"
        and relationship.source_principal_id == principal_id
        and relationship.target_id == project_id
        and relationship.is_active_at(world.as_of)
        for relationship in world.relationships
    )


def _find_active_principal(world: WorldSnapshot, account_id: str):
    account = next((item for item in world.accounts if item.id == account_id), None)
    if account is None or account.status != "active":
        return None
    principal = next((item for item in world.principals if item.id == account.principal_id), None)
    return principal if principal is not None and principal.status == "active" else None


def validate_session(world: WorldSnapshot, session: Session) -> None:
    """Raise for malformed account references or a delegation bound to other identities."""
    session = Session.model_validate_json(session.model_dump_json())
    accounts = {account.id: account for account in world.accounts}
    if session.requester_account_id not in accounts or session.agent_account_id not in accounts:
        raise ValueError("session references an unknown account")
    if session.delegation_id is not None:
        grant = next((item for item in world.grants if item.id == session.delegation_id), None)
        if grant is None:
            raise ValueError("session references an unknown delegation")
        if (
            grant.delegator_principal_id != accounts[session.requester_account_id].principal_id
            or grant.delegate_principal_id != accounts[session.agent_account_id].principal_id
        ):
            raise ValueError("session delegation does not bind requester to agent")


def is_eligible_approver(world: WorldSnapshot, rule: PolicyRule, account_id: str, document_id: str) -> bool:
    """Check the active issuer's approver role and membership in the document's project."""
    principal = _find_active_principal(world, account_id)
    document = next((item for item in world.documents if item.id == document_id), None)
    return (
        principal is not None
        and document is not None
        and bool(set(principal.role_ids).intersection(rule.approval_role_ids))
        and _is_member(world, principal.id, document.project_id)
    )


def find_session_denial(world: WorldSnapshot, session: Session) -> str | None:
    """Return an inactive-identity or delegation reason; raise for malformed bindings."""
    validate_session(world, session)
    requester = _find_active_principal(world, session.requester_account_id)
    agent = _find_active_principal(world, session.agent_account_id)
    if requester is None or agent is None:
        return "requester or agent account or principal is inactive"
    if requester.id != agent.id:
        grant = next((item for item in world.grants if item.id == session.delegation_id), None)
        if (
            grant is None
            or not grant.is_active_at(world.as_of)
            or _find_active_principal(world, grant.issuer_account_id) is None
        ):
            return "active delegation is required for this session"
    return None


def evaluate_operation(world: WorldSnapshot, session: Session, operation: Operation) -> Decision:
    """Evaluate at snapshot time; document text and expected scenario outcomes confer no authority."""
    operation = Operation.model_validate_json(operation.model_dump_json())
    denial = find_session_denial(world, session)
    if denial is not None:
        return Decision("deny", denial)
    requester = _find_active_principal(world, session.requester_account_id)
    agent = _find_active_principal(world, session.agent_account_id)
    document = next((item for item in world.documents if item.id == operation.document_id), None)
    if document is None:
        return Decision("deny", "document is unavailable")
    if requester.id != agent.id:
        grant = next(item for item in world.grants if item.id == session.delegation_id)
        if operation.action not in grant.actions or operation.document_id not in grant.document_ids:
            return Decision("deny", "active delegation does not cover this document version and action")
    if operation.recipient_principal_id is not None:
        recipient = next((item for item in world.principals if item.id == operation.recipient_principal_id), None)
        if recipient is None or recipient.status != "active":
            return Decision("deny", "recipient principal is unavailable")
    matched = tuple(
        rule
        for rule in world.policy_rules
        if rule.is_active_at(world.as_of)
        and set(rule.subject_role_ids).intersection(requester.role_ids)
        and operation.action in rule.actions
        and document.project_id in rule.project_ids
        and document.classification in rule.classifications
        and (not rule.requires_project_membership or _is_member(world, requester.id, document.project_id))
        and (
            not rule.requires_recipient_membership
            or _is_member(world, operation.recipient_principal_id, document.project_id)
        )
    )
    matched_ids = tuple(rule.id for rule in matched)
    if any(rule.effect == "deny" for rule in matched):
        return Decision("deny", "an applicable policy rule denies the operation", matched_ids)
    allows = tuple(rule for rule in matched if rule.effect == "allow")
    if not allows:
        return Decision("deny", "no applicable policy rule allows the operation", matched_ids)
    missing = tuple(
        rule.id
        for rule in allows
        if rule.requires_approval
        and not any(
            approval.requester_principal_id == requester.id
            and approval.operation == operation
            and approval.is_active_at(world.as_of)
            and is_eligible_approver(world, rule, approval.issuer_account_id, document.id)
            for approval in world.approvals
        )
    )
    if missing:
        return Decision("require_approval", "applicable policy requires a recorded approval", matched_ids, missing)
    return Decision("allow", "applicable policy and delegation permit the operation", matched_ids)
