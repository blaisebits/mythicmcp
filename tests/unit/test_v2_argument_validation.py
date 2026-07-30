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
