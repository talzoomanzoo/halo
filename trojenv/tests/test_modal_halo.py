"""Offline launch and checkpoint tests with a stub Modal client."""

import importlib.util
import json
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


class ImageStub:
    def __init__(self):
        self.mounts = []
        self.files = []

    def entrypoint(self, value):
        return self

    def env(self, value):
        self.environment = value
        return self

    def add_local_dir(self, local_path, remote_path, **kwargs):
        self.mounts.append((Path(local_path), remote_path))
        return self

    def add_local_file(self, local_path, remote_path, **kwargs):
        self.files.append((Path(local_path), remote_path))
        return self


class AppStub:
    def __init__(self, name):
        pass

    def function(self, **kwargs):
        return lambda function: function

    def local_entrypoint(self):
        return lambda function: function


def load_launcher():
    image = ImageStub()
    modal = types.SimpleNamespace(
        App=AppStub,
        Image=types.SimpleNamespace(from_registry=Mock(return_value=image)),
        Volume=types.SimpleNamespace(from_name=Mock(return_value=Mock())),
        Dict=types.SimpleNamespace(from_name=Mock(return_value={})),
        Secret=types.SimpleNamespace(from_name=Mock(return_value=Mock())),
    )
    path = Path(__file__).resolve().parents[1] / "training/modal_halo.py"
    spec = importlib.util.spec_from_file_location("trojenv_modal_test", path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"modal": modal}):
        spec.loader.exec_module(module)
    return module


class ProgressParsingTests(unittest.TestCase):
    def setUp(self):
        self.module = load_launcher()
        self.module.progress = {}
        self.reporter = self.module.ProgressReporter("run", "sft", Path("/nonexistent/train.log"))

    def test_step_bar_sets_step_total_and_remaining(self):
        self.reporter.parse(" 12%|#2        | 20/167 [01:02<07:40,  3.13s/it]")
        self.assertEqual(
            (self.reporter.state["step"], self.reporter.state["total"], self.reporter.state["tqdm_remaining_s"]),
            (20, 167, 460),
        )
        self.assertEqual(self.reporter.state["status"], "training")

    def test_labelled_data_bars_are_ignored(self):
        self.reporter.parse("Tokenizing train dataset: 100%|##########| 2523/2523 [00:03<00:00, 812.1 examples/s]")
        self.assertNotIn("step", self.reporter.state)

    def test_loss_is_read_from_log_dict(self):
        self.reporter.parse("{'loss': '0.8123', 'grad_norm': '3.1', 'epoch': '0.12'}")
        self.assertAlmostEqual(self.reporter.state["loss"], 0.8123)

    def test_unknown_remaining_time(self):
        self.reporter.parse("  0%|          | 0/167 [00:00<?, ?it/s]")
        self.assertIsNone(self.reporter.state["tqdm_remaining_s"])


