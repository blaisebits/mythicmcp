"""Tests for dynamic capability parameter resolution."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import TypeAdapter

from mythicmcp.capabilities import CapabilityDescription, GraphQLBinding
from mythicmcp.resolvers import ResolutionError, resolve_description
from mythicmcp.v2_models import ResolutionRequest


def _context() -> MagicMock:
    context = MagicMock()
    context.mythic = MagicMock()
    return context


def _command() -> CapabilityDescription:
    return CapabilityDescription(
        id="mythic://callback/7/command/apollo/test",
        kind="callback_command",
        name="test",
        target_type="callback",
        target_id="7",
        executable=True,
        executor="mythic_task",
        input_schema={
            "type": "object",
            "properties": {
                "choice": {
                    "type": "string",
                    "x-mythic-dynamic-query": "resolve_choice",
                },
                "rows": {
                    "type": "array",
                    "items": {"type": "string"},
                    "x-mythic-resolvers": [
                        {
                            "kind": "typed_array",
                            "request": {
                                "kind": "typed_array",
                                "parameter_name": "rows",
                            },
                        }
                    ],
                },
            },
        },
        graphql=GraphQLBinding(
            operation_type="mutation",
            field="createTask",
            dynamic_resolvers=[
                "dynamic_query_function",
                "typedarray_parse_function",
            ],
        ),
        metadata={"source": "apollo"},
    )


@pytest.mark.asyncio
async def test_resolves_callback_dynamic_choices() -> None:
    query = AsyncMock(
        return_value={
            "dynamic_query_function": {
                "status": "success",
                "parameter_name": "choice",
                "choices": ["one"],
                "complex_choices": [],
            }
        }
    )
    with patch("mythicmcp.resolvers.mythic.execute_custom_query", query):
        result = await resolve_description(
            _context(),
            _command(),
            {
                "kind": "dynamic_choices",
                "parameter_name": "choice",
                "arguments": {"other": "value"},
            },
        )

    assert result.metadata["resolution"]["kind"] == "dynamic_choices"
    assert result.metadata["resolution"]["choices"] == ["one"]
    assert result.input_schema["properties"]["choice"]["enum"] == ["one"]
    assert query.await_args.kwargs["variables"]["callback"] == 7
    assert query.await_args.kwargs["variables"]["other_parameters"] == {
        "other": "value"
    }


@pytest.mark.asyncio
async def test_resolves_typed_array() -> None:
    query = AsyncMock(
        return_value={
            "typedarray_parse_function": {
                "status": "success",
                "typed_array": [{"name": "row"}],
            }
        }
    )
    with patch("mythicmcp.resolvers.mythic.execute_custom_query", query):
        result = await resolve_description(
            _context(),
            _command(),
            {
                "kind": "typed_array",
                "parameter_name": "rows",
                "input_array": ["row"],
            },
        )

    assert result.metadata["resolution"]["kind"] == "typed_array"
    assert result.metadata["resolution"]["typed_array"] == [{"name": "row"}]


@pytest.mark.asyncio
async def test_resolves_dynamic_build_parameter() -> None:
    detail = CapabilityDescription(
        id="mythic://payload-type/apollo/build",
        kind="payload_build",
        name="Build apollo payload",
        target_type="payload_type",
        target_id="apollo",
        executable=True,
        executor="mythic_build",
        input_schema={
            "type": "object",
            "properties": {
                "build_parameters": {
                    "type": "object",
                    "properties": {
                        "output": {
                            "type": "string",
                            "x-mythic-dynamic-query": "resolve_output",
                        }
                    },
                }
            },
        },
    )
    query = AsyncMock(
        return_value={
            "dynamicQueryBuildParameterFunction": {
                "status": "success",
                "parameter_name": "output",
                "choices": ["WinExe"],
            }
        }
    )
    with patch("mythicmcp.resolvers.mythic.execute_custom_query", query):
        result = await resolve_description(
            _context(),
            detail,
            {
                "kind": "dynamic_choices",
                "parameter_name": "output",
                "selected_os": "Windows",
            },
        )

    assert result.metadata["resolution"]["choices"] == ["WinExe"]
    output_schema = result.input_schema["properties"]["build_parameters"]
    assert output_schema["properties"]["output"]["enum"] == ["WinExe"]


@pytest.mark.asyncio
async def test_rejects_non_dynamic_parameter() -> None:
    with pytest.raises(ResolutionError, match="no dynamic choice resolver"):
        await resolve_description(
            _context(),
            _command(),
            {"kind": "dynamic_choices", "parameter_name": "rows"},
        )


@pytest.mark.asyncio
async def test_resolves_dynamic_choices_for_array_items() -> None:
    detail = _command()
    detail.input_schema["properties"]["commands"] = {
        "type": "array",
        "items": {"type": "string"},
        "x-mythic-dynamic-query": "get_remaining_commands",
    }
    query = AsyncMock(
        return_value={
            "dynamic_query_function": {
                "status": "success",
                "parameter_name": "commands",
                "choices": ["cat", "shell"],
                "complex_choices": [],
            }
        }
    )
    with patch("mythicmcp.resolvers.mythic.execute_custom_query", query):
        result = await resolve_description(
            _context(),
            detail,
            {
                "kind": "dynamic_choices",
                "parameter_name": "commands",
                "arguments": {},
            },
        )

    commands = result.input_schema["properties"]["commands"]
    assert commands["items"]["enum"] == ["cat", "shell"]


@pytest.mark.asyncio
async def test_resolution_kind_rejects_unrelated_fields() -> None:
    with pytest.raises(ResolutionError, match="dynamic_choices or typed_array"):
        await resolve_description(
            _context(),
            _command(),
            {
                "kind": "dynamic_choices",
                "parameter_name": "choice",
                "input_array": [],
            },
        )

def test_resolution_request_schema_is_discriminated() -> None:
    schema = TypeAdapter(ResolutionRequest).json_schema()

    assert schema["discriminator"]["propertyName"] == "kind"
    assert set(schema["discriminator"]["mapping"]) == {
        "dynamic_choices",
        "typed_array",
    }
    dynamic_schema = schema["$defs"]["DynamicChoiceResolution"]
    typed_schema = schema["$defs"]["TypedArrayResolution"]
    assert dynamic_schema["additionalProperties"] is False
    assert "input_array" not in dynamic_schema["properties"]
    assert typed_schema["additionalProperties"] is False
    assert "input_array" in typed_schema["required"]