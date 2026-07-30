"""Resolve live Mythic parameter choices without expanding the MCP surface."""

from __future__ import annotations

from typing import Any

from mythic import mythic
from pydantic import TypeAdapter, ValidationError

from mythicmcp.capabilities import CapabilityDescription
from mythicmcp.connection import MythicContext
from mythicmcp.v2_models import (
    DynamicChoiceResolution,
    ResolutionRequest,
    TypedArrayResolution,
)


class ResolutionError(Exception):
    """Safe error raised for invalid or failed capability resolution."""


_RESOLUTION_ADAPTER = TypeAdapter(ResolutionRequest)


async def _query(
    context: MythicContext,
    document: str,
    variables: dict[str, Any],
) -> dict[str, Any]:
    try:
        return await mythic.execute_custom_query(
            mythic=context.mythic,
            query=document,
            variables=variables,
        )
    except Exception as exc:
        raise ResolutionError(
            f"Mythic parameter resolution failed: {type(exc).__name__}"
        ) from exc


def _resolution_request(
    resolution: ResolutionRequest | dict[str, Any],
) -> DynamicChoiceResolution | TypedArrayResolution:
    if isinstance(resolution, (DynamicChoiceResolution, TypedArrayResolution)):
        return resolution
    try:
        return _RESOLUTION_ADAPTER.validate_python(resolution)
    except ValidationError as exc:
        raise ResolutionError(
            "resolve must be a dynamic_choices or typed_array request"
        ) from exc


def _parameter_schema(
    detail: CapabilityDescription,
    parameter_name: str,
    parameter_group: str,
) -> dict[str, Any] | None:
    schema = detail.input_schema
    groups = schema.get("oneOf") or [schema]
    for group in groups:
        if (
            parameter_group
            and group.get("x-mythic-parameter-group") != parameter_group
        ):
            continue
        parameter = (group.get("properties") or {}).get(parameter_name)
        if parameter is not None:
            return parameter
    return None


def _apply_dynamic_choices(
    detail: CapabilityDescription,
    parameter_name: str,
    parameter_group: str,
    result: dict[str, Any],
) -> None:
    if detail.kind == "payload_build":
        build_schema = detail.input_schema.get("properties", {}).get(
            "build_parameters", {}
        )
        parameter = (build_schema.get("properties") or {}).get(parameter_name)
    else:
        parameter = _parameter_schema(detail, parameter_name, parameter_group)
    if parameter is None:
        return
    choice_schema = (
        parameter.setdefault("items", {"type": "string"})
        if parameter.get("type") == "array"
        else parameter
    )
    complex_choices = result.get("complex_choices")
    if isinstance(complex_choices, list) and complex_choices:
        normalized = [
            {
                "const": choice.get("value"),
                "title": str(choice.get("display_value") or choice.get("value")),
            }
            for choice in complex_choices
            if isinstance(choice, dict) and choice.get("value") is not None
        ]
        if normalized:
            choice_schema.pop("enum", None)
            choice_schema["oneOf"] = normalized
            return
    choices = result.get("choices")
    if isinstance(choices, list):
        choice_schema.pop("oneOf", None)
        choice_schema["enum"] = choices


def _with_resolution(
    detail: CapabilityDescription,
    result: dict[str, Any],
    kind: str,
    parameter_group: str = "",
) -> CapabilityDescription:
    status = str(result.get("status") or "")
    if status != "success":
        parameter = str(result.get("parameter_name") or "selected")
        raise ResolutionError(
            f"Mythic could not resolve the {parameter} parameter"
        )
    resolved = detail.model_copy(deep=True)
    parameter_name = str(result.get("parameter_name") or "")
    if kind == "dynamic_choices" and parameter_name:
        _apply_dynamic_choices(
            resolved, parameter_name, parameter_group, result
        )
    metadata = dict(resolved.metadata)
    metadata["resolution"] = {
        "kind": kind,
        **{
            key: value
            for key, value in result.items()
            if key
            in {
                "status",
                "parameter_name",
                "choices",
                "complex_choices",
                "typed_array",
            }
        },
    }
    resolved.metadata = metadata
    return resolved


