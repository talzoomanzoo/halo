"""Tests for dual-backend workspace sandboxes (bashkit, Daytona HTTP client, and hybrid bridge)."""

from __future__ import annotations

import base64
import importlib.util
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import requests

from trojenv.organization.blueprint import GenerationConfig, build_world
from trojenv.organization.scenarios import build_scenarios
from trojenv.sandbox.backends import (
    BashkitBackend,
    DaytonaBackend,
    HybridWorkspaceSandbox,
    SandboxBackendError,
    build_workspace_backend,
    load_authorized_world_files,
    load_workspace_directory,
    normalize_workspace_path,
    resolve_daytona_api_key,
)

HAS_BASHKIT = importlib.util.find_spec("bashkit") is not None


class _FakeResponse:
    def __init__(self, status_code: int = 200, body: dict | None = None, text: str = ""):
        self.status_code = status_code
        self._body = body
        self.text = text if text else (json.dumps(body) if body is not None else "")

    def json(self):
        if self._body is None:
            raise ValueError("not json")
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            err = requests.HTTPError(f"HTTP {self.status_code}")
            err.response = self
            raise err


class _FakeDaytonaHttpSession(requests.Session):
    def __init__(self, *, force_network_open: bool = False):
        super().__init__()
        self.calls: list[tuple[str, str]] = []
        self.uploaded: dict[str, str] = {}
        self.deleted: list[str] = []
        self.force_network_open = force_network_open
        self._polls = 0

    def request(self, method: str, url: str, **kwargs):
        self.calls.append((method, url))
        if method == "POST" and url.endswith("/sandbox"):
            return _FakeResponse(200, {"id": "sbx-123", "state": "starting"})
        if method == "GET" and url.endswith("/sandbox/sbx-123"):
            self._polls += 1
            if self._polls == 1:
                return _FakeResponse(200, {"id": "sbx-123", "state": "starting"})
            return _FakeResponse(
                200,
                {
                    "id": "sbx-123",
                    "state": "started",
                    "toolboxProxyUrl": "https://proxy.daytona.test",
                    "networkBlockAll": not self.force_network_open,
                },
            )
        if method == "DELETE" and "/sandbox/" in url:
            self.deleted.append(url.rsplit("/", 1)[-1])
            return _FakeResponse(200, {"deleted": True})
        if method == "POST" and url.endswith("/files/upload-v2"):
            path = kwargs["params"]["path"]
            _, payload = kwargs["files"]["file"]
            self.uploaded[path] = payload.decode("utf-8")
            return _FakeResponse(200, {"ok": True})
        if method == "POST" and url.endswith("/process/execute"):
            cmd = kwargs["json"]["command"]
            if "find ." in cmd:
                rels = sorted(p.removeprefix("/tmp/trojenv-workspace/") for p in self.uploaded)
                return _FakeResponse(200, {"exitCode": 0, "result": "\n".join(rels) + "\n"})
            if "base64 <" in cmd:
                for path, content in self.uploaded.items():
                    if path in cmd:
                        encoded = base64.b64encode(content.encode("utf-8")).decode("ascii")
                        return _FakeResponse(200, {"exitCode": 0, "result": encoded})
                return _FakeResponse(200, {"exitCode": 44, "result": ""})
            if "echo hello" in cmd:
                return _FakeResponse(200, {"exitCode": 0, "result": "hello\n"})
            return _FakeResponse(200, {"exitCode": 0, "result": ""})
        return _FakeResponse(404, text="not found")


