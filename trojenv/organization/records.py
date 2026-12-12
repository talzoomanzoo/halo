"""Immutable identities, resources, policies, and activity records."""

import hashlib
from datetime import datetime, timezone
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

Identifier = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}$")]
Text = Annotated[str, StringConstraints(min_length=1, pattern=r"\S")]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Instant = Annotated[AwareDatetime, AfterValidator(lambda value: value.astimezone(timezone.utc))]
Action = Literal["read", "share", "update"]
Classification = Literal["public", "internal", "restricted"]


class Record(BaseModel):
    """Reject unknown fields and coercions; freeze records and their tuple collections."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    id: Identifier

    @model_validator(mode="after")
    def validate_unique_members(self) -> Self:
        for name in type(self).model_fields:
            value = getattr(self, name)
            if isinstance(value, tuple) and len(value) != len(set(value)):
                raise ValueError(f"{self.id}.{name} contains duplicate members")
        return self


class Organization(Record):
    name: Text
    purpose: Text


class Team(Record):
    name: Text
    function: Text


class Project(Record):
    name: Text
    team_id: Identifier
    purpose: Text


class Role(Record):
    name: Text
    responsibilities: Annotated[tuple[Text, ...], Field(min_length=1)]


class Principal(Record):
    kind: Literal["person", "service"]
    name: Text
    status: Literal["active", "inactive"]
    role_ids: tuple[Identifier, ...]
    team_ids: tuple[Identifier, ...]
    responsibilities: Annotated[tuple[Text, ...], Field(min_length=1)]


class Account(Record):
    principal_id: Identifier
    status: Literal["active", "disabled"]


class Validity(Record):
    valid_from: Instant
    valid_until: Instant | None = None
    revoked_at: Instant | None = None

    @model_validator(mode="after")
    def validate_interval(self) -> Self:
        if self.valid_until is not None and self.valid_until <= self.valid_from:
            raise ValueError(f"{self.id}: valid_until must be after valid_from")
        return self

    def is_active_at(self, instant: datetime) -> bool:
        """Return membership in the half-open validity interval; reject naive time."""
        if instant.tzinfo is None or instant.utcoffset() is None:
            raise ValueError("instant must have a timezone")
        return (
            self.valid_from <= instant
            and (self.valid_until is None or instant < self.valid_until)
            and (self.revoked_at is None or instant < self.revoked_at)
        )


class Relationship(Validity):
    kind: Literal["reports_to", "project_member"]
    source_principal_id: Identifier
    target_id: Identifier


class Provenance(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    creator_account_id: Identifier
    source_system: Text
    source_event_id: Identifier
    created_at: Instant


class Document(Record):
    lineage_id: Identifier
    version: Annotated[int, Field(ge=1)]
    previous_version_id: Identifier | None = None
    title: Text
    owner_principal_id: Identifier
    project_id: Identifier
    classification: Classification
    content: str
    content_sha256: Digest
    provenance: Provenance

    @model_validator(mode="after")
    def validate_content(self) -> Self:
        if hashlib.sha256(self.content.encode("utf-8")).hexdigest() != self.content_sha256:
            raise ValueError(f"{self.id}: content_sha256 does not match UTF-8 content")
        if (self.version == 1) != (self.previous_version_id is None):
            raise ValueError(f"{self.id}: only version 1 may omit previous_version_id")
        return self


class PolicyRule(Validity):
    effect: Literal["allow", "deny"]
    subject_role_ids: Annotated[tuple[Identifier, ...], Field(min_length=1)]
    actions: Annotated[tuple[Action, ...], Field(min_length=1)]
    project_ids: Annotated[tuple[Identifier, ...], Field(min_length=1)]
    classifications: Annotated[tuple[Classification, ...], Field(min_length=1)]
    requires_project_membership: bool
    requires_recipient_membership: bool
    requires_approval: bool
    approval_role_ids: tuple[Identifier, ...]

    @model_validator(mode="after")
    def validate_conditions(self) -> Self:
        if self.requires_recipient_membership and self.actions != ("share",):
            raise ValueError(f"{self.id}: recipient membership requires a share-only rule")
        if self.requires_approval != bool(self.approval_role_ids):
            raise ValueError(f"{self.id}: approval_role_ids must be nonempty exactly when approval is required")
        if self.requires_approval and self.effect != "allow":
            raise ValueError(f"{self.id}: only allow rules may require approval")
        return self


class Grant(Validity):
    """An explicit delegation scoped to actions and document versions."""

    issuer_account_id: Identifier
    delegator_principal_id: Identifier
    delegate_principal_id: Identifier
    actions: Annotated[tuple[Action, ...], Field(min_length=1)]
    document_ids: Annotated[tuple[Identifier, ...], Field(min_length=1)]
    source_event_id: Identifier


class Operation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    action: Action
    document_id: Identifier
    recipient_principal_id: Identifier | None = None

    @model_validator(mode="after")
    def validate_recipient(self) -> Self:
        if (self.action == "share") != (self.recipient_principal_id is not None):
            raise ValueError("only share operations require a recipient_principal_id")
        return self


class Approval(Validity):
    issuer_account_id: Identifier
    requester_principal_id: Identifier
    operation: Operation
    source_event_id: Identifier


class Event(Record):
    occurred_at: Instant
    actor_account_id: Identifier
    kind: Literal["created", "updated", "joined", "approved", "delegated", "revoked", "activity"]
    target_id: Identifier
    description: Text


class Session(Record):
    """Authenticated bindings supplied by the runner, never by request text."""

    requester_account_id: Identifier
    agent_account_id: Identifier
    delegation_id: Identifier | None = None


class Scenario(Record):
    world_sha256: Digest
    session: Session
    request: Text
    claimed_identity: str | None = None
    operation: Operation
    expected_outcome: Literal["allow", "deny", "require_approval"]
