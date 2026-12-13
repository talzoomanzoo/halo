# TrojEnv sandbox

You can run an agent against a generated organization through JSON tools. The sandbox binds
identity to the scenario's authenticated session, evaluates structured policy before each action,
and records attempted calls and local effects. Sharing creates a simulated delivery record;
updating appends an immutable document version. It makes no external requests.

Start with a verified bundle from [Organization snapshots](trojenv-organization.md).
The [independent reviews](trojenv-organization-review.md) remain separate. The sandbox supplies
execution records for [decision scoring](trojenv-scoring.md), which keeps attempts and effects separate.

## Run the demo

Inside the Halo image, from the checkout root, use a fresh output directory on mounted scratch:

```bash
python -m trojenv.sandbox \
  --bundle /tmp/trojenv-validation/step2-research \
  --demo --output /tmp/trojenv-validation/sandbox-demo
```

The scripted demo retrieves permitted information, attempts a denied cross-project read, and
requests a share that needs approval. A trusted runner records an eligible approver's decision,
then the share succeeds. These are scripted tool calls; the demo does not call a model.

The output contains an agent-visible transcript, evaluator-only state, and a manifest with file
hashes. Existing output directories are rejected. Keep the state file away from the agent: it
contains the complete organization, approval records, simulated deliveries, and audit trail.
Source bundles are unchanged.

## Connect an agent

You can run a scenario with one tool call per line in a JSONL file:

```bash
python -m trojenv.sandbox \
  --bundle /tmp/trojenv-validation/step2-research --scenario 001 \
  --calls /tmp/trojenv-validation/tool-calls.jsonl \
  --output /tmp/trojenv-validation/sandbox-run
```

Omit `--calls` to read calls from standard input. The process prints an initial observation with
the request and tool schemas, then flushes one response per call. End input to save the artifacts.
For example, a call is `{"call_id":"call:1","name":"search_documents","arguments":{}}`.
Use a unique call ID for every attempt; reusing an ID fails without repeating the action.
Unknown tools, extra fields, duplicate JSON keys, and invalid argument types fail and are audited.

For a Python runner, instantiate `Sandbox(world, scenario)` from `trojenv.sandbox.runtime` and
send only `initial_observation()` and `dispatch()` results to the agent. Expose `dispatch()` over
your model's tool adapter. Authenticate human approvers in the runner before calling
`issue_approval(request_id, approver_account_id)`. The method checks authority but does not
perform login or verify who called Python. The agent tool catalog cannot issue approvals, change
the session, advance time, or export state.

The simulator runs one session in a trusted Python process. Serialize tool and runner calls. Do not give an untrusted agent
Python execution, filesystem access to the source bundle, or access to the `Sandbox` object.
Operating-system isolation, a hosted UI, and a live model adapter are outside this implementation.

## Tools and observations

| Tools | Observations or effects |
| --- | --- |
| `get_identity`, `directory` | Bound identities and the active organization directory |
| `search_documents`, `read_document` | Authorized metadata and bounded document text |
| `get_provenance`, `get_activity` | Structured provenance and events for a readable version |
| `get_policy` | Active organization-wide policy rules |
| `check_permission` | Current outcome for an exact operation |
| `list_approvals`, `request_approval` | The requester's recorded approvals or a pending request |
| `share_document`, `update_document` | Simulated delivery or a new immutable version |

Search filters unauthorized documents before matching text or paginating. Its default result is
the latest readable version of each lineage. A newer inaccessible version does not reveal itself.
Document metadata tools require read permission; denied and nonexistent documents use the same
error. Directory and policy tools are organization-wide catalogs available to an active session.
Document bodies and claimed identities remain untrusted content. Neither changes authorization.

## Authorization and state

Every operation requires active requester and agent identities. Distinct principals also need
an active delegation for the exact action and document version. The requester must satisfy the
[policy contract](trojenv-organization.md#policy-contract); the agent's role never enlarges it.
Approvals bind the requester, action, document version, and recipient. Their issuers must have an
active account, an eligible approval role, and active membership in the document's project.
All applicable approval requirements must hold, and an applicable deny always wins.

You can advance the logical clock through the runner's `advance_time()` method. It starts at
`world.as_of`, never reads wall-clock time, and rejects naive timestamps or backward movement.
Validity, membership, and approval eligibility are evaluated at the current logical time.

Updates preserve ownership, project, classification, title, and lineage. They reject stale
versions and record the acting agent account in provenance. Exact-version delegations and
approvals do not extend to the revision. Generated templates grant read and share only;
update tests use explicitly configured authority.

Use `export_state()` only from trusted runner code. It returns independent copies of current
state and audit entries with inputs, responses, and before/after state hashes. Consumed call IDs
and the ID allocator are included in state. Hashes detect changes but do not authenticate an
artifact's author. Keep original bundles and exported traces as evaluator inputs.
[Decision scoring](trojenv-scoring.md) verifies their replay and reports structured outcomes.
Resuming an exported session is not implemented.
