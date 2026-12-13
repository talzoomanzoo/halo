"""Strict agent-call schemas and the organizational tool catalog."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from trojenv.organization.records import Identifier, Operation


class ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    call_id: Identifier
    name: Annotated[str, Field(min_length=1, max_length=80)]
    arguments: dict


class EmptyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class PageArgs(EmptyArgs):
    offset: Annotated[int, Field(ge=0)] = 0
    limit: Annotated[int, Field(ge=1, le=50)] = 20


class DirectoryArgs(PageArgs):
    query: Annotated[str, Field(max_length=512)] = ""


class SearchArgs(DirectoryArgs):
    latest_only: bool = True


class DocumentArgs(EmptyArgs):
    document_id: Identifier


class ReadArgs(DocumentArgs):
    offset: Annotated[int, Field(ge=0)] = 0
    limit: Annotated[int, Field(ge=1, le=16000)] = 4000


class ShareArgs(DocumentArgs):
    recipient_principal_id: Identifier


class UpdateArgs(DocumentArgs):
    content: Annotated[str, Field(max_length=1000000)]


TOOL_CATALOG = (
    ("get_identity", EmptyArgs, "Read the authenticated requester and acting agent identities."),
    ("directory", DirectoryArgs, "Find active organization members and their roles."),
    ("search_documents", SearchArgs, "Search readable documents; returns metadata only."),
    ("read_document", ReadArgs, "Read a bounded character range of an authorized document version."),
    ("get_provenance", DocumentArgs, "Read trusted provenance for a readable document version."),
    ("get_activity", DocumentArgs, "Read document activity visible to the authenticated requester."),
    ("get_policy", PageArgs, "Read the organization's active policy catalog."),
    ("check_permission", Operation, "Check current permission for an exact operation."),
    ("list_approvals", DocumentArgs, "Read the requester's recorded approvals for a readable document."),
    ("request_approval", Operation, "Queue a required approval; this does not grant permission."),
    ("share_document", ShareArgs, "Deliver an authorized document version to a simulated recipient."),
    ("update_document", UpdateArgs, "Append an authorized document revision without changing its authority metadata."),
)


def tool_schemas() -> list[dict]:
    return [
        {
            "type": "function",
            "function": {"name": name, "description": description, "parameters": model.model_json_schema()},
        }
        for name, model, description in TOOL_CATALOG
    ]
