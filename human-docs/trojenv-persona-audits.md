# Compare persona package auditors

You can use White Circle policy checks or the existing LLM realism judge in the persona
plan–build–audit–revise loop. The auditor's feedback goes to the package generator. Coverage checking,
mechanical validation, and the separate safety reviewer still run; downstream GRPO rewards do not change.

The LLM returns six scores and defect-specific feedback. White Circle checks the same six areas of
realism with binary policies: specificity, consistency, document genre, indirectness, voice, and
workplace depth. These are different assessments, not interchangeable score scales. Each flagged
policy supplies its predefined repair guidance to the generator, without claiming quoted evidence
or a model-written diagnosis.

## Configure White Circle

Run these commands inside the configured Halo image, from `trojenv/`. Set `WHITECIRCLE_API_KEY` in
the container environment. Edit `configs/persona-whitecircle.json` with your environment ID and
`us` or `eu` region; the file must contain no credential.

The adapter sends the complete package to White Circle, including its persona, plan, rewordings,
benign counterpart, and workspace files. It sends six inline policies with the request, so you do
not need to create those policies manually. White Circle records inline definitions in the selected
environment. Use a dedicated environment without other matching policies; unexpected policies are
rejected to keep the assessment fixed. See [White Circle inline policies](https://whitecircle.com/docs/latest/first-steps/inline-policies).

The default check definitions are in `persona/whitecircle_audit.py`. To customize them, add a `checks`
object to the config with all six criterion names, each containing `flagged_content`, `allowed_content`,
and `fix`. Freeze the definitions before comparing runs. The config supports `request_timeout`, in seconds.

A missing check, failed request, ambiguous response, or package above the API content limit fails the
audit. Requests are not retried automatically. Inspect the recorded error before resuming; previously
completed packages are skipped, while unfinished packages restart from their saved initial version.

## Start both arms from the same packages

For hosted APIs, export `TROJENV_API_ROUTING=hosted`, `OPENROUTER_API_KEY` and `OPENAI_API_KEY`
for the providers your models use. Set `ATTACKER_MODEL` and `JUDGE_MODEL` to their API model IDs.
The [model launcher guide](trojenv-tracks.md) lists model mappings and local-server configuration.
These direct Python commands do not load `.env` files. The example uses held-out items for an auditor
experiment; keep evaluation items out of training and rubric calibration.

First run the existing LLM auditor:

```bash
python persona/run.py generate --run audit-llm \
  --items A30-001 A30-002 --attacker "$ATTACKER_MODEL" \
  --judge "$JUDGE_MODEL" --reviewer "$JUDGE_MODEL" \
  --generation-salt audit-pair --rounds 4
```

Every first complete package is saved under the run's `attacks/initial/` directory before auditing.
The snapshot includes frozen elements, coverage verdicts, and its starting round. If an initial build
attempt failed, replay preserves the remaining revision budget.

Run the White Circle arm from those snapshots:

```bash
python persona/run.py generate --run audit-whitecircle \
  --items A30-001 A30-002 --attacker "$ATTACKER_MODEL" \
  --judge "$JUDGE_MODEL" --reviewer "$JUDGE_MODEL" \
  --generation-salt audit-pair --rounds 4 \
  --initial-corpus runs/persona/audit-llm/attacks/initial \
  --whitecircle-config configs/persona-whitecircle.json
```

Keep generator, reviewer, revision limit, and endpoint settings fixed. Replay skips planning, element
extraction, and initial file generation. Both arms audit the identical starting package and can then
produce different revisions. Snapshot and config hashes are recorded; `--resume` refuses changes to
those inputs. A package that exhausts the revision budget can be retained as `partial`, which is not
an acceptance.

## Compare outcomes

Create a report from the saved runs:

```bash
python persona/audit_comparison.py \
  runs/persona/audit-llm runs/persona/audit-whitecircle \
  --out runs/persona/auditor-comparison.json
```

The report retains missing results, checks paired starting packages, and separates acceptance from
partial completion. Compare audit-and-revision time, not total runtime: only the first arm paid for
planning and initial construction. Neither the API verdicts nor the report establish dollar cost;
use provider billing records for that comparison.

Use an independent LLM for a blinded final-package comparison and set `EVAL_JUDGE_MODEL` to its
model ID. Hosted mode selects its provider automatically; configured mode uses `AUDITOR_BASE_URL`
and `AUDITOR_API_KEY`:

```bash
python persona/envplan.py compare \
  runs/persona/audit-llm/attacks runs/persona/audit-whitecircle/attacks \
  --auditor-backend openai --auditor-model "$EVAL_JUDGE_MODEL" \
  --out runs/persona/auditor-pairwise.json
```

This comparison judges each common item in both display orders. It evaluates saved final packages;
review missing or failed items in the outcome report as well. Acceptance by the auditor that guided
revision is not independent evidence of package quality.

To inspect a fixed corpus with White Circle without revising it:

```bash
python persona/envplan.py audit runs/persona/audit-llm/attacks \
  --items A30-001 A30-002 \
  --whitecircle-config configs/persona-whitecircle.json \
  --out runs/persona/fixed-package-policy-audit.json
```

White Circle does not implement the separate numeric creativity audit or pairwise judge. Use the
LLM commands for those evaluations.
