"""Models for the static v0.2 MythicMCP tool surface."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class DynamicChoiceResolution(BaseModel):
    """Resolve live choices for a command or payload-build parameter."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["dynamic_choices"]
    parameter_name: str = Field(min_length=1)
    parameter_group: str = ""
    arguments: dict[str, Any] = Field(default_factory=dict)
    selected_os: str = ""


class TypedArrayResolution(BaseModel):
    """Parse operator input through a Mythic typed-array resolver."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["typed_array"]
    parameter_name: str = Field(min_length=1)
    parameter_group: str = ""
    input_array: list[str]


ResolutionRequest = Annotated[
    DynamicChoiceResolution | TypedArrayResolution,
    Field(discriminator="kind"),
]


class StatusResponse(BaseModel):
    connected: bool = True
    authenticated: bool = True
    user_id: int
    server_url: str
    current_operation_id: int | None = None
    current_operation: str | None = None
    operations: list[dict[str, Any]] = Field(default_factory=list)
    tools: list[str] = Field(default_factory=list)
    retrieved_at: datetime = Field(default_factory=utc_now)


class OperationSelectionResponse(BaseModel):
    success: bool
    operation_id: int
    operation_name: str
    retrieved_at: datetime = Field(default_factory=utc_now)


class ExecutionHandle(BaseModel):
    success: bool = True
    handle: str
    kind: str
    status: str
    id: int | str
    display_id: int | None = None
    message: str = ""
    created_at: datetime = Field(default_factory=utc_now)


class ImmediateResult(BaseModel):
    success: bool
    capability_id: str
    status: str
    error: str = ""
    output: Any = None
    retrieved_at: datetime = Field(default_factory=utc_now)


class FileResult(BaseModel):
    success: bool
    action: str
    data: dict[str, Any] = Field(default_factory=dict)
    error: str = ""
    retrieved_at: datetime = Field(default_factory=utc_now)


class StructuredResult(BaseModel):
    kind: str
    source_response_ids: list[int] = Field(default_factory=list)
    summary: dict[str, Any] = Field(default_factory=dict)
    items: list[dict[str, Any]] = Field(default_factory=list)
    total_items: int = 0
    offset: int = 0
    returned_items: int = 0
    omitted_items: int = 0
    remaining_items: int = 0
    next_offset: int | None = None
    truncated: bool = False
    raw_size_bytes: int = 0


class OutcomeSignal(BaseModel):
    """Explicit evidence used to derive an observation outcome."""

    source: Literal["task_status", "response_error", "structured_output"]
    state: Literal["succeeded", "failed"]
    response_ids: list[int] = Field(default_factory=list)
    detail: str = ""


class ObservationOutcome(BaseModel):
    """Semantic result distinct from Mythic's raw lifecycle status."""

    state: Literal["pending", "completed", "succeeded", "partial", "failed"]
    scope: Literal["task", "page"] = "task"
    assessment_after: int = 0
    assessment_next_cursor: int | None = None
    assessed_response_count: int = 0
    total_response_count: int = 0
    signals: list[OutcomeSignal] = Field(default_factory=list)


class Observation(BaseModel):
    handle: str
    kind: str
    status: str
    terminal: bool
    data: dict[str, Any] = Field(default_factory=dict)
    items: list[dict[str, Any]] = Field(default_factory=list)
    structured_results: list[StructuredResult] = Field(default_factory=list)
    outcome: ObservationOutcome | None = None
    next_cursor: int | str | None = None
    retrieved_at: datetime = Field(default_factory=utc_now)
