"""Tests for schema-guided payload build validation."""

from __future__ import annotations

import pytest

from mythicmcp.capabilities import CapabilityDescription
from mythicmcp.v2_tools import V2ToolError, _validate_payload_arguments


def _detail() -> CapabilityDescription:
    return CapabilityDescription(
        id="mythic://payload-type/apollo/build",
        kind="payload_build",
        name="Build apollo payload",
        target_type="payload_type",
        target_id="apollo",
        executable=True,
        input_schema={
            "type": "object",
            "properties": {
                "selected_os": {"type": "string", "enum": ["Windows"]},
                "filename": {"type": "string"},
                "commands": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["shell"]},
                },
                "c2_profiles": {
                    "type": "array",
                    "items": {
                        "oneOf": [
                            {
                                "type": "object",
                                "properties": {
                                    "c2_profile": {
                                        "type": "string",
                                        "enum": ["http"],
                                    },
                                    "c2_profile_parameters": {
                                        "type": "object",
                                        "properties": {
                                            "callback_host": {
                                                "type": "string"
                                            }
                                        },
                                        "required": ["callback_host"],
                                        "additionalProperties": False,
                                    },
                                },
                            }
                        ]
                    },
                },
                "build_parameters": {
                    "type": "object",
                    "properties": {"output_type": {"type": "string"}},
                    "required": ["output_type"],
                    "additionalProperties": False,
                },
            },
            "required": [
                "selected_os",
                "filename",
                "c2_profiles",
                "build_parameters",
            ],
            "additionalProperties": False,
        },
        metadata={"compatible_c2_profiles": ["http"]},
    )


def _valid() -> dict:
    return {
        "selected_os": "Windows",
        "filename": "agent.exe",
        "commands": ["shell"],
        "c2_profiles": [
            {
                "c2_profile": "http",
                "c2_profile_parameters": {"callback_host": "https://example"},
            }
        ],
        "build_parameters": {"output_type": "WinExe"},
    }


def test_accepts_described_payload_definition() -> None:
    _validate_payload_arguments(_detail(), _valid())


def test_rejects_unknown_command_and_build_parameter() -> None:
    invalid = _valid()
    invalid["commands"] = ["not-loaded"]
    with pytest.raises(V2ToolError, match="not available"):
        _validate_payload_arguments(_detail(), invalid)

    invalid = _valid()
    invalid["build_parameters"]["unknown"] = True
    with pytest.raises(V2ToolError, match="Unknown build parameters"):
        _validate_payload_arguments(_detail(), invalid)


def test_rejects_incompatible_c2_profile() -> None:
    invalid = _valid()
    invalid["c2_profiles"][0]["c2_profile"] = "tcp"
    with pytest.raises(V2ToolError, match="not compatible"):
        _validate_payload_arguments(_detail(), invalid)


def test_rejects_missing_or_unknown_c2_parameters() -> None:
    invalid = _valid()
    invalid["c2_profiles"][0]["c2_profile_parameters"] = {}
    with pytest.raises(V2ToolError, match="Missing required parameters"):
        _validate_payload_arguments(_detail(), invalid)

    invalid = _valid()
    invalid["c2_profiles"][0]["c2_profile_parameters"]["unknown"] = True
    with pytest.raises(V2ToolError, match="Unknown parameters"):
        _validate_payload_arguments(_detail(), invalid)