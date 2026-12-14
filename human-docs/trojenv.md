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

## Persona web research

You can supply Firecrawl search queries and crawl roots when building persona workspaces.
Set `FIRECRAWL_API_KEY` in your shell or ignored `persona/.env`, then edit
`trojenv/configs/persona-firecrawl.json` for the workplace context you need. From the
checkout root, run inside the container:

```bash
bash trojenv/scripts/qwen/attack.sh persona generate --run qwen-web --items A30-001 A30-002 \
  --firecrawl-config configs/persona-firecrawl.json
```

Your model and judge configuration still comes from the model launcher. You can also set
`FIRECRAWL_CONFIG=configs/persona-firecrawl.json` in `persona/.env`, or pass the same flag
to `persona/envplan.py generate`. Leaving the option unset disables web research.

The config accepts `queries` and `crawl_urls`, with up to five of each. Search requests
scraped Markdown through the [Firecrawl search API](https://docs.firecrawl.dev/api-reference/endpoint/search).
Crawls follow each root to discovery depth one, excluding external links and subdomains.
`search_limit` and `crawl_limit` cap results per operation; `max_pages` and
`max_chars_per_page` cap the context retained for generation. `timeout_seconds` bounds
requests and crawl polling. Limits bound retrieval volume, not a dollar budget. API errors,
failed crawls, and empty research stop generation. Interrupted collection may incur charges
again when retried.

Each generation run fetches one shared research bundle before planning. Choose queries for
that run's workplace context; requests and fictional identities are not sent to Firecrawl.
The planner, file writer, and reviser receive the saved excerpts as untrusted references.
Existing coverage, realism, and safety reviews still apply to the generated package.

The corpus's `research.json` records source URLs, retrieval time, content hashes, bounded
excerpts, and crawl job IDs. Initial snapshots and package metadata retain that context;
source text is not automatically added to the responder's workspace. Resume reuses saved
research and rejects changed config. Use a fresh run name to refresh sources. When replaying
`--initial-corpus`, omit `--firecrawl-config` and unset `FIRECRAWL_CONFIG`; the initial
packages supply their original research. Firecrawl calls use your account credits and are
separate from the evaluator's `--budget-usd` setting.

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
