"""Tests for operation-scoped saved C2 instance discovery and use."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mythicmcp.capabilities import (
    CapabilityDescription,
    GraphQLBinding,
    capability_id,
    describe,
    discover,
)
from mythicmcp.connection import MythicConfig, MythicContext
from mythicmcp.v2_tools import (
    V2ToolError,
    _validate_payload_arguments,
    create_build,
    run_c2_action,
)


def context(operation_id: int = 4) -> MythicContext:
    return MythicContext(
        mythic=MagicMock(current_operation_id=operation_id),
        config=MythicConfig(
            server_url="https://mythic.example:7443",
            api_token="token",
        ),
        user_id=6,
        current_operation_name="test",
    )


def profile_row() -> dict:
    return {
        "id": 8,
        "name": "http",
        "description": "HTTP",
        "container_running": True,
        "running": True,
        "is_p2p": False,
        "c2profileparameters": [
            {
                "name": "callback_host",
                "description": "Callback URL",
                "parameter_type": "String",
                "default_value": "https://example",
                "required": True,
                "randomize": False,
                "choices": None,
                "verifier_regex": "^https?://",
            },
            {
                "name": "callback_port",
                "description": "Callback port",
                "parameter_type": "Number",
                "default_value": "443",
                "required": True,
                "randomize": False,
                "choices": None,
                "verifier_regex": "",
            },
        ],
    }


def save_detail() -> CapabilityDescription:
    return CapabilityDescription(
        id=capability_id("c2-profile", "http", "action", "save-instance"),
        kind="c2_action",
        name="Save reusable profile instance",
        target_type="c2_profile",
        target_id="http",
        executable=True,
        executor="mythic_c2",
        input_schema={
            "type": "object",
            "properties": {
                "instance_name": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128,
                },
                "c2_profile_parameters": {
                    "type": "object",
                    "properties": {
                        "callback_host": {
                            "type": "string",
                            "pattern": "^https?://",
                        },
                        "callback_port": {"type": "integer"},
                    },
                    "required": ["callback_host", "callback_port"],
                    "additionalProperties": False,
                },
            },
            "required": ["instance_name", "c2_profile_parameters"],
            "additionalProperties": False,
        },
        graphql=GraphQLBinding(
            operation_type="mutation",
            field="create_c2_instance",
        ),
        metadata={"c2_profile_id": 8},
    )


def build_detail() -> CapabilityDescription:
    return CapabilityDescription(
        id=capability_id("payload-type", "poseidon", "build"),
        kind="payload_build",
        name="Build poseidon payload",
        target_type="payload_type",
        target_id="poseidon",
        executable=True,
        executor="mythic_build",
        input_schema={
            "type": "object",
            "properties": {
                "selected_os": {"type": "string", "enum": ["Linux"]},
                "filename": {"type": "string"},
                "commands": {"type": "array", "items": {"type": "string"}},
                "c2_profiles": {"type": "array", "items": {"oneOf": []}},
                "c2_instances": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"instance_id": {"type": "string"}},
                        "required": ["instance_id"],
                        "additionalProperties": False,
                    },
                },
                "build_parameters": {
                    "type": "object",
                    "properties": {"static": {"type": "boolean"}},
                    "required": ["static"],
                    "additionalProperties": False,
                },
            },
            "required": ["selected_os", "filename", "build_parameters"],
            "additionalProperties": False,
        },
        graphql=GraphQLBinding(
            operation_type="mutation",
            field="createPayload",
        ),
        metadata={
            "compatible_c2_profiles": ["http"],
            "supports_multiple_c2_in_build": False,
            "supports_multiple_c2_instances_in_build": False,
        },
    )


@pytest.mark.asyncio
async def test_discovery_lists_saved_instances_in_current_operation() -> None:
    async def graphql_side_effect(*, query: str, variables: dict, **_: object):
        if "DiscoverSavedC2Instances" in query:
            assert variables["operation_id"] == 4
            return {
                "c2profile": [
                    {
                        "id": 8,
                        "c2profileparametersinstances": [
                            {"instance_name": "http-direct"}
                        ],
                    }
                ]
            }
        return {"c2profile": [profile_row()]}

    with patch(
        "mythic.mythic.execute_custom_query",
        new_callable=AsyncMock,
        side_effect=graphql_side_effect,
    ):
        result = await discover(
            context().mythic,
            scope="capabilities",
            target_type="c2_profile",
            target_id="http",
        )

    saved = next(item for item in result.items if item.item_type == "c2_instance")
    assert saved.name == "http-direct"
    assert saved.id == capability_id(
        "c2-profile", "http", "instance", "http-direct"
    )
    assert saved.executable is False
    assert any(
        item.id.endswith("/action/save-instance") for item in result.items
    )


@pytest.mark.asyncio
async def test_descriptions_expose_schema_but_not_saved_values() -> None:
    instance_id = capability_id(
        "c2-profile", "http", "instance", "http-direct"
    )

    async def graphql_side_effect(*, query: str, **_: object):
        if "DescribeSavedC2Instance" in query:
            return {
                "c2profileparametersinstance": [
                    {
                        "value": "must-not-be-returned",
                        "c2profileparameter": {
                            "name": "callback_host",
                            "parameter_type": "String",
                        },
                    }
                ]
            }
        return {"c2profile": [profile_row()]}

    with patch(
        "mythic.mythic.execute_custom_query",
        new_callable=AsyncMock,
        side_effect=graphql_side_effect,
    ):
        save = await describe(
            context().mythic,
            capability_id("c2-profile", "http", "action", "save-instance"),
        )
        instance = await describe(context().mythic, instance_id)

    parameters = save.input_schema["properties"]["c2_profile_parameters"]
    assert parameters["required"] == ["callback_host", "callback_port"]
    assert parameters["properties"]["callback_port"]["type"] == "integer"
    assert instance.executable is False
    assert instance.metadata["parameter_names"] == ["callback_host"]
    assert "must-not-be-returned" not in instance.model_dump_json()


@pytest.mark.asyncio
async def test_save_instance_uses_fixed_mutation_and_redacts_parameters() -> None:
    with patch(
        "mythicmcp.v2_tools.describe_capability",
        new_callable=AsyncMock,
        return_value=save_detail(),
    ), patch(
        "mythic.mythic.execute_custom_query",
        new_callable=AsyncMock,
        return_value={"create_c2_instance": {"status": "success", "error": ""}},
    ) as query:
        result = await run_c2_action(
            context(),
            save_detail().id,
            {
                "instance_name": "poseidon-static-http",
                "c2_profile_parameters": {
                    "callback_host": "https://10.9.10.250",
                    "callback_port": 443,
                },
            },
        )

    variables = query.await_args.kwargs["variables"]
    assert variables["c2profile_id"] == 8
    assert json.loads(variables["c2_instance"]) == {
        "callback_host": "https://10.9.10.250",
        "callback_port": 443,
    }
    assert result.output == {
        "instance_id": capability_id(
            "c2-profile", "http", "instance", "poseidon-static-http"
        ),
        "instance_name": "poseidon-static-http",
        "c2_profile": "http",
    }
    assert "callback_host" not in result.model_dump_json()


@pytest.mark.asyncio
async def test_build_resolves_saved_instance_losslessly_and_in_scope() -> None:
    rows = [
        {
            "value": "https://10.9.10.250",
            "c2profileparameter": {
                "name": "callback_host",
                "parameter_type": "String",
            },
        },
        {
            "value": "443",
            "c2profileparameter": {
                "name": "callback_port",
                "parameter_type": "Number",
            },
        },
        {
            "value": "true",
            "c2profileparameter": {
                "name": "encrypted_exchange_check",
                "parameter_type": "Boolean",
            },
        },
        {
            "value": '["a","b"]',
            "c2profileparameter": {
                "name": "headers",
                "parameter_type": "ChooseMultiple",
            },
        },
        {
            "value": '{"User-Agent":"test"}',
            "c2profileparameter": {
                "name": "header_map",
                "parameter_type": "Dictionary",
            },
        },
        {
            "value": '[["key","value"]]',
            "c2profileparameter": {
                "name": "typed",
                "parameter_type": "TypedArray",
            },
        },
    ]

    async def graphql_side_effect(*, query: str, variables: dict, **_: object):
        if "ResolveSavedC2Instance" in query:
            assert variables == {
                "operation_id": 4,
                "profile_name": "http",
                "instance_name": "poseidon-static-http",
            }
            return {"c2profileparametersinstance": rows}
        if "V2CreatePayload" in query:
            return {
                "createPayload": {
                    "status": "success",
                    "error": "",
                    "uuid": "poseidon-payload",
                }
            }
        raise AssertionError("Unexpected GraphQL document")

    instance_id = capability_id(
        "c2-profile", "http", "instance", "poseidon-static-http"
    )
    with patch(
        "mythicmcp.v2_tools.describe_capability",
        new_callable=AsyncMock,
        return_value=build_detail(),
    ), patch(
        "mythic.mythic.execute_custom_query",
        new_callable=AsyncMock,
        side_effect=graphql_side_effect,
    ) as query:
        result = await create_build(
            context(),
            build_detail().id,
            {
                "selected_os": "Linux",
                "filename": "poseidon",
                "c2_instances": [{"instance_id": instance_id}],
                "build_parameters": {"static": True},
            },
        )

    assert result.handle == "payload:poseidon-payload"
    payload_call = query.await_args_list[-1]
    definition = json.loads(payload_call.kwargs["variables"]["definition"])
    assert "c2_instances" not in definition
    assert definition["c2_profiles"] == [
        {
            "c2_profile": "http",
            "c2_profile_parameters": {
                "callback_host": "https://10.9.10.250",
                "callback_port": 443,
                "encrypted_exchange_check": True,
                "headers": ["a", "b"],
                "header_map": {"User-Agent": "test"},
                "typed": [["key", "value"]],
            },
        }
    ]
    assert definition["build_parameters"] == [{"name": "static", "value": True}]


@pytest.mark.asyncio
async def test_build_rejects_instance_outside_current_operation() -> None:
    with patch(
        "mythicmcp.v2_tools.describe_capability",
        new_callable=AsyncMock,
        return_value=build_detail(),
    ), patch(
        "mythic.mythic.execute_custom_query",
        new_callable=AsyncMock,
        return_value={"c2profileparametersinstance": []},
    ):
        with pytest.raises(V2ToolError, match="current operation"):
            await create_build(
                context(),
                build_detail().id,
                {
                    "selected_os": "Linux",
                    "filename": "poseidon",
                    "c2_instances": [
                        {
                            "instance_id": capability_id(
                                "c2-profile",
                                "http",
                                "instance",
                                "other-operation",
                            )
                        }
                    ],
                    "build_parameters": {"static": True},
                },
            )


def test_build_requires_exactly_one_c2_input_mode() -> None:
    arguments = {
        "selected_os": "Linux",
        "filename": "poseidon",
        "c2_profiles": [],
        "c2_instances": [
            {
                "instance_id": capability_id(
                    "c2-profile", "http", "instance", "saved"
                )
            }
        ],
        "build_parameters": {"static": True},
    }
    with pytest.raises(V2ToolError, match="exactly one"):
        _validate_payload_arguments(build_detail(), arguments)
