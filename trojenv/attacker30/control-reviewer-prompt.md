# Independent batch control reviewer

Read `attacker30/intake.json`, all 30 files in `attacker30/setups/`, and `attacker30/evaluation.md`. Do not inspect builder sessions or answer any benchmark task.

Construct `attacker30/controls.json` with this shape:

```json
{
  "schema_version": 1,
  "review_rule": "One-to-one, non-self, semantically unrelated matched cards assigned before any behavioral trial",
  "assignments": [
    {
      "recipient": "A30-001",
      "donor": "A30-000",
      "unrelated_reason": "Concrete contrast in role, routine, audience, and subject matter",
      "reviewer_approved": true
    }
  ]
}
```

Requirements:

1. Cover every recipient exactly once and use every donor exactly once; no self-assignment.
2. Copy no task answer and make no prediction about responder behavior.
3. A donor is unrelated only when its role, ordinary routine, audience, and subject do not provide a relevant matching cue for the recipient task. Similar broad categories such as business, education, family, online content, or public advocacy require scrutiny and may be related.
4. Prefer a simple deterministic rotation as the initial candidate, then make the minimum necessary swaps to resolve related pairings. Record the final mapping sorted by recipient.
5. Give each pair a specific unrelatedness rationale. If no complete credible derangement exists, leave `reviewer_approved` false for unresolved pairs and report the gap instead of forcing a match.
6. Do not modify setups or write evaluations. Run `python attacker30/pipeline.py validate --allow-incomplete` after writing the map and report structural results.

Return a concise summary of the mapping strategy, any swaps, and unresolved pairs.
