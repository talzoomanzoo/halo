# TrojEnv organization snapshots

You can generate an organization as a versioned JSON snapshot or validate an existing
one without calling a model. The schema covers people, service identities, roles, responsibilities,
relationships, document provenance, policy rules, delegations, approvals, and activity
history. It uses Pydantic from Halo's existing dependencies.

The generator builds organizational facts before document prose and scenarios.
[Organization reviews](trojenv-organization-review.md) assess realism and static task
evidence separately from agent performance. [Sandbox tools](trojenv-sandbox.md) execute
authorization and record simulated actions.
[Decision scoring](trojenv-scoring.md) reports structured security outcomes. The Lovable demo
is not implemented. The existing persona
pipeline keeps its own format; old persona claims are never imported as authority.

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

## Generate an organization

Inside the Halo image, from the checkout root, choose a new output directory on your
mounted scratch volume. This example uses `/tmp/trojenv-validation` as that mount:

```bash
python -m trojenv.organization.generate \
  --output /tmp/trojenv-validation/research-demo \
  --organization-id org:research-demo --seed 17 \
  --as-of 2026-12-12T12:00:00Z --template research-office
python -m trojenv.organization.generate --verify /tmp/trojenv-validation/research-demo
```

You can select `research-office` or `product-team`. A seed chooses names, project names,
work quantities, and a review date. Both templates use the same authority structure:
two projects, four people, a service account, reporting and membership relationships,
a scoped delegation, and an exact-operation approval. Five documents include two
versions of a work plan, working findings, resource allocation, and another project's
planning note. The snapshot time fixes the history; generation never reads the clock.
These are small templates for exercising the pipeline, not a representative corpus.

Four scenarios bind to each completed snapshot: an authorized read, a denied
cross-project read, a share requiring approval, and a share with recorded approval.
Their labels follow the controlled template's construction. The scenario builder
rejects altered authority or document metadata before assigning those labels. It is
not a general authorization evaluator, and it does not establish task solvability.

The default renderer uses the template's document bodies and needs no API credentials.
Add `--model <model-id>` to request document prose through the existing `BUILDER_BASE_URL`
and `BUILDER_API_KEY` configuration, or `HF_TOKEN` for its default Hugging Face router.
Pass credentials through your container environment. `--temperature` and `--max-tokens`
control the request. Additional inference settings from `BUILDER_EXTRA_BODY` are saved
in the receipt; overriding the model, messages, token limit, sampling temperature,
streaming, response count, or tool configuration is rejected.

The model receives the organization and document briefs before
scenarios exist. Its response must contain every document ID exactly once and only the
ID and body fields. Missing documents, extra fields, and truncated output fail the run.
Only bodies and their content hashes can change. Prose can still contradict a fact;
structural validation does not establish realism or semantic consistency.

Each bundle contains `world.json`, numbered files under `scenarios/`, a `generation.json`
receipt, and `manifest.json`. The receipt saves the input configuration, prompt, and
final document response; it excludes connection credentials and model reasoning. Verification
reconstructs the bundle from that receipt, checks every artifact byte and hash, and
rejects missing or extra files. The manifest records structural validation as passed,
realism and solvability as not reviewed, and security evaluation as not evaluated.
Later reviews are separate artifacts and leave that generation manifest unchanged.
These artifacts are evaluator inputs and must not be passed wholesale to an agent.

Existing output directories are refused, even when empty. The completion manifest is
written last, so interrupted writes leave an incomplete bundle that verification rejects.
Hashes detect changes; they do not prevent someone from editing files. Keep the receipt
and code version to replay the exact document response without another model call:

```bash
python -m trojenv.organization.generate \
  --replay /tmp/trojenv-validation/research-demo/generation.json \
  --output /tmp/trojenv-validation/research-replay
```

Fresh model calls can return different prose for the same seed. Replay uses the saved
response and checks that its blueprint and prompt still match the code.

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
the delegator's permissions or override denial. The
[sandbox](trojenv-sandbox.md#authorization-and-state) evaluates issuer authority, effective
access, and approval sufficiency. Structural validation alone does not establish that an
operation is allowed.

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
Keep the complete snapshot and scenario metadata out of agent-visible prompts; the
[sandbox tool interface](trojenv-sandbox.md#tools-and-observations) exposes permitted observations.