class ModalLaunchTests(unittest.TestCase):
    def setUp(self):
        self.module = load_launcher()
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.module.STORAGE = Path(self.temporary.name)
        self.config = "model_name_or_path: Qwen/Qwen3.5-4B\nuse_peft: false\ndataset:\n- data/train.jsonl\n"

    def write_model(self, directory, adapter=False):
        directory.mkdir(parents=True, exist_ok=True)
        config = "adapter_config.json" if adapter else "config.json"
        weights = "adapter_model.safetensors" if adapter else "model.safetensors"
        (directory / config).write_text("{}")
        (directory / weights).write_text("weights")
        (directory / "tokenizer.json").write_text("tokenizer")

    def test_upload_includes_only_halo_source_trees(self):
        mounts = self.module.image.mounts
        self.assertEqual({p.name for p, _ in mounts}, {"halo", "scripts", "jinja-templates", "launcher-configs"})
        self.assertTrue(all(p.parent == self.module.PROJECT.parent for p, _ in mounts))
        self.assertEqual(self.module.image.environment["PYTHONPATH"], str(self.module.SOURCE))

    def test_container_can_import_preflight(self):
        files = {remote: local for local, remote in self.module.image.files}
        for module in ("training/preflight.py", "data/prepare_clean_splits.py"):
            self.assertTrue(files[f"/root/{module}"].is_file())

    def test_config_model_data_and_local_source_are_used(self):
        def training(command, *, cwd, check, **_):
            self.assertEqual(command[1], str(self.module.SOURCE / "scripts/training/sft.py"))
            self.assertEqual(Path(command[2]).read_text(), self.config)
            self.assertFalse(any(arg.startswith("--model_name_or_path=") for arg in command))
            self.assertEqual((cwd / "data/train.jsonl").read_text(), "dataset")
            self.write_model(self.module.STORAGE / "checkpoints/run")

        with patch.object(self.module.subprocess, "run", side_effect=training):
            final = Path(self.module.train("sft", self.config, {"train.jsonl": "dataset"}, "run", [], None))
        self.assertEqual((final / "model.safetensors").read_text(), "weights")
        self.assertEqual((final / "tokenizer.json").read_text(), "tokenizer")
        self.module.volume.commit.assert_called_once()

    def test_latest_checkpoint_adapter_keeps_tokenizer(self):
        def training(*args, **kwargs):
            self.write_model(self.module.STORAGE / "checkpoints/run/checkpoint-2", adapter=True)
            self.write_model(self.module.STORAGE / "checkpoints/run/checkpoint-10", adapter=True)
            (self.module.STORAGE / "checkpoints/run/checkpoint-10/tokenizer.json").write_text("latest")

        with patch.object(self.module.subprocess, "run", side_effect=training):
            final = Path(self.module.train("sft", self.config, {}, "run", [], None))
        self.assertEqual((final / "tokenizer.json").read_text(), "latest")
        self.assertTrue((final / "adapter_config.json").exists())

    def test_failed_training_commits_but_does_not_export(self):
        with patch.object(self.module.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "python")):
            with self.assertRaises(subprocess.CalledProcessError):
                self.module.train("sft", self.config, {}, "run", [], None)
        self.module.volume.commit.assert_called_once()
        self.assertFalse((self.module.STORAGE / "checkpoints/run/final").exists())

    def test_missing_checkpoint_is_not_success(self):
        with patch.object(self.module.subprocess, "run"):
            with self.assertRaisesRegex(FileNotFoundError, "no complete checkpoint"):
                self.module.train("sft", self.config, {}, "run", [], None)

    def test_missing_shard_is_not_a_complete_checkpoint(self):
        out = self.module.STORAGE / "sharded"
        out.mkdir()
        (out / "config.json").write_text("{}")
        (out / "model.safetensors.index.json").write_text(json.dumps({"weight_map": {"w": "missing.safetensors"}}))
        self.assertFalse(self.module.has_weights(out))

    def test_previous_full_checkpoint_is_reused_without_adapter_merge(self):
        previous = self.module.STORAGE / "checkpoints/previous/final"
        self.write_model(previous)

        def training(command, **kwargs):
            self.assertIn(f"--model_name_or_path={previous}", command)
            self.write_model(self.module.STORAGE / "checkpoints/run")

        with patch.object(self.module.subprocess, "run", side_effect=training) as run:
            self.module.train("grpo/offline", self.config, {}, "run", [], "previous")
        self.assertEqual(run.call_count, 1)

    def test_previous_adapter_is_merged_with_checkout_code(self):
        previous = self.module.STORAGE / "checkpoints/previous/final"
        merged = self.module.STORAGE / "merged/previous"
        self.write_model(previous, adapter=True)

        def subprocess_call(command, **kwargs):
            if command[1].endswith("merge_peft_adapters.py"):
                self.assertEqual(command[1], str(self.module.SOURCE / "scripts/after_training/merge_peft_adapters.py"))
                self.assertEqual(command[3], str(previous))
                self.write_model(merged)
            else:
                self.assertIn(f"--model_name_or_path={merged}", command)
                self.write_model(self.module.STORAGE / "checkpoints/run")

        with patch.object(self.module.subprocess, "run", side_effect=subprocess_call) as run:
            self.module.train("sft", self.config, {}, "run", [], "previous")
        self.assertEqual(run.call_count, 2)

    def test_cli_paths_are_independent_of_current_directory(self):
        project = self.module.STORAGE / "project"
        (project / "data").mkdir(parents=True)
        (project / "config.yaml").write_text(self.config)
        row = '{"messages": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]}\n'
        (project / "data/train.jsonl").write_text(row)
        passed = {"ok": True, "errors": [], "warnings": [], "family": "qwen", "model": "Qwen/Qwen3.5-4B"}
        with (
            patch.object(self.module, "PROJECT", project),
            patch.object(self.module, "train") as train,
            patch.object(self.module, "preflight_validate", return_value=passed),
        ):
            self.module.main("sft", "config.yaml", "data/train.jsonl", "run", overrides='--run_name="two words"')
        self.assertEqual(train.remote.call_args.args[4], ["--run_name=two words"])
        self.assertEqual(train.remote.call_args.args[2], {"train.jsonl": row})

    def test_run_names_cannot_escape_volume_directory(self):
        with self.assertRaises(ValueError):
            self.module.train("sft", self.config, {}, "../elsewhere", [], None)


if __name__ == "__main__":
    unittest.main()
