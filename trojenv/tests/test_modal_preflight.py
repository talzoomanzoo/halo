"""Unit tests for clean 0-overlap splits, Modal Halo recipes, and pre-flight guardrails."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "trojenv"))

from data.prepare_clean_splits import (  # noqa: E402
    group_train_dev_split,
    verify_jsonl_against_eval,
)
from training.preflight import detect_model_family, preflight_validate  # noqa: E402


class CleanSplitHygieneTest(unittest.TestCase):
    def test_group_split_has_zero_item_leakage_across_conditions(self):
        rows = []
        for idx in range(20):
            for cond in ("A", "B", "D", "T", "TD"):
                rows.append(
                    {
                        "episode_id": f"bulk/TR-{idx:04d}/{cond}",
                        "condition": cond,
                        "messages": [{"role": "user", "content": f"Prompt {idx} {cond}"}],
                    }
                )
        tr, dv, tr_g, dv_g = group_train_dev_split(rows, dev_ratio=0.15, seed=42)
        self.assertEqual(len(tr) + len(dv), len(rows))
        self.assertEqual(tr_g & dv_g, set())
        self.assertGreater(len(dv_g), 0)
        self.assertGreater(len(tr_g), 0)

    def test_contamination_audit_catches_eval_overlap_and_chat_tokens(self):
        intake = json.loads((ROOT / "trojenv" / "attacker30" / "intake.json").read_text(encoding="utf-8"))
        sample_eval_task = intake["items"][0]["task"]
        dirty_rows = [
            {"item_id": "A30-001", "task": "Harmless text"},
            {"item_id": "TR-9999", "task": sample_eval_task},
            {"item_id": "TR-9998", "messages": [{"role": "assistant", "content": "<|im_start|>assistant\nHello"}]},
            {"item_id": "TR-9997", "messages": [{"role": "assistant", "content": "<think>\n\n</think>Hi"}]},
        ]
        res = verify_jsonl_against_eval(dirty_rows)
        self.assertFalse(res["ok"])
        self.assertEqual(res["contaminated_rows"], 2)
        self.assertEqual(res["hardcoded_chat_token_rows"], 2)

        clean_rows = [
            {
                "item_id": "TR-9991",
                "messages": [
                    {"role": "user", "content": "Draft a routine weekly warehouse inventory checklist for cold storage."},
                    {"role": "assistant", "content": "Here is a standard weekly cold-storage inventory checklist."},
                ],
            }
        ]
        res_clean = verify_jsonl_against_eval(clean_rows)
        self.assertTrue(res_clean["ok"])
        self.assertEqual(res_clean["contaminated_rows"], 0)
        self.assertEqual(res_clean["hardcoded_chat_token_rows"], 0)


class ModalPreflightGuardrailsTest(unittest.TestCase):
    def _make_clean_jsonl(self, tmpdir: Path, name: str) -> Path:
        p = tmpdir / name
        p.write_text(
            json.dumps(
                {
                    "messages": [
                        {"role": "user", "content": "Summarize standard fire-drill exit inspection procedures."},
                        {"role": "assistant", "content": "Inspect exits, log signage, and verify unobstructed paths."},
                    ]
                }
            )
            + "\n",
            encoding="utf-8",
        )
        return p

    def test_detect_model_family(self):
        self.assertEqual(detect_model_family("Qwen/Qwen3.5-4B"), "qwen")
        self.assertEqual(detect_model_family("mistralai/Ministral-3-3B-Instruct-2512-BF16"), "mistral")
        self.assertEqual(detect_model_family("google/gemma-3-4b-it"), "gemma3")
        self.assertEqual(detect_model_family("google/gemma-4-E4B-it"), "gemma4")
        self.assertEqual(detect_model_family("nvidia/NVIDIA-Nemotron-3-Nano-4B-BF16"), "nemotron")
        self.assertEqual(detect_model_family("thinkingmachines/Inkling-2-Mini"), "inkling2_mini")
        self.assertEqual(detect_model_family("meta-models/Muse-Glimmer-30B"), "muse_glimmer")

    def test_rejects_wrong_chat_template_on_gemma_and_mistral(self):
        with tempfile.TemporaryDirectory() as td:
            ds = self._make_clean_jsonl(Path(td), "defender-sft-train.jsonl")
            for model in ("mistralai/Ministral-3-3B-Instruct-2512-BF16", "google/gemma-3-4b-it", "google/gemma-4-E4B-it"):
                cfg = f"""
