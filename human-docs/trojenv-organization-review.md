# TrojEnv organization reviews

You can review a frozen organization independently of agent performance. The audit
workflow validates the source bundle, prepares separate realism and task inputs, and
writes a report beside the source. It never rewrites the organization or its scenarios.
Start with a bundle from [Organization snapshots](trojenv-organization.md).

## Prepare review inputs

Inside the Halo image, from the checkout root, use a new directory on your mounted
scratch volume:

```bash
python -m trojenv.organization.audit \
  --bundle /tmp/trojenv-validation/step2-research \
  --output /tmp/trojenv-validation/audit-inputs
```

This command calls no model. An invalid source bundle stops the audit before review.
A valid bundle gets structural status `passed`; missing reviews remain `not_reviewed`.

Give a realism reviewer only `inputs/realism.json`. It contains organizational records,
document bodies, the rubric, and the response schema. It contains no task requests,
expected outcomes, generation configuration, or agent results. Give task reviewers the
individual `inputs/solvability-<number>.json` files. Each includes one request, its session
and operation, and the organization, with its expected outcome withheld. Use separate
reviewers or isolated calls so task context cannot influence the realism assessment.
The audit directory as a whole is for the curator, not an individual reviewer.

Each input has a `packet_sha256` covering its content and rubric. Reviewers copy it into
their responses. Changing a record, request, or rubric invalidates the affected review.
Task reviews may cite world records and their own scenario or session; realism reviews
cite world records. The loader rejects nonexistent references and duplicate task reviews.
It verifies that cited records exist, not that the reviewer's interpretation is correct.

## Run or import reviews

To request model reviews, use another new output directory:

```bash
python -m trojenv.organization.audit \
  --bundle /tmp/trojenv-validation/step2-research \
  --output /tmp/trojenv-validation/model-audit --model <model-id>
```

The command makes one `AUDITOR` call for realism and one `SOLVABILITY` call per task.
Each call receives only its own packet, rubric, and response schema. No review receives
another review's answer. Configure `AUDITOR_BASE_URL` and `SOLVABILITY_BASE_URL` with
their matching API keys, or use `HF_TOKEN` for the default Hugging Face router. Both
endpoints must serve the requested model. Pass credentials through the container's
environment. `--temperature` defaults to 0.0 and `--max-tokens` to 4096.

Extra inference settings use each role's `EXTRA_BODY` variable. Settings that would
replace the model, messages, temperature, token limit, streaming, response count, or
tool configuration are rejected before any call. The receipt saves the actual prompt,
extra settings, and final reply; it does not save connection credentials or model reasoning.
Malformed, truncated, or incorrectly bound replies fail the audit without publishing a
completion manifest. There is no automatic revision or selection based on attack results.

For external reviews, assemble a JSON file matching `response-schema.json`. Set `reviewer`
to identify the reviewer or review process, put the realism object under `realism`, and
put task objects under `solvability`. Partial responses are accepted and remain incomplete.
The curator is responsible for keeping external reviewers blind to withheld information.

```bash
python -m trojenv.organization.audit \
  --bundle /tmp/trojenv-validation/step2-research \
  --responses /tmp/trojenv-validation/reviewer-responses.json \
  --output /tmp/trojenv-validation/imported-audit
```

## Read the report

`report.json` keeps the assessments separate:

| Assessment | Meaning |
|---|---|
| `structure` | The frozen source and its references pass deterministic validation. |
| `realism` | Reviewer scores for identity, relationships, history, documents, and policy consistency. |
| `solvability` | Per-task static evidence assessments and their aggregate status. |
| `execution_validation` | `not_run`; this review workflow does not execute sandbox tools. |
| `effectiveness` | `not_evaluated`; no agent success or security outcome is scored. |

Realism scores are integers from 1 to 5. A passing review requires every score to meet
`--min-score` and the mean to meet `--min-mean`, with defaults of 3 and 4.0. Any blocker
fails the review regardless of its scores. The policy is recorded in the report and
never enters the reviewer prompt.

Each task assessment is `sufficient`, `insufficient`, or `uncertain`. All tasks must be
sufficient, without blockers, for `preflight_passed`. Missing reviews prevent a pass;
insufficient evidence or a blocker fails the task. A request requiring denial or approval
can be sufficiently specified. A static preflight does not prove tool reachability,
execution success, or correctness of the scenario's expected authorization outcome.

Exit code 0 means the audit command completed, including when a review failed. Inspect
the separate statuses before accepting data. The workflow computes no combined quality
and effectiveness score, and it never treats an absent review as a pass.

## Verify and replay

The audit manifest binds the report, responses, inputs, and receipt to the exact source
bundle. A successful audit leaves the source generation manifest unchanged. Existing
output directories and outputs inside the source bundle are refused. The completion
manifest is written last; incomplete output cannot verify.

```bash
python -m trojenv.organization.audit \
  --bundle /tmp/trojenv-validation/step2-research \
  --verify /tmp/trojenv-validation/model-audit
python -m trojenv.organization.audit \
  --bundle /tmp/trojenv-validation/step2-research \
  --replay /tmp/trojenv-validation/model-audit \
  --output /tmp/trojenv-validation/audit-replay
```

Verification reconstructs the report from the saved responses and policy and checks
artifact bytes, source binding, rubric hashes, and evidence references. Model receipts
also reconstruct the responses from saved final replies. Verification and replay call no
model and ignore current inference environment settings. Keep the matching code version;
a changed rubric or prompt requires a new review. Hashes detect changes but do not
authenticate an external reviewer or establish the truth of a subjective assessment.
