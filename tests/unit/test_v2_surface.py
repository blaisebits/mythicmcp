"""Unit tests for the static v0.2 MCP surface."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mythicmcp.capabilities import CapabilityDescription, GraphQLBinding
from mythicmcp.connection import MythicContext, MythicConfig
from mythicmcp.v2_tools import (
    STATIC_TOOLS,
    V2ToolError,
    create_build,
    create_task,
    observe,
    run_c2_action,
    run_service_action,
    select_operation,
)


def context() -> MythicContext:
    instance = MagicMock(current_operation_id=3)
    return MythicContext(
        mythic=instance,
        config=MythicConfig(
            server_url="https://mythic.example:7443",
            api_token="token",
        ),
        user_id=6,
        current_operation_name="test",
    )


def callback_detail() -> CapabilityDescription:
    return CapabilityDescription(
        id="mythic://callback/42/command/apollo/shell",
        kind="callback_command",
        name="shell",
        description="Run a command",
        target_type="callback",
        target_id="42",
        executable=True,
        executor="mythic_task",
        input_schema={"type": "string"},
        graphql=GraphQLBinding(
            operation_type="mutation",
            field="createTask",
        ),
        metadata={"source": "apollo", "callback_display_id": 39},
    )


def build_detail() -> CapabilityDescription:
    return CapabilityDescription(
        id="mythic://payload-type/apollo/build",
        kind="payload_build",
        name="Build apollo payload",
        target_type="payload_type",
        target_id="apollo",
        executable=True,
        executor="mythic_build",
        graphql=GraphQLBinding(
            operation_type="mutation",
            field="createPayload",
        ),
    )


def c2_detail(field: str = "startStopProfile") -> CapabilityDescription:
    return CapabilityDescription(
        id="mythic://c2-profile/http/action/start-stop",
        kind="c2_action",
        name="Start or stop profile",
        target_type="c2_profile",
        target_id="http",
        executable=True,
        executor="mythic_c2",
        graphql=GraphQLBinding(operation_type="mutation", field=field),
        metadata={"c2_profile_id": 1},
    )


@pytest.mark.asyncio
async def test_select_operation_uses_authenticated_user_id():
    with patch(
        "mythic.mythic.execute_custom_query",
        new_callable=AsyncMock,
        return_value={
            "updateCurrentOperation": {
                "status": "success",
                "operation_id": 8,
                "name": "new-operation",
            }
        },
    ) as query:
        result = await select_operation(context(), 8)

    assert result.operation_id == 8
    assert query.await_args.kwargs["variables"] == {
        "user_id": 6,
        "operation_id": 8,
    }


@pytest.mark.asyncio
async def test_task_returns_handle_without_waiting():
    with patch(
        "mythicmcp.v2_tools.describe_capability",
        new_callable=AsyncMock,
        return_value=callback_detail(),
    ), patch(
        "mythic.mythic.execute_custom_query",
        new_callable=AsyncMock,
        return_value={
            "createTask": {
                "status": "success",
                "id": 901,
                "display_id": 77,
                "error": "",
            }
        },
    ) as query:
        result = await create_task(
            context(),
            callback_detail().id,
            "whoami",
        )

    assert result.handle == "task:901"
    assert result.display_id == 77
    variables = query.await_args.kwargs["variables"]
    assert variables["callback_id"] == 39
    assert variables["params"] == "whoami"
    assert variables["tasking_location"] == "command_line"
    assert "tasking_location: $tasking_location" in query.await_args.kwargs["query"]


@pytest.mark.asyncio
async def test_structured_task_uses_mythic_dictionary_parser():
    detail = callback_detail()
    detail.input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "depth": {"type": "integer", "default": 1},
        },
        "additionalProperties": False,
        "x-mythic-parameter-group": "Default",
    }
    with patch(
        "mythicmcp.v2_tools.describe_capability",
        new_callable=AsyncMock,
        return_value=detail,
    ), patch(
        "mythic.mythic.execute_custom_query",
        new_callable=AsyncMock,
        return_value={
            "createTask": {
                "status": "success",
                "id": 902,
                "display_id": 78,
                "error": "",
            }
        },
    ) as query:
        result = await create_task(
            context(), detail.id, {"path": ".", "depth": 1}
        )

    assert result.handle == "task:902"
    variables = query.await_args.kwargs["variables"]
    assert variables["params"] == '{"path":".","depth":1}'
    assert variables["parameter_group_name"] == "Default"
    assert variables["tasking_location"] == "mcp"



@pytest.mark.asyncio
async def test_task_requires_parameter_group_for_alternatives():
    detail = callback_detail()
    detail.input_schema = {
        "oneOf": [
            {"x-mythic-parameter-group": "Default"},
            {"x-mythic-parameter-group": "Alternate"},
        ]
    }
    with patch(
        "mythicmcp.v2_tools.describe_capability",
        new_callable=AsyncMock,
        return_value=detail,
    ):
        with pytest.raises(V2ToolError, match="parameter_group"):
            await create_task(context(), detail.id, {"path": "x"})


@pytest.mark.asyncio
async def test_build_normalizes_build_parameter_object():
    with patch(
        "mythicmcp.v2_tools.describe_capability",
        new_callable=AsyncMock,
        return_value=build_detail(),
    ), patch(
        "mythic.mythic.execute_custom_query",
        new_callable=AsyncMock,
        return_value={
            "createPayload": {
                "status": "success",
                "error": "",
                "uuid": "payload-uuid",
            }
        },
    ) as query:
        result = await create_build(
            context(),
            build_detail().id,
            {
                "selected_os": "Windows",
                "filename": "agent.exe",
                "c2_profiles": [],
                "build_parameters": {"output_type": "WinExe"},
            },
        )

    assert result.handle == "payload:payload-uuid"
    definition = query.await_args.kwargs["variables"]["definition"]
    parsed = __import__("json").loads(definition)
    assert parsed["payload_type"] == "apollo"
    assert parsed["build_parameters"] == [
        {"name": "output_type", "value": "WinExe"}
    ]


@pytest.mark.asyncio
async def test_c2_dispatches_only_whitelisted_field():
    with patch(
        "mythicmcp.v2_tools.describe_capability",
        new_callable=AsyncMock,
        return_value=c2_detail(),
    ), patch(
        "mythic.mythic.execute_custom_query",
        new_callable=AsyncMock,
        return_value={
            "startStopProfile": {
                "status": "success",
                "error": "",
                "output": "started",
            }
        },
    ) as query:
        result = await run_c2_action(
            context(),
            c2_detail().id,
            {"action": "start"},
        )

    assert result.success
    assert query.await_args.kwargs["variables"]["id"] == 1


@pytest.mark.asyncio
async def test_service_subscription_cannot_execute():
    detail = CapabilityDescription(
        id="mythic://service/example/subscription/custom",
        kind="service_subscription",
        name="custom",
        target_type="service",
        target_id="example",
        executable=False,
    )
    with patch(
        "mythicmcp.v2_tools.describe_capability",
        new_callable=AsyncMock,
        return_value=detail,
    ):
        with pytest.raises(V2ToolError, match="no authenticated"):
            await run_service_action(context(), detail.id, {})


@pytest.mark.asyncio
async def test_observe_task_pages_responses():
    with patch(
        "mythic.mythic.execute_custom_query",
        new_callable=AsyncMock,
        return_value={
            "task": [{
                "id": 901,
                "display_id": 77,
                "status": "completed",
                "completed": True,
            }],
            "response": [
                {
                    "id": 1,
                    "sequence_number": None,
                    "response_text": "aGVsbG8=",
                    "is_error": False,
                    "timestamp": "2026-01-01T00:00:00Z",
                }
            ],
        },
    ):
        result = await observe(context(), "task:901")

    assert result.terminal
    assert result.items[0]["response"] == "hello"
    assert result.items[0]["cursor"] == 1


def test_server_registers_only_static_v2_tools():
    from mythicmcp.server import mcp

    assert set(mcp._tool_manager._tools) == set(STATIC_TOOLS)


@pytest.mark.asyncio
async def test_observe_task_pages_null_sequences_by_response_id():
    query = AsyncMock(
        return_value={
            "task": [
                {
                    "id": 901,
                    "display_id": 77,
                    "status": "completed",
                    "completed": True,
                    "response_count": 2,
                }
            ],
            "response": [
                {
                    "id": 38328,
                    "sequence_number": None,
                    "response_text": "b25l",
                    "is_error": False,
                    "timestamp": "2026-01-01T00:00:00Z",
                },
                {
                    "id": 38329,
                    "sequence_number": None,
                    "response_text": "dHdv",
                    "is_error": False,
                    "timestamp": "2026-01-01T00:00:01Z",
                },
            ],
        }
    )
    with patch("mythic.mythic.execute_custom_query", query):
        result = await observe(context(), "task:901", after=0, limit=1)

    assert [item["response"] for item in result.items] == ["one"]
    assert result.next_cursor == 38328
    assert query.await_args.kwargs["variables"]["limit"] == 2
    assert "id: {_gt: $after}" in query.await_args.kwargs["query"]
    assert "order_by: {id: asc}" in query.await_args.kwargs["query"]


@pytest.mark.asyncio
async def test_invalid_structured_task_is_rejected_before_graphql():
    detail = callback_detail()
    detail.input_schema = {
        "type": "object",
        "properties": {"limit": {"type": "integer"}},
        "additionalProperties": False,
        "x-mythic-parameter-group": "Default",
    }
    with patch(
        "mythicmcp.v2_tools.describe_capability",
        new_callable=AsyncMock,
        return_value=detail,
    ), patch(
        "mythic.mythic.execute_custom_query",
        new_callable=AsyncMock,
    ) as query:
        with pytest.raises(
            V2ToolError,
            match=r"arguments\.limit must be of type integer",
        ):
            await create_task(context(), detail.id, {"limit": "10"})

    query.assert_not_awaited()
