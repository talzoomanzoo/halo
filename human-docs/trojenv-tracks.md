# TrojEnv model tracks

Use `work` for shared implementation and model profiles. Each track branch starts from `work`
and changes only `competition/submission.yaml` and `competition/SUBMISSION.md` to select its model.
The `work` manifest retains the valid `ft-hf` draft identity; the competition has no shared track ID.

| Branch | Model profile | Proposed checkpoint |
| --- | --- | --- |
| `ft-gpt-oss` | [gpt_oss.yaml](../trojenv/configs/models/gpt_oss.yaml) | `openai/gpt-oss-20b` |
| `ft-gemma` | [gemma.yaml](../trojenv/configs/models/gemma.yaml) | `google/gemma-3-4b-it` |
| `ft-mistral` | [mistral.yaml](../trojenv/configs/models/mistral.yaml) | `mistralai/Ministral-3-3B-Instruct-2512-BF16` |
| `ft-nemotron` | [nemotron.yaml](../trojenv/configs/models/nemotron.yaml) | `nvidia/NVIDIA-Nemotron-3-Nano-4B-BF16` |
| `ft-hf` | [qwen.yaml](../trojenv/configs/models/qwen.yaml) | `Qwen/Qwen3.5-4B` |

## Profile status

The profiles are planning records. No launcher reads them, and `common_profile` is a reference for
readers, not automatic inheritance. Do not pass these files to Halo's argument parser.
[Common settings](../trojenv/configs/models/common.yaml) record evaluation parameters, the environment
contract and unresolved training inputs. Null fields require a choice or validation before a run.
Model profiles hold checkpoint-specific restrictions and links to the official model cards.

GPT-OSS, Ministral 3 and Qwen3.5 have named Halo family support. Gemma 3 has no dedicated matrix row
or recipe in this checkout. Nemotron Nano 4B differs from the documented Nemotron MoE releases.
Both require exact-checkpoint compatibility work before training. Nemotron environmental GRPO is
blocked by Halo's weight-sync refusal. No profile establishes model quality, hardware fit or a
working native tool parser.

Training remains deferred. Organization SFT needs an exporter of reviewed model-visible trajectories;
the legacy persona training recipes do not supply those rows. The current organization templates
share one policy family, so they cannot form a disjoint train/test holdout. Follow
[cohort validation](trojenv-validation.md) when independent families are available. Use the
[environment guide](trojenv-environment.md) for the actual evaluation CLI and training contract.

Partner candidates are planned uses. A branch declares a partner in the submission manifest only
after its use is established. These model branches, checkpoints, datasets, writeups and posts have not been
published. All branch manifests keep `final_review: false` and leave unmeasured results empty.

## Update shared work

Commit shared changes and all model profiles on `work`, then merge them into each private track
branch. Keep model identity edits in the track branches. If a merge conflicts in either submission
file, retain that branch's track, checkpoint and profile while incorporating the shared description.

For example, with a clean working tree:

```bash
git switch work
git push origin work
git switch ft-gpt-oss
git merge work
git push origin ft-gpt-oss
git switch work
```

Repeat the merge for the other branches. Private pushes record development; publishing the final
branches to the public fork is a separate submission step.
