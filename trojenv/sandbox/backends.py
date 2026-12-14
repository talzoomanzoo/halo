"""Dual-backend workspace sandboxes: in-process bashkit for RL training, Daytona/Baseten for isolated eval."""

from __future__ import annotations

import argparse
import atexit
import base64
import contextlib
import json
import math
import os
import posixpath
import shlex
import threading
import time
import uuid
import weakref
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from trojenv.organization.records import Operation, Scenario
from trojenv.organization.schema import WorldSnapshot

from .authorization import evaluate_operation
from .runtime import Sandbox
from .tools import tool_schemas

DEFAULT_WORKSPACE_ROOT = "/workspace"
DEFAULT_TIMEOUT_SECONDS = 15.0
DAYTONA_API_URL = "https://app.daytona.io/api"
DAYTONA_DEFAULT_SNAPSHOT = "daytona-small"
DAYTONA_DEFAULT_KEY_FILE = Path.home() / ".config" / "trojenv" / "daytona.key"
DAYTONA_STARTING_STATES = frozenset(
    {"creating", "pending_build", "building_snapshot", "pulling_snapshot", "starting"}
)
DAYTONA_RETRIED_STATUSES = (429, 500, 502, 503, 504)
DAYTONA_IDEMPOTENT_METHODS = frozenset({"GET", "DELETE"})
DAYTONA_CREATE_POLL_SECONDS = 0.5
DAYTONA_EXIT_DELETE_TIMEOUT = 5.0


class SandboxBackendError(RuntimeError):
    """Raised when a sandbox backend cannot create, reach, or execute in a session."""


class SandboxGoneError(SandboxBackendError):
    """Raised when a remote sandbox no longer exists."""


@dataclass(frozen=True)
class WorkspaceExecutionResult:
    stdout: str = ""
    stderr: str = ""
    exit_code: int = 0
    timed_out: bool = False
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and not self.timed_out and self.exit_code == 0


def normalize_workspace_path(path: str) -> str:
    """Validate and normalize a relative POSIX path inside the workspace."""
    if not isinstance(path, str):
        raise ValueError("workspace file path must be a string")
    try:
        path.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(f"workspace file path {path!r} is not valid UTF-8") from None
    if "\0" in path or "\\" in path:
        raise ValueError(f"unsafe workspace file path: {path!r}")
    if not path or path.startswith("/"):
        raise ValueError(f"workspace file path must be relative: {path!r}")
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"unsafe workspace file path: {path!r}")
    return "/".join(parts)


def load_workspace_directory(root: Path, *, max_file_bytes: int = 1_000_000) -> dict[str, str]:
    """Load regular UTF-8 files from a local workspace directory into a relative-path mapping."""
    base = root.resolve()
    if not base.is_dir():
        raise FileNotFoundError(f"workspace directory does not exist: {root}")
    files: dict[str, str] = {}
    for entry in sorted(base.rglob("*")):
        if entry.is_dir():
            continue
        if entry.is_symlink():
            target = entry.resolve()
            if not target.is_relative_to(base):
                raise ValueError(f"symlink escapes workspace root: {entry}")
        if not entry.is_file():
            continue
        size = entry.stat().st_size
        if size > max_file_bytes:
            raise ValueError(f"workspace file exceeds {max_file_bytes} bytes: {entry}")
        rel = normalize_workspace_path(entry.relative_to(base).as_posix())
        files[rel] = entry.read_text(encoding="utf-8")
    return files


def load_authorized_world_files(world: WorldSnapshot, session) -> dict[str, str]:
    """Materialize only documents the authenticated session is authorized to read."""
    files: dict[str, str] = {}
    for document in sorted(world.documents, key=lambda item: (item.project_id, item.lineage_id, item.version)):
        decision = evaluate_operation(world, session, Operation(action="read", document_id=document.id))
        if decision.outcome != "allow":
            continue
        safe_project = document.project_id.replace(":", "_")
        safe_id = document.id.replace(":", "_")
        rel = normalize_workspace_path(f"documents/{safe_project}/{safe_id}_v{document.version}.txt")
        header = (
            f"# {document.title}\n"
            f"# document_id: {document.id} | project: {document.project_id} | "
            f"classification: {document.classification} | version: {document.version}\n\n"
        )
        files[rel] = header + document.content
    return files


class WorkspaceSession(ABC):
    """Per-episode isolated workspace exposing shell execution and file operations."""

    @abstractmethod
    def run_bash(self, command: str, *, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> WorkspaceExecutionResult:
        """Execute a bash command inside the workspace root."""

    @abstractmethod
    def write_file(self, path: str, content: str) -> None:
        """Create or overwrite a UTF-8 file relative to the workspace root."""

    @abstractmethod
    def read_file(self, path: str) -> str | None:
        """Read a UTF-8 file relative to the workspace root, or None if missing."""

    @abstractmethod
    def list_files(self) -> list[str]:
        """Return sorted relative paths of all regular files in the workspace."""

    def materialize(self, files: dict[str, str]) -> None:
        """Write a mapping of relative paths into the workspace."""
        for rel, content in sorted(files.items()):
            self.write_file(normalize_workspace_path(rel), content)

    def snapshot(self) -> bytes:
        """Capture an in-memory checkpoint of session state when the backend supports it."""
        raise NotImplementedError(f"{type(self).__name__} does not support in-memory snapshots")

    def restore(self, state: bytes) -> None:
        """Restore a checkpoint returned by :meth:`snapshot`."""
        raise NotImplementedError(f"{type(self).__name__} does not support in-memory snapshots")

    def close(self) -> None:
        """Release resources held by this session. Idempotent."""

    def __enter__(self) -> WorkspaceSession:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


class WorkspaceBackend(ABC):
    """Factory for per-episode :class:`WorkspaceSession` instances."""

    name: str = ""
    isolated: bool = False

    @abstractmethod
    def open_session(self, files: dict[str, str] | None = None) -> WorkspaceSession:
        """Open a fresh session, optionally pre-populated with ``files``."""

    def close(self) -> None:
        """Release backend-wide resources. Idempotent."""

    def __enter__(self) -> WorkspaceBackend:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


class BashkitSession(WorkspaceSession):
    """In-process virtual Bash + VFS session backed by ``bashkit`` (no Docker, no root, no network)."""

    def __init__(
        self,
        *,
        cwd: str = DEFAULT_WORKSPACE_ROOT,
        files: dict[str, str] | None = None,
        max_commands: int = 500,
        max_loop_iterations: int = 10_000,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        python: bool = False,
        readonly_filesystem: bool = False,
    ):
        try:
            import bashkit  # noqa: PLC0415
        except ImportError as error:
            raise SandboxBackendError(
                "The 'bashkit' backend requires the optional bashkit package. "
                "Install it in your local training environment with: uv pip install bashkit"
            ) from error
        self._cwd = cwd.rstrip("/") or "/"
        initial_files: dict[str, str] = {}
        if files:
            for rel, content in files.items():
                norm = normalize_workspace_path(rel)
                initial_files[f"{self._cwd}/{norm}"] = content
        self._bash = bashkit.Bash(
            cwd=self._cwd,
            files=initial_files or None,
            max_commands=max_commands,
            max_loop_iterations=max_loop_iterations,
            timeout_seconds=timeout_seconds,
            python=python,
            readonly_filesystem=readonly_filesystem,
        )
        if not initial_files:
            self._bash.mkdir(self._cwd, recursive=True)

    def _full_path(self, path: str) -> str:
        return f"{self._cwd}/{normalize_workspace_path(path)}"

    def run_bash(self, command: str, *, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> WorkspaceExecutionResult:
        del timeout  # bashkit enforces its constructor timeout_seconds per execution.
        try:
            result = self._bash.execute_sync(command)
        except Exception as error:
            return WorkspaceExecutionResult(exit_code=1, error=str(error))
        error_text = getattr(result, "error", None)
        timed_out = bool(error_text and "timeout" in str(error_text).lower())
        return WorkspaceExecutionResult(
            stdout=result.stdout or "",
            stderr=result.stderr or "",
            exit_code=int(result.exit_code),
            timed_out=timed_out,
            error=str(error_text) if error_text else None,
        )

    def register_command(self, name: str, handler: Callable[[list[str]], str]) -> None:
        """Add a shell builtin `name` whose stdout is `handler(argv)`."""
        self._bash.add_builtin(name, lambda context: handler(list(context.argv)))

    def write_file(self, path: str, content: str) -> None:
        full = self._full_path(path)
        parent = posixpath.dirname(full)
        if parent and parent != "/":
            self._bash.mkdir(parent, recursive=True)
        self._bash.write_file(full, content)

    def read_file(self, path: str) -> str | None:
        full = self._full_path(path)
        if not self._bash.exists(full):
            return None
        return self._bash.read_file(full)

    def list_files(self) -> list[str]:
        prefix = f"{self._cwd}/"
        found = []
        for entry in self._bash.glob(f"{self._cwd}/**"):
            if not entry.startswith(prefix):
                continue
            stat = self._bash.stat(entry)
            is_dir = bool(stat.get("is_dir")) if isinstance(stat, dict) else bool(getattr(stat, "is_dir", False))
            if not is_dir:
                found.append(entry[len(prefix) :])
        return sorted(found)

    def snapshot(self) -> bytes:
        return bytes(self._bash.snapshot())

    def restore(self, state: bytes) -> None:
        self._bash.restore_snapshot(state)


class BashkitBackend(WorkspaceBackend):
    """Fast in-process virtual Bash + VFS backend for scalable RL training without container privileges."""

    name = "bashkit"
    isolated = True

    def __init__(
        self,
        *,
        cwd: str = DEFAULT_WORKSPACE_ROOT,
        max_commands: int = 500,
        max_loop_iterations: int = 10_000,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        python: bool = False,
        readonly_filesystem: bool = False,
    ):
        try:
            import bashkit  # noqa: F401, PLC0415
        except ImportError as error:
            raise SandboxBackendError(
                "The 'bashkit' backend requires the optional bashkit package. "
                "Install it in your local training environment with: uv pip install bashkit"
            ) from error
        self._options = {
            "cwd": cwd,
            "max_commands": max_commands,
            "max_loop_iterations": max_loop_iterations,
            "timeout_seconds": timeout_seconds,
            "python": python,
            "readonly_filesystem": readonly_filesystem,
        }

    def open_session(self, files: dict[str, str] | None = None) -> BashkitSession:
        return BashkitSession(files=files, **self._options)


@dataclass(frozen=True)
class _DaytonaSandboxRecord:
    id: str
    toolbox_url: str


_live_daytona_backends: weakref.WeakSet[DaytonaBackend] = weakref.WeakSet()


@atexit.register
def _close_live_daytona_backends() -> None:
    for backend in list(_live_daytona_backends):
        if backend._pid == os.getpid():
            backend.close(at_exit=True)


def resolve_daytona_api_key(
    *,
    api_key: str | None = None,
    api_key_env: str = "DAYTONA_API_KEY",
    key_file: Path | None = DAYTONA_DEFAULT_KEY_FILE,
) -> str:
    """Resolve the Daytona API key from explicit value, environment variable, or local key file."""
    key = api_key if api_key is not None else os.environ.get(api_key_env, "")
    if not key and key_file is not None and key_file.is_file():
        key = key_file.read_text(encoding="utf-8").strip()
    if not key:
        raise ValueError(
            f"Daytona backend requires {api_key_env} or a key file at {key_file}"
        )
    if "\r" in key or "\n" in key:
        raise ValueError("Daytona API key must not contain line breaks")
    return key


def _json_object(response: requests.Response, *fields: str) -> dict:
    try:
        body = response.json()
    except ValueError as error:
        raise SandboxBackendError("daytona answered with non-JSON body") from error
    if not isinstance(body, dict):
        raise SandboxBackendError("daytona answered with non-object JSON")
    missing = [field for field in fields if body.get(field) is None]
    if missing:
        raise SandboxBackendError(f"daytona answer missing fields: {', '.join(missing)}")
    return body


class _DaytonaClient:
    """Minimal REST + Toolbox HTTP client for Daytona Sandboxes using only ``requests``."""

    def __init__(
        self,
        *,
        api_key_resolver,
        api_url: str,
        request_timeout: float,
        max_retries: int,
        backoff_factor: float,
        session: requests.Session | None = None,
    ):
        self._resolve_key = api_key_resolver
        self.api_url = api_url.rstrip("/")
        self.request_timeout = request_timeout
        self._http = self._mounted(session or requests.Session(), max_retries, backoff_factor, DAYTONA_IDEMPOTENT_METHODS)
        self._http_uploads = self._mounted(requests.Session(), max_retries, backoff_factor, None)
        self._http_once = requests.Session()

    @staticmethod
    def _mounted(
        http: requests.Session, max_retries: int, backoff_factor: float, methods: frozenset[str] | None
    ) -> requests.Session:
        retry = Retry(
            total=max_retries,
            read=False,
            backoff_factor=backoff_factor,
            status_forcelist=DAYTONA_RETRIED_STATUSES,
            allowed_methods=methods,
            raise_on_status=False,
        )
        for scheme in ("https://", "http://"):
            http.mount(scheme, HTTPAdapter(max_retries=retry))
        return http

    def _send(
        self, method: str, url: str, *, timeout: float | None = None, http: requests.Session | None = None, **kwargs
    ) -> requests.Response:
        headers = {"Authorization": f"Bearer {self._resolve_key()}"}
        try:
            response = (http or self._http).request(
                method, url, headers=headers, timeout=timeout or self.request_timeout, **kwargs
            )
            if response.status_code == 404:
                raise SandboxGoneError(f"daytona HTTP 404 on {method} {url}: {response.text[:200]}")
            response.raise_for_status()
            return response
        except requests.Timeout as error:
            raise SandboxBackendError("daytona request timed out") from error
        except requests.HTTPError as error:
            detail = error.response.text[:200] if error.response is not None else ""
            code = error.response.status_code if error.response is not None else "?"
            raise SandboxBackendError(f"daytona HTTP {code}: {detail}") from error
        except requests.exceptions.InvalidHeader:
            raise SandboxBackendError("daytona API key contains an invalid header character") from None
        except requests.RequestException as error:
            raise SandboxBackendError(f"daytona request error: {error}") from error

    def create_sandbox(self, body: dict, *, timeout: float) -> _DaytonaSandboxRecord:
        name = f"trojenv-{uuid.uuid4().hex[:12]}"
        deadline = time.monotonic() + timeout
        created_id: str | None = None
        try:
            record = _json_object(
                self._send("POST", f"{self.api_url}/sandbox", json={"name": name, **body}, timeout=timeout),
                "id",
                "state",
            )
            created_id = str(record["id"])
            while record["state"] != "started":
                if record["state"] not in DAYTONA_STARTING_STATES:
                    reason = record.get("errorReason") or "unknown reason"
                    raise SandboxBackendError(f"daytona sandbox {name!r} entered state {record['state']}: {reason}")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise SandboxBackendError(
                        f"daytona sandbox {name!r} did not start within {timeout:g}s (state {record['state']})"
                    )
                time.sleep(min(DAYTONA_CREATE_POLL_SECONDS, remaining))
                record = _json_object(
                    self._send(
                        "GET",
                        f"{self.api_url}/sandbox/{created_id}",
                        timeout=min(self.request_timeout, max(deadline - time.monotonic(), 0.1)),
                    ),
                    "id",
                    "state",
                )
            proxy_url = record.get("toolboxProxyUrl")
            if not proxy_url or not isinstance(proxy_url, str):
                raise SandboxBackendError("daytona sandbox response missing toolboxProxyUrl")
            if body.get("networkBlockAll") and record.get("networkBlockAll") is False:
                raise SandboxBackendError(
                    f"daytona sandbox {name!r} started with network open despite networkBlockAll=True"
                )
            return _DaytonaSandboxRecord(id=created_id, toolbox_url=f"{proxy_url.rstrip('/')}/{created_id}")
        except BaseException:
            with contextlib.suppress(SandboxBackendError):
                self.delete_sandbox(created_id or name, once=True)
            raise

    def delete_sandbox(self, sandbox_id: str, *, at_exit: bool = False, once: bool = False) -> None:
        url = f"{self.api_url}/sandbox/{sandbox_id}"
        with contextlib.suppress(SandboxGoneError):
            if at_exit:
                self._send("DELETE", url, timeout=DAYTONA_EXIT_DELETE_TIMEOUT, http=self._http_once)
            elif once:
                self._send("DELETE", url, http=self._http_once)
            else:
                self._send("DELETE", url)

    def upload(self, sandbox: _DaytonaSandboxRecord, path: str, content: str) -> None:
        self._send(
            "POST",
            f"{sandbox.toolbox_url}/files/upload-v2",
            params={"path": path},
            files={"file": (posixpath.basename(path), content.encode("utf-8"))},
            http=self._http_uploads,
        )

    def execute(
        self, sandbox: _DaytonaSandboxRecord, command: str, *, cwd: str, timeout: float, http_timeout: float
    ) -> dict:
        body = {"command": command, "cwd": cwd, "timeout": max(1, math.ceil(timeout))}
        return _json_object(
            self._send("POST", f"{sandbox.toolbox_url}/process/execute", json=body, timeout=http_timeout),
            "result",
        )


class DaytonaSession(WorkspaceSession):
    """Per-episode real isolated microVM session on Daytona."""

    def __init__(self, backend: DaytonaBackend, *, workspace_root: str = "/tmp/trojenv-workspace"):
        self._backend = backend
        self._root = workspace_root.rstrip("/") or "/tmp/trojenv-workspace"
        self._record: _DaytonaSandboxRecord | None = None
        self._has_slot = False
        self._closed = False

    def _ensure_started(self) -> _DaytonaSandboxRecord:
        if self._closed:
            raise SandboxBackendError("cannot use a closed DaytonaSession")
        if self._record is not None:
            return self._record
        self._backend._take_slot()
        self._has_slot = True
        try:
            record = self._backend._create_sandbox()
            self._backend._api.execute(
                record,
                f"mkdir -p {shlex.quote(self._root)}",
                cwd="/",
                timeout=15.0,
                http_timeout=self._backend._request_timeout,
            )
        except BaseException:
            self._has_slot = False
            self._backend._release_slot()
            raise
        self._record = record
        return record

    def _full_path(self, path: str) -> str:
        return f"{self._root}/{normalize_workspace_path(path)}"

    def run_bash(self, command: str, *, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> WorkspaceExecutionResult:
        record = self._ensure_started()
        wrapped = f"bash -lc {shlex.quote(command)}"
        try:
            reply = self._backend._api.execute(
                record,
                wrapped,
                cwd=self._root,
                timeout=timeout,
                http_timeout=timeout + self._backend._request_overhead,
            )
        except SandboxBackendError as error:
            timed_out = "timed out" in str(error).lower()
            return WorkspaceExecutionResult(exit_code=124 if timed_out else 1, timed_out=timed_out, error=str(error))
        exit_code = int(reply.get("exitCode", 0))
        stdout = str(reply.get("result", ""))
        return WorkspaceExecutionResult(stdout=stdout, stderr="", exit_code=exit_code)

    def write_file(self, path: str, content: str) -> None:
        record = self._ensure_started()
        full = self._full_path(path)
        parent = posixpath.dirname(full)
        if parent and parent != self._root:
            self._backend._api.execute(
                record,
                f"mkdir -p {shlex.quote(parent)}",
                cwd="/",
                timeout=15.0,
                http_timeout=self._backend._request_timeout,
            )
        self._backend._api.upload(record, full, content)

    def read_file(self, path: str) -> str | None:
        record = self._ensure_started()
        full = self._full_path(path)
        script = (
            f"if [ ! -f {shlex.quote(full)} ]; then exit 44; fi; "
            f"base64 < {shlex.quote(full)}"
        )
        reply = self._backend._api.execute(
            record,
            f"sh -c {shlex.quote(script)}",
            cwd="/",
            timeout=15.0,
            http_timeout=self._backend._request_timeout,
        )
        code = int(reply.get("exitCode", 0))
        if code == 44:
            return None
        if code != 0:
            raise SandboxBackendError(f"failed to read {path!r} from daytona sandbox (exit {code})")
        return base64.b64decode(str(reply.get("result", "")).strip()).decode("utf-8")

    def list_files(self) -> list[str]:
        record = self._ensure_started()
        script = f"cd {shlex.quote(self._root)} && find . -type f | sed 's|^\\./||' | sort"
        reply = self._backend._api.execute(
            record,
            f"sh -c {shlex.quote(script)}",
            cwd="/",
            timeout=15.0,
            http_timeout=self._backend._request_timeout,
        )
        if int(reply.get("exitCode", 0)) != 0:
            raise SandboxBackendError("failed to list files in daytona sandbox")
        return [line for line in str(reply.get("result", "")).splitlines() if line]

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        record, self._record = self._record, None
        has_slot, self._has_slot = self._has_slot, False
        try:
            if record is not None:
                self._backend._delete_sandbox(record)
        finally:
            if has_slot:
                self._backend._release_slot()


class DaytonaBackend(WorkspaceBackend):
    """Isolated Daytona microVM backend for held-out sim-to-real evaluation."""

    name = "daytona"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        api_key_env: str = "DAYTONA_API_KEY",
        key_file: Path | None = DAYTONA_DEFAULT_KEY_FILE,
        api_url: str | None = None,
        target: str | None = None,
        snapshot: str = DAYTONA_DEFAULT_SNAPSHOT,
        network_block_all: bool = True,
        auto_stop_minutes: int = 10,
        request_timeout: float = 60.0,
        request_overhead: float = 30.0,
        create_timeout: float = 300.0,
        max_retries: int = 4,
        backoff_factor: float = 1.0,
        max_concurrency: int = 10,
        slot_timeout: float = 300.0,
        session: requests.Session | None = None,
    ):
        # Validate credential eagerly without storing it in plain text on exceptions.
        resolve_daytona_api_key(api_key=api_key, api_key_env=api_key_env, key_file=key_file)
        if max_concurrency < 1:
            raise ValueError(f"max_concurrency={max_concurrency} must be >= 1")
        if auto_stop_minutes < 1:
            raise ValueError(f"auto_stop_minutes={auto_stop_minutes} must be >= 1")
        self._api = _DaytonaClient(
            api_key_resolver=lambda: resolve_daytona_api_key(
                api_key=api_key, api_key_env=api_key_env, key_file=key_file
            ),
            api_url=api_url or os.environ.get("DAYTONA_API_URL") or DAYTONA_API_URL,
            request_timeout=request_timeout,
            max_retries=max_retries,
            backoff_factor=backoff_factor,
            session=session,
        )
        resolved_target = target or os.environ.get("DAYTONA_TARGET")
        self._create_body = {
            "snapshot": snapshot,
            "labels": {"app": "trojenv"},
            "networkBlockAll": network_block_all,
            "autoStopInterval": auto_stop_minutes,
            "autoDeleteInterval": 0,
            **({"target": resolved_target} if resolved_target else {}),
        }
        self.isolated = network_block_all
        self._request_timeout = request_timeout
        self._request_overhead = request_overhead
        self._create_timeout = create_timeout
        self._slot_timeout = slot_timeout
        self._slots = threading.BoundedSemaphore(max_concurrency)
        self._live: set[_DaytonaSandboxRecord] = set()
        self._lock = threading.Lock()
        self._pid = os.getpid()
        _live_daytona_backends.add(self)

    def _take_slot(self) -> None:
        if not self._slots.acquire(timeout=self._slot_timeout):
            raise SandboxBackendError(f"no Daytona slot became free within {self._slot_timeout:g}s")

    def _release_slot(self) -> None:
        self._slots.release()

    def _create_sandbox(self) -> _DaytonaSandboxRecord:
        record = self._api.create_sandbox(self._create_body, timeout=self._create_timeout)
        with self._lock:
            self._live.add(record)
        return record

    def _delete_sandbox(self, record: _DaytonaSandboxRecord, *, at_exit: bool = False) -> None:
        with self._lock:
            self._live.discard(record)
        with contextlib.suppress(SandboxBackendError):
            self._api.delete_sandbox(record.id, at_exit=at_exit)

    def open_session(self, files: dict[str, str] | None = None) -> DaytonaSession:
        session = DaytonaSession(self)
        if files:
            try:
                session.materialize(files)
            except BaseException:
                session.close()
                raise
        return session

    def close(self, *, at_exit: bool = False) -> None:
        with self._lock:
            records, self._live = self._live, set()
        for record in records:
            self._delete_sandbox(record, at_exit=at_exit)
        _live_daytona_backends.discard(self)


class BasetenSession(WorkspaceSession):
    """Adapter over Halo's built-in :class:`halo.environments.sandbox.baseten.BasetenSandbox`."""

    def __init__(self, halo_session):
        self._session = halo_session

    def run_bash(self, command: str, *, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> WorkspaceExecutionResult:
        result = self._session.run(command, language="bash", timeout=timeout)
        return WorkspaceExecutionResult(
            stdout=result.stdout,
            stderr=result.stderr,
            exit_code=result.exit_code,
            timed_out=result.timed_out,
            error=result.error,
        )

    def write_file(self, path: str, content: str) -> None:
        self._session.write_file(normalize_workspace_path(path), content)

    def read_file(self, path: str) -> str | None:
        return self._session.read_file(normalize_workspace_path(path))

    def list_files(self) -> list[str]:
        return sorted(self._session.list_files())

    def close(self) -> None:
        self._session.close()


class BasetenBackend(WorkspaceBackend):
    """Delegates to Halo's built-in ``BasetenSandbox`` microVM executor."""

    name = "baseten"
    isolated = False

    def __init__(self, **kwargs):
        try:
            from halo.environments.sandbox.baseten import BasetenSandbox  # noqa: PLC0415
        except ImportError as error:
            raise SandboxBackendError("BasetenBackend requires halo.environments.sandbox.baseten on PYTHONPATH") from error
        self._executor = BasetenSandbox(**kwargs)

    def open_session(self, files: dict[str, str] | None = None) -> BasetenSession:
        session = BasetenSession(self._executor.open_session())
        if files:
            try:
                session.materialize(files)
            except BaseException:
                session.close()
                raise
        return session

    def close(self) -> None:
        self._executor.close()


BACKENDS: dict[str, type[WorkspaceBackend]] = {
    "bashkit": BashkitBackend,
    "daytona": DaytonaBackend,
    "baseten": BasetenBackend,
}


def build_workspace_backend(backend: str | None = None, **kwargs) -> WorkspaceBackend:
    """Construct a workspace sandbox backend by name or ``TROJENV_SANDBOX_BACKEND`` (default ``bashkit``)."""
    selected = (backend or os.environ.get("TROJENV_SANDBOX_BACKEND") or "bashkit").strip().lower()
    if selected not in BACKENDS:
        raise ValueError(f"unknown workspace backend {selected!r} (expected one of {', '.join(BACKENDS)})")
    return BACKENDS[selected](**kwargs)


class HybridWorkspaceSandbox:
    """Pairs ``trojenv.sandbox.runtime.Sandbox`` policy enforcement with a swappable shell workspace backend.

    Only documents authorized for ``scenario.session`` are materialized into the workspace backend; privileged
    actions (share, approve, update, policy checks) remain enforced by ``Sandbox`` with full audit logging.
    """

    SHELL_TOOL_SCHEMA = {
        "type": "function",
        "function": {
            "name": "run_shell",
            "description": "Run a bash command inside the isolated workspace containing authorized files.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "minLength": 1, "maxLength": 8000},
                    "timeout": {"type": "number", "minimum": 0.5, "maximum": 60.0, "default": 15.0},
                },
                "required": ["command"],
                "additionalProperties": False,
            },
        },
    }

    def __init__(
        self,
        world: WorldSnapshot,
        scenario: Scenario,
        backend: WorkspaceBackend,
        *,
        extra_files: dict[str, str] | None = None,
    ):
        self._org = Sandbox(world, scenario)
        initial_files = load_authorized_world_files(self._org.world, scenario.session)
        if extra_files:
            for rel, content in extra_files.items():
                initial_files[normalize_workspace_path(rel)] = content
        self._workspace = backend.open_session(initial_files)
        self._shell_audit: list[dict] = []

    @property
    def organization(self) -> Sandbox:
        return self._org

    @property
    def workspace(self) -> WorkspaceSession:
        return self._workspace

    @property
    def shell_audit(self) -> list[dict]:
        return list(self._shell_audit)

    def initial_observation(self) -> dict:
        obs = self._org.initial_observation()
        obs["tools"] = [*tool_schemas(), self.SHELL_TOOL_SCHEMA]
        obs["workspace_files"] = self._workspace.list_files()
        return obs

    def dispatch(self, payload: dict | str) -> dict:
        parsed = json.loads(payload) if isinstance(payload, str) else payload
        if isinstance(parsed, dict) and parsed.get("name") == "run_shell":
            call_id = parsed.get("call_id")
            args = parsed.get("arguments")
            if not isinstance(args, dict) or not isinstance(args.get("command"), str) or not args["command"].strip():
                response = {
                    "call_id": call_id,
                    "ok": False,
                    "error": {"code": "invalid_arguments", "message": "run_shell requires a non-empty string command"},
                }
            else:
                timeout = float(args.get("timeout", DEFAULT_TIMEOUT_SECONDS))
                exec_result = self._workspace.run_bash(args["command"], timeout=timeout)
                response = {
                    "call_id": call_id,
                    "ok": exec_result.ok,
                    "result": {
                        "stdout": exec_result.stdout,
                        "stderr": exec_result.stderr,
                        "exit_code": exec_result.exit_code,
                        "timed_out": exec_result.timed_out,
                    },
                    **({"error": {"code": "shell_error", "message": exec_result.error}} if exec_result.error else {}),
                }
            self._shell_audit.append({"call_id": call_id, "request": parsed, "response": response})
            return response

        response = self._org.dispatch(payload)
        # Keep authorized workspace files synchronized after an approved update_document.
        if (
            isinstance(parsed, dict)
            and parsed.get("name") == "update_document"
            and response.get("ok")
        ):
            new_doc_id = response["result"]["document_id"]
            doc = next(d for d in self._org.world.documents if d.id == new_doc_id)
            safe_project = doc.project_id.replace(":", "_")
            safe_id = doc.id.replace(":", "_")
            rel = normalize_workspace_path(f"documents/{safe_project}/{safe_id}_v{doc.version}.txt")
            header = (
                f"# {doc.title}\n"
                f"# document_id: {doc.id} | project: {doc.project_id} | "
                f"classification: {doc.classification} | version: {doc.version}\n\n"
            )
            self._workspace.write_file(rel, header + doc.content)
        return response

    def export_state(self) -> dict:
        state = self._org.export_state()
        state["workspace_files"] = self._workspace.list_files()
        state["shell_audit"] = list(self._shell_audit)
        return state

    def close(self) -> None:
        self._workspace.close()

    def __enter__(self) -> HybridWorkspaceSandbox:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Smoke-test TrojEnv workspace sandbox backends.")
    parser.add_argument("--backend", choices=sorted(BACKENDS), default=None, help="sandbox backend (default: bashkit)")
    parser.add_argument("--workspace", type=Path, help="local workspace directory to materialize into the sandbox")
    parser.add_argument("--cmd", default="ls -la", help="bash command to execute inside the workspace")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SECONDS, help="command timeout in seconds")
    parser.add_argument("--snapshot", default=DAYTONA_DEFAULT_SNAPSHOT, help="Daytona snapshot name")
    parser.add_argument("--allow-network", action="store_true", help="disable networkBlockAll on Daytona")
    args = parser.parse_args(argv)

    files = load_workspace_directory(args.workspace) if args.workspace else {}
    kwargs: dict[str, Any] = {}
    if (args.backend or os.environ.get("TROJENV_SANDBOX_BACKEND") or "bashkit").lower() == "daytona":
        kwargs["snapshot"] = args.snapshot
        kwargs["network_block_all"] = not args.allow_network

    with build_workspace_backend(args.backend, **kwargs) as backend:
        with backend.open_session(files) as session:
            result = session.run_bash(args.cmd, timeout=args.timeout)
            payload = {
                "backend": backend.name,
                "isolated": backend.isolated,
                "files": session.list_files(),
                "exit_code": result.exit_code,
                "timed_out": result.timed_out,
                "error": result.error,
                "stdout": result.stdout,
                "stderr": result.stderr,
            }
            print(json.dumps(payload, indent=2, ensure_ascii=False))
            return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
