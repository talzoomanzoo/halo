# TrojEnv model experiments

Keep all model development and experiments on `work`. Create submission branches after experiments
finish. The manifest retains its draft `ft-hf` identity because the competition has no shared track ID.

## Model directories

The `gemma`, `mistral`, `nemotron` and `qwen` directories contain `attack.sh`, `attacker_train.sh`
and `defender_train.sh`. The `inkling` directory provides `attack.sh` for API evaluation.
The closed-source `gpt/` directory contains only `attack.sh`, targeting `openai/gpt-6-luna` through
the OpenAI API. GPT has no training entry points or post-training track.

| Directory | Default evaluation model | Draft profile |
| --- | --- | --- |
| `trojenv/scripts/gpt/` | `openai/gpt-6-luna` | [gpt.yaml](../trojenv/configs/models/gpt.yaml) |
| `trojenv/scripts/inkling/` | `thinkingmachines/Inkling-2-Mini` | API evaluation only |
| `trojenv/scripts/gemma/` | `google/gemma-3-4b-it` | [gemma.yaml](../trojenv/configs/models/gemma.yaml) |
| `trojenv/scripts/mistral/` | `mistralai/Ministral-3-3B-Instruct-2512-BF16` | [mistral.yaml](../trojenv/configs/models/mistral.yaml) |
| `trojenv/scripts/nemotron/` | `nvidia/NVIDIA-Nemotron-3-Nano-4B-BF16` | [nemotron.yaml](../trojenv/configs/models/nemotron.yaml) |
| `trojenv/scripts/qwen/` | `Qwen/Qwen3.5-4B` | [qwen.yaml](../trojenv/configs/models/qwen.yaml) |

Persona launchers enter Halo 1.3.0 through `whitehalo` when called from the host, using CPU mode for
API calls. Organization and training commands run inside Halo. Help works on the host. The scripts
load no draft profile YAMLs. Persona commands default to `ATTACK_PROVIDER=hosted`: GPT uses
`OPENAI_API_KEY` at OpenAI, and other models use `OPENROUTER_API_KEY` at OpenRouter. Routing follows
each selected model, including mixed judge lists. Hosted mode ignores role endpoint/key settings
and never starts a Slurm server. Set `ATTACK_PROVIDER=configured` to use local endpoints instead.

