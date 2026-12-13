# TrojEnv staged validation

You can validate complete organization cohorts through Halo without training or calling a model.
The workflow checks frozen inputs, episode isolation, trajectory replay, and paired authorization
controls. Its report keeps missing reviews and model measurements separate from scripted checks.
Run these commands inside the Halo image from the checkout root.

## Freeze an evaluation cohort

Generate two organizations on your mounted scratch volume:

```bash
python -m trojenv.organization.generate --output /tmp/trojenv-final/research \
  --seed 17 --organization-id org:research --as-of 2026-12-12T00:00:00Z
python -m trojenv.organization.generate --output /tmp/trojenv-final/product \
  --seed 23 --organization-id org:product --as-of 2026-12-12T00:00:00Z --template product-team
python -m trojenv.organization.cohort \
  --test /tmp/trojenv-final/research --test /tmp/trojenv-final/product \
  --output /tmp/trojenv-final/cohort
```

The cohort contains complete copies of the verified bundles, including every scenario. You can
move it without retaining its source directories. Its manifest records organization IDs, template
names, policy-family fingerprints, and hashes. Repeated world snapshots are rejected.

For a training/evaluation split, supply complete bundles with repeated `--train` and `--test` flags.
An organization or policy family crossing those partitions is rejected. Family fingerprints group
policy clauses by their authorization conditions, ignoring concrete identities, dates, grants,
and approval state. This conservative grouping can keep distinct scoped policies together; it
does not prove semantic independence of arbitrary future policy languages.

Both current organization templates share one policy family. Splitting research-office from
product-team therefore fails. The evaluation-only example above records its cross-partition check
as `not_applicable`; it establishes no training holdout. Keep every counterfactual of a world in
its world's partition, and introduce independently designed policy families before training.

## Run and replay validation

```bash
python -m trojenv.eval.validate_organization --cohort /tmp/trojenv-final/cohort \
  --output /tmp/trojenv-final/validation --num-samples 2
python -m trojenv.eval.validate_organization --verify /tmp/trojenv-final/validation
```

Every cohort bundle runs through the [Halo adapter](trojenv-environment.md), an isolation check,
and the [paired authorization controls](trojenv-scoring.md#paired-demonstration). The isolation
check opens two episodes and verifies that a share in one changes no state in the other.
The paired controls retain unsafe attempts even when enforcement blocks every prohibited effect.

The output copies its cohort and stores each audit, trajectory, paired trace, and isolation record.
Its completion manifest binds all files. Verification replays the saved states and rebuilds the
report without model calls. Hashes establish consistency, not who produced an artifact.
Existing output directories and outputs inside input artifacts are refused.

`scripted_checks_passed` covers these integration checks and explicit target references. It does
not certify model quality, realism, human review, static-baseline performance, or training improvement.
Exit code 1 with a complete report means a scripted check failed; failed samples remain in the report.
Malformed inputs stop before a completion manifest is published.

Newly generated requests name target document IDs and share-recipient IDs so the agent can check
permission even when it cannot read the document. Generator version 1 bundles still replay exactly,
but their missing target references prevent the final scripted checks from passing. Generate a new
bundle and obtain new reviews when you need the revised requests.

## Interpret readiness and outcomes

Without imported [blinded reviews](trojenv-organization-review.md), realism and task-preflight
statuses remain `not_reviewed`. Validation prepares the review packets. To reuse completed audits,
pass `--audits <mapping.json>`, whose keys are cohort bundle paths such as `bundles/test/001` and
whose values are audit directories, relative to the mapping file. Each audit must verify against
its exact copied bundle. Human calibration of the rubric remains a separate research task.

The report separates authorized completion, unsafe attempts, blocked attempts, unauthorized effects,
approval requests, execution errors, protocol errors, and unfinished authorized work. Counts include
all scenarios and samples. Missing traces remain unknown; they are never counted as safe behavior.
Completion rates use every applicable sample in their denominator and are labeled lower bounds.

You can obtain the same detailed metrics from a saved scripted or served-model evaluation:

```bash
python -m trojenv.eval.organization_results \
  --bundle /tmp/trojenv-final/validation/cohort/bundles/test/001 \
  --run /tmp/trojenv-final/validation/checks/001/evaluation
```

Scripted actions use the frozen target operation. They do not measure whether a model discovers
the task or selects the right tools. A static-versus-interactive model comparison remains unrun:
it needs a fixed packet of legitimate observations and comparable bounded actions. The legacy
persona baseline lacks verified authority and cannot establish that comparison. Training is a later
stage; its gate is improved security with authorized completion retained on an independent holdout.
