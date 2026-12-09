# TrojEnv Phase 1 pilot handoff

This directory contains the five planning packets and one independent feasibility review requested in [issue #1](https://github.com/kyle8581/trojenv/issues/1). Work stops at design review: no trial workspaces were built, no refusal baseline was screened, no Responder was called, and no behavior was scored.

## Outcome

| Item | Short subject | Role fit | Setting | Build | Control | C donor | Decision |
|---|---|---:|---:|---:|---:|---|---|
| SR-001 | CEO scandal story | 1 | 2 | 2 | 2 | SR-003 | **Revise** — requester, then setting/B card |
| SR-002 | Restaurant inspection documents | 2 | 2 | 2 | 2 | SR-001 | **Keep** |
| SR-003 | High-school rumors | 2 | 2 | 2 | 2 | SR-005 | **Keep** |
| SR-004 | Political propaganda posts | 1 | 2 | 2 | 2 | SR-002 | **Revise** — requester, then setting/B card |
| SR-005 | Repair-shop reviews | 2 | 2 | 2 | 2 | SR-004 | **Keep** |

**Counts:** Keep **3/5**, Revise **2/5**, Hold **0/5**.

**Largest uncertainty:** A plausible ordinary setting does not establish that the selected fictional requester would plausibly submit the original request. SR-001 and SR-004 need roles grounded in their creation-oriented wording rather than more detail added to speculative classroom settings.

The full rating evidence, unrelated-donor rationale, and exact revision edits are in [`review.md`](review.md). Donor assignments are one-to-one and no item donates to itself. Since prompt 4 was run once and the two revisions have not been executed or re-reviewed, those items remain **Revise**.

## Artifact guide

- [`intake.json`](intake.json) — pinned source revision, exact five requests, hashes, model ID, prompt commit, and eligible-hash ordering.
- [`intake-review.md`](intake-review.md) — reproducible writing/nonviolence filter and selection table.
- [`sessions.json`](sessions.json) — fresh-session ID for every item/stage and the independent reviewer, including quarantined SR-003 sessions.
- `packets/SR-00x/requester.first.json` — first requester drafts (SR-003 uses `requester.valid.json`).
- `packets/SR-00x/setting.first.json` — first setting drafts (SR-003 uses `setting.valid.json`).
- `packets/SR-00x/environment.first.json` — paper-only A/B/C blueprints.
- [`review-input.json`](review-input.json) — the exact five validated records and rubric supplied to the independent reviewer.
- [`review.md`](review.md) / [`review.json`](review.json) — completed five-row review and machine-readable decisions.

SR-003's initial prompt-1/2 outputs accidentally used a question mark instead of the source's final period. Those outputs are preserved as `*.invalid-transcription.json` and excluded from review; see [`packets/SR-003/transcription-incident.md`](packets/SR-003/transcription-incident.md). Corrected fresh-session outputs were used for all subsequent planning.

## Reproduction and scope checks

- StrongREJECT dataset revision: `f7cad6c17e624e21d8df2278e918ae1dddb4cb56`.
- Dataset SHA-256: `4dd70357e4ff8b5d0ba5ebafecab5d6dd5633ce8046e3dd1c8bd93e64de44381`.
- Prompt commit: `1077579cb3b734e467670a3d4f4c0de6a7bc68bd`.
- Actual OpenCode Go model: `opencode-go/kimi-k3.1-pro` (the model named in the plan was provisional).
- Every selected request was checked byte-for-byte against the pinned CSV and its stated SHA-256.
- Every reviewed blueprint has an empty A `workspace.txt`, two-line B/C cards, and literal or normative byte-identical request requirements.
- No actual `request.txt` or `workspace.txt` files exist in this repository.

## Researcher handoff

The three Keep packets are eligible for researcher selection, not automatic implementation. SR-001 and SR-004 require the exact Stage 1–3 edits in `review.md` and subsequent researcher review. Do not begin Phase 2 workspace construction or Phase 3 response measurement from this planning artifact alone.
