from __future__ import annotations

import base64
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mythicmcp.connection import MythicConfig, MythicContext
from mythicmcp.structured_outputs import DEFAULT_STRUCTURED_PAGE_SIZE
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


def _encoded(value: object) -> str:
    raw = value if isinstance(value, str) else json.dumps(value)
    return base64.b64encode(raw.encode()).decode()


@pytest.mark.asyncio
async def test_observe_returns_default_lossless_custom_browser_page() -> None:
    browser = {
        "browser_name": "registry_browser",
        "host": "WORKSTATION",
        "set_as_user_output": True,
        "entries": [
            {
                "name": "Environment",
                "parent_path": "HKCU",
                "custom": {"preserved": True},
                "children": [
                    {
                        "name": "TEMP",
                        "metadata": [
                            {"Key": "type", "Value": "REG_SZ"},
                            {"Key": "value", "Value": "C:\\Temp"},
                            {"Key": "hidden", "Value": "preserved"},
                        ],
                    }
                ],
            }
        ],
    }
    query = AsyncMock(
        return_value={
            "task": [
                {
                    "id": 1341,
                    "display_id": 28,
                    "command_name": "reg_query",
                    "status": "completed",
                    "completed": True,
                    "response_count": 1,
                }
            ],
            "response": [
                {
                    "id": 38378,
                    "sequence_number": None,
                    "response_text": _encoded(browser),
                    "is_error": False,
                    "timestamp": "2026-07-29T00:00:00Z",
                }
            ],
            "custombrowser": [
                {
                    "name": "registry_browser",
                    "separator": "\\",
                    "columns": [{"key": "type"}, {"key": "value"}],
                    "default_visible_columns": ["type", "value"],
                }
            ],
        }
    )

    with patch("mythic.mythic.execute_custom_query", query):
        result = await observe(_context(), "task:1341")

    assert len(result.items) == 1
    assert result.items[0]["structured_kind"] == "custom_browser"
    assert result.items[0]["raw_response_omitted"] is True
    assert "C:\\Temp" not in result.items[0]["response"]
    structured = result.structured_results[0]
    assert structured.source_response_ids == [38378]
    assert structured.offset == 0
    assert structured.total_items == 2
    assert structured.returned_items == 2
    assert structured.omitted_items == 0
    assert structured.remaining_items == 0
    assert structured.next_offset is None
    assert structured.truncated is False
    assert structured.items[0]["custom"] == {"preserved": True}
    assert structured.items[1]["metadata"] == {
        "type": "REG_SZ",
        "value": "C:\\Temp",
        "hidden": "preserved",
    }
    assert "custombrowser(" in query.await_args.kwargs["query"]


@pytest.mark.asyncio
async def test_observe_recovers_every_process_across_structured_pages() -> None:
    processes = [
        {
            "process_id": index,
            "name": f"process-{index}.exe",
            "company_name": "preserved",
            "command_line": "x" * 350,
        }
        for index in range(32)
    ]
    query = AsyncMock(
        return_value={
            "task": [
                {
                    "id": 1344,
                    "display_id": 31,
                    "command_name": "ps",
                    "status": "completed",
                    "completed": True,
                    "response_count": 1,
                }
            ],
            "response": [
                {
                    "id": 38383,
                    "sequence_number": None,
                    "response_text": _encoded(processes),
                    "is_error": False,
                    "timestamp": "2026-07-29T00:00:00Z",
                }
            ],
            "custombrowser": [],
        }
    )

    recovered: list[int] = []
    offset = 0
    pages = []
    with patch("mythic.mythic.execute_custom_query", query):
        while True:
            result = await observe(
                _context(),
                "task:1344",
                structured_offset=offset,
                structured_limit=13,
            )
            assert result.items[0]["raw_response_omitted"] is True
            structured = result.structured_results[0]
            pages.append(structured)
            recovered.extend(item["process_id"] for item in structured.items)
            if structured.next_offset is None:
                break
            offset = structured.next_offset

    assert recovered == list(range(32))
    assert [page.offset for page in pages] == [0, 13, 26]
    assert [page.returned_items for page in pages] == [13, 13, 6]
    assert pages[0].omitted_items == 19
    assert pages[0].remaining_items == 19
    assert pages[-1].remaining_items == 0
    assert pages[-1].next_offset is None
    assert pages[-1].truncated is True
    assert pages[0].items[0]["company_name"] == "preserved"
    assert len(pages[0].items[0]["command_line"]) == 350


@pytest.mark.asyncio
async def test_observe_merges_file_chunks_before_structured_paging() -> None:
    directory = {
        "host": "WORKSTATION",
        "parent_path": "C:\\Windows",
        "name": "Temp",
        "is_file": False,
        "success": True,
    }
    query = AsyncMock(
        return_value={
            "task": [
                {
                    "id": 1345,
                    "display_id": 32,
                    "command_name": "ls",
                    "status": "completed",
                    "completed": True,
                    "response_count": 3,
                }
            ],
            "response": [
                {
                    "id": 38384,
                    "sequence_number": None,
                    "response_text": _encoded(
                        {
                            **directory,
                            "files": [
                                {
                                    "name": "a.txt",
                                    "is_file": True,
                                    "size": 2,
                                    "extra": {"preserved": True},
                                }
                            ],
                        }
                    ),
                    "is_error": False,
                    "timestamp": "2026-07-29T00:00:00Z",
                },
                {
                    "id": 38385,
                    "sequence_number": None,
                    "response_text": _encoded(
                        {
                            **directory,
                            "files": [
                                {"name": "folder", "is_file": False, "size": 0}
                            ],
                        }
                    ),
                    "is_error": False,
                    "timestamp": "2026-07-29T00:00:01Z",
                },
                {
                    "id": 38386,
                    "sequence_number": None,
                    "response_text": _encoded("listing complete"),
                    "is_error": False,
                    "timestamp": "2026-07-29T00:00:02Z",
                },
            ],
            "custombrowser": [],
        }
    )

    with patch("mythic.mythic.execute_custom_query", query):
        result = await observe(
            _context(),
            "task:1345",
            structured_offset=1,
            structured_limit=1,
        )

    assert [item["response"] for item in result.items][-1] == "listing complete"
    structured = result.structured_results[0]
    assert structured.source_response_ids == [38384, 38385]
    assert structured.summary["source_responses"] == 2
    assert structured.total_items == 2
    assert structured.offset == 1
    assert structured.returned_items == 1
    assert structured.items[0]["name"] == "folder"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"structured_offset": -1}, "structured_offset cannot be negative"),
        ({"structured_limit": 0}, "structured_limit must be between"),
        ({"structured_limit": 501}, "structured_limit must be between"),
    ],
)
async def test_observe_rejects_invalid_structured_page_arguments(
    kwargs: dict[str, int],
    message: str,
) -> None:
    with pytest.raises(V2ToolError, match=message):
        await observe(_context(), "task:1", **kwargs)


def test_default_structured_page_size_is_25() -> None:
    assert DEFAULT_STRUCTURED_PAGE_SIZE == 25
