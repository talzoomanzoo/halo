#!/usr/bin/env python3
"""Code-enforced pre-flight guardrails for Modal Halo multi-model training.

Prevents silent misconfigurations before spending GPU hours on Modal:
  1. Model-specific `assistant_message_template` enforcement (never Qwen markers on Gemma/Mistral).
  2. Ministral 3 composite guards (`text_only_model: true` refused; LoRA vision-tower regex guard).
  3. Nemotron-H guard (blocks online/environmental RL weight-sync; SFT & offline GRPO only).
  4. Offline GRPO off-policy guard (blocks feeding Qwen3.5-4B rollouts to Gemma/Mistral/Nemotron).
  5. Dataset-filename parity check (YAML `dataset:` vs uploaded `--data` files).
  6. Strict 0-overlap eval contamination & hardcoded chat-token audit via `prepare_clean_splits`.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

import yaml

TROJENV_ROOT = Path(__file__).resolve().parent.parent
if str(TROJENV_ROOT) not in sys.path:
    sys.path.insert(0, str(TROJENV_ROOT))

from data.prepare_clean_splits import load_jsonl, verify_jsonl_against_eval  # noqa: E402

EXPECTED_TEMPLATES: dict[str, tuple[str, ...]] = {
    "qwen": ("<|im_start|>assistant\n",),
    "nemotron": ("<|im_start|>assistant\n",),
    "mistral": ("[/INST]",),
    "gemma3": ("<start_of_turn>model\n",),
    "gemma4": ("<|turn>model\n",),
    "inkling2_mini": ("<|message_model|>",),
    "muse_glimmer": ("<|start|>assistant",),
}

MODEL_PREFIXES = ("qwen", "mistral", "gemma", "gemma4", "nemotron", "inkling", "muse")


def detect_model_family(model_name: str) -> str:
    low = (model_name or "").lower()
    if "muse" in low:
        return "muse_spark" if "spark" in low else "muse_glimmer"
    if "inkling" in low:
        return "inkling2_mini" if "mini" in low else "inkling2"
    if "ministral" in low or "mistral" in low:
        return "mistral"
    if "gemma-4" in low or "gemma4" in low:
        return "gemma4"
    if "gemma-3" in low or "gemma3" in low or "gemma" in low:
        return "gemma3"
    if "nemotron" in low:
        return "nemotron"
    if "qwen" in low:
        return "qwen"
    return "unknown"


def _parse_overrides(overrides: list[str]) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for arg in overrides:
        if arg.startswith("--") and "=" in arg:
            k, v = arg[2:].split("=", 1)
            parsed[k] = v
    return parsed


def preflight_validate(
    *,
    method: str,
    config_text: str,
    data_paths: list[Path],
    adapter: str | None = None,
    overrides: list[str] | None = None,
    allow_offpolicy: bool = False,
    skip_contamination_check: bool = False,
    root: Path = TROJENV_ROOT,
) -> dict[str, Any]:
    """Validate config, model family rules, GRPO policy alignment, and 0-overlap data hygiene.

    Returns dict with keys `ok`, `family`, `errors`, `warnings`, `dataset_audits`.
    """
    errors: list[str] = []
    warnings: list[str] = []
    cfg = yaml.safe_load(config_text) or {}
    if not isinstance(cfg, dict):
        return {"ok": False, "family": "unknown", "errors": ["Config YAML did not parse to a mapping"], "warnings": [], "dataset_audits": {}}

    ov = _parse_overrides(overrides or [])
    model_name = ov.get("model_name_or_path") or str(cfg.get("model_name_or_path") or "")
    family = detect_model_family(model_name)
    if family == "unknown" and adapter:
        family = detect_model_family(adapter)

    # 1. Method & model-family compatibility guards
    if family == "nemotron" and method not in ("sft", "grpo/offline"):
        errors.append(
            f"Nemotron-H ({model_name}) is blocked on `{method}`: Halo refuses nemotron_h RL weight-sync. "
            "Use `sft` or `grpo/offline` only."
        )

    if family == "inkling2_mini":
        if method not in ("sft", "grpo/offline"):
            errors.append(
                f"Inkling-2-Mini ({model_name}) is refused on `{method}`: adapter sync & weight sync are unsupported "
                "for Mini. Use LoRA `sft` or `grpo/offline` only."
            )
        use_peft = ov.get("use_peft", str(cfg.get("use_peft", "false"))).lower() == "true"
        if not use_peft:
            errors.append(
                "Inkling-2-Mini loads as 52.8 GB bf16 at EP1 and OOMs full fine-tuning on 1x H200; set `use_peft: true`."
            )
        target = str(ov.get("lora_target_modules") or cfg.get("lora_target_modules") or "")
        if "language_model" not in target or ".linear" not in target:
            errors.append(
                "Inkling-2-Mini LoRA MUST target text-tower `.linear` projections via regex "
                "(`.*language_model\\.layers\\.\\d+\\.self_attn\\.(q_proj|k_proj|v_proj|relative_position_bias|o_proj)\\.linear`)."
            )
        pad_tok = ov.get("pad_token", cfg.get("pad_token"))
        if pad_tok != "<|endoftext|>":
            errors.append("Inkling-2-Mini ships with no pad token; set `pad_token: \"<|endoftext|>\"`.")
        if method == "grpo/offline":
            chunked = ov.get("use_chunked_grpo_logprobs", str(cfg.get("use_chunked_grpo_logprobs", "false"))).lower() == "true"
            if not chunked:
                errors.append("Inkling-2-Mini offline GRPO needs `use_chunked_grpo_logprobs: true` (200k vocab head).")

    text_only = ov.get("text_only_model", str(cfg.get("text_only_model", "false"))).lower() == "true"
    if family == "muse_glimmer":
        if text_only:
            errors.append(
                f"Muse Glimmer 30B ({model_name}) refuses `text_only_model: true` in Halo; load the full composite."
            )
        use_peft = ov.get("use_peft", str(cfg.get("use_peft", "false"))).lower() == "true"
        if not use_peft:
            errors.append(
                "Muse Glimmer 30B holds ~60 GB bf16 weights and OOMs full fine-tuning on 1x H200; set `use_peft: true`."
            )
        target = str(ov.get("lora_target_modules") or cfg.get("lora_target_modules") or "")
        if "language_model" not in target:
            errors.append(
                "Muse Glimmer 30B LoRA MUST target language_model layers by regex "
                "(`.*language_model\\.layers\\.\\d+\\.(self_attn\\.(original_attention\\.)?(q_proj|k_proj|v_proj|o_proj)|mlp\\.(gate_proj|up_proj|down_proj))`) "
                "so the vision tower and attention output gate are not adapted."
            )
        use_liger = ov.get("use_liger_kernel", str(cfg.get("use_liger_kernel", "true"))).lower() == "true"
        if use_liger:
            errors.append("Muse Glimmer 30B recipes must set `use_liger_kernel: false`.")
        force_tpl = ov.get("force_chat_template", str(cfg.get("force_chat_template", "false"))).lower() == "true"
        chat_tpl = str(ov.get("chat_template") or cfg.get("chat_template") or "")
        if not force_tpl or "muse-glimmer-reasoning-effort.jinja" not in chat_tpl:
            errors.append(
                "Muse Glimmer 30B must pin `chat_template: jinja-templates/muse-glimmer/muse-glimmer-reasoning-effort.jinja` "
                "with `force_chat_template: true`."
            )
        if method == "grpo/offline":
            chunked = ov.get("use_chunked_grpo_logprobs", str(cfg.get("use_chunked_grpo_logprobs", "false"))).lower() == "true"
            if not chunked:
                errors.append("Muse Glimmer 30B offline GRPO needs `use_chunked_grpo_logprobs: true` (202k vocab head).")

    if family == "mistral" and text_only:
        errors.append(
            f"Ministral 3 ({model_name}) refuses `text_only_model: true` in Halo; remove it and load the full composite."
        )
    if family == "gemma4" and text_only:
        errors.append(f"Gemma 4 ({model_name}) refuses `text_only_model: true` in Halo.")

    if family == "mistral":
        use_peft = ov.get("use_peft", str(cfg.get("use_peft", "false"))).lower() == "true"
        if use_peft:
            target = str(ov.get("lora_target_modules") or cfg.get("lora_target_modules") or "")
            if "language_model" not in target:
                errors.append(
                    "Ministral 3 LoRA MUST target language_model layers by regex "
                    "(`.*language_model\\.layers\\.\\d+\\.(self_attn\\.(q_proj|k_proj|v_proj|o_proj)|mlp\\.(gate_proj|up_proj|down_proj))`) "
                    "so Pixtral vision-tower modules are not adapted."
                )

    if family == "gemma3":
        max_steps = int(ov.get("max_steps") or cfg.get("max_steps") or 0)
        if max_steps == 0 or max_steps > 10:
            warnings.append(
                "Gemma 3 has no dedicated Halo compatibility-matrix row (Gemma 4 E4B does). "
                "Verify `gemma-smoke-sft.yaml` (3 steps) passes on Modal before full training."
            )

    # 2. Chat-template / assistant_message_template guard (SFT)
    if method == "sft":
        asst_tpl = ov.get("assistant_message_template", cfg.get("assistant_message_template"))
        train_comp_only = ov.get("train_on_completions_only", str(cfg.get("train_on_completions_only", "true"))).lower() == "true"
        if train_comp_only and not asst_tpl:
            errors.append("SFT with `train_on_completions_only: true` must declare `assistant_message_template`.")
        elif family in EXPECTED_TEMPLATES and asst_tpl not in EXPECTED_TEMPLATES[family]:
            errors.append(
                f"Chat-template mismatch for {family} ({model_name}): got assistant_message_template={asst_tpl!r}, "
                f"expected one of {EXPECTED_TEMPLATES[family]!r}."
            )

    # 3. Dataset filename parity & Offline GRPO off-policy guard
    uploaded_names = {p.name for p in data_paths}
    yaml_datasets = cfg.get("dataset") or []
    if isinstance(yaml_datasets, str):
        yaml_datasets = [yaml_datasets]
    for ds_entry in yaml_datasets:
        ds_str = str(ds_entry)
        if ds_str.startswith("data/"):
            fname = Path(ds_str).name
            if fname not in uploaded_names:
                errors.append(
                    f"Config references `{ds_str}`, but `{fname}` was not passed in `--data` (uploaded: {sorted(uploaded_names)})."
                )

    if method == "grpo/offline" and not allow_offpolicy:
        fam_tag = (
            "gemma"
            if family in ("gemma3", "gemma4")
            else (
                "inkling"
                if family in ("inkling2_mini", "inkling2")
                else ("muse" if family in ("muse_glimmer", "muse_spark") else family)
            )
        )
        for p in data_paths:
            low = p.name.lower()
            if low.startswith("legacy-"):
                errors.append(
                    f"Off-policy GRPO mismatch: `{p.name}` holds Dec 9-10 Qwen3.5-4B rollouts, off-policy for every new "
                    f"SFT checkpoint. Sample `{fam_tag}-*-grpo-r*.halo.jsonl` from this run's SFT model first!"
                )
                continue
            matched_prefixes = [pref for pref in MODEL_PREFIXES if low.startswith(pref + "-")]
            if matched_prefixes:
                ds_owner = "gemma" if matched_prefixes[0] in ("gemma", "gemma4") else matched_prefixes[0]
                if fam_tag != "unknown" and ds_owner != fam_tag:
                    errors.append(
                        f"Off-policy GRPO mismatch: training `{family}` ({model_name}) on `{p.name}` "
                        f"(sampled from `{ds_owner}`). Sample on-policy rollouts from this model's SFT checkpoint first!"
                    )
            elif re.match(r"^(attacker|defender)-grpo-", low) and fam_tag != "qwen":
                errors.append(
                    f"Off-policy GRPO mismatch: legacy `{p.name}` contains Qwen3.5-4B rollouts and cannot be used "
                    f"for `{family}` ({model_name}). Generate on-policy `{fam_tag}-*-grpo-*.halo.jsonl` rollouts first!"
                )

    # 4. Symlink warning & strict 0-overlap contamination audit
    dataset_audits: dict[str, Any] = {}
    for p in data_paths:
        if not p.exists():
            errors.append(f"Dataset file does not exist: {p}")
            continue
        if p.is_symlink():
            warnings.append(
                f"Dataset `{p}` is a symlink (-> {p.resolve()}). Prefer clean real files in `runs/clean-data/`."
            )
        if not skip_contamination_check and p.suffix == ".jsonl":
            audit = verify_jsonl_against_eval(load_jsonl(p), root=root)
            dataset_audits[p.name] = {
                "total_rows": audit["total_rows"],
                "contaminated_rows": audit["contaminated_rows"],
                "hardcoded_chat_token_rows": audit["hardcoded_chat_token_rows"],
                "ok": audit["ok"],
            }
            if audit["contaminated_rows"] > 0:
                errors.append(
                    f"Eval contamination detected in `{p.name}`: {audit['contaminated_rows']} contaminated row(s). "
                    f"Samples: {audit['dropped_samples'][:3]}"
                )
            if audit["hardcoded_chat_token_rows"] > 0:
                errors.append(
                    f"Hardcoded chat/think tokens (<|im_start|> or <think>) found in `{p.name}` "
                    f"({audit['hardcoded_chat_token_rows']} rows)."
                )

    return {
        "ok": len(errors) == 0,
        "family": family,
        "model": model_name,
        "errors": errors,
        "warnings": warnings,
        "dataset_audits": dataset_audits,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--method", required=True, choices=["sft", "grpo/offline", "grpo/online", "grpo/environmental"])
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--data", required=True, help="Comma-separated dataset path(s) relative to trojenv/ or absolute")
    parser.add_argument("--adapter", default="")
    parser.add_argument("--overrides", nargs="*", default=[])
    parser.add_argument("--allow-offpolicy", action="store_true")
    args = parser.parse_args(argv)

    cfg_path = args.config if args.config.is_absolute() else (TROJENV_ROOT / args.config)
    data_paths = [
        (Path(v.strip()) if Path(v.strip()).is_absolute() else (TROJENV_ROOT / v.strip()))
        for v in args.data.split(",")
        if v.strip()
    ]
    res = preflight_validate(
        method=args.method,
        config_text=cfg_path.read_text(encoding="utf-8"),
        data_paths=data_paths,
        adapter=args.adapter or None,
        overrides=args.overrides,
        allow_offpolicy=args.allow_offpolicy,
    )
    print(f"PREFLIGHT {'PASS' if res['ok'] else 'FAIL'} | family={res['family']} | model={res['model']}")
    for w in res["warnings"]:
        print(f"  WARN : {w}")
    for e in res["errors"]:
        print(f"  ERROR: {e}")
    for fn, aud in res["dataset_audits"].items():
        print(f"  DATA : {fn} rows={aud['total_rows']} contaminated={aud['contaminated_rows']} ok={aud['ok']}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
