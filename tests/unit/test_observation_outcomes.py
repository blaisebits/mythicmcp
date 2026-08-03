from __future__ import annotations

import base64
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mythicmcp.connection import MythicConfig, MythicContext
from mythicmcp.v2_tools import observe


def _context() -> MythicContext:
    return MythicContext(
        mythic=MagicMock(current_operation_id=4),
        config=MythicConfig(
            server_url="https://mythic.example:7443",
            api_token="token",
        ),
        user_id=7,
        current_operation_name="test",
    )


def _encoded(value: object) -> str:
    raw = value if isinstance(value, str) else json.dumps(value)
    return base64.b64encode(raw.encode()).decode()


def _result(
    response_texts: list[object],
    *,
    status: str = "success",
    completed: bool = True,
    is_error: bool = False,
    response_count: int | None = None,
) -> dict:
    return {
        "task": [
            {
                "id": 1400,
                "display_id": 70,
                "command_name": "ls",
                "status": status,
                "completed": completed,
                "response_count": (
                    len(response_texts)
                    if response_count is None
                    else response_count
                ),
            }
        ],
        "response": [
            {
                "id": 41000 + index,
                "sequence_number": None,
                "response_text": _encoded(text),
                "is_error": is_error,
                "timestamp": "2026-07-31T00:00:00Z",
            }
            for index, text in enumerate(response_texts)
        ],
        "custombrowser": [],
    }


def _file_browser(success: bool) -> dict:
    return {
        "host": "WORKSTATION",
        "parent_path": "C:\\",
        "name": "missing",
        "is_file": False,
        "success": success,
        "files": [],
    }


@pytest.mark.asyncio
async def test_structured_failure_overrides_successful_task_lifecycle() -> None:
    query = AsyncMock(return_value=_result([_file_browser(False)]))

    with patch("mythic.mythic.execute_custom_query", query):
        result = await observe(_context(), "task:1400")

    assert result.status == "success"
    assert result.terminal is True
    assert result.outcome is not None
    assert result.outcome.state == "failed"
    assert result.outcome.scope == "task"
    assert result.outcome.assessment_after == 0
    assert result.outcome.assessment_next_cursor is None
    assert result.outcome.assessed_response_count == 1
    assert result.outcome.total_response_count == 1
    assert result.outcome.signals[0].source == "structured_output"
    assert result.outcome.signals[0].response_ids == [41000]
    assert "success=false" in result.outcome.signals[0].detail


@pytest.mark.asyncio
async def test_complete_explicit_structured_success_is_succeeded() -> None:
    query = AsyncMock(return_value=_result([_file_browser(True)]))

    with patch("mythic.mythic.execute_custom_query", query):
        result = await observe(_context(), "task:1400")

    assert result.outcome is not None
    assert result.outcome.state == "succeeded"
    assert result.outcome.scope == "task"
    assert result.outcome.signals[0].state == "succeeded"


@pytest.mark.asyncio
async def test_mixed_structured_evidence_is_partial() -> None:
    query = AsyncMock(
        return_value=_result(
            [_file_browser(True), _file_browser(False)]
        )
    )

    with patch("mythic.mythic.execute_custom_query", query):
        result = await observe(_context(), "task:1400")

    assert result.outcome is not None
    assert result.outcome.state == "partial"
    assert result.outcome.scope == "task"
    assert {signal.state for signal in result.outcome.signals} == {
        "failed",
        "succeeded",
    }


@pytest.mark.asyncio
async def test_terminal_plain_text_is_completed_not_semantic_success() -> None:
    query = AsyncMock(return_value=_result(["command finished"]))

    with patch("mythic.mythic.execute_custom_query", query):
        result = await observe(_context(), "task:1400")

    assert result.outcome is not None
    assert result.outcome.state == "completed"
    assert result.outcome.scope == "task"
    assert result.outcome.signals == []


@pytest.mark.asyncio
async def test_response_error_and_task_error_are_explicit_failures() -> None:
    response_query = AsyncMock(
        return_value=_result(["failed response"], is_error=True)
    )
    with patch("mythic.mythic.execute_custom_query", response_query):
        response_result = await observe(_context(), "task:1400")

    assert response_result.outcome is not None
    assert response_result.outcome.state == "failed"
    assert response_result.outcome.signals[0].source == "response_error"

    task_query = AsyncMock(
        return_value=_result(
            [],
            status="Error: Container Down",
            response_count=0,
        )
    )
    with patch("mythic.mythic.execute_custom_query", task_query):
        task_result = await observe(_context(), "task:1400")

    assert task_result.outcome is not None
    assert task_result.outcome.state == "failed"
    assert task_result.outcome.signals[0].source == "task_status"


@pytest.mark.asyncio
async def test_outer_page_outcome_exposes_scope_and_continuation() -> None:
    query = AsyncMock(
        return_value=_result(
            [_file_browser(True), _file_browser(True)],
            response_count=2,
        )
    )

    with patch("mythic.mythic.execute_custom_query", query):
        result = await observe(_context(), "task:1400", limit=1)

    assert result.next_cursor == 41000
    assert result.outcome is not None
    assert result.outcome.state == "succeeded"
    assert result.outcome.scope == "page"
    assert result.outcome.assessment_after == 0
    assert result.outcome.assessment_next_cursor == 41000
    assert result.outcome.assessed_response_count == 1
    assert result.outcome.total_response_count == 2


@pytest.mark.asyncio
async def test_nonterminal_task_remains_pending_without_failure_signal() -> None:
    query = AsyncMock(
        return_value=_result(
            [],
            status="submitted",
            completed=False,
            response_count=0,
        )
    )

    with patch("mythic.mythic.execute_custom_query", query):
        result = await observe(_context(), "task:1400")

    assert result.outcome is not None
    assert result.outcome.state == "pending"
