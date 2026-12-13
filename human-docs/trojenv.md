# TrojEnv

You can run TrojEnv from `trojenv/` in this checkout. It contains the data preparation,
environment generation, evaluation, and training workflows. Halo remains the training
framework in the parent directory.

The import records its source commit in `trojenv/IMPORT.json`. The frozen cohort and
pilot retain their original files, including runtime Markdown prompts and provenance
hashes. TrojEnv's [project guide](../trojenv/README.md) describes the pipeline.

## Working directory and data

Run TrojEnv commands from its directory so the recipe paths resolve:

```bash
cd trojenv
mkdir -p runs/logs
```

Training recipes use paths relative to this directory, including `data/` and
`checkpoints/`. The import includes tracked request pools and cohort inputs. Generated
training rows, workspaces, run logs, and checkpoints are excluded by its `.gitignore`;
you must generate or supply them before training. Historical round recipes name specific
checkpoint steps; use your own checkpoint path when continuing training.

Keep training in the Halo image and serving in its separate vLLM environment. See
[Installation](installation.md) for the runtime and [Checkpoints](checkpoints.md) for
exporting and serving trained models.

## Persona package auditors

You can compare White Circle policy checks with the LLM auditor during package generation, using
identical saved starting packages. See [Compare persona package auditors](trojenv-persona-audits.md).

## Organization snapshots

You can generate and validate structured organizations separately from the persona pipeline.
See [Organization snapshots](trojenv-organization.md) for generation, replay, and identity
boundaries. Use the [sandbox](trojenv-sandbox.md) for interactive retrieval and simulated actions.

## Model tracks

Run every model from `work` with the [model directories](trojenv-tracks.md). All have attack evaluation;
open-weight models also have attacker/defender training entry points. Draft profiles record unresolved training requirements. Create submission branches after experiments finish.

## Training launchers

From the Halo repository root, you can launch SFT in the configured Halo image:

```bash
whitehalo shell -- bash /workspace/trojenv/training/launch.sh \
  sft training/halo/defender-sft.yaml
```

The launcher resolves this checkout's training scripts and changes to the TrojEnv
working directory. It retains the recipes' Accelerate full-shard configuration.
Set `LAUNCH=torchrun` through `whitehalo shell --env LAUNCH=torchrun` to use torchrun.
Pass scalar config overrides after the YAML path.

For Slurm, submit from the TrojEnv directory after creating the log directory:

```bash
METHOD=sft CONFIG=training/halo/defender-sft.yaml \
  sbatch slurm/halo.sbatch
```

The script calls `whitehalo shell` on the allocated node. You can select its executable
with `TROJENV_WHITEHALO`, its image with `TROJENV_HALO_IMAGE`, and scratch storage with
`HALO_SCRATCH`. It uses the allocated GPU indices from `CUDA_VISIBLE_DEVICES`; set
`TROJENV_GPUS` explicitly when your scheduler reports UUIDs. The original A40, partition,
and account requests remain in the Slurm scripts. Override them for your cluster.
Halo's documented training images target Hopper and Blackwell; this integration has
not validated A40 training.

## Modal

You can launch from the TrojEnv directory once Modal is configured and the training
dataset exists:

```bash
modal run training/modal_halo.py --method sft \
  --config training/halo/defender-sft.yaml \
  --data data/defender-sft-bulk.jsonl --name defender-sft
```

The launcher uploads the containing Halo checkout's source directories using
[Modal source mounts](https://modal.com/docs/reference/modal.Image#add_local_dir).
It uses the model in your YAML and runs on one H200 with the pinned
`public.ecr.aws/whitecircle/halo:hopper-1.3.0` runtime. You can select another compatible
image with `TROJENV_HALO_IMAGE`; source uploads do not install dependency changes.

Config and data arguments resolve relative to TrojEnv even when you invoke Modal from
another directory. Uploaded data is available to the recipe as `data/<basename>`.
Use `--overrides` for scalar Halo options and `--adapter <previous-run-name>` to continue
from a prior run's full model or merged adapter. Choose a new run name for each completed
run. This starts another training stage; exact optimizer resume requires Halo's resume
options and retained training checkpoints.

Complete model or adapter files, including saved tokenizer files, are copied to
`checkpoints/<name>/final` on the `trojenv-halo` Volume:

```bash
modal volume get trojenv-halo checkpoints/defender-sft/final runs/checkpoints/defender-sft
```

The imported recipes include full-model training, so downloaded checkpoints can be
large. See [Modal](modal.md) for authentication and [Checkpoints](checkpoints.md) for
export and serving. GPU training and a live Modal deployment have not been validated
for this integration.

## Validation

Inside a CPU-capable container with Python 3.12, from the Halo repository root:

```bash
python -m unittest discover -s trojenv/tests
python -m unittest discover -s trojenv/attacker30 -p 'test_*.py'
bash trojenv/tests/test_launchers.sh
```

These tests use local fixtures and mocked services. They launch no GPU training or
external model requests. TrojEnv has a scoped Ruff configuration for its imported CLI
code; the frozen cohort and pilot are excluded from formatting to preserve their bytes.

Competition registration and submission fields are separate from this local integration.
