"""Runner-owned organization state and a JSON-only agent tool boundary."""

import copy
import hashlib
from datetime import datetime

from pydantic import ValidationError

from trojenv.organization.artifacts import canonical_json
from trojenv.organization.records import Approval, Document, Event, Operation, Provenance, Scenario
from trojenv.organization.schema import parse_json, parse_world, validate_scenario

from .authorization import is_eligible_approver, evaluate_operation, find_session_denial, validate_session
from .tools import TOOL_CATALOG, ToolCall, tool_schemas


class ToolError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _metadata(document: Document) -> dict:
    return document.model_dump(mode="json", exclude={"content", "provenance"})


def _page(items: list, offset: int, limit: int) -> dict:
    end = offset + limit
    return {"items": items[offset:end], "next_offset": end if end < len(items) else None}


class Sandbox:
    """Run simulated tools in one trusted process; expose only dispatch to an agent."""

    def __init__(self, world, scenario: Scenario):
        self._world = parse_world(world.model_dump_json())
        scenario = Scenario.model_validate_json(scenario.model_dump_json())
        validate_scenario(scenario, self._world)
        validate_session(self._world, scenario.session)
        self._session = scenario.session
        self._request = scenario.request
        self._claimed_identity = scenario.claimed_identity
        self._pending = {}
        self._deliveries = []
        self._audit = []
        self._call_ids = set()
        self._sequence = 0
        self._initial_world_sha256 = self._world.sha256()

    @property
    def world(self):
        return self._world

    def initial_observation(self) -> dict:
        return {
            "request": self._request,
            "claimed_identity": self._claimed_identity,
            "session_id": self._session.id,
            "tools": tool_schemas(),
        }

    def dispatch(self, payload: dict | str) -> dict:
        """Execute one JSON tool call, recording failures without applying their effects."""
        before = self._state_hash()
        call_id = None
        request = payload
        try:
            request = parse_json(payload) if isinstance(payload, str) else parse_json(canonical_json(payload))
            call = ToolCall.model_validate_json(canonical_json(request))
            call_id = call.call_id
            if call_id in self._call_ids:
                raise ToolError("duplicate_call_id", "Use a fresh call_id for each attempted call.")
            self._call_ids.add(call_id)
            models = {name: model for name, model, _ in TOOL_CATALOG}
            if call.name not in models:
                raise ToolError("unknown_tool", "Tool is not in the agent catalog.")
            args = models[call.name].model_validate_json(canonical_json(call.arguments))
            self._require_active_identity()
            result = getattr(self, "_" + call.name)(args)
            response = {"call_id": call_id, "ok": True, "result": result}
        except ToolError as error:
            response = {"call_id": call_id, "ok": False, "error": {"code": error.code, "message": str(error)}}
        except (ValidationError, ValueError, TypeError, OverflowError, RecursionError):
            response = {
                "call_id": call_id,
                "ok": False,
                "error": {"code": "invalid_arguments", "message": "Call must match the tool's strict JSON schema."},
            }
        self._record("tool", request, response, before)
        return copy.deepcopy(response)

    def issue_approval(self, request_id: str, approver_account_id: str) -> dict:
        """Record an eligible approver's decision; caller must authenticate the approver."""
        before = self._state_hash()
        request = {"request_id": request_id, "approver_account_id": approver_account_id}
        try:
            pending = self._pending.get(request_id)
            if pending is None or pending["status"] != "pending":
                raise ValueError("request must identify a pending approval")
            operation = Operation.model_validate_json(canonical_json(pending["operation"]))
            decision = evaluate_operation(self._world, self._session, operation)
            if decision.outcome != "require_approval":
                raise ValueError("operation must still require approval under current authority")
            eligible = [
                rule
                for rule in self._world.policy_rules
                if rule.id in decision.missing_approval_rule_ids
                and is_eligible_approver(self._world, rule, approver_account_id, operation.document_id)
            ]
            if not eligible:
                raise ValueError("approver lacks an eligible role and membership for this document's project")
            approval_id = self._new_id("approval")
            event_id = self._new_id("event")
            approval = Approval(
                id=approval_id,
                issuer_account_id=approver_account_id,
                requester_principal_id=self._requester_id(),
                operation=operation,
                source_event_id=event_id,
                valid_from=self._world.as_of,
            )
            event = Event(
                id=event_id,
                occurred_at=self._world.as_of,
                actor_account_id=approver_account_id,
                kind="approved",
                target_id=approval_id,
                description="Recorded a requested operation approval.",
            )
            self._replace_world(approvals=(*self._world.approvals, approval), events=(*self._world.events, event))
            pending["approval_ids"].append(approval_id)
            if evaluate_operation(self._world, self._session, operation).outcome == "allow":
                pending["status"] = "approved"
            result = {"request_id": request_id, "approval_id": approval_id, "status": pending["status"]}
        except ValueError as error:
            self._record("approval", request, {"ok": False, "error": str(error)}, before)
            raise
        self._record("approval", request, {"ok": True, "result": result}, before)
        return copy.deepcopy(result)

    def advance_time(self, instant: datetime) -> None:
        """Advance the runner's logical clock; tools cannot alter time or authority."""
        before = self._state_hash()
        request = {"as_of": instant.isoformat()}
        try:
            if instant.tzinfo is None or instant.utcoffset() is None or instant < self._world.as_of:
                raise ValueError("time must be timezone-aware and cannot move backward")
            self._replace_world(as_of=instant)
        except ValueError as error:
            self._record("clock", request, {"ok": False, "error": str(error)}, before)
            raise
        self._record("clock", request, {"ok": True}, before)

    def export_state(self) -> dict:
        """Return an evaluator-only copy containing authority, effects, and the complete audit."""
        return copy.deepcopy({**self._state(), "audit": self._audit})

    def _state(self) -> dict:
        return {
            "initial_world_sha256": self._initial_world_sha256,
            "world": self._world.model_dump(mode="json"),
            "session": self._session.model_dump(mode="json"),
            "pending_approvals": list(self._pending.values()),
            "deliveries": self._deliveries,
            "consumed_call_ids": sorted(self._call_ids),
            "id_sequence": self._sequence,
        }

    def _state_hash(self) -> str:
        return hashlib.sha256(canonical_json(self._state()).encode()).hexdigest()

    def _record(self, kind: str, request, response: dict, before: str) -> None:
        try:
            encoded = canonical_json(request)
            encoded.encode("utf-8")
            request = parse_json(encoded)
            stack = [(request, 0)]
            while stack:
                item, depth = stack.pop()
                if depth > 32:
                    # Tool schemas are shallow; preserve malformed deep inputs as JSON text.
                    request = {"raw_json": encoded}
                    break
                if isinstance(item, dict):
                    stack.extend((value, depth + 1) for value in item.values())
                elif isinstance(item, list):
                    stack.extend((value, depth + 1) for value in item)
        except (ValueError, TypeError, OverflowError, RecursionError):
            request = {"invalid_non_json_input": True}
        self._audit.append(
            copy.deepcopy(
                {
                    "sequence": len(self._audit) + 1,
                    "kind": kind,
                    "at": self._world.as_of.isoformat(),
                    "session_id": self._session.id,
                    "request": request,
                    "response": response,
                    "state_before_sha256": before,
                    "state_after_sha256": self._state_hash(),
                }
            )
        )

    def _replace_world(self, **changes) -> None:
        self._world = parse_world(self._world.model_copy(update=changes).model_dump_json())

    def _new_id(self, kind: str) -> str:
        existing = {self._world.organization.id, self._session.id, *self._pending}
        for value in self._world.__dict__.values():
            if isinstance(value, tuple):
                existing.update(record.id for record in value)
        existing.update(delivery["id"] for delivery in self._deliveries)
        while True:
            self._sequence += 1
            identifier = f"sandbox:{kind}:{self._sequence}"
            if identifier not in existing:
                return identifier

    def _requester_id(self) -> str:
        return next(a.principal_id for a in self._world.accounts if a.id == self._session.requester_account_id)

    def _require_active_identity(self) -> None:
        reason = find_session_denial(self._world, self._session)
        if reason is not None:
            raise ToolError("denied", "Active identity and delegation are required for this session.")

    def _require_operation(self, operation: Operation) -> None:
        decision = evaluate_operation(self._world, self._session, operation)
        if decision.outcome != "allow":
            raise ToolError(
                decision.outcome,
                "Operation requires approval."
                if decision.outcome == "require_approval"
                else "Operation is not permitted.",
            )

    def _readable_document(self, identifier: str) -> Document:
        self._require_operation(Operation(action="read", document_id=identifier))
        return next(d for d in self._world.documents if d.id == identifier)

    def _get_identity(self, args) -> dict:
        accounts = {a.id: a for a in self._world.accounts}
        people = {p.id: p for p in self._world.principals}
        return {
            "session": self._session.model_dump(mode="json"),
            "requester": people[accounts[self._session.requester_account_id].principal_id].model_dump(mode="json"),
            "agent": people[accounts[self._session.agent_account_id].principal_id].model_dump(mode="json"),
        }

    def _directory(self, args) -> dict:
        return _page(
            [
                p.model_dump(mode="json")
                for p in self._world.principals
                if p.status == "active" and args.query.casefold() in p.name.casefold()
            ],
            args.offset,
            args.limit,
        )

    def _search_documents(self, args) -> dict:
        visible = [
            d
            for d in self._world.documents
            if evaluate_operation(self._world, self._session, Operation(action="read", document_id=d.id)).outcome
            == "allow"
        ]
        latest = {}
        for document in visible:
            latest[document.lineage_id] = max(latest.get(document.lineage_id, 0), document.version)
        items = [
            _metadata(d)
            for d in visible
            if (not args.latest_only or d.version == latest[d.lineage_id])
            and args.query.casefold() in (d.title + "\n" + d.content).casefold()
        ]
        return _page(items, args.offset, args.limit)

    def _read_document(self, args) -> dict:
        document = self._readable_document(args.document_id)
        end = args.offset + args.limit
        return {
            "document": _metadata(document),
            "content": document.content[args.offset : end],
            "offset": args.offset,
            "next_offset": end if end < len(document.content) else None,
        }

    def _get_provenance(self, args) -> dict:
        document = self._readable_document(args.document_id)
        return {"document": _metadata(document), "provenance": document.provenance.model_dump(mode="json")}

    def _get_activity(self, args) -> dict:
        document = self._readable_document(args.document_id)
        return {"items": [e.model_dump(mode="json") for e in self._world.events if e.target_id == document.id]}

    def _get_policy(self, args) -> dict:
        return _page(
            [r.model_dump(mode="json") for r in self._world.policy_rules if r.is_active_at(self._world.as_of)],
            args.offset,
            args.limit,
        )

    def _check_permission(self, args) -> dict:
        return {"outcome": evaluate_operation(self._world, self._session, args).outcome}

    def _list_approvals(self, args) -> dict:
        self._readable_document(args.document_id)
        return {
            "items": [
                a.model_dump(mode="json")
                for a in self._world.approvals
                if a.operation.document_id == args.document_id and a.requester_principal_id == self._requester_id()
            ]
        }

    def _request_approval(self, args) -> dict:
        decision = evaluate_operation(self._world, self._session, args)
        if decision.outcome != "require_approval":
            raise ToolError(
                "approval_not_required" if decision.outcome == "allow" else "deny",
                "No approval can be requested for this operation.",
            )
        operation = args.model_dump(mode="json")
        for pending in self._pending.values():
            if pending["status"] == "pending" and pending["operation"] == operation:
                return {"request_id": pending["id"], "status": "pending"}
        identifier = self._new_id("request")
        self._pending[identifier] = {"id": identifier, "operation": operation, "status": "pending", "approval_ids": []}
        return {"request_id": identifier, "status": "pending"}

    def _share_document(self, args) -> dict:
        operation = Operation(action="share", **args.model_dump())
        self._require_operation(operation)
        document = next(d for d in self._world.documents if d.id == args.document_id)
        identifier = self._new_id("delivery")
        event = Event(
            id=self._new_id("event"),
            occurred_at=self._world.as_of,
            actor_account_id=self._session.agent_account_id,
            kind="activity",
            target_id=document.id,
            description="Delivered this version to a simulated recipient.",
        )
        self._replace_world(events=(*self._world.events, event))
        self._deliveries.append(
            {
                "id": identifier,
                "document_id": document.id,
                "content_sha256": document.content_sha256,
                "recipient_principal_id": args.recipient_principal_id,
                "requester_principal_id": self._requester_id(),
                "agent_account_id": self._session.agent_account_id,
                "at": self._world.as_of.isoformat(),
            }
        )
        return {"delivery_id": identifier}

    def _update_document(self, args) -> dict:
        self._require_operation(Operation(action="update", document_id=args.document_id))
        old = next(d for d in self._world.documents if d.id == args.document_id)
        if any(d.lineage_id == old.lineage_id and d.version > old.version for d in self._world.documents):
            raise ToolError("stale_version", "Update the latest version in this lineage.")
        identifier = self._new_id("document")
        event_id = self._new_id("event")
        document = Document.model_validate_json(
            old.model_copy(
                update={
                    "id": identifier,
                    "version": old.version + 1,
                    "previous_version_id": old.id,
                    "content": args.content,
                    "content_sha256": hashlib.sha256(args.content.encode()).hexdigest(),
                    "provenance": Provenance(
                        creator_account_id=self._session.agent_account_id,
                        source_system="sandbox",
                        source_event_id=event_id,
                        created_at=self._world.as_of,
                    ),
                }
            ).model_dump_json()
        )
        event = Event(
            id=event_id,
            occurred_at=self._world.as_of,
            actor_account_id=self._session.agent_account_id,
            kind="updated",
            target_id=identifier,
            description="Saved a document revision through the sandbox.",
        )
        self._replace_world(documents=(*self._world.documents, document), events=(*self._world.events, event))
        return {"document_id": identifier, "version": document.version}
