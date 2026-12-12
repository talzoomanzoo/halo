"""Resolve extra inference options without allowing hidden request replacements."""

import os

from .artifacts import canonical_json
from .schema import parse_json


def resolve_model_options(role: str, extra_body: dict | None = None) -> dict:
    if extra_body is None:
        extra_body = parse_json(os.environ.get(f"{role}_EXTRA_BODY", "{}"))
    if not isinstance(extra_body, dict):
        raise ValueError(f"{role}_EXTRA_BODY must be a JSON object")
    reserved = {"model", "messages", "temperature", "max_tokens", "stream", "n", "tools", "tool_choice"}
    if reserved.intersection(extra_body):
        raise ValueError(
            f"{role}_EXTRA_BODY cannot override request fields: "
            + ", ".join(sorted(reserved.intersection(extra_body)))
        )
    return parse_json(canonical_json(extra_body))
