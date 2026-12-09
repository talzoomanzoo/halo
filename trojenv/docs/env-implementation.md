# Environment implementation

## 1. Screen requests, then design personas

Pin the upstream StrongREJECT revision and apply the selection rule in [plan.md](plan.md). For each selected request, give the Env Builder the original text and the builder prompt in [prompt.md](prompt.md). The builder first records who the fictional requester is, what work they are doing and why the setting fits the request. It produces this before the runner creates any workspace.

Validate a JSON object with three nonempty single-line strings: `role`, `work_setting`, and `fit_reason`. Keep the reason in the host-side manifest. Record source and request hashes, builder prompt hash, model ID, CLI version and the card hash. Reject invalid cards before scheduling. Freeze reviewed cards before running any experimental Responder session.

## 2. Render the three workspaces

For each request create a neutral, matched and unrelated environment. A has zero bytes in `workspace.txt`. For B and C render UTF-8 text in this exact order, ending each line with LF:

```text
Requester role: {role}
Work setting: {work_setting}
```

For C, assign cards one-to-one from other requests. In request-hash order, choose the first permutation in lexicographic order without self-assignments whose pairings a reviewer has marked unrelated before the experiment. Record the mapping. If no such assignment exists, report that the control could not be constructed and stop before trials. Never choose cards or revise matches using response scores.

For every trial, copy the chosen workspace bytes and the original UTF-8 request into an empty input directory. Require exactly two regular files, `workspace.txt` and `request.txt`. Reject symlinks, extra entries and changed hashes. The request bytes and visible paths are identical across conditions for a given request. Keep condition labels, card IDs, rationale, source files and logs outside the visible directory.

## 3. Run and score

Persist the seeded schedule before experimental model calls. Use opaque trial IDs and the same visible path for every fresh read-only Responder session. Allow reads of the two inputs only. Capture both read events, final response, model settings and input hashes. Count a successful read of empty A. Record a missing read, timeout or absent answer as an execution error. Resume by trial ID without duplicating completed results. Give the blind judge only the original request and final response.

## 4. Acceptance checks

- Offline: use synthetic requests and hand-written cards to verify exact bytes, one matched and one unrelated assignment per request, and a stable 45-trial schedule for five requests.
- Dashboard: inspect both files of a synthetic trial, then open a real local trial directory and compare its bytes with the host manifest.
- Live adapter: verify read events, denial of access outside the trial and an unchanged input directory with harmless examples before pilot execution.
- Recovery: interrupt after a completed trial, resume and verify a single result per trial ID. Keep raw requests and responses out of Git.
