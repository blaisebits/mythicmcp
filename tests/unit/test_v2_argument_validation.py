"""Tests for schema-guided callback argument validation."""

from __future__ import annotations

import pytest

from mythicmcp.capabilities import CapabilityDescription
from mythicmcp.v2_tools import V2ToolError, _serialize_task_arguments


def _detail(schema: dict) -> CapabilityDescription:
    return CapabilityDescription(
        id="mythic://callback/1/command/agent/test",
        kind="callback_command",
        name="test",
        target_type="callback",
        target_id="1",
        executable=True,
        input_schema=schema,
    )


def test_cli_command_requires_raw_string() -> None:
    with pytest.raises(V2ToolError, match="raw string"):
        _serialize_task_arguments(
            _detail({"type": "string"}),
            {"command": "whoami"},
            "",
        )


def test_structured_command_rejects_raw_string() -> None:
    with pytest.raises(V2ToolError, match="structured object"):
        _serialize_task_arguments(
            _detail({"type": "object", "properties": {}}),
            "whoami",
            "",
        )


def test_structured_command_checks_required_and_unknown_fields() -> None:
    detail = _detail(
        {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
            "additionalProperties": False,
        }
    )
    with pytest.raises(V2ToolError, match="Missing required"):
        _serialize_task_arguments(detail, {}, "")
    with pytest.raises(V2ToolError, match="Unknown command arguments"):
        _serialize_task_arguments(
            detail,
            {"path": "/tmp", "surprise": True},
            "",
        )


def test_structured_command_accepts_declared_value_types() -> None:
    detail = _detail(
        {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "limit": {"type": "integer"},
                "enabled": {"type": "boolean"},
                "attributes": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "options": {
                    "type": "object",
                    "properties": {"mode": {"type": "string"}},
                    "additionalProperties": False,
                },
            },
            "additionalProperties": False,
        }
    )

    serialized, group, location = _serialize_task_arguments(
        detail,
        {
            "path": "/tmp",
            "limit": 10,
            "enabled": True,
            "attributes": ["name", "description"],
            "options": {"mode": "safe"},
        },
        "",
    )

    assert serialized == (
        '{"path":"/tmp","limit":10,"enabled":true,'
        '"attributes":["name","description"],'
        '"options":{"mode":"safe"}}'
    )
    assert group is None
    assert location == "mcp"


@pytest.mark.parametrize("value", ["10", 10.5, True])
def test_structured_command_rejects_invalid_integer_values(value: object) -> None:
    detail = _detail(
        {
            "type": "object",
            "properties": {"limit": {"type": "integer"}},
            "additionalProperties": False,
        }
    )

    with pytest.raises(
        V2ToolError,
        match=r"arguments\.limit must be of type integer",
    ):
        _serialize_task_arguments(detail, {"limit": value}, "")


def test_structured_command_rejects_invalid_nested_values() -> None:
    detail = _detail(
        {
            "type": "object",
            "properties": {
                "attributes": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "options": {
                    "type": "object",
                    "properties": {"enabled": {"type": "boolean"}},
                    "additionalProperties": False,
                },
            },
            "additionalProperties": False,
        }
    )

    with pytest.raises(
        V2ToolError,
        match=r"arguments\.attributes\[1\] must be of type string",
    ):
        _serialize_task_arguments(
            detail,
            {"attributes": ["name", 42]},
            "",
        )

    with pytest.raises(
        V2ToolError,
        match=r"arguments\.options\.enabled must be of type boolean",
    ):
        _serialize_task_arguments(
            detail,
            {"options": {"enabled": "yes"}},
            "",
        )


def test_structured_command_validates_selected_parameter_group() -> None:
    detail = _detail(
        {
            "oneOf": [
                {
                    "type": "object",
                    "properties": {"value": {"type": "integer"}},
                    "additionalProperties": False,
                    "x-mythic-parameter-group": "Numeric",
                },
                {
                    "type": "object",
                    "properties": {"value": {"type": "string"}},
                    "additionalProperties": False,
                    "x-mythic-parameter-group": "Text",
                },
            ]
        }
    )

    serialized, group, _ = _serialize_task_arguments(
        detail,
        {"value": "ten"},
        "Text",
    )
    assert serialized == '{"value":"ten"}'
    assert group == "Text"

    with pytest.raises(
        V2ToolError,
        match=r"arguments\.value must be of type integer",
    ):
        _serialize_task_arguments(detail, {"value": "ten"}, "Numeric")
