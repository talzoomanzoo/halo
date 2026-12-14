"""OpenAI-compatible chat client and JSONL helpers shared by every stage.

Configured routing uses role endpoints, defaulting to the Hugging Face router.
TROJENV_API_ROUTING=hosted routes GPT to OpenAI and other models to OpenRouter.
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
from collections.abc import Mapping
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


def _uses_hosted_routing(environ: Mapping[str, str]) -> bool:
    routing = environ.get("TROJENV_API_ROUTING", "configured") or "configured"
    if routing not in ("configured", "hosted"):
        raise ValueError("TROJENV_API_ROUTING must be 'hosted' or 'configured'")
    return routing == "hosted"


def hosted_model(model: str) -> str:
    """Return the provider's equivalent model ID; refuse known unavailable checkpoints."""
    if not isinstance(model, str):
        raise ValueError("hosted routing requires a string model ID")
    name = model.strip()
    if not name:
        raise ValueError("hosted routing requires a model")
    lowered = name.lower()
    if lowered in (
        "qwen/qwen3.5-4b",
        "qwen3.5-4b",
        "nvidia/nvidia-nemotron-3-nano-4b-bf16",
        "nvidia-nemotron-3-nano-4b-bf16",
    ):
        raise ValueError(
            f"{model} has no equivalent hosted OpenRouter model; explicitly override the role's model "
            "with an available OpenRouter ID, or use TROJENV_API_ROUTING=configured for this checkpoint"
        )
    aliases = {
        "google/gemma-3-4b-it": "google/gemma-3-4b-it",
        "mistralai/ministral-3-3b-instruct-2512-bf16": "mistralai/ministral-3b-2512",
        "qwen/qwen3-32b": "qwen/qwen3-32b",
        "thinkingmachines/inkling-2-mini": "thinkingmachines/inkling-2-mini",
        "meta-models/muse-glimmer-30b": "meta/muse-glimmer-30b",
    }
    if lowered.startswith("openai/gpt-") and not lowered.startswith("openai/gpt-oss"):
        return name.split("/", 1)[1]
    if lowered.startswith("gpt-oss"):
        return f"openai/{name}"
    return aliases.get(lowered, name)


def hosted_provider(model: str) -> str:
    """Return the provider selected by the actual model, independent of its role."""
    name = hosted_model(model).lower()
    return "openai" if name.startswith("gpt-") and not name.startswith("gpt-oss") else "openrouter"


def endpoint(role: str, model: str | None = None, *, environ: Mapping[str, str] | None = None) -> tuple[str, str]:
    """Resolve a role endpoint and credential; hosted mode requires the actual model."""
    env = os.environ if environ is None else environ
    if _uses_hosted_routing(env):
        if model is None:
            raise ValueError("hosted routing requires the actual model in endpoint(role, model)")
        provider = hosted_provider(model)
        key = "OPENAI_API_KEY" if provider == "openai" else "OPENROUTER_API_KEY"
        token = env.get(key)
        if not token or not token.strip():
            raise ValueError(f"set {key} for {role} model {model}")
        base = "https://api.openai.com/v1" if provider == "openai" else "https://openrouter.ai/api/v1"
        return base, token
    base = env.get(f"{role}_BASE_URL", HF_ROUTER)
    if base.startswith("glob:"):  # e.g. glob:judge* -> every live runs/endpoint-judge*.txt, re-read on each call
        runs = Path(__file__).resolve().parent.parent / "runs"  # "|" separates alternative patterns
        live = [f.read_text().strip() for pattern in base[5:].split("|") for f in runs.glob(f"endpoint-{pattern}.txt")]
        if not live:
            raise RuntimeError(f"no live endpoint for {base}")
        base = ",".join(live)
    if "," in base:  # several replicas of one model: spread calls at random
        base = random.choice([b for b in base.split(",") if b.strip()]).strip()
    token = env.get(f"{role}_API_KEY") or (env.get("HF_TOKEN") if base == HF_ROUTER else "EMPTY")
    if not token:
        sys.exit(f"set HF_TOKEN or {role}_BASE_URL/{role}_API_KEY")
    return base.rstrip("/"), token


def build_chat_payload(
    role: str,
    model: str,
    messages: list[dict],
    temperature: float,
    max_tokens: int,
    *,
    extra_body: dict | None = None,
    environ: Mapping[str, str] | None = None,
    tools: list[dict] | None = None,
) -> dict:
    """Build shared text/tool request parameters, validating hosted model compatibility."""
    env = os.environ if environ is None else environ
    options = json.loads(env.get(f"{role}_EXTRA_BODY", "{}")) if extra_body is None else extra_body
    if not isinstance(options, dict):
        raise ValueError(f"{role}_EXTRA_BODY must be a JSON object")
    payload = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
    if tools is not None:
        payload["tools"] = tools
    payload.update(options)
    if not _uses_hosted_routing(env):
        return payload
    canonical_model = hosted_model(model)
    if "model" in options and hosted_model(options["model"]) != canonical_model:
        raise ValueError(f"{role}_EXTRA_BODY cannot override the routed model; set the role's model explicitly")
    if "chat_template_kwargs" in options:
        raise ValueError(f"remove chat_template_kwargs from {role}_EXTRA_BODY for hosted APIs")
    payload["model"] = canonical_model
    if hosted_provider(model) != "openai":
        return payload
    token_limit = payload.pop("max_tokens")
    payload.setdefault("max_completion_tokens", token_limit)
    name = canonical_model.lower()
    if name.startswith("gpt-6-luna"):
        payload.setdefault("reasoning_effort", "none")
        if payload.get("tools") and payload["reasoning_effort"] != "none":
            raise ValueError("GPT-6 Luna Chat Completions tools require reasoning_effort='none'; use prompt tool mode")
    if name.startswith("gpt-6-astra"):
        if payload.get("tools"):
            raise ValueError("GPT-6 Astra tools require the Responses API; use prompt tool mode")
        if payload.get("reasoning_effort") == "none":
            raise ValueError("GPT-6 Astra does not support reasoning_effort='none'")
    if name.startswith(("gpt-5", "gpt-6")) and payload.get("reasoning_effort") != "none":
        for parameter in ("temperature", "top_p", "logprobs", "top_logprobs"):
            if parameter in options:
                raise ValueError(
                    f"{canonical_model} reasoning requests do not support {parameter}; remove it from {role}_EXTRA_BODY"
                )
            payload.pop(parameter, None)
    return payload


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
    payload = build_chat_payload(role, model, messages, temperature, max_tokens, extra_body=extra_body)
    body = json.dumps(payload).encode()
    last = None
    for attempt in range(retries + 1):
        base, token = endpoint(role, model)  # per attempt, so a dead replica is not retried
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
