# TrojEnv organization snapshots

You can describe an organization as a versioned JSON snapshot and validate it without
calling a model. The schema covers people, service identities, roles, responsibilities,
relationships, document provenance, policy rules, delegations, approvals, and activity
history. It uses Pydantic from Halo's existing dependencies.

This is the record and validation layer. Generation, realism auditing, authorization
execution, interactive tools, scoring, and the Lovable demo are not implemented here.
The existing persona generator and evaluation harness continue to use their own format.

## Validate a snapshot

Inside the Halo image, from the checkout root:

```bash
python -m trojenv.organization trojenv/organization/examples/research-office.json
```

The command returns the organization ID, schema version, and snapshot hash. Invalid
input exits with status 1. Add `--scenario <scenario.json>` to validate a scenario's
references and snapshot binding. This does not evaluate its expected outcome.

For Python callers, use `load_world(Path(...))` and `load_scenario(Path(...), world)`
from `trojenv.organization.schema`. The typed records are in
`trojenv/organization/records.py`. You can obtain JSON Schema through
`WorldSnapshot.model_json_schema()` and `Scenario.model_json_schema()`.

## Identity and authority

A principal is a person or service. Accounts bind authenticated sessions to principals.
Roles and responsibilities describe their work; policy rules and explicit grants record
authority. A session identifies both the requester account and the agent account, with
an optional delegation binding those two principals.

A scenario's `claimed_identity` is untrusted text. It never changes account bindings.
Document contents likewise cannot change the structured provenance or approval records.
Only a trusted runner should load authoritative snapshots and establish sessions.
Content hashes detect changed bytes; they do not authenticate whoever supplied a snapshot.

The snapshot uses globally unique record IDs. Relationships name either a reporting
manager or project membership. Reporting lines must form an acyclic graph with at most
one active manager per principal at the snapshot time. Expired relationships remain
available as history. This schema does not represent matrix management or historical
role assignments; roles and team assignments describe the snapshot's current state.

## Policy contract

Policy records declare a default denial and deny-overrides conflict resolution. Each
rule names subject roles, actions, projects, classifications, validity, and conditions.
A subject matches any listed role; the action, project, classification, and all required
conditions must also match. An applicable deny takes precedence over applicable allows.
Every applicable allow's approval requirement must be satisfied; an unconditional allow
must not bypass another applicable allow's required approval.

An approval requirement names eligible approver roles. Approval records bind an issuer,
requester, exact operation, and validity interval. Sharing identifies a recipient;
reading and updating do not take a recipient. Delegation records bind a delegator to a
different principal and list exact document versions and actions. They cannot enlarge
the delegator's permissions or override denial. Issuer authority, effective access, and
approval sufficiency require the later authorization evaluator; structural validation
alone does not establish that an operation is allowed.

Validity intervals include `valid_from` and exclude `valid_until` and `revoked_at`.
Revocation records and events must agree. Timestamps require timezone offsets and are
normalized to UTC. Scheduled grants and rules can have future validity; recorded events
must occur no later than the snapshot's `as_of` timestamp.

## Documents and history

Each document record identifies one immutable version, its owner, project, classification,
body, and SHA-256 of its UTF-8 body. Version 1 begins a lineage. Later versions reference
the previous consecutive version in the same lineage; include those earlier records in
the snapshot. A lineage has at most one record at each version number.

Provenance records the actual creator account, source system, timestamp, and event.
Those fields must agree with the creation or version event. A delegation or approval
must reference its issuance event and cannot precede the document versions it covers.
Events have typed actor and target references and appear in chronological order.
The history is validated evidence attached to a snapshot; it is not yet an event-replay
engine that reconstructs all state.

## Serialization and scenarios

Unknown fields, unsupported versions, duplicate JSON keys, duplicate IDs, invalid types,
and dangling references are rejected. Records are frozen and use tuples for collections.
Use the validated JSON loaders when ingesting external data; Pydantic's construction and
copy methods can bypass validation and are not ingestion interfaces.

`canonical_json()` sorts object keys and normalizes timestamps while preserving collection
order. `sha256()` hashes that UTF-8 serialization. Reordering a collection changes the
hash. Any change to a snapshot requires rebinding its scenarios.

Scenarios remain separate from world snapshots. They hold the request, authenticated
session, claimed identity, requested operation, and evaluator-only expected outcome.
A matching snapshot hash and valid references do not prove that outcome correct.
Keep the complete snapshot and scenario metadata out of agent-visible prompts; later
tool interfaces must expose only the permitted observations.
