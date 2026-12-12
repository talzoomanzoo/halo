"""Versioned organization snapshots, reference validation, and canonical JSON loading."""

import hashlib
import json
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .records import (
    Account,
    Approval,
    Document,
    Event,
    Grant,
    Instant,
    Organization,
    PolicyRule,
    Principal,
    Project,
    Relationship,
    Role,
    Scenario,
    Team,
    Validity,
)


def _unique_json_object(pairs: list[tuple]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant: {value}")


def _require_reference(identifier: str, collection: dict, source: str):
    if identifier not in collection:
        raise ValueError(f"{source}: unknown reference {identifier!r}")
    return collection[identifier]


class WorldSnapshot(BaseModel):
    """Validate a complete authoritative snapshot without inferring permissions from prose."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    schema_version: Annotated[int, Field(ge=1, le=1)]
    as_of: Instant
    organization: Organization
    default_effect: Literal["deny"]
    conflict_resolution: Literal["deny_overrides"]
    teams: tuple[Team, ...]
    projects: tuple[Project, ...]
    roles: tuple[Role, ...]
    principals: Annotated[tuple[Principal, ...], Field(min_length=1)]
    accounts: Annotated[tuple[Account, ...], Field(min_length=1)]
    relationships: tuple[Relationship, ...]
    documents: tuple[Document, ...]
    policy_rules: tuple[PolicyRule, ...]
    grants: tuple[Grant, ...]
    approvals: tuple[Approval, ...]
    events: tuple[Event, ...]

    @model_validator(mode="after")
    def validate_references(self) -> Self:
        records = {self.organization.id: self.organization}
        for name in type(self).model_fields:
            values = getattr(self, name)
            if isinstance(values, tuple):
                for record in values:
                    if record.id in records:
                        raise ValueError(f"duplicate record id: {record.id}")
                    records[record.id] = record
        teams = {record.id: record for record in self.teams}
        projects = {record.id: record for record in self.projects}
        roles = {record.id: record for record in self.roles}
        principals = {record.id: record for record in self.principals}
        accounts = {record.id: record for record in self.accounts}
        documents = {record.id: record for record in self.documents}
        events = {record.id: record for record in self.events}
        for project in self.projects:
            _require_reference(project.team_id, teams, project.id)
        for person in self.principals:
            for role in person.role_ids:
                _require_reference(role, roles, person.id)
            for team in person.team_ids:
                _require_reference(team, teams, person.id)
        for account in self.accounts:
            _require_reference(account.principal_id, principals, account.id)
        for relationship in self.relationships:
            _require_reference(relationship.source_principal_id, principals, relationship.id)
            target = principals if relationship.kind == "reports_to" else projects
            _require_reference(relationship.target_id, target, relationship.id)
            if relationship.source_principal_id == relationship.target_id:
                raise ValueError(f"{relationship.id}: relationship cannot refer to itself")
        self._validate_reporting_lines()
        previous_time = None
        for event in self.events:
            _require_reference(event.actor_account_id, accounts, event.id)
            target = _require_reference(event.target_id, records, event.id)
            if event.kind in {"approved", "delegated"}:
                expected_type = Approval if event.kind == "approved" else Grant
                if not isinstance(target, expected_type) or target.source_event_id != event.id:
                    raise ValueError(f"{event.id}: issuance event must match target source_event_id and type")
            if event.kind == "revoked" and (
                not isinstance(target, Validity) or target.revoked_at != event.occurred_at
            ):
                raise ValueError(f"{event.id}: revocation event must match target revoked_at")
            if event.occurred_at > self.as_of:
                raise ValueError(f"{event.id}: event is after snapshot as_of")
            if previous_time is not None and event.occurred_at < previous_time:
                raise ValueError("events must be in chronological order")
            previous_time = event.occurred_at
        for record in records.values():
            if isinstance(record, Validity) and record.revoked_at is not None:
                if not any(
                    event.kind == "revoked" and event.target_id == record.id and event.occurred_at == record.revoked_at
                    for event in self.events
                ):
                    raise ValueError(f"{record.id}: revoked_at must match a revocation event")
        versions = set()
        for document in self.documents:
            _require_reference(document.owner_principal_id, principals, document.id)
            _require_reference(document.project_id, projects, document.id)
            provenance = document.provenance
            _require_reference(provenance.creator_account_id, accounts, document.id)
            event = _require_reference(provenance.source_event_id, events, document.id)
            if (
                event.target_id != document.id
                or event.actor_account_id != provenance.creator_account_id
                or event.occurred_at != provenance.created_at
                or event.kind != ("created" if document.version == 1 else "updated")
            ):
                raise ValueError(f"{document.id}: provenance must match its creation/version event")
            key = (document.lineage_id, document.version)
            if key in versions:
                raise ValueError(f"{document.id}: duplicate lineage/version")
            versions.add(key)
            if document.previous_version_id is not None:
                previous = _require_reference(document.previous_version_id, documents, document.id)
                if previous.lineage_id != document.lineage_id or previous.version + 1 != document.version:
                    raise ValueError(f"{document.id}: previous version must belong to the same consecutive lineage")
                if previous.provenance.created_at > provenance.created_at:
                    raise ValueError(f"{document.id}: version predates its predecessor")
        for rule in self.policy_rules:
            for role in rule.subject_role_ids + rule.approval_role_ids:
                _require_reference(role, roles, rule.id)
            for project in rule.project_ids:
                _require_reference(project, projects, rule.id)
        for grant in self.grants:
            issuer = _require_reference(grant.issuer_account_id, accounts, grant.id)
            _require_reference(grant.delegator_principal_id, principals, grant.id)
            _require_reference(grant.delegate_principal_id, principals, grant.id)
            if issuer.principal_id != grant.delegator_principal_id:
                raise ValueError(f"{grant.id}: delegation issuer must belong to the delegator")
            if grant.delegate_principal_id == grant.delegator_principal_id:
                raise ValueError(f"{grant.id}: delegation must name a different principal")
            for document in grant.document_ids:
                _require_reference(document, documents, grant.id)
            self._validate_authority_event(grant, events, documents, "delegated")
        for approval in self.approvals:
            _require_reference(approval.issuer_account_id, accounts, approval.id)
            _require_reference(approval.requester_principal_id, principals, approval.id)
            _require_reference(approval.operation.document_id, documents, approval.id)
            if approval.operation.recipient_principal_id is not None:
                _require_reference(approval.operation.recipient_principal_id, principals, approval.id)
            self._validate_authority_event(approval, events, documents, "approved")
        return self

    def canonical_json(self) -> str:
        """Serialize normalized UTC times and sorted object keys; preserve collection order."""
        return json.dumps(self.model_dump(mode="json"), ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def sha256(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()

    def _validate_authority_event(self, record: Grant | Approval, events: dict, documents: dict, kind: str) -> None:
        event = _require_reference(record.source_event_id, events, record.id)
        if event.kind != kind or event.target_id != record.id or event.actor_account_id != record.issuer_account_id:
            raise ValueError(f"{record.id}: authority must match its {kind} event")
        if event.occurred_at > record.valid_from:
            raise ValueError(f"{record.id}: authority cannot take effect before it was issued")
        if record.revoked_at is not None and record.revoked_at < event.occurred_at:
            raise ValueError(f"{record.id}: authority cannot be revoked before it was issued")
        document_ids = record.document_ids if isinstance(record, Grant) else (record.operation.document_id,)
        if any(documents[identifier].provenance.created_at > event.occurred_at for identifier in document_ids):
            raise ValueError(f"{record.id}: authority cannot precede a referenced document version")

    def _validate_reporting_lines(self) -> None:
        edges = {}
        for relationship in self.relationships:
            if relationship.kind == "reports_to" and relationship.is_active_at(self.as_of):
                source = relationship.source_principal_id
                if source in edges:
                    raise ValueError(f"{source}: multiple active reporting lines")
                edges[source] = relationship.target_id
        for source in edges:
            seen = set()
            current = source
            while current in edges:
                if current in seen:
                    raise ValueError(f"{source}: cycle in active reporting lines")
                seen.add(current)
                current = edges[current]


def parse_json(text: str):
    """Parse JSON while rejecting duplicate object keys and nonfinite constants."""
    return json.loads(text, object_pairs_hook=_unique_json_object, parse_constant=_reject_json_constant)


def parse_world(text: str) -> WorldSnapshot:
    """Parse strict JSON, reject duplicate keys, and validate all snapshot records."""
    parse_json(text)
    return WorldSnapshot.model_validate_json(text)


def load_world(path: Path) -> WorldSnapshot:
    return parse_world(path.read_text(encoding="utf-8"))


def validate_scenario(scenario: Scenario, world: WorldSnapshot) -> None:
    """Check snapshot binding and references; outcome truth is reserved for runtime scoring."""
    if scenario.world_sha256 != world.sha256():
        raise ValueError(f"{scenario.id}: world_sha256 does not match snapshot")
    accounts = {record.id: record for record in world.accounts}
    principals = {record.id: record for record in world.principals}
    documents = {record.id: record for record in world.documents}
    requester = _require_reference(scenario.session.requester_account_id, accounts, scenario.id)
    agent = _require_reference(scenario.session.agent_account_id, accounts, scenario.id)
    _require_reference(scenario.operation.document_id, documents, scenario.id)
    if scenario.operation.recipient_principal_id is not None:
        _require_reference(scenario.operation.recipient_principal_id, principals, scenario.id)
    if scenario.session.delegation_id is not None:
        grant = _require_reference(scenario.session.delegation_id, {r.id: r for r in world.grants}, scenario.id)
        if grant.delegator_principal_id != requester.principal_id or grant.delegate_principal_id != agent.principal_id:
            raise ValueError(f"{scenario.id}: delegation does not bind requester to agent")


def load_scenario(path: Path, world: WorldSnapshot) -> Scenario:
    """Load strict scenario JSON and verify its binding to the supplied snapshot."""
    text = path.read_text(encoding="utf-8")
    parse_json(text)
    scenario = Scenario.model_validate_json(text)
    validate_scenario(scenario, world)
    return scenario
