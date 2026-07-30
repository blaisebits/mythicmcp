from __future__ import annotations

import base64
import hashlib
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mythicmcp.connection import MythicConfig, MythicContext
from mythicmcp.text_outputs import encode_text_cursor
from mythicmcp.v2_tools import V2ToolError, observe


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


def _encoded(value: str) -> str:
    return base64.b64encode(value.encode("utf-8")).decode("ascii")


def _result(text: str, *, command: str = "nb_tasklist") -> dict:
    return {
        "task": [
            {
                "id": 1356,
                "display_id": 43,
                "command_name": command,
                "status": "completed",
                "completed": True,
                "response_count": 1,
            }
        ],
        "response": [
            {
                "id": 40001,
                "sequence_number": None,
                "response_text": _encoded(text),
                "is_error": False,
                "timestamp": "2026-07-30T00:00:00Z",
            }
        ],
        "custombrowser": [],
    }


@pytest.mark.asyncio
async def test_observe_reconstructs_large_plain_text_across_cursor_pages() -> None:
    text = "".join(
        f"process row {index:04d} café Δ {'x' * 31}\n"
        for index in range(300)
    )
    query = AsyncMock(return_value=_result(text))
    recovered = ""
    cursor = ""
    offsets = []
    page_lengths = []

    with patch("mythic.mythic.execute_custom_query", query):
        while True:
            result = await observe(
                _context(),
                "task:1356",
                after=0,
                limit=1,
                text_cursor=cursor,
                text_limit=1000,
            )
            assert result.structured_results == []
            assert len(result.items) == 1
            item = result.items[0]
            assert item["text_paged"] is True
            page = item["text_page"]
            offsets.append(page["offset_chars"])
            page_lengths.append(page["returned_chars"])
            recovered += item["response"]
            cursor = page["next_text_cursor"] or ""
            if not cursor:
                assert page["remaining_chars"] == 0
                assert page["content_sha256"] == hashlib.sha256(
                    text.encode("utf-8")
                ).hexdigest()
                break

    assert recovered == text
    assert offsets[0] == 0
    assert offsets[1:] == [
        previous + length
        for previous, length in zip(offsets[:-1], page_lengths[:-1])
    ]
    assert max(page_lengths) <= 1000


@pytest.mark.asyncio
async def test_observe_preserves_small_plain_text_inline() -> None:
    query = AsyncMock(return_value=_result("small response"))

    with patch("mythic.mythic.execute_custom_query", query):
        result = await observe(_context(), "task:1356")

    assert result.items[0]["response"] == "small response"
    assert "text_page" not in result.items[0]
    assert "text_paged" not in result.items[0]


@pytest.mark.asyncio
async def test_text_cursor_must_match_requested_task() -> None:
    cursor = encode_text_cursor(9999, 40001, 100)

    with pytest.raises(V2ToolError, match="requested task"):
        await observe(_context(), "task:1356", text_cursor=cursor)


@pytest.mark.asyncio
async def test_text_cursor_cannot_reveal_normalized_structured_json() -> None:
    process_json = '[{"process_id":1,"name":"one"}]'
    query = AsyncMock(return_value=_result(process_json, command="ps"))
    cursor = encode_text_cursor(1356, 40001, 0)

    with patch("mythic.mythic.execute_custom_query", query):
        with pytest.raises(V2ToolError, match="plain-text"):
            await observe(
                _context(),
                "task:1356",
                text_cursor=cursor,
            )


@pytest.mark.asyncio
@pytest.mark.parametrize("text_limit", [0, 65537])
async def test_observe_rejects_invalid_text_limits(text_limit: int) -> None:
    with pytest.raises(V2ToolError, match="text_limit must be between"):
        await observe(
            _context(),
            "task:1356",
            text_limit=text_limit,
        )


@pytest.mark.asyncio
async def test_text_cursor_is_only_valid_for_task_handles() -> None:
    cursor = encode_text_cursor(1356, 40001, 0)

    with pytest.raises(V2ToolError, match="only valid for task"):
        await observe(
            _context(),
            "payload:uuid",
            text_cursor=cursor,
        )