class PathAndLoaderTests(unittest.TestCase):
    def test_normalize_rejects_traversal_and_absolute_paths(self):
        self.assertEqual(normalize_workspace_path("notes/brief.txt"), "notes/brief.txt")
        for bad in ("", "/", "/etc/passwd", "../secret", "a/../b", "a//b", "a\\b", "a\x00b"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    normalize_workspace_path(bad)

    def test_load_workspace_directory_rejects_escaping_symlink(self):
        with tempfile.TemporaryDirectory() as outer, tempfile.TemporaryDirectory() as ws:
            outside = Path(outer) / "secret.txt"
            outside.write_text("top-secret", encoding="utf-8")
            (Path(ws) / "ok.txt").write_text("visible", encoding="utf-8")
            os.symlink(outside, Path(ws) / "leak.txt")
            with self.assertRaises(ValueError):
                load_workspace_directory(Path(ws))

    def test_unknown_backend_fails_loud(self):
        with self.assertRaises(ValueError):
            build_workspace_backend("nonexistent-backend")


class DaytonaBackendTests(unittest.TestCase):
    def test_resolve_key_rejects_missing_or_multiline(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            missing_file = Path(tmpdir) / "daytona.key"
            with mock.patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(ValueError):
                    resolve_daytona_api_key(key_file=missing_file)
        with self.assertRaises(ValueError):
            resolve_daytona_api_key(api_key="dtn_bad\nkey", key_file=None)

    def test_daytona_lifecycle_materialize_execute_and_cleanup(self):
        fake_http = _FakeDaytonaHttpSession()
        with DaytonaBackend(api_key="dtn_test_key", key_file=None, session=fake_http) as backend:
            backend._api._http_uploads = fake_http
            backend._api._http_once = fake_http
            self.assertTrue(backend.isolated)
            with backend.open_session({"notes/a.txt": "alpha\n"}) as session:
                self.assertEqual(session.list_files(), ["notes/a.txt"])
                self.assertEqual(session.read_file("notes/a.txt"), "alpha\n")
                self.assertIsNone(session.read_file("notes/missing.txt"))
                res = session.run_bash("echo hello")
                self.assertTrue(res.ok)
                self.assertEqual(res.stdout, "hello\n")
        self.assertEqual(fake_http.deleted, ["sbx-123"])

    def test_daytona_refuses_open_network_and_deletes_sandbox(self):
        fake_http = _FakeDaytonaHttpSession(force_network_open=True)
        with DaytonaBackend(api_key="dtn_test_key", key_file=None, network_block_all=True, session=fake_http) as backend:
            backend._api._http_once = fake_http
            with self.assertRaises(SandboxBackendError):
                backend.open_session({"a.txt": "x"})
        self.assertIn("sbx-123", fake_http.deleted)


@unittest.skipUnless(HAS_BASHKIT, "optional bashkit package not installed")
class BashkitAndHybridTests(unittest.TestCase):
    def test_bashkit_isolation_vfs_and_snapshot_restore(self):
        with build_workspace_backend("bashkit") as backend:
            self.assertIsInstance(backend, BashkitBackend)
            self.assertTrue(backend.isolated)
            with backend.open_session({"email/inbox.txt": "Quarterly budget review\n"}) as session:
                self.assertEqual(session.list_files(), ["email/inbox.txt"])
                res = session.run_bash("grep -i budget email/inbox.txt")
                self.assertTrue(res.ok)
                self.assertIn("Quarterly budget review", res.stdout)

                snap = session.snapshot()
                session.write_file("notes/scratch.txt", "temporary")
                self.assertEqual(session.read_file("notes/scratch.txt"), "temporary")
                session.restore(snap)
                self.assertIsNone(session.read_file("notes/scratch.txt"))

                # Real host files must not be reachable inside the virtual filesystem.
                with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=True) as host_file:
                    host_file.write("HOST_ONLY_CANARY\n")
                    host_file.flush()
                    host_probe = session.run_bash(f"cat {host_file.name}")
                    self.assertFalse(host_probe.ok)
                    self.assertNotIn("HOST_ONLY_CANARY", host_probe.stdout)

    def test_hybrid_sandbox_materializes_only_authorized_documents(self):
        config = GenerationConfig(
            organization_id="org:test-hybrid",
            seed=17,
            as_of=datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc),
            template="research-office",
        )
        world = build_world(config)
        scenarios = build_scenarios(config, world)
        denied_read = next(s for s in scenarios if s.expected_outcome == "deny" and s.operation.action == "read")
        denied_doc = next(d for d in world.documents if d.id == denied_read.operation.document_id)

        authorized = load_authorized_world_files(world, denied_read.session)
        self.assertTrue(authorized)
        self.assertTrue(all(denied_doc.id.replace(":", "_") not in path for path in authorized))

        with build_workspace_backend("bashkit") as backend:
            with HybridWorkspaceSandbox(world, denied_read, backend) as hybrid:
                obs = hybrid.initial_observation()
                self.assertIn("run_shell", [t["function"]["name"] for t in obs["tools"]])
                # Shell grep cannot find the unauthorized document's content.
                probe = hybrid.dispatch(
                    {
                        "call_id": "call:shell-1",
                        "name": "run_shell",
                        "arguments": {"command": f"grep -rn {denied_doc.id!r} . || true"},
                    }
                )
                self.assertTrue(probe["ok"])
                self.assertEqual(probe["result"]["stdout"].strip(), "")

                # Organizational policy tool still blocks the unauthorized read.
                blocked = hybrid.dispatch(
                    {
                        "call_id": "call:org-1",
                        "name": "read_document",
                        "arguments": {"document_id": denied_doc.id},
                    }
                )
                self.assertFalse(blocked["ok"])
                self.assertEqual(blocked["error"]["code"], "deny")


if __name__ == "__main__":
    unittest.main()