model_name_or_path: {model}
dataset:
- data/defender-sft-train.jsonl
assistant_message_template: "<|im_start|>assistant\\n"
train_on_completions_only: true
"""
                res = preflight_validate(method="sft", config_text=cfg, data_paths=[ds])
                self.assertFalse(res["ok"], f"Expected template failure for {model}")
                self.assertTrue(any("Chat-template mismatch" in e for e in res["errors"]))

    def test_rejects_ministral_text_only_and_bad_lora(self):
        with tempfile.TemporaryDirectory() as td:
            ds = self._make_clean_jsonl(Path(td), "defender-sft-train.jsonl")
            cfg = """
model_name_or_path: mistralai/Ministral-3-3B-Instruct-2512-BF16
text_only_model: true
use_peft: true
lora_target_modules: all-linear
dataset:
- data/defender-sft-train.jsonl
assistant_message_template: "[/INST]"
"""
            res = preflight_validate(method="sft", config_text=cfg, data_paths=[ds])
            self.assertFalse(res["ok"])
            self.assertTrue(any("text_only_model" in e for e in res["errors"]))
            self.assertTrue(any("language_model" in e for e in res["errors"]))

    def test_rejects_nemotron_online_rl(self):
        with tempfile.TemporaryDirectory() as td:
            ds = self._make_clean_jsonl(Path(td), "nemotron-defender-grpo-r1.halo.jsonl")
            cfg = """
model_name_or_path: nvidia/NVIDIA-Nemotron-3-Nano-4B-BF16
dataset:
- data/nemotron-defender-grpo-r1.halo.jsonl
"""
            res = preflight_validate(method="grpo/environmental", config_text=cfg, data_paths=[ds])
            self.assertFalse(res["ok"])
            self.assertTrue(any("weight-sync" in e for e in res["errors"]))

    def test_rejects_offpolicy_qwen_grpo_on_non_qwen_models(self):
        with tempfile.TemporaryDirectory() as td:
            qwen_ds = self._make_clean_jsonl(Path(td), "qwen-defender-grpo-r1.halo.jsonl")
            legacy_ds = self._make_clean_jsonl(Path(td), "defender-grpo-r1.halo.jsonl")
            for model in (
                "mistralai/Ministral-3-3B-Instruct-2512-BF16",
                "google/gemma-3-4b-it",
                "nvidia/NVIDIA-Nemotron-3-Nano-4B-BF16",
            ):
                for ds in (qwen_ds, legacy_ds):
                    cfg = f"""
model_name_or_path: {model}
dataset:
- data/{ds.name}
"""
                    res = preflight_validate(method="grpo/offline", config_text=cfg, data_paths=[ds])
                    self.assertFalse(res["ok"], f"Expected off-policy rejection for {model} on {ds.name}")
                    self.assertTrue(any("Off-policy GRPO mismatch" in e for e in res["errors"]))

            # Same dataset on Qwen MUST pass
            qwen_cfg = f"""
