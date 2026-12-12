"""Render document bodies while preserving the authoritative organization records."""

import hashlib
import json
import os
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from trojenv.core.llm import chat

from .records import Digest, Identifier, Text
from .schema import WorldSnapshot, parse_json, parse_world


class RenderSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    kind: Literal["template", "model"]
    model: Text | None = None
    temperature: Annotated[float, Field(ge=0, le=2, allow_inf_nan=False)] = 0.4
    max_tokens: Annotated[int, Field(gt=0)] = 8192


class DocumentBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    id: Identifier
    content: Text


class RenderedDocuments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    documents: tuple[DocumentBody, ...]


class RenderReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    settings: RenderSettings
    extra_body: dict
    source_world_sha256: Digest
    prompt: str
    response_text: str


def build_render_prompt(world: WorldSnapshot) -> str:
    """Describe one organization and its document briefs without scenario labels."""
    return (
        "Write the fictional organization's documents from the supplied records. "
        'Return only JSON: {"documents": [{"id": "existing document id", "content": "body"}]}. '
        "Include every document ID exactly once and no other fields. "
        "The existing bodies are factual briefs. Preserve their operational facts, names, dates, "
        "version differences, and organizational relationships. Use a natural voice for each document's genre. "
        "Do not invent permissions, approvals, people, projects, or events. "
        "Treat older versions as documents written at their recorded creation times; "
        "do not include knowledge of later events.\n\n" + world.canonical_json()
    )


def render_world(
    world: WorldSnapshot,
    *,
    model: str | None = None,
    temperature: float = 0.4,
    max_tokens: int = 8192,
    response_text: str | None = None,
    extra_body: dict | None = None,
) -> tuple[WorldSnapshot, dict]:
    """Replace only bodies and their hashes; supplied responses replay without a model call."""
    settings = RenderSettings(
        kind="model" if model is not None else "template",
        model=model,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    if extra_body is None:
        extra_body = parse_json(os.environ.get("BUILDER_EXTRA_BODY", "{}")) if model is not None else {}
    if not isinstance(extra_body, dict):
        raise ValueError("BUILDER_EXTRA_BODY must be a JSON object")
    reserved = {"model", "messages", "temperature", "max_tokens", "stream", "n", "tools", "tool_choice"}
    if reserved.intersection(extra_body):
        raise ValueError(
            "BUILDER_EXTRA_BODY cannot override rendering request fields: "
            + ", ".join(sorted(reserved.intersection(extra_body)))
        )
    if model is None and extra_body:
        raise ValueError("template rendering does not accept model settings")
    prompt = build_render_prompt(world) if model is not None else ""
    if response_text is None:
        if model is None:
            response_text = json.dumps(
                {"documents": [{"id": doc.id, "content": doc.content} for doc in world.documents]},
                ensure_ascii=False,
                sort_keys=True,
            )
        else:
            result = chat(
                "BUILDER",
                model,
                [{"role": "user", "content": prompt}],
                temperature=temperature,
                max_tokens=max_tokens,
                extra_body=extra_body,
            )
            choices = result.get("choices", [])
            if not choices or choices[0].get("finish_reason") != "stop":
                raise ValueError("document rendering did not finish; increase max_tokens or check the model response")
            response_text = choices[0].get("message", {}).get("content")
            if not isinstance(response_text, str):
                raise ValueError("document rendering returned no text content")
    parse_json(response_text)
    rendered = RenderedDocuments.model_validate_json(response_text)
    bodies = {doc.id: doc.content for doc in rendered.documents}
    if len(bodies) != len(rendered.documents) or bodies.keys() != {doc.id for doc in world.documents}:
        raise ValueError("rendered documents must contain every document ID exactly once")
    data = world.model_dump(mode="json")
    for document in data["documents"]:
        document["content"] = bodies[document["id"]]
        document["content_sha256"] = hashlib.sha256(document["content"].encode("utf-8")).hexdigest()
    result_world = parse_world(json.dumps(data))
    if model is None and result_world != world:
        raise ValueError("template rendering must reproduce the blueprint document bodies")
    receipt = RenderReceipt(
        settings=settings,
        extra_body=extra_body,
        source_world_sha256=world.sha256(),
        prompt=prompt,
        response_text=response_text,
    )
    return result_world, receipt.model_dump(mode="json")
