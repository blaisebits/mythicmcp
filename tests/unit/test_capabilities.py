"""Tests for the v0.2 discovery hierarchy."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mythicmcp.capabilities import (
    DiscoveryError,
    capability_id,
    command_parameter_groups_schema,
    describe,
    discover,
    parameter_schema,
)
from mythicmcp.models import (
    CallbackCommandDetail,
    CallbackCommandParameter,
    GetCallbackCommandResponse,
)


@pytest.mark.asyncio
async def test_discovers_static_target_types_without_graphql():
    result = await discover(MagicMock(), scope="target_types")

    assert result.scope == "target_types"
    assert {item.target_type for item in result.items} == {
        "callback",
        "payload_type",
        "c2_profile",
        "service",
    }
    assert all(not item.executable for item in result.items)


@pytest.mark.asyncio
async def test_discovers_callback_targets_with_pagination():
    mythic_instance = MagicMock(current_operation_id=3)
    rows = [
        {
            "id": 42,
            "display_id": 39,
            "active": True,
            "host": "TARGET",
            "user": "operator",
            "domain": "LAB",
            "os": "Windows",
            "architecture": "x64",
            "payload": {"payloadtype": {"name": "apollo"}},
        },
        {
            "id": 43,
            "display_id": 40,
            "active": True,
            "host": "TARGET2",
            "user": "operator",
            "domain": "LAB",
            "os": "Windows",
            "architecture": "x64",
            "payload": {"payloadtype": {"name": "apollo"}},
        },
    ]
    with patch(
        "mythic.mythic.execute_custom_query",
        new_callable=AsyncMock,
        return_value={"callback": rows},
    ) as query:
        result = await discover(
            mythic_instance,
            scope="targets",
            target_type="callback",
            limit=1,
        )

    assert result.items[0].target_id == "42"
    assert result.items[0].metadata["agent_type"] == "apollo"
    assert result.items[0].metadata["observation_handle"] == "callback:42"
    assert result.items[0].metadata["liveness_status"] == "active_unverified"
    assert result.items[0].metadata["checkin_age_source"] == "unavailable"
    assert result.next_offset == 1
    assert query.await_args.kwargs["variables"]["operation_id"] == 3
    assert query.await_args.kwargs["variables"]["limit"] == 2
    assert "current_time" in query.await_args.kwargs["query"]
    assert "last_checkin" in query.await_args.kwargs["query"]


@pytest.mark.asyncio
async def test_callback_capabilities_are_loaded_commands():
    mythic_instance = MagicMock(current_operation_id=3)
    graphql_result = {
        "callback": [
            {
                "id": 42,
                "active": True,
                "payload": {"payloadtype": {"name": "apollo"}},
                "loadedcommands": [
                    {
                        "command": {
                            "cmd": "shell",
                            "help_cmd": "shell [command]",
                            "description": "Execute a shell command",
                            "needs_admin": False,
                            "script_only": False,
                            "version": 1,
                            "payloadtype": {"name": "apollo"},
                        }
                    },
                    {
                        "command": {
                            "cmd": "nb_md5",
                            "help_cmd": "nb_md5 <path>",
                            "description": "Calculate MD5",
                            "needs_admin": False,
                            "script_only": False,
                            "version": 1,
                            "payloadtype": {"name": "nano_bofs"},
                        }
                    },
                ],
            }
        ]
    }
    with patch(
        "mythic.mythic.execute_custom_query",
        new_callable=AsyncMock,
        return_value=graphql_result,
    ):
        result = await discover(
            mythic_instance,
            scope="capabilities",
            target_type="callback",
            target_id="42",
        )

    assert result.count == 2
    assert result.items[0].executor == "mythic_task"
    assert result.items[1].metadata["source"] == "nano_bofs"
    assert result.items[1].metadata["native"] is False
    assert result.items[1].id == (
        "mythic://callback/42/command/nano_bofs/nb_md5"
    )


@pytest.mark.asyncio
async def test_describes_callback_command_as_create_task_binding():
    mythic_instance = MagicMock(current_operation_id=3)
    command = CallbackCommandDetail(
        command_name="nb_md5",
        source="nano_bofs",
        is_native=False,
        usage="nb_md5 <path>",
        description="Calculate MD5",
        attributes={},
        parameters=[
            CallbackCommandParameter(
                name="path",
                cli_name="path",
                display_name="Path",
                description="Path to hash",
                type="String",
                required=True,
                parameter_group_name="Default",
                ui_position=1,
            )
        ],
        argument_mode="json_object",
        execution_usage='{"path":"<string>"}',
        example_arguments='{"path":"C:\\\\Windows\\\\win.ini"}',
        execution_notes="Send a JSON object",
    )
    response = GetCallbackCommandResponse(
        callback_id=42,
        display_id=39,
        agent_type="apollo",
        command=command,
    )
    with patch(
        "mythicmcp.tools.commands.get_callback_command",
        new_callable=AsyncMock,
        return_value=response,
    ):
        result = await describe(
            mythic_instance,
            capability_id("callback", 42, "command", "nano_bofs", "nb_md5"),
        )

    assert result.graphql is not None
    assert result.graphql.field == "createTask"
    assert result.input_schema["required"] == ["path"]
    assert result.input_schema["x-mythic-parameter-group"] == "Default"
    path_schema = result.input_schema["properties"]["path"]
    assert path_schema["x-mythic-cli-name"] == "path"
    assert path_schema["x-mythic-display-name"] == "Path"
    assert result.metadata["input_mode"] == "structured_object"
    assert result.metadata["parser_mode"] == "dictionary"
    assert result.metadata["example_input"] == {"path": r"C:\Windows\win.ini"}
    assert result.graphql.arguments["tasking_location"] == "$derived_tasking_location"


@pytest.mark.asyncio
async def test_c2_action_uses_fixed_graphql_vocabulary():
    with patch(
        "mythic.mythic.execute_custom_query",
        new_callable=AsyncMock,
        return_value={
            "c2profile": [
                {
                    "id": 1,
                    "name": "http",
                    "running": True,
                    "container_running": True,
                }
            ]
        },
    ):
        result = await describe(
            MagicMock(),
            capability_id("c2-profile", "http", "action", "start-stop"),
        )

    assert result.executor == "mythic_c2"
    assert result.graphql is not None
    assert result.graphql.field == "startStopProfile"
    assert result.input_schema["properties"]["action"]["enum"] == [
        "start",
        "stop",
    ]


@pytest.mark.asyncio
async def test_service_subscriptions_are_not_assumed_executable():
    subscriptions = [
        {"name": "custom_event", "description": "Handle a custom event"}
    ]
    graphql_result = {
        "consuming_container": [
            {
                "id": 9,
                "name": "example_service",
                "type": "eventing",
                "container_running": True,
                "subscriptions": subscriptions,
            }
        ]
    }
    with patch(
        "mythic.mythic.execute_custom_query",
        new_callable=AsyncMock,
        return_value=graphql_result,
    ):
        found = await discover(
            MagicMock(),
            scope="capabilities",
            target_type="service",
            target_id="example_service",
        )
        described = await describe(
            MagicMock(),
            capability_id(
                "service",
                "example_service",
                "subscription",
                "custom_event",
            ),
        )

    subscription = next(
        item for item in found.items if item.item_type == "service_subscription"
    )
    assert subscription.executable is False
    assert described.executable is False
    assert described.graphql is None


def test_parameter_type_normalization():
    assert parameter_schema("Boolean") == {"type": "boolean"}
    assert parameter_schema("Number") == {"type": "integer"}
    assert parameter_schema("ChooseOne", ["a", "b"]) == {
        "type": "string",
        "enum": ["a", "b"],
    }


@pytest.mark.asyncio
async def test_rejects_malformed_capability_id():
    with pytest.raises(DiscoveryError, match="mythic://"):
        await describe(MagicMock(), "callback/42/shell")


@pytest.mark.asyncio
async def test_payload_build_description_includes_live_c2_schema_and_defaults():
    graphql_result = {
        "payloadtype": [
            {
                "id": 7,
                "name": "apollo",
                "note": "Apollo",
                "container_running": True,
                "supported_os": ["Windows"],
                "wrapper": False,
                "buildparameters": [
                    {
                        "name": "keying_value",
                        "description": "Optional keying value",
                        "parameter_type": "String",
                        "default_value": "",
                        "required": True,
                        "choices": None,
                        "dynamic_query_function": None,
                        "verifier_regex": "",
                    }
                ],
                "commands": [{"cmd": "shell"}],
                "payloadtypec2profiles": [
                    {
                        "c2profile": {
                            "name": "http",
                            "description": "HTTP",
                            "container_running": True,
                            "running": True,
                            "c2profileparameters": [
                                {
                                    "name": "callback_host",
                                    "description": "Callback URL",
                                    "parameter_type": "String",
                                    "default_value": "https://domain.com",
                                    "required": True,
                                    "randomize": False,
                                    "choices": None,
                                    "verifier_regex": "^https?://",
                                },
                                {
                                    "name": "callback_port",
                                    "description": "Port",
                                    "parameter_type": "Number",
                                    "default_value": "80",
                                    "required": False,
                                    "randomize": False,
                                    "choices": None,
                                    "verifier_regex": "",
                                },
                                {
                                    "name": "killdate",
                                    "description": "Kill date",
                                    "parameter_type": "Date",
                                    "default_value": "365",
                                    "required": False,
                                    "randomize": False,
                                    "choices": None,
                                    "verifier_regex": "",
                                },
                                {
                                    "name": "headers",
                                    "description": "Headers",
                                    "parameter_type": "Dictionary",
                                    "default_value": "",
                                    "required": False,
                                    "randomize": False,
                                    "choices": None,
                                    "verifier_regex": "",
                                },
                            ],
                        }
                    }
                ],
            }
        ]
    }
    with patch(
        "mythic.mythic.execute_custom_query",
        new_callable=AsyncMock,
        return_value=graphql_result,
    ) as query:
        result = await describe(
            MagicMock(), capability_id("payload-type", "apollo", "build")
        )

    properties = result.input_schema["properties"]
    assert properties["commands"]["items"]["enum"] == ["shell"]
    assert properties["build_parameters"]["properties"]["keying_value"][
        "default"
    ] == ""
    http_schema = properties["c2_profiles"]["items"]["oneOf"][0]
    parameters = http_schema["properties"]["c2_profile_parameters"]
    assert parameters["required"] == ["callback_host"]
    assert parameters["properties"]["callback_host"]["pattern"] == "^https?://"
    assert parameters["properties"]["callback_port"]["default"] == 80
    assert parameters["properties"]["killdate"]["default"] == "365"
    assert parameters["properties"]["headers"]["default"] == {}
    assert "c2profileparameters" in query.await_args.kwargs["query"]

def test_dynamic_parameter_advertises_discriminated_resolver_request():
    parameter = CallbackCommandParameter(
        name="commands",
        cli_name="commands",
        display_name="Commands",
        description="Commands to load",
        type="ChooseMultiple",
        default_value="[]",
        required=True,
        parameter_group_name="Default",
        ui_position=1,
        dynamic_query_function="get_remaining_commands",
    )

    schema = command_parameter_groups_schema([parameter])
    resolver = schema["properties"]["commands"]["x-mythic-resolvers"][0]

    assert resolver == {
        "kind": "dynamic_choices",
        "request": {
            "kind": "dynamic_choices",
            "parameter_name": "commands",
            "parameter_group": "Default",
        },
    }