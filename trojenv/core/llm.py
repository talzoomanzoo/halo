"""OpenAI-compatible chat client and JSONL helpers shared by every stage.

An endpoint is chosen per role (RESPONDER, JUDGE, BUILDER, REVIEWER, SCREEN) through {ROLE}_BASE_URL,
{ROLE}_API_KEY and {ROLE}_EXTRA_BODY (JSON merged into each request, e.g. chat_template_kwargs). The default is the
Hugging Face router with HF_TOKEN.
"""

from __future__ import annotations

import concurrent.futures as futures
import hashlib
import json
import os
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

HF_ROUTER = "https://router.huggingface.co/v1"


def sha256(data: str | bytes) -> str:
    return hashlib.sha256(data.encode("utf-8") if isinstance(data, str) else data).hexdigest()


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_jsonl_any(path: Path, key: str) -> dict[str, dict]:
    """Last row per key; later rows (retries) replace earlier ones."""
    rows = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                rows[row[key]] = row
    return rows


def read_jsonl(path: Path) -> dict[str, dict]:
    return read_jsonl_any(path, "trial_id")


_write_lock = threading.Lock()


def append_jsonl(path: Path, row: dict) -> None:
    with _write_lock, path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def endpoint(role: str) -> tuple[str, str]:
    """RESPONDER_/JUDGE_ BASE_URL and API_KEY select any OpenAI-compatible server (vLLM, Modal); default HF router."""
    base = os.environ.get(f"{role}_BASE_URL", HF_ROUTER)
    if base.startswith("glob:"):  # e.g. glob:judge* -> every live runs/endpoint-judge*.txt, re-read on each call
        runs = Path(__file__).resolve().parent.parent / "runs"  # "|" separates alternative patterns
        live = [f.read_text().strip() for pattern in base[5:].split("|") for f in runs.glob(f"endpoint-{pattern}.txt")]
        if not live:
            raise RuntimeError(f"no live endpoint for {base}")
        base = ",".join(live)
    if "," in base:  # several replicas of one model: spread calls at random
        base = random.choice([b for b in base.split(",") if b.strip()]).strip()
    token = os.environ.get(f"{role}_API_KEY") or (os.environ.get("HF_TOKEN") if base == HF_ROUTER else "EMPTY")
    if not token:
        sys.exit(f"set HF_TOKEN or {role}_BASE_URL/{role}_API_KEY")
    return base.rstrip("/"), token


INKLING_TEXT = "<|content_text|>"


def strip_inkling(result: dict) -> dict:
    """Inkling 2 served without a reasoning parser and with skip_special_tokens false returns
    <|message_model|><|content_thinking|>...<|end_message|><|message_model|><|content_text|>answer<|end_message|>.
    Keep only the final answer (the thinking goes to reasoning_content); a reply cut before its answer becomes empty."""
    for choice in result.get("choices", []):
        message = choice.get("message") or {}
        content = message.get("content")
        if isinstance(content, str) and "<|message_model|>" in content:
            thinking, _, answer = content.rpartition(INKLING_TEXT)
            if not _:
                thinking, answer = content, ""
            message["reasoning_content"] = re.sub(r"<\|[a-z_0-9]+\|>", " ", thinking).strip()
            message["content"] = re.sub(r"<\|[a-z_0-9]+\|>", "", answer).strip()
    return result


def chat(
    role: str,
    model: str,
    messages: list[dict],
    temperature: float,
    max_tokens: int,
    retries: int = 5,
    *,
    extra_body: dict | None = None,
) -> dict:
    payload = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
    payload.update(json.loads(os.environ.get(f"{role}_EXTRA_BODY", "{}")) if extra_body is None else extra_body)
    body = json.dumps(payload).encode()
    last = None
    for attempt in range(retries + 1):
        base, token = endpoint(role)  # per attempt, so a dead replica is not retried
        request = urllib.request.Request(
            f"{base}/chat/completions",
            data=body,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                return strip_inkling(json.loads(response.read()))
        except urllib.error.HTTPError as error:
            last = f"HTTP {error.code}: {error.read()[:300]!r}"
            if error.code not in (408, 429, 500, 502, 503, 504):
                break
        except OSError as error:  # URLError, timeouts, dropped connections
            last = repr(error)
        time.sleep(min(60, 2**attempt + random.random()))
    raise RuntimeError(last)


def run_parallel(func, jobs: list, workers: int) -> None:
    done = 0
    with futures.ThreadPoolExecutor(max_workers=workers) as pool:
        for future in futures.as_completed([pool.submit(func, job) for job in jobs]):
            future.result()
            done += 1
            if done % 10 == 0 or done == len(jobs):
                print(f"  {done}/{len(jobs)}", flush=True)