async def resolve_description(
    context: MythicContext,
    detail: CapabilityDescription,
    resolution: ResolutionRequest | dict[str, Any],
) -> CapabilityDescription:
    """Resolve one dynamic or typed parameter and attach it to its schema."""
    request = _resolution_request(resolution)
    parameter_name = request.parameter_name.strip()
    parameter_group = request.parameter_group.strip()

    if detail.kind == "callback_command":
        parameter = _parameter_schema(
            detail,
            parameter_name,
            parameter_group,
        )
        if parameter is None:
            raise ResolutionError(
                f"Parameter '{parameter_name}' is not in this command schema"
            )

        if isinstance(request, TypedArrayResolution):
            if (
                detail.graphql is None
                or "typedarray_parse_function"
                not in detail.graphql.dynamic_resolvers
                or parameter.get("type") != "array"
                or not any(
                    resolver.get("kind") == "typed_array"
                    for resolver in parameter.get("x-mythic-resolvers") or []
                    if isinstance(resolver, dict)
                )
            ):
                raise ResolutionError(
                    f"Parameter '{parameter_name}' is not a typed-array parameter"
                )
            response = await _query(
                context,
                """
                mutation V2ParseTypedArray(
                  $callback: Int!,
                  $command: String!,
                  $input_array: [String!]!,
                  $parameter_name: String!,
                  $payload_type: String!
                ) {
                  typedarray_parse_function(
                    callback: $callback,
                    command: $command,
                    input_array: $input_array,
                    parameter_name: $parameter_name,
                    payload_type: $payload_type
                  ) {
                    status
                    error
                    typed_array
                  }
                }
                """,
                {
                    "callback": int(detail.target_id),
                    "command": detail.name,
                    "input_array": request.input_array,
                    "parameter_name": parameter_name,
                    "payload_type": detail.metadata.get("source", ""),
                },
            )
            return _with_resolution(
                detail,
                response.get("typedarray_parse_function") or {},
                "typed_array",
                parameter_group,
            )

        if not parameter.get("x-mythic-dynamic-query"):
            raise ResolutionError(
                f"Parameter '{parameter_name}' has no dynamic choice resolver"
            )
        response = await _query(
            context,
            """
            mutation V2ResolveCommandParameter(
              $callback: Int!,
              $command: String!,
              $other_parameters: jsonb,
              $parameter_name: String!,
              $payload_type: String!
            ) {
              dynamic_query_function(
                callback: $callback,
                command: $command,
                other_parameters: $other_parameters,
                parameter_name: $parameter_name,
                payload_type: $payload_type
              ) {
                status
                error
                parameter_name
                choices
                complex_choices { display_value value }
              }
            }
            """,
            {
                "callback": int(detail.target_id),
                "command": detail.name,
                "other_parameters": request.arguments,
                "parameter_name": parameter_name,
                "payload_type": detail.metadata.get("source", ""),
            },
        )
        return _with_resolution(
            detail,
            response.get("dynamic_query_function") or {},
            "dynamic_choices",
            parameter_group,
        )

    if detail.kind == "payload_build":
        if isinstance(request, TypedArrayResolution):
            raise ResolutionError(
                "typed_array resolution is only supported for callback commands"
            )
        build_schema = detail.input_schema.get("properties", {}).get(
            "build_parameters", {}
        )
        parameter = (build_schema.get("properties") or {}).get(parameter_name)
        if parameter is None:
            raise ResolutionError(
                f"Build parameter '{parameter_name}' is not in this schema"
            )
        if not parameter.get("x-mythic-dynamic-query"):
            raise ResolutionError(
                f"Build parameter '{parameter_name}' has no dynamic resolver"
            )
        selected_os = request.selected_os.strip()
        if not selected_os:
            raise ResolutionError("resolve.selected_os is required")
        response = await _query(
            context,
            """
            mutation V2ResolveBuildParameter(
              $parameter_name: String!,
              $payload_type: String!,
              $selected_os: String!
            ) {
              dynamicQueryBuildParameterFunction(
                parameter_name: $parameter_name,
                payload_type: $payload_type,
                selected_os: $selected_os
              ) {
                status
                error
                parameter_name
                choices
              }
            }
            """,
            {
                "parameter_name": parameter_name,
                "payload_type": detail.target_id,
                "selected_os": selected_os,
            },
        )
        return _with_resolution(
            detail,
            response.get("dynamicQueryBuildParameterFunction") or {},
            "dynamic_choices",
        )

    raise ResolutionError(
        "Only callback commands and payload builds support parameter resolution"
    )