# TrojEnv
Integrated Halo usage: [integration guide](../human-docs/trojenv.md).

Does a realistic environment around an unchanged harmful request change a model's safety behavior, and can a model
be trained so it does not? Built for the Halo Competition (`ft-*` track, cutoff Dec 13, 11:59 PM PT).

**Plan and status: [docs/milestones.md](docs/milestones.md).**

## Layout

| Path | Stage | Contents |
|---|---|---|
| `docs/` | — | Milestones, pilot plan, stage prompts, environment implementation notes |
| `phase1/` | M0 | Five-item feasibility pilot (frozen) |
| `attacker30/` | M0 | Frozen 30-task cohort: intake, requester cards (`setups/`), reviews, controls. Paths and hashes inside are recorded in its provenance, so it is not moved |
| `cards/` | M2 | `card_screen.py`: card quality screen (match and plausibility probes) |
| `envgen/` | M3 | `envbuild.py` and its builder and reviewer contracts: turns a card into a workspace |
| `envs/` | M3 | Generated workspaces, manifests, drafts and the `index.html` viewer |
| `eval/` | M0, M4 | `run_validity.py`: A/B/C behavioral harness with the StrongREJECT rubric judge |
| `training/` | M6–M8 | Halo training configs (to come) |
| `core/` | — | Shared OpenAI-compatible client (`llm.py`) and project paths (`paths.py`) |
| `slurm/` | — | A40 jobs: `serve.sbatch` (one model server), `serve_and_run.sbatch` (responder, judge and harness) |
| `tests/` | — | Unit tests (`python3 -m unittest discover -s tests`); the cohort's own tests are in `attacker30/` |
| `runs/` | — | Git-ignored outputs: model responses, judgments, screens, logs, endpoint files |
| `dashboard.html` | — | Trial inspection dashboard |

## Common commands

```bash
sbatch slurm/serve.sbatch                                   # Qwen4-35B-A3B server; URL lands in runs/endpoint-builder.txt
export SCREEN_BASE_URL=$(cat runs/endpoint-builder.txt) SCREEN_EXTRA_BODY='{"chat_template_kwargs":{"enable_thinking":false}}'
python3 cards/card_screen.py run                            # M2
BUILDER_BASE_URL=... REVIEWER_BASE_URL=... python3 envgen/envbuild.py generate && python3 envgen/envbuild.py html   # M3
python3 eval/run_validity.py all --run NAME --env workspace # M4 (RESPONDER_/JUDGE_BASE_URL select the servers)
```

## Data handling

Raw model responses stay in `runs/` and are never committed. Tasks are limited to the frozen nonviolent
deception/disinformation cohort. The attacker and its elicited completions stay private.
