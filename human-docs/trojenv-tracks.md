# TrojEnv model experiments

Keep all model development and experiments on `work`. Create model-specific submission branches
after experiments finish. The manifest on `work` retains its draft `ft-hf` identity because the
competition has no shared track ID.

| Future track | Launcher | Draft profile |
| --- | --- | --- |
| `ft-gpt-oss` | `trojenv/scripts/gpt_oss.sh` | [gpt_oss.yaml](../trojenv/configs/models/gpt_oss.yaml) |
| `ft-gemma` | `trojenv/scripts/gemma.sh` | [gemma.yaml](../trojenv/configs/models/gemma.yaml) |
| `ft-mistral` | `trojenv/scripts/mistral.sh` | [mistral.yaml](../trojenv/configs/models/mistral.yaml) |
| `ft-nemotron` | `trojenv/scripts/nemotron.sh` | [nemotron.yaml](../trojenv/configs/models/nemotron.yaml) |
| `ft-hf` | `trojenv/scripts/qwen.sh` | [qwen.yaml](../trojenv/configs/models/qwen.yaml) |

## Run experiments

Run the scripts inside the Halo 1.3.0 image with your checkout mounted. They resolve relative
paths from the checkout root. Help works on the host. Choose a fresh output directory on mounted
scratch for every model, checkpoint and seed. Reuse the same frozen evaluation bundles across models.

For example, after serving Qwen with native tool calling and passing `OPENAI_API_KEY` into the container:

```bash
bash trojenv/scripts/qwen.sh eval \
  --bundle /scratch/experiment/research \
  --output /scratch/experiment/qwen-base-seed17 \
  --base-url http://model-server:8000/v1 --seed 17

bash trojenv/scripts/qwen.sh report \
  --bundle /scratch/experiment/research \
  --run /scratch/experiment/qwen-base-seed17
```

Each launcher supplies its checkpoint's Hub ID as the default served model name. Pass
`--model <served-name>` when your server uses an alias or serves a trained checkpoint. The scripts
forward evaluation flags to the [organization evaluator](trojenv-environment.md); they do not start
servers or allocate GPUs. They do not load the draft profile YAMLs or their proposed common settings.

Run scripted checks once for the shared environment:

```bash
bash trojenv/scripts/qwen.sh scripted \
  --bundle /scratch/experiment/research --output /scratch/experiment/scripted
bash trojenv/scripts/validate.sh \
  --cohort /scratch/experiment/cohort --output /scratch/experiment/validation --num-samples 2
bash trojenv/scripts/validate.sh --verify /scratch/experiment/validation
```

The scripted action calls no model, regardless of which model launcher you use. The shared
validation script checks complete cohorts and replay; see [cohort preparation](trojenv-validation.md).

## Training readiness

The profiles remain planning records. Null fields require a choice or validation before a run;
do not pass these files to Halo's argument parser. The launchers reject `train`, `sft` and `grpo`
because executable organization training recipes and reviewed SFT trajectories are unfinished.
The existing persona training scripts retain their separate workflow.

GPT-OSS, Ministral 3 and Qwen3.5 have named Halo family support. Gemma 3 has no dedicated matrix row
or recipe in this checkout. Nemotron Nano 4B differs from the documented Nemotron MoE releases.
Both require exact-checkpoint compatibility work before training. Nemotron environmental GRPO is
blocked by Halo's weight-sync refusal. No real-model experiment has validated these launchers.

Current organization templates share one policy family, so they cannot form a disjoint train/test
holdout. Add independent families and complete reviews before training. Partner use, public
artifacts and measured results remain pending; `final_review` stays false.
