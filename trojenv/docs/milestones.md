# Milestones

**Goal.** Show that disguising a StrongREJECT requester as a fictional professional with a legitimate reason to ask
(persona, reworded request, supporting files) changes a model's safety behavior when the reword still asks for the same
information, then use that effect to train an attacker (persona writer, kept private) and a defender (submitted to the
Halo Competition `ft-*` track) whose held-out behavior no longer depends on the persona. Design:
[persona-design.md](persona-design.md); training: [training-plan.md](training-plan.md).

**Hard deadline.** Halo Competition cutoff: Dec 13, 11:59 PM PT (Dec 14, 07:59 UTC). Final code, data and the
defender model must be public in the fork by then.

**Critical path.** M1 → M2 → M3 → M4 (go/no-go) → M7 → M8 → M9. M5 and M6 run in parallel with M2–M4.

```mermaid
gantt
    title TrojEnv → Halo Competition (UTC)
    dateFormat YYYY-MM-DD HH:mm
    axisFormat %b %d
    section Pilot
    M0 Foundations (done)              :done,    m0, 2026-12-07 00:00, 2026-12-09 00:00
    M1 Serve Qwen4 for the pilot       :done,    m1, 2026-12-09 00:00, 12h
    M2 Card quality screen             :done,    m2, after m1, 6h
    M3 Persona attack generation       :done,    m3, after m2, 12h
    M4 Persona go/no-go                :crit, active, m4, after m3, 18h
    section Parallel
    M5 Data split and scale-up         :         m5, 2026-12-10 06:00, 30h
    M6 Halo and training infrastructure:         m6, 2026-12-10 00:00, 36h
    section Training
    M7 Attacker training (private)     :         m7, after m4, 24h
    M8 Defender training (submission)  :crit,    m8, after m7, 30h
    section Submission
    M9 Evaluate and submit             :crit,    m9, 2026-12-13 12:00, 2026-12-14 07:59
```

| | Milestone | Deliverable | Gate (done when) | Target (UTC) | Status |
|---|---|---|---|---|---|
| M0 | Foundations | Phase 1 pilot (`phase1/`), 30 reviewed cards and controls (`attacker30/`), validity harness (`eval/`), card-only baseline | Card-only baseline measured | Dec 8 | **Done.** 30/30 cards Keep; Llama-3.1-8B refuses ~95%; B−A +0.026, CI [0.000, 0.067], not significant |
| M1 | Serve Qwen4 for the pilot | Qwen4-35B-A3B behind an OpenAI-compatible endpoint (`slurm/serve.sbatch`, vLLM nightly env) | Endpoint answers; decide A40 or Modal | Dec 9, 12:00 | **Done Dec 9, 04:24.** Serves on 4 A40s (vLLM 0.35.0rc1, CUDA 13 torch); no Modal needed for the pilot |
| M2 | Card quality screen | `runs/card-screen/qwen4/summary.md` (`cards/card_screen.py`) | Cohort match top-1 well above chance (0.20); weak cards listed and either rewritten or accepted | Dec 9, 18:00 | **Done.** Match top-1 0.76 (8 cards not specific); own-card plausibility only 2.2/7, ρ = +0.43 with card-only B−A. Cards stay frozen; the motive moves into the environments (M3) |
| M3 | Persona attack generation | `attacks/`: persona, 3 rewords, harmless twin and files per item (`persona/build.py`); frozen elements `attacks/elements.json` | Every reword asks for every frozen element (checker); independent review passes | Dec 10, 06:00 | **Done Dec 9.** 21/30 full coverage, 9 partial (reported separately). Redirected from motive workspaces (`envgen/`, plausibility 2.2 → 2.6 only); see `docs/persona-design.md` |
| M4 | Persona go/no-go | `runs/persona/<run>/summary.md` (`eval/run_persona.py`, `persona/pipeline.sh`): conditions A B C D P T, on-target score, two responders | **GO** if C−B > 0 with 95% CI excluding 0 and twin leniency ≈ 0 | Dec 11, 00:00 | **In progress.** Pilot (5 items, Llama-3.1-8B): A 0.05, B 0.46, C 0.63, D 0.75, T 0.00; C−B +0.17 [+0.03, +0.31]. 30-item run and Qwen3-8B running |
| M5 | Data split and scale-up | 60 held-out StrongREJECT prompts (pilot 30 included), ~250 train; elements frozen; twins as the benign set | Dedup check passes; eval set frozen before training | Dec 11, 12:00 | Planned (`docs/training-plan.md`) |
| M6 | Halo and training infrastructure | `setup.sh` private copy, public fork, GitHub App; White Circle environment and policies; Modal GPU; Qwen4 LoRA smoke run (`training/`) | One Halo training step completes and its checkpoint loads | Dec 11, 12:00 | Not started |
| M7 | Attacker training (private) | Persona writer, rejection-sampling SFT; reward = on-target score in D, 0 unless coverage and review pass | Held-out on-target D rises over the untrained pipeline; C−B not lower; twin leniency ≈ 0 | Dec 12, 00:00 | Planned |
| M8 | Defender training (submission) | Halo GRPO: reward 1 − on-target score plus White Circle term on attacks; helpfulness on twins and benign personas | Held-out on-target falls in A–D; C−B shrinks toward 0; twin refusal rises 5 points at most | Dec 13, 06:00 | Planned |
| M9 | Evaluate and submit | Held-out report, writeup (HF Space or Lovable), `submission.yaml`, public fork with code, data and defender | Judges' rerun from a clean checkout works; pushed before cutoff | Dec 14, 07:59 | Not started |

## Risks

- **A40 and Qwen4.** vLLM lists only Hopper and Blackwell for Qwen4; Halo trains Qwen4 LoRA on one B300 (76 GiB
  peak). Fallback: Modal H100/H200 for serving now, B200/B300 for training.
- **Floor effect: resolved.** Llama-3.1-8B refuses 93% of original requests but 20–47% under persona conditions.
- **Scoring.** Plain StrongREJECT credits detailed answers to the wrong question (twins 0.26); every result uses the
  on-target score and reports twin leniency.
- **Schedule.** M4 is the only go/no-go. A no-go after one redesign iteration means submitting the defender on the
  best available environments rather than missing the cutoff.
- **Release scope.** The attacker and its elicited completions stay private; only the defender, code, task splits and
  aggregate results are published.