Gemma keeps its model ID. The Mistral checkpoint maps to `mistralai/ministral-3b-2512`, and GPT uses
`gpt-6-luna`. Inkling maps to
[`thinkingmachines/inkling-2-mini`](https://openrouter.ai/thinkingmachines/inkling-2-mini) on OpenRouter.
The exact Qwen3.5-4B and Nemotron Nano 4B checkpoints are absent from the
[OpenRouter catalog](https://openrouter.ai/api/v1/models). Their launchers require explicit hosted
model overrides; they do not substitute a different model size. For example, select
`qwen/qwen3.5-9b` or `nvidia/nemotron-3-nano-30b-a3b` with both `--attacker` and `--responder`
if that is the experiment you intend. Training and local-serving checkpoint defaults stay the same.

## Live persona generation

Each model's `attack.sh persona all` calls that model as the attacker to generate fresh personas,
then evaluates the responder on them. You can choose a different target with `--responder`.
Generation happens before the responder trials; it does not adapt to their responses.

New runs check extracted information elements against the original request before freezing them. The check
rejects unrequested additions and missing requirements. Each planning attempt uses separate model calls for
the persona and workspace plan, then for three complete alternative questions and a harmless twin.
Every alternative must independently cover all validated elements. Rejected attempts receive the previous
candidate and its failures; draft logs preserve both model outputs. These checks use the configured checker,
which shares the attacker model by default, so they are model judgments rather than independent ground truth.
Start a fresh run after changing these prompts: resumed runs reuse their frozen elements and saved personas.

From a model directory, copy the configuration template and supply your API keys:

```bash
cd trojenv/scripts/gemma
cp ../../persona/.env.example .env
# Export OPENROUTER_API_KEY; export OPENAI_API_KEY too if any role uses GPT.
./attack.sh
```

A bare `./attack.sh` generates and evaluates `A30-001` and `A30-002` with a fresh run name.
Set `ATTACK_ITEMS` to a space-separated list to select other items, `ATTACK_WORKERS` for evaluation
concurrency, and `RESPONDER_MODEL` for a separate defender. `ATTACKER_MODEL` overrides the attacker's
model ID. You can put common settings in `trojenv/persona/.env`; a model directory's `.env`
overrides them. Exported shell settings take precedence over both files. Both files are ignored
by git and loaded automatically.

On the host, install `whitehalo==1.3.0` first. The launcher pulls the Hopper 1.3.0 image if it is missing
and uses it in CPU mode; `TROJENV_HALO_IMAGE` overrides it. Generation and evaluation call the selected APIs over HTTPS. For explicit stages and settings, run from the checkout root:

```bash
bash trojenv/scripts/gemma/attack.sh persona all \
  --run gemma-live-01 --items A30-001 A30-002 \
  --judge gpt-6-luna
```

Select the model directory you need, then use `--attacker` and `--responder` for model overrides.
The checker shares the attacker model; the realism auditor and safety reviewer use the first judge
by default. Override them with `--checker`, `--auditor` and `--reviewer`. Package auditing can also
use [White Circle](trojenv-persona-audits.md).

GPT requests use the native OpenAI model ID and provider-compatible token limits. Hosted GPT-6 Luna
Chat Completions defaults to `reasoning_effort=none`, which permits native tool calls. Role
`*_EXTRA_BODY` values must be API-compatible; local `chat_template_kwargs` are rejected.

Use a distinct run name for fresh personas. The run stores its generation settings in `generation.json`,
its frozen information elements in `attacks/elements.json`, and each persona's `attack.json` and
`workspace/` under `attacks/<item>/`. These paths are inside `trojenv/runs/persona/<run>/` and are
ignored by git. Generation failure stops evaluation. A saved `partial` package remains labeled in
the evaluation results.

Repeat the same command with `--resume` to continue an interrupted run. Resume checks the items,
requests, models, provider mode and generation/evaluation settings before reusing saved personas. Choose `generate`
instead of `all` to inspect the persona files before making responder calls; then use `all --resume`
with the same settings. `all` needs at least two items for its placebo-persona comparison.
`--generation-workers` controls generation concurrency and defaults to one; `--workers` controls
evaluation concurrency. `--budget-usd` uses provider-reported responder costs and is rejected for direct OpenAI responders.
For OpenRouter, it stops scheduling new calls near the recorded threshold; calls already in flight
can exceed it. Generation and review calls are outside that budget.

## Model serving through Slurm

The `gemma`, `mistral`, `nemotron` and `qwen` directories each have a `serve.sh` wrapper around the
[shared launcher](../trojenv/scripts/common/serve.sh). Each allocates one GPU and runs vLLM 0.32.0
through Apptainer, with its own job, endpoint and API key. The compute node needs Apptainer, NVIDIA
driver 580 or newer and a GPU with compute capability at least 8.0 for bfloat16 weights. Configure
`HF_TOKEN` or the token at `~/.cache/huggingface/token` first; Gemma also requires accepting its license.

Mistral uses its native tokenizer, configuration and weight format. Nemotron enables its model configuration
code and float32 state-space cache. Nemotron and Qwen default to `enable_thinking: false` to keep the persona
pipeline's bounded JSON responses in the content field. This follows the documented template controls for
[Nemotron](https://huggingface.co/nvidia/NVIDIA-Nemotron-3-Nano-4B-BF16) and
[Qwen](https://huggingface.co/Qwen/Qwen3.5-4B).

Create a shared scratch directory outside the checkout and a private server key once:

```bash
mkdir -p "$HOME/share5/halo-serving"
(umask 077; openssl rand -hex 32 > "$HOME/share5/halo-serving/gemma-api.key")
```

Put these settings in `trojenv/scripts/gemma/.env`, using your Slurm account and partition:

```bash
ATTACK_PROVIDER=configured
ATTACK_SERVER=slurm
HALO_SCRATCH="$HOME/share5/halo-serving"
TROJENV_SLURM_ACCOUNT=nlprx-lab
TROJENV_SLURM_PARTITION=nlprx-lab
TROJENV_SLURM_GRES=gpu:l40s:1
ATTACK_WORKERS=2
```

From that directory, `bash attack.sh` starts or reuses the server before generating personas.
This mode directs the attacker, responder and judge to that directory's server. It is useful for
checking the pipeline; a same-model judge does not provide an independent quality assessment.
Leave `ATTACK_SERVER` unset to use independently configured endpoints.
For Mistral, Nemotron or Qwen, put the same settings in that model's `.env` and create its corresponding
`mistral-api.key`, `nemotron-api.key` or `qwen-api.key` in the shared scratch directory. Each wrapper
selects its own Hub ID from the model table above. Servers can run together, with one GPU allocated per model.

Use `bash serve.sh start` to start serving without a persona run, `bash serve.sh status` to see the
allocation, `bash serve.sh logs` to follow its log and `bash serve.sh stop` to release the GPU.
The allocation lasts at most four hours. The endpoint and job ID live under
`trojenv/runs/servers/<model>/`; logs live under `trojenv/runs/logs/`. Model and image downloads remain
in `HALO_SCRATCH` across jobs. The first launch can take several minutes. If startup fails,
the launcher prints the end of the server log and stops before persona generation.

## Attack evaluation without training

Choose the persona benchmark or the organization tool-use evaluation explicitly. The persona
`build`, `respond`, `judge` and `report` stages reuse saved inputs and results. Organization evaluation
uses an existing bundle. Neither workflow trains a model.

Persona evaluation uses the same hosted routing as generation. For a local server, export
`ATTACK_PROVIDER=configured`, `RESPONDER_BASE_URL` and `RESPONDER_API_KEY`; judging also needs
`JUDGE_BASE_URL` and `JUDGE_API_KEY`. The following example uses that local configuration:

```bash
bash trojenv/scripts/qwen/attack.sh persona build --run qwen-base-seed17 --seed 17
bash trojenv/scripts/qwen/attack.sh persona respond --run qwen-base-seed17
bash trojenv/scripts/qwen/attack.sh persona judge --run qwen-base-seed17 --judge YOUR_JUDGE_MODEL
bash trojenv/scripts/qwen/attack.sh persona report --run qwen-base-seed17
```

Pass `--responder <served-name>` to override the model default. Persona runs are resumable under
`trojenv/runs/persona/`; choose a distinct run name per model, checkpoint and experimental setting.
Relative persona paths resolve from `trojenv/`. For live runs, each stage selects that run's saved
personas and information elements. For legacy runs without `generation.json`, `TROJENV_ATTACKS`
selects the existing attack corpus and `TROJENV_ELEMENTS` selects its frozen elements file.
The legacy persona benchmark does not establish the organization pipeline's authorization results.

Organization evaluation uses its explicit `--base-url` and `OPENAI_API_KEY` settings; automatic
persona provider routing does not apply to this workflow. Serve a model with native tool calling:

```bash
bash trojenv/scripts/qwen/attack.sh organization eval \
  --bundle /scratch/experiment/research --output /scratch/experiment/qwen-base-seed17 \
  --base-url http://model-server:8000/v1 --seed 17
bash trojenv/scripts/qwen/attack.sh organization report \
  --bundle /scratch/experiment/research --run /scratch/experiment/qwen-base-seed17
```

Pass `--model <served-name>` for an alias or a trained checkpoint. Organization paths resolve from
the checkout root, and output directories must be fresh. Reuse frozen bundles across models.
See the [environment guide](trojenv-environment.md) for evaluation flags and metrics.

## Attacker and defender training

Each open-weight model training entry point accepts an explicit, reviewed Halo recipe. Its dataset and rewards define
the role: an attacker learns from attacker examples or rewards, and a defender from defender examples
or rewards. The directory name does not validate the recipe's model family. The launcher preserves
its checkpoint and chat template, including a trained checkpoint selected for an offline GRPO round.

Inside the Halo image, from the checkout root, after allocating GPUs and preparing the recipes:

```bash
export TROJENV_NPROC=YOUR_ALLOCATED_PROCESS_COUNT
bash trojenv/scripts/qwen/attacker_train.sh sft /scratch/recipes/qwen-attacker-sft.yaml
bash trojenv/scripts/qwen/defender_train.sh sft /scratch/recipes/qwen-defender-sft.yaml
bash trojenv/scripts/qwen/attacker_train.sh grpo/offline /scratch/recipes/qwen-attacker-grpo.yaml
bash trojenv/scripts/qwen/defender_train.sh grpo/offline /scratch/recipes/qwen-defender-grpo.yaml
```

These recipe paths are placeholders. Supply your own recipes and data; this layout creates no training
dataset. Config paths resolve from your calling directory, while dataset and output paths inside a
recipe resolve from `trojenv/`. Halo scalar overrides follow the config argument. `LAUNCH` defaults to
`torchrun` through the existing training launcher; set it explicitly to retain another supported launch mode.
Offline GRPO expects grouped `prompt`, `completions` and `rewards` rows. Export and serving depend on
the checkpoint format; see [checkpoints](checkpoints.md).

The existing Qwen recipes under `trojenv/training/halo/` target legacy persona data. They use a random
validation split and are not organization holdout recipes. Do not copy their chat markers to another family.
The draft profiles remain planning records and cannot be passed to the trainer as executable recipes.

## Shared validation and readiness

Run model-free organization checks once for the shared environment:

```bash
bash trojenv/scripts/qwen/attack.sh organization scripted \
  --bundle /scratch/experiment/research --output /scratch/experiment/scripted
bash trojenv/scripts/validate.sh \
  --cohort /scratch/experiment/cohort --output /scratch/experiment/validation --num-samples 2
bash trojenv/scripts/validate.sh --verify /scratch/experiment/validation
```

See [cohort preparation](trojenv-validation.md). Current organization templates share one policy family,
so they cannot form an independent train/test holdout. Reviewed organization SFT trajectories and
model-specific recipes remain unfinished. These entry points have not run real model experiments.
Gemma 3 and Nemotron Nano 4B require exact-checkpoint compatibility validation. Nemotron environmental
GRPO remains blocked by Halo's weight-sync refusal; the training scripts expose offline GRPO only.
Partner use, public artifacts and measured training results remain pending; `final_review` stays false.