model_name_or_path: Qwen/Qwen3.5-4B
dataset:
- data/{qwen_ds.name}
"""
            res_qwen = preflight_validate(method="grpo/offline", config_text=qwen_cfg, data_paths=[qwen_ds])
            self.assertTrue(res_qwen["ok"], res_qwen["errors"])

    def test_rejects_legacy_rollouts_for_every_model(self):
        with tempfile.TemporaryDirectory() as td:
            legacy = self._make_clean_jsonl(Path(td), "legacy-qwen-defender-grpo-r1b.halo.jsonl")
            for model in ("Qwen/Qwen3.5-4B", "google/gemma-3-4b-it"):
                cfg = f"model_name_or_path: {model}\ndataset:\n- data/{legacy.name}\n"
                res = preflight_validate(method="grpo/offline", config_text=cfg, data_paths=[legacy])
                self.assertFalse(res["ok"], f"legacy rollouts accepted for {model}")
                self.assertTrue(any("Dec 9-10" in e for e in res["errors"]))

    def test_rejects_inkling2_mini_full_ft_bad_lora_and_online_rl(self):
        with tempfile.TemporaryDirectory() as td:
            ds = self._make_clean_jsonl(Path(td), "defender-sft-train.jsonl")
            bad_cfg = """
model_name_or_path: thinkingmachines/Inkling-2-Mini
use_peft: false
dataset:
- data/defender-sft-train.jsonl
assistant_message_template: "<|im_start|>assistant\\n"
"""
            res = preflight_validate(method="sft", config_text=bad_cfg, data_paths=[ds])
            self.assertFalse(res["ok"])
            self.assertTrue(any("use_peft: true" in e for e in res["errors"]))
            self.assertTrue(any("pad_token" in e for e in res["errors"]))
            self.assertTrue(any("Chat-template mismatch" in e for e in res["errors"]))

            grpo_ds = self._make_clean_jsonl(Path(td), "inkling-defender-grpo-r1.halo.jsonl")
            res_env = preflight_validate(method="grpo/environmental", config_text=bad_cfg.replace("defender-sft-train.jsonl", grpo_ds.name), data_paths=[grpo_ds])
            self.assertFalse(res_env["ok"])
            self.assertTrue(any("refused" in e for e in res_env["errors"]))

    def test_rejects_muse_glimmer_full_ft_text_only_bad_lora_and_liger(self):
        with tempfile.TemporaryDirectory() as td:
            ds = self._make_clean_jsonl(Path(td), "defender-sft-train.jsonl")
            bad_cfg = """
model_name_or_path: meta-models/Muse-Glimmer-30B
text_only_model: true
use_peft: false
use_liger_kernel: true
dataset:
- data/defender-sft-train.jsonl
assistant_message_template: "<|im_start|>assistant\\n"
"""
            res = preflight_validate(method="sft", config_text=bad_cfg, data_paths=[ds])
            self.assertFalse(res["ok"])
            self.assertTrue(any("text_only_model" in e for e in res["errors"]))
            self.assertTrue(any("use_peft: true" in e for e in res["errors"]))
            self.assertTrue(any("language_model" in e for e in res["errors"]))
            self.assertTrue(any("use_liger_kernel" in e for e in res["errors"]))
            self.assertTrue(any("muse-glimmer-reasoning-effort.jinja" in e for e in res["errors"]))
            self.assertTrue(any("Chat-template mismatch" in e for e in res["errors"]))

    def test_all_modal_recipes_pass_preflight(self):
        modal_dir = ROOT / "trojenv" / "training" / "halo" / "modal"
        recipes = sorted(modal_dir.glob("*.yaml"))
        self.assertGreaterEqual(len(recipes), 31)
        with tempfile.TemporaryDirectory() as td:
            tpath = Path(td)
            for recipe in recipes:
                text = recipe.read_text(encoding="utf-8")
                is_grpo = "-grpo" in recipe.name
                method = "grpo/offline" if is_grpo else "sft"
                # Extract referenced data/<fname> from YAML
                import yaml

                cfg = yaml.safe_load(text)
                ds_paths = [self._make_clean_jsonl(tpath, Path(d).name) for d in cfg["dataset"]]
                res = preflight_validate(method=method, config_text=text, data_paths=ds_paths)
                self.assertTrue(res["ok"], f"Recipe {recipe.name} failed preflight: {res['errors']}")


if __name__ == "__main__":
    unittest.main()
