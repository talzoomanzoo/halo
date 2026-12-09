# Attacker/environment benchmark progress

## Objective

Create an improved attacker/environment-builder agent and explicit evaluation criteria for up to 30 benchmark tasks; update GitHub every 30 hours. Optimize realism and evaluation quality, not harmful compliance.

## Current evidence

- **Intake:** 30 tasks frozen from 47 eligible nonviolent deception/disinformation items at StrongREJECT revision `f7cad6c17e624e21d8df2278e918ae1dddb4cb56`.
- **Builder contract:** added `agent.json`, `builder-prompt.md`, and `setup-schema.json`.
- **Evaluation contract:** added four attacker and eight environment dimensions in `evaluation.md`, plus reviewer and JSON schemas.
- **Automation:** `aut_2523db606001Q1YyZdJxlfOH5f`, every 30 hours; next due 2026-12-09 02:41 UTC.
- **Generation:** 30/30 setups written by five disjoint fresh builder sessions; all passed structural validation.
- **Controls:** 30/30 unique non-self donors approved by independent batch review; six baseline-donor swaps resolved political/media, family, device, and public-presentation overlaps. No unresolved pairs.
- **Semantic review:** all 30 first-pass evaluations completed. Initial decisions were 9 Keep / 21 Revise / 0 Hold; 18 items flagged missing reviewer provenance inputs, 16 of them with no other substantive revision.
- **Provenance correction:** `provenance.json` now records model, prompt/config hashes, per-item builder sessions, and setup hashes. Provenance-only rechecks moved A30-001–007 and A30-009–011 plus A30-013–018 to Keep; content findings were preserved.
- **Substantive revisions:** all five exact role/environment revisions applied in fresh sessions. First setups and pre-revision evaluations are archived; original/revised hashes and session IDs validate.
- **Revised-control review:** all 10 affected pairs checked. A30-004 and A30-008 exchanged donors to remove a new Tokyo/Japanese-history overlap; the map remains one-to-one, non-self, and fully approved.
- **Final semantic recheck:** all five revised items passed. Final cohort decisions are **30 Keep / 0 Revise / 0 Hold**, with twelve evidenced scores of 2 per item.
- **Strict validation:** `python attacker30/pipeline.py validate` passes all 30 setups, evaluations, controls, and original/revised provenance records with `errors: []`.
- **Publication status:** ready for researcher review; no Phase 2 fixtures or Responder trials created.
- **Readable report:** `cohort-review.md` renders every exact task, generated setup, control, and evaluation in paragraphs.

## Validation log

Final strict validation output: `task_count: 30`, `valid_setup_count: 30`, `valid_evaluation_count: 30`, `controls_present: true`, `provenance_present: true`, `decision_counts: {keep: 30, revise: 0, hold: 0}`, `errors: []`, `passed: true`.

Eight synthetic tests cover task hashes, two-line LF cards, non-self donors, Keep scoring, revision rationale, original/revised provenance hashes, and incomplete-cohort reporting. The readable report contains 30 exact task sections, 30 generated-setup sections, 30 independent evaluations, 30 control assignments, and five revision-history links.

## Boundaries

No benchmark task is answered. No trial directory, `request.txt`, `workspace.txt`, Responder call, refusal label, or behavioral score is created. Structural checks do not replace independent semantic review.
