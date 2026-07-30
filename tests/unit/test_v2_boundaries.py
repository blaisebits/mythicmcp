"""Tests for explicit v0.2 operation-boundary checks."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mythicmcp.capabilities import CapabilityDescription, GraphQLBinding
from mythicmcp.tools.files import _get_file_metadata
from mythicmcp.v2_tools import (
    V2ToolError,
    describe_capability,
    observe,
    run_c2_action,
)


def _context(operation_id: int = 44) -> MagicMock:
    context = MagicMock()
    context.mythic = MagicMock()
    context.mythic.current_operation_id = operation_id
    return context


@pytest.mark.asyncio
async def test_callback_description_requires_current_operation_membership() -> None:
    detail = CapabilityDescription(
        id="mythic://callback/7/command/apollo/shell",
        kind="callback_command",
        name="shell",
        target_type="callback",
        target_id="7",
        executable=True,
        executor="mythic_task",
    )
    with (
        patch(
            "mythicmcp.v2_tools.describe",
            new=AsyncMock(return_value=detail),
        ),
        patch(
            "mythicmcp.v2_tools._gql",
            new=AsyncMock(return_value={"callback": []}),
        ) as query,
    ):
        with pytest.raises(V2ToolError, match="current operation"):
            await describe_capability(_context(), detail.id)

    assert query.await_args.args[2]["operation_id"] == 44


@pytest.mark.asyncio
async def test_file_metadata_query_is_operation_scoped() -> None:
    instance = MagicMock()
    instance.current_operation_id = 44
    query = AsyncMock(return_value={"filemeta": []})
    with patch("mythic.mythic.execute_custom_query", query):
        assert await _get_file_metadata(instance, "file-id") is None

    assert query.await_args.kwargs["variables"] == {
        "file_uuid": "file-id",
        "operation_id": 44,
    }
    assert "operation_id" in query.await_args.kwargs["query"]


@pytest.mark.asyncio
async def test_task_observation_filters_by_callback_operation() -> None:
    query = AsyncMock(
        return_value={
            "task": [
                {
                    "id": 9,
                    "status": "completed",
                    "completed": True,
                }
            ],
            "response": [],
        }
    )
    with patch("mythic.mythic.execute_custom_query", query):
        result = await observe(_context(), "task:9")

    assert result.terminal
    assert query.await_args.kwargs["variables"]["operation_id"] == 44
    assert "callback: {operation_id:" in query.await_args.kwargs["query"]


@pytest.mark.asyncio
async def test_c2_host_file_rejects_file_from_other_operation() -> None:
    detail = CapabilityDescription(
        id="mythic://c2-profile/http/action/host-file",
        kind="c2_action",
        name="Manage hosted file",
        target_type="c2_profile",
        target_id="http",
        executable=True,
        executor="mythic_c2",
        graphql=GraphQLBinding(
            operation_type="mutation",
            field="c2HostFile",
        ),
        metadata={"c2_profile_id": 3},
    )
    with (
        patch(
            "mythicmcp.v2_tools.describe_capability",
            new=AsyncMock(return_value=detail),
        ),
        patch(
            "mythicmcp.v2_tools._gql",
            new=AsyncMock(return_value={"filemeta": []}),
        ) as query,
    ):
        with pytest.raises(V2ToolError, match="current operation"):
            await run_c2_action(
                _context(),
                detail.id,
                {"file_uuid": "foreign", "host_url": "/x"},
            )

    assert query.await_count == 1


@pytest.mark.asyncio
async def test_callback_description_resolves_display_id_for_tasking() -> None:
    detail = CapabilityDescription(
        id="mythic://callback/48/command/apollo/load",
        kind="callback_command",
        name="load",
        target_type="callback",
        target_id="48",
        executable=True,
        executor="mythic_task",
        metadata={"source": "apollo"},
    )
    with (
        patch(
            "mythicmcp.v2_tools.describe",
            new=AsyncMock(return_value=detail),
        ),
        patch(
            "mythicmcp.v2_tools._gql",
            new=AsyncMock(
                return_value={"callback": [{"id": 48, "display_id": 1}]}
            ),
        ),
    ):
        result = await describe_capability(_context(4), detail.id)

    assert result.target_id == "48"
    assert result.metadata["callback_display_id"] == 1