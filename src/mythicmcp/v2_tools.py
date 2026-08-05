"""Implementations for the static v0.2 MythicMCP tools."""

from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from mythic import mythic

from mythicmcp.capabilities import (
    capability_id as make_capability_id,
    CapabilityDescription,
    DiscoveryResponse,
    describe,
    discover,
)
from mythicmcp.callback_liveness import (
    callback_liveness_data,
    callback_liveness_status,
)
from mythicmcp.resolvers import ResolutionError, resolve_description
from mythicmcp.connection import MythicContext
from mythicmcp.structured_outputs import (
    DEFAULT_STRUCTURED_PAGE_SIZE,
    MAX_STRUCTURED_PAGE_SIZE,
    merge_structured_results,
    normalize_structured_output,
    paginate_structured_results,
)
from mythicmcp.text_outputs import (
    DEFAULT_TEXT_PAGE_CHARS,
    MAX_TEXT_PAGE_CHARS,
    TEXT_PAGING_THRESHOLD_CHARS,
    TextCursorError,
    decode_text_cursor,
    page_text,
)
from mythicmcp.v2_models import (
    ExecutionHandle,
    FileResult,
    ImmediateResult,
    Observation,
    ObservationOutcome,
    OperationSelectionResponse,
    OutcomeSignal,
    StatusResponse,
    StructuredResult,
)


STATIC_TOOLS = [
    "mythic_status",
    "mythic_discover",
    "mythic_describe",
    "mythic_select_operation",
    "mythic_task",
    "mythic_build",
    "mythic_c2",
    "mythic_file",
    "mythic_service",
    "mythic_observe",
]

MAX_FILE_BYTES = 25 * 1024 * 1024


class V2ToolError(Exception):
    """Safe error surfaced by the static MCP tools."""


async def _gql(
    context: MythicContext,
    query: str,
    variables: dict[str, Any] | None = None,
) -> dict[str, Any]:
    try:
        return await mythic.execute_custom_query(
            mythic=context.mythic,
            query=query,
            variables=variables or {},
        )
    except Exception as exc:
        raise V2ToolError(f"Mythic GraphQL request failed: {type(exc).__name__}") from exc


def _require_operation(context: MythicContext) -> int:
    operation_id = int(context.mythic.current_operation_id or 0)
    if not operation_id:
        raise V2ToolError(
            "No current operation selected. Use mythic_status and "
            "mythic_select_operation first."
        )
    return operation_id


async def get_status(context: MythicContext) -> StatusResponse:
    result = await _gql(
        context,
        """
        query V2Status {
          operation(order_by: {name: asc}) {
            id
            name
            complete
            admin { username }
          }
        }
        """,
    )
    operations = [
        {
            "id": row.get("id"),
            "name": row.get("name", ""),
            "complete": bool(row.get("complete")),
            "admin": (row.get("admin") or {}).get("username", ""),
        }
        for row in result.get("operation", [])
    ]
    operation_id = int(context.mythic.current_operation_id or 0) or None
    current = next(
        (row["name"] for row in operations if row["id"] == operation_id),
        context.current_operation_name,
    )
    context.current_operation_name = current
    return StatusResponse(
        user_id=context.user_id,
        server_url=context.config.safe_server_url,
        current_operation_id=operation_id,
        current_operation=current,
        operations=operations,
        tools=STATIC_TOOLS,
    )


async def select_operation(
    context: MythicContext,
    operation_id: int,
) -> OperationSelectionResponse:
    if operation_id <= 0:
        raise V2ToolError("operation_id must be positive")
    result = await _gql(
        context,
        """
        mutation V2SelectOperation($user_id: Int!, $operation_id: Int!) {
          updateCurrentOperation(user_id: $user_id, operation_id: $operation_id) {
            status
            error
            operation_id
            name
          }
        }
        """,
        {"user_id": context.user_id, "operation_id": operation_id},
    )
    update = result.get("updateCurrentOperation") or {}
    if update.get("status") != "success":
        raise V2ToolError("Unable to select operation")
    context.mythic.current_operation_id = int(
        update.get("operation_id") or operation_id
    )
    context.current_operation_name = update.get("name") or ""
    return OperationSelectionResponse(
        success=True,
        operation_id=context.mythic.current_operation_id,
        operation_name=context.current_operation_name,
    )


async def discover_capabilities(
    context: MythicContext,
    scope: str,
    target_type: str,
    target_id: str,
    search: str,
    limit: int,
    offset: int,
) -> DiscoveryResponse:
    return await discover(
        context.mythic,
        scope=scope,
        target_type=target_type,
        target_id=target_id,
        search=search,
        limit=limit,
        offset=offset,
    )


async def _verify_callback_scope(
    context: MythicContext,
    callback_id: int,
) -> int:
    operation_id = _require_operation(context)
    result = await _gql(
        context,
        """
        query V2VerifyCallback($callback_id: Int!, $operation_id: Int!) {
          callback(
            where: {
              id: {_eq: $callback_id},
              operation_id: {_eq: $operation_id},
              active: {_eq: true}
            },
            limit: 1
          ) { id display_id }
        }
        """,
        {"callback_id": callback_id, "operation_id": operation_id},
    )
    rows = result.get("callback") or []
    if not rows:
        raise V2ToolError(
            "Callback was not found or active in the current operation"
        )
    display_id = int(rows[0].get("display_id") or 0)
    if not display_id:
        raise V2ToolError("Callback has no operator-facing display ID")
    return display_id


async def describe_capability(
    context: MythicContext,
    capability_id: str,
    resolution: dict[str, Any] | None = None,
) -> CapabilityDescription:
    detail = await describe(context.mythic, capability_id)
    if detail.target_type == "callback":
        callback_display_id = await _verify_callback_scope(
            context, int(detail.target_id)
        )
        metadata = dict(detail.metadata)
        metadata["callback_display_id"] = callback_display_id
        detail = detail.model_copy(update={"metadata": metadata})
    if not resolution:
        return detail
    try:
        return await resolve_description(context, detail, resolution)
    except ResolutionError as exc:
        raise V2ToolError(str(exc)) from exc


def _serialize_task_arguments(
    detail: CapabilityDescription,
    arguments: str | dict[str, Any],
    parameter_group: str,
) -> tuple[str, str | None, str]:
    schema = detail.input_schema
    if schema.get("type") == "string":
        if not isinstance(arguments, str):
            raise V2ToolError("This command requires raw string arguments")
        if parameter_group:
            raise V2ToolError("CLI commands do not accept parameter_group")
        return arguments, None, "command_line"
    if not isinstance(arguments, dict):
        raise V2ToolError("This command requires structured object arguments")

    groups = schema.get("oneOf") or []
    selected_schema = schema
    if groups and not parameter_group:
        raise V2ToolError(
            "parameter_group is required because this command has multiple "
            "Mythic parameter groups"
        )
    if groups:
        by_name = {
            group.get("x-mythic-parameter-group"): group
            for group in groups
            if group.get("x-mythic-parameter-group")
        }
        if parameter_group not in by_name:
            raise V2ToolError(
                f"parameter_group must be one of: {', '.join(sorted(by_name))}"
            )
        selected_schema = by_name[parameter_group]
    elif not parameter_group:
        parameter_group = schema.get("x-mythic-parameter-group", "")

    properties = selected_schema.get("properties") or {}
    unknown = sorted(set(arguments) - set(properties))
    if unknown and selected_schema.get("additionalProperties") is False:
        raise V2ToolError(
            f"Unknown command arguments: {', '.join(unknown)}"
        )
    missing = sorted(set(selected_schema.get("required") or []) - set(arguments))
    if missing:
        raise V2ToolError(
            f"Missing required command arguments: {', '.join(missing)}"
        )
    _validate_schema_value("arguments", arguments, selected_schema)
    return (
        json.dumps(arguments, separators=(",", ":")),
        parameter_group or None,
        "mcp",
    )

async def create_task(
    context: MythicContext,
    capability_id: str,
    arguments: str | dict[str, Any],
    parameter_group: str = "",
    files: list[str] | None = None,
    token_id: int | None = None,
) -> ExecutionHandle:
    _require_operation(context)
    detail = await describe_capability(context, capability_id)
    if detail.kind != "callback_command" or not detail.executable:
        raise V2ToolError("capability_id is not an executable callback command")
    params, selected_group, tasking_location = _serialize_task_arguments(
        detail, arguments, parameter_group
    )
    callback_display_id = int(detail.metadata.get("callback_display_id") or 0)
    if not callback_display_id:
        raise V2ToolError("Callback display ID was not resolved")
    result = await _gql(
        context,
        """
        mutation V2CreateTask(
          $callback_id: Int!,
          $command: String!,
          $payload_type: String,
          $params: String!,
          $tasking_location: String!,
          $parameter_group_name: String,
          $files: [String],
          $token_id: Int
        ) {
          createTask(
            callback_id: $callback_id,
            command: $command,
            payload_type: $payload_type,
            params: $params,
            tasking_location: $tasking_location,
            parameter_group_name: $parameter_group_name,
            files: $files,
            token_id: $token_id
          ) {
            status
            error
            id
            display_id
          }
        }
        """,
        {
            "callback_id": callback_display_id,
            "command": detail.name,
            "payload_type": detail.metadata.get("source") or None,
            "params": params,
            "tasking_location": tasking_location,
            "parameter_group_name": selected_group,
            "files": files or None,
            "token_id": token_id,
        },
    )
    created = result.get("createTask") or {}
    if created.get("status") != "success" or not created.get("id"):
        raise V2ToolError("Mythic did not create the task")
    task_id = int(created["id"])
    return ExecutionHandle(
        handle=f"task:{task_id}",
        kind="task",
        status=created.get("status", "submitted"),
        id=task_id,
        display_id=created.get("display_id"),
        message="Task submitted; use mythic_observe for status and output.",
    )


def _validate_schema_value(
    name: str,
    value: Any,
    schema: dict[str, Any],
) -> None:
    """Validate the JSON Schema subset emitted by capability discovery."""
    expected = schema.get("type")
    valid = True
    if expected == "string":
        valid = isinstance(value, str)
    elif expected == "integer":
        valid = isinstance(value, int) and not isinstance(value, bool)
    elif expected == "number":
        valid = isinstance(value, (int, float)) and not isinstance(value, bool)
    elif expected == "boolean":
        valid = isinstance(value, bool)
    elif expected == "array":
        valid = isinstance(value, list)
    elif expected == "object":
        valid = isinstance(value, dict)
    if not valid:
        raise V2ToolError(f"{name} must be of type {expected}")

    choices = schema.get("enum") or []
    if choices and value not in choices:
        raise V2ToolError(f"{name} is not one of the allowed values")
    if isinstance(value, str):
        minimum = schema.get("minLength")
        maximum = schema.get("maxLength")
        if isinstance(minimum, int) and len(value) < minimum:
            raise V2ToolError(f"{name} is too short")
        if isinstance(maximum, int) and len(value) > maximum:
            raise V2ToolError(f"{name} is too long")
        pattern = schema.get("pattern")
        if pattern:
            try:
                if re.search(str(pattern), value) is None:
                    raise V2ToolError(f"{name} does not match the required format")
            except re.error as exc:
                raise V2ToolError(f"{name} has an invalid server-side pattern") from exc
    if isinstance(value, list):
        minimum_items = schema.get("minItems")
        if isinstance(minimum_items, int) and len(value) < minimum_items:
            raise V2ToolError(f"{name} does not contain enough items")
        item_schema = schema.get("items") or {}
        for index, item in enumerate(value):
            _validate_schema_value(f"{name}[{index}]", item, item_schema)
    if isinstance(value, dict):
        properties = schema.get("properties") or {}
        if schema.get("additionalProperties") is False:
            unknown = sorted(set(value) - set(properties))
            if unknown:
                raise V2ToolError(
                    f"Unknown {name} fields: {', '.join(unknown)}"
                )
        missing = sorted(set(schema.get("required") or []) - set(value))
        if missing:
            raise V2ToolError(
                f"Missing required {name} fields: {', '.join(missing)}"
            )
        for child_name, child_value in value.items():
            child_schema = properties.get(child_name)
            if child_schema:
                _validate_schema_value(
                    f"{name}.{child_name}", child_value, child_schema
                )


def _parse_c2_instance_id(instance_id: str) -> tuple[str, str]:
    parsed = urlparse(instance_id)
    parts = [
        unquote(parsed.netloc),
        *[unquote(part) for part in parsed.path.split("/") if part],
    ]
    if (
        parsed.scheme != "mythic"
        or len(parts) != 4
        or parts[0] != "c2-profile"
        or parts[2] != "instance"
        or not parts[1]
        or not parts[3]
    ):
        raise V2ToolError("instance_id is not a saved C2 instance identifier")
    return parts[1], parts[3]


def _validate_c2_cardinality(
    detail: CapabilityDescription,
    profile_names: list[str],
) -> None:
    if (
        len(profile_names) > 1
        and not detail.metadata.get("supports_multiple_c2_in_build", False)
    ):
        raise V2ToolError("This payload type supports only one C2 entry")
    if (
        len(profile_names) != len(set(profile_names))
        and not detail.metadata.get(
            "supports_multiple_c2_instances_in_build", False
        )
    ):
        raise V2ToolError(
            "This payload type supports only one instance of each C2 profile"
        )


def _validate_payload_arguments(
    detail: CapabilityDescription,
    arguments: dict[str, Any],
) -> None:
    schema = detail.input_schema
    properties = schema.get("properties") or {}
    unknown = sorted(set(arguments) - set(properties))
    if unknown and schema.get("additionalProperties") is False:
        raise V2ToolError(f"Unknown payload arguments: {', '.join(unknown)}")
    missing = sorted(set(schema.get("required") or []) - set(arguments))
    if missing:
        raise V2ToolError(
            f"Missing required payload arguments: {', '.join(missing)}"
        )

    filename = arguments.get("filename")
    if not isinstance(filename, str) or not filename.strip():
        raise V2ToolError("filename must be a non-empty string")
    selected_os = arguments.get("selected_os")
    supported_os = (properties.get("selected_os") or {}).get("enum") or []
    if not isinstance(selected_os, str) or (
        supported_os and selected_os not in supported_os
    ):
        raise V2ToolError("selected_os is not supported by this payload type")

    build_parameters = arguments.get("build_parameters")
    if not isinstance(build_parameters, dict):
        raise V2ToolError("build_parameters must be an object")
    build_schema = properties.get("build_parameters") or {}
    build_properties = build_schema.get("properties") or {}
    unknown_build = sorted(set(build_parameters) - set(build_properties))
    if unknown_build and build_schema.get("additionalProperties") is False:
        raise V2ToolError(
            f"Unknown build parameters: {', '.join(unknown_build)}"
        )
    missing_build = sorted(
        set(build_schema.get("required") or []) - set(build_parameters)
    )
    if missing_build:
        raise V2ToolError(
            f"Missing required build parameters: {', '.join(missing_build)}"
        )

    commands = arguments.get("commands", [])
    allowed_commands = (
        (properties.get("commands") or {}).get("items") or {}
    ).get("enum") or []
    if not isinstance(commands, list) or not all(
        isinstance(command, str) for command in commands
    ):
        raise V2ToolError("commands must be an array of strings")
    invalid_commands = sorted(set(commands) - set(allowed_commands))
    if invalid_commands:
        raise V2ToolError(
            f"Commands are not available for this payload type: "
            f"{', '.join(invalid_commands)}"
        )

    has_inline_profiles = "c2_profiles" in arguments
    has_saved_instances = "c2_instances" in arguments
    if has_inline_profiles == has_saved_instances:
        raise V2ToolError(
            "Provide exactly one of c2_profiles or c2_instances"
        )
    allowed_profiles = set(detail.metadata.get("compatible_c2_profiles") or [])
    if has_saved_instances:
        saved_instances = arguments.get("c2_instances")
        if not isinstance(saved_instances, list) or not saved_instances:
            raise V2ToolError("c2_instances must be a non-empty array")
        saved_profiles: list[str] = []
        for entry in saved_instances:
            if not isinstance(entry, dict) or set(entry) != {"instance_id"}:
                raise V2ToolError(
                    "Each c2_instances entry requires only instance_id"
                )
            instance_id = entry.get("instance_id")
            if not isinstance(instance_id, str):
                raise V2ToolError("instance_id must be a string")
            profile_name, _ = _parse_c2_instance_id(instance_id)
            if profile_name not in allowed_profiles:
                raise V2ToolError(
                    f"C2 profile '{profile_name}' is not compatible"
                )
            saved_profiles.append(profile_name)
        _validate_c2_cardinality(detail, saved_profiles)
        return

    c2_profiles = arguments.get("c2_profiles")
    profile_schemas = (
        (properties.get("c2_profiles") or {}).get("items") or {}
    ).get("oneOf") or []
    if not isinstance(c2_profiles, list):
        raise V2ToolError("c2_profiles must be an array")
    for entry in c2_profiles:
        if not isinstance(entry, dict):
            raise V2ToolError("Each c2_profiles entry must be an object")
        if set(entry) != {"c2_profile", "c2_profile_parameters"}:
            raise V2ToolError(
                "Each C2 entry requires only c2_profile and "
                "c2_profile_parameters"
            )
        if entry["c2_profile"] not in allowed_profiles:
            raise V2ToolError(
                f"C2 profile '{entry['c2_profile']}' is not compatible"
            )
        if not isinstance(entry["c2_profile_parameters"], dict):
            raise V2ToolError("c2_profile_parameters must be an object")
        matching_schemas = [
            profile_schema
            for profile_schema in profile_schemas
            if entry["c2_profile"]
            in (
                (
                    (profile_schema.get("properties") or {}).get("c2_profile")
                    or {}
                ).get("enum")
                or []
            )
        ]
        if not matching_schemas:
            continue
        c2_parameter_schema = (
            (matching_schemas[0].get("properties") or {}).get(
                "c2_profile_parameters"
            )
            or {}
        )
        parameter_values = entry["c2_profile_parameters"]
        parameter_properties = c2_parameter_schema.get("properties") or {}
        unknown_parameters = sorted(
            set(parameter_values) - set(parameter_properties)
        )
        if (
            unknown_parameters
            and c2_parameter_schema.get("additionalProperties") is False
        ):
            raise V2ToolError(
                f"Unknown parameters for C2 profile "
                f"'{entry['c2_profile']}': {', '.join(unknown_parameters)}"
            )
        missing_parameters = sorted(
            set(c2_parameter_schema.get("required") or [])
            - set(parameter_values)
        )
        if missing_parameters:
            raise V2ToolError(
                f"Missing required parameters for C2 profile "
                f"'{entry['c2_profile']}': {', '.join(missing_parameters)}"
            )
        for parameter_name, parameter_value in parameter_values.items():
            _validate_schema_value(
                f"c2_profile_parameters.{parameter_name}",
                parameter_value,
                parameter_properties[parameter_name],
            )
    _validate_c2_cardinality(
        detail, [entry["c2_profile"] for entry in c2_profiles]
    )

SAVED_C2_INSTANCE_QUERY = """
query ResolveSavedC2Instance(
  $operation_id: Int!,
  $profile_name: String!,
  $instance_name: String!
) {
  c2profileparametersinstance(
    where: {
      operation_id: {_eq: $operation_id},
      instance_name: {_eq: $instance_name},
      c2profile: {name: {_eq: $profile_name}, deleted: {_eq: false}},
      c2profileparameter: {deleted: {_eq: false}}
    },
    order_by: {c2_profile_parameters_id: asc}
  ) {
    value
    c2profileparameter { name parameter_type }
  }
}
"""


def _coerce_saved_c2_value(parameter_type: str, value: Any) -> Any:
    normalized = parameter_type.lower().replace("_", "").replace("-", "")
    if normalized in {
        "array",
        "choosemultiple",
        "typedarray",
        "filemultiple",
        "dictionary",
    }:
        if not isinstance(value, str):
            return value
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError) as exc:
            raise V2ToolError("Saved C2 instance contains an invalid value") from exc
        expected = dict if normalized == "dictionary" else list
        if not isinstance(parsed, expected):
            raise V2ToolError("Saved C2 instance contains an invalid value")
        return parsed
    if normalized in {"boolean", "bool"}:
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.lower() in {"true", "false"}:
            return value.lower() == "true"
        raise V2ToolError("Saved C2 instance contains an invalid Boolean")
    if normalized in {"number", "integer"}:
        try:
            return int(value)
        except (TypeError, ValueError) as exc:
            raise V2ToolError("Saved C2 instance contains an invalid Number") from exc
    return value


async def _resolve_saved_c2_instances(
    context: MythicContext,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    saved_instances = arguments.get("c2_instances")
    if saved_instances is None:
        return arguments
    operation_id = _require_operation(context)
    resolved_profiles: list[dict[str, Any]] = []
    for reference in saved_instances:
        profile_name, instance_name = _parse_c2_instance_id(
            reference["instance_id"]
        )
        result = await _gql(
            context,
            SAVED_C2_INSTANCE_QUERY,
            {
                "operation_id": operation_id,
                "profile_name": profile_name,
                "instance_name": instance_name,
            },
        )
        rows = result.get("c2profileparametersinstance", [])
        if not rows:
            raise V2ToolError(
                "Saved C2 instance was not found in the current operation"
            )
        parameters: dict[str, Any] = {}
        for row in rows:
            parameter = row.get("c2profileparameter") or {}
            parameter_name = parameter.get("name")
            if parameter_name:
                parameters[parameter_name] = _coerce_saved_c2_value(
                    str(parameter.get("parameter_type") or "String"),
                    row.get("value"),
                )
        resolved_profiles.append(
            {
                "c2_profile": profile_name,
                "c2_profile_parameters": parameters,
            }
        )
    resolved = dict(arguments)
    resolved.pop("c2_instances", None)
    resolved["c2_profiles"] = resolved_profiles
    return resolved


def _normalize_payload_definition(
    payload_type: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    definition = dict(arguments)
    definition["payload_type"] = payload_type
    build_parameters = definition.get("build_parameters", {})
    if isinstance(build_parameters, dict):
        definition["build_parameters"] = [
            {"name": name, "value": value}
            for name, value in build_parameters.items()
        ]
    definition.setdefault("commands", [])
    definition.setdefault("description", "")
    return definition


async def create_build(
    context: MythicContext,
    capability_id: str,
    arguments: dict[str, Any],
) -> ExecutionHandle:
    _require_operation(context)
    detail = await describe_capability(context, capability_id)
    if detail.kind != "payload_build" or not detail.executable:
        raise V2ToolError("capability_id is not an executable payload build")
    _validate_payload_arguments(detail, arguments)
    resolved_arguments = await _resolve_saved_c2_instances(context, arguments)
    definition = _normalize_payload_definition(detail.target_id, resolved_arguments)
    result = await _gql(
        context,
        """
        mutation V2CreatePayload($definition: String!) {
          createPayload(payloadDefinition: $definition) {
            status
            error
            uuid
          }
        }
        """,
        {"definition": json.dumps(definition, separators=(",", ":"))},
    )
    created = result.get("createPayload") or {}
    if created.get("status") != "success" or not created.get("uuid"):
        raise V2ToolError("Mythic did not create the payload build")
    payload_uuid = str(created["uuid"])
    return ExecutionHandle(
        handle=f"payload:{payload_uuid}",
        kind="payload",
        status=created.get("status", "submitted"),
        id=payload_uuid,
        message="Payload build submitted; use mythic_observe for build status.",
    )


async def _verify_payload_c2(
    context: MythicContext,
    payload_uuid: str,
    profile_name: str,
) -> None:
    operation_id = _require_operation(context)
    result = await _gql(
        context,
        """
        query V2VerifyPayloadC2(
          $uuid: String!,
          $operation_id: Int!
        ) {
          payload(
            where: {
              uuid: {_eq: $uuid},
              operation_id: {_eq: $operation_id},
              deleted: {_eq: false}
            }
          ) {
            payloadc2profiles { c2profile { name } }
          }
        }
        """,
        {"uuid": payload_uuid, "operation_id": operation_id},
    )
    rows = result.get("payload", [])
    if not rows:
        raise V2ToolError("Payload was not found in the current operation")
    profiles = {
        (entry.get("c2profile") or {}).get("name")
        for entry in rows[0].get("payloadc2profiles") or []
    }
    if profile_name not in profiles:
        raise V2ToolError(
            f"Payload does not use C2 profile '{profile_name}'"
        )


async def _verify_file_scope(
    context: MythicContext,
    file_uuid: str,
) -> None:
    operation_id = _require_operation(context)
    if not file_uuid:
        raise V2ToolError("file_uuid is required")
    result = await _gql(
        context,
        """
        query V2VerifyFile($file_uuid: String!, $operation_id: Int!) {
          filemeta(
            where: {
              agent_file_id: {_eq: $file_uuid},
              operation_id: {_eq: $operation_id}
            },
            limit: 1
          ) { id }
        }
        """,
        {"file_uuid": file_uuid, "operation_id": operation_id},
    )
    if not result.get("filemeta"):
        raise V2ToolError("File was not found in the current operation")


C2_DOCUMENTS = {
    "create_c2_instance": """
      mutation V2SaveC2Instance(
        $instance_name: String!,
        $c2_instance: String!,
        $c2profile_id: Int!
      ) {
        create_c2_instance(
          instance_name: $instance_name,
          c2_instance: $c2_instance,
          c2profile_id: $c2profile_id
        ) { status error }
      }
    """,
    "startStopProfile": """
      mutation V2StartStop($id: Int!, $action: String) {
        startStopProfile(id: $id, action: $action) {
          status error output version
        }
      }
    """,
    "c2HostFile": """
      mutation V2HostFile(
        $c2_id: Int!,
        $file_uuid: String!,
        $host_url: String!,
        $remove: Boolean,
        $alert_on_download: Boolean
      ) {
        c2HostFile(
          c2_id: $c2_id,
          file_uuid: $file_uuid,
          host_url: $host_url,
          remove: $remove,
          alert_on_download: $alert_on_download
        ) { status error }
      }
    """,
    "config_check": """
      query V2ConfigCheck($uuid: String!) {
        config_check(uuid: $uuid) { status error output }
      }
    """,
    "redirect_rules": """
      query V2RedirectRules($uuid: String!) {
        redirect_rules(uuid: $uuid) { status error output }
      }
    """,
    "c2GetIOC": """
      query V2GetIOC($uuid: String!) {
        c2GetIOC(uuid: $uuid) { status error output }
      }
    """,
    "c2SampleMessage": """
      query V2SampleMessage($uuid: String!) {
        c2SampleMessage(uuid: $uuid) { status error output }
      }
    """,
}


async def run_c2_action(
    context: MythicContext,
    capability_id: str,
    arguments: dict[str, Any],
) -> ImmediateResult:
    detail = await describe_capability(context, capability_id)
    if detail.kind != "c2_action" or not detail.executable or not detail.graphql:
        raise V2ToolError("capability_id is not an executable C2 action")
    field = detail.graphql.field
    document = C2_DOCUMENTS.get(field)
    if not document:
        raise V2ToolError("Unsupported C2 action")

    variables = dict(arguments)
    if field == "startStopProfile":
        variables["id"] = int(detail.metadata["c2_profile_id"])
    elif field == "create_c2_instance":
        _require_operation(context)
        _validate_schema_value("arguments", arguments, detail.input_schema)
        instance_name = str(arguments["instance_name"]).strip()
        if not instance_name:
            raise V2ToolError("instance_name must not be blank")
        parameters = arguments["c2_profile_parameters"]
        variables = {
            "instance_name": instance_name,
            "c2_instance": json.dumps(parameters, separators=(",", ":")),
            "c2profile_id": int(detail.metadata["c2_profile_id"]),
        }
    elif field == "c2HostFile":
        await _verify_file_scope(
            context, str(arguments.get("file_uuid") or "")
        )
        variables["c2_id"] = int(detail.metadata["c2_profile_id"])
        variables.setdefault("remove", False)
        variables.setdefault("alert_on_download", False)
    else:
        payload_uuid = str(arguments.get("payload_uuid") or "")
        if not payload_uuid:
            raise V2ToolError("payload_uuid is required")
        await _verify_payload_c2(context, payload_uuid, detail.target_id)
        variables = {"uuid": payload_uuid}

    result = await _gql(context, document, variables)
    action_result = result.get(field) or {}
    status = action_result.get("status", "")
    error = (
        "" if status == "success" else "Mythic C2 action failed"
    )
    output = action_result.get("output")
    if field == "create_c2_instance" and status == "success":
        output = {
            "instance_id": make_capability_id(
                "c2-profile", detail.target_id, "instance", instance_name
            ),
            "instance_name": instance_name,
            "c2_profile": detail.target_id,
        }

    return ImmediateResult(
        success=status == "success",
        capability_id=capability_id,
        status=status,
        error=error,
        output=output,
    )


async def run_service_action(
    context: MythicContext,
    capability_id: str,
    arguments: dict[str, Any],
) -> ImmediateResult:
    del arguments
    detail = await describe_capability(context, capability_id)
    if (
        detail.kind != "service_test"
        or not detail.executable
        or not detail.graphql
        or detail.graphql.field != "consumingServicesTestWebhook"
    ):
        raise V2ToolError(
            "This service capability has no authenticated GraphQL action"
        )
    result = await _gql(
        context,
        """
        mutation V2TestService($service_type: String!) {
          consumingServicesTestWebhook(service_type: $service_type) {
            status
            error
          }
        }
        """,
        {"service_type": detail.metadata.get("service_type", "")},
    )
    tested = result.get("consumingServicesTestWebhook") or {}
    return ImmediateResult(
        success=tested.get("status") == "success",
        capability_id=capability_id,
        status=tested.get("status", ""),
        error=(
            ""
            if tested.get("status") == "success"
            else "Mythic service action failed"
        ),
    )


async def run_file_action(
    context: MythicContext,
    action: str,
    filename: str = "",
    content: str = "",
    file_path: str = "",
    file_uuid: str = "",
) -> FileResult:
    _require_operation(context)
    from mythicmcp.tools.files import (
        _decode_base64_content,
        _read_local_file,
        download_file,
        list_downloaded_files,
        list_uploaded_files,
        upload_file,
    )

    try:
        if action == "upload":
            if bool(content.strip()) == bool(file_path.strip()):
                raise V2ToolError(
                    "Specify exactly one of content or file_path for upload"
                )
            if file_path:
                path = Path(file_path)
                if path.stat().st_size > MAX_FILE_BYTES:
                    raise V2ToolError("File exceeds the 25 MiB MCP upload limit")
                raw = _read_local_file(file_path)
                filename = filename.strip() or path.name
            else:
                raw = _decode_base64_content(content)
                if len(raw) > MAX_FILE_BYTES:
                    raise V2ToolError("File exceeds the 25 MiB MCP upload limit")
            response = await upload_file(context.mythic, filename, raw)
        elif action == "download":
            response = await download_file(context.mythic, file_uuid)
            if response.size_bytes > MAX_FILE_BYTES:
                return FileResult(
                    success=False,
                    action=action,
                    error="File exceeds the 25 MiB MCP download limit",
                    data={
                        "file_uuid": file_uuid,
                        "filename": response.filename,
                        "size_bytes": response.size_bytes,
                    },
                )
        elif action == "list_uploaded":
            response = await list_uploaded_files(context.mythic)
        elif action == "list_downloaded":
            response = await list_downloaded_files(context.mythic)
        else:
            raise V2ToolError(
                "action must be upload, download, list_uploaded, or list_downloaded"
            )
        data = response.model_dump(mode="json")
        return FileResult(success=bool(data.get("success", True)), action=action, data=data)
    except V2ToolError:
        raise
    except Exception as exc:
        raise V2ToolError(f"File action failed: {type(exc).__name__}") from exc


TASK_OBSERVE_QUERY = """
query V2ObserveTask(
  $id: Int!,
  $operation_id: Int!,
  $after: Int!,
  $limit: Int!
) {
  task(
    where: {
      id: {_eq: $id},
      callback: {operation_id: {_eq: $operation_id}}
    },
    limit: 1
  ) {
    id display_id command_name status completed response_count
    callback { id display_id }
  }
  response(
    where: {task_id: {_eq: $id}, id: {_gt: $after}},
    order_by: {id: asc},
    limit: $limit
  ) {
    id sequence_number response_text is_error timestamp
  }
  custombrowser(
    where: {deleted: {_eq: false}},
    order_by: {name: asc}
  ) {
    name separator columns default_visible_columns
  }
}
"""


PAYLOAD_OBSERVE_QUERY = """
query V2ObservePayload($uuid: String!, $operation_id: Int!) {
  payload(
    where: {uuid: {_eq: $uuid}, operation_id: {_eq: $operation_id}},
    limit: 1
  ) {
    uuid build_phase
    filemetum { agent_file_id filename_utf8 complete }
  }
}
"""


EVENT_OBSERVE_QUERY = """
query V2ObserveEvent($id: Int!, $operation_id: Int!) {
  eventgroupinstance(
    where: {id: {_eq: $id}, operation_id: {_eq: $operation_id}},
    limit: 1
  ) {
    id operation_id status trigger created_at updated_at end_timestamp
    current_order_step total_order_steps
    eventstepinstances(order_by: {order: asc}) {
      id status order stdout stderr
    }
  }
}
"""


CALLBACK_OBSERVE_QUERY = """
query V2ObserveCallback($id: Int!, $operation_id: Int!) {
  callback(
    where: {id: {_eq: $id}, operation_id: {_eq: $operation_id}},
    limit: 1
  ) {
    id display_id active dead host user os architecture
    last_checkin current_time sleep_info
    payload { payloadtype { name } }
  }
}
"""


_FAILED_TASK_STATUSES = {
    "canceled",
    "cancelled",
    "cleared",
    "error",
    "failed",
    "opsec post blocked",
    "opsec pre blocked",
    "timed out",
    "timeout",
}


def _task_status_failed(status: Any) -> bool:
    normalized = str(status or "").strip().casefold()
    return normalized in _FAILED_TASK_STATUSES or normalized.startswith("error:")


def _structured_outcome_signal(
    normalized: dict[str, Any],
) -> OutcomeSignal | None:
    summary = normalized.get("summary") or {}
    success = summary.get("success")
    response_ids = [
        int(response_id)
        for response_id in normalized.get("source_response_ids") or []
    ]
    kind = str(normalized.get("kind") or "structured")
    if success is False:
        return OutcomeSignal(
            source="structured_output",
            state="failed",
            response_ids=response_ids,
            detail=f"{kind} explicitly reported success=false",
        )
    error = summary.get("error")
    if error not in (None, "", False, [], {}):
        return OutcomeSignal(
            source="structured_output",
            state="failed",
            response_ids=response_ids,
            detail=f"{kind} explicitly reported an error",
        )
    if success is True:
        return OutcomeSignal(
            source="structured_output",
            state="succeeded",
            response_ids=response_ids,
            detail=f"{kind} explicitly reported success=true",
        )
    return None


def _compact_outcome_signals(
    signals: list[OutcomeSignal],
) -> list[OutcomeSignal]:
    compacted: dict[tuple[str, str, str], OutcomeSignal] = {}
    for signal in signals:
        key = (signal.source, signal.state, signal.detail)
        if key not in compacted:
            compacted[key] = signal.model_copy(deep=True)
            continue
        known_ids = set(compacted[key].response_ids)
        compacted[key].response_ids.extend(
            response_id
            for response_id in signal.response_ids
            if response_id not in known_ids
        )
        known_ids.update(signal.response_ids)
    return list(compacted.values())


def _task_outcome(
    task: dict[str, Any],
    rows: list[dict[str, Any]],
    normalized_results: list[dict[str, Any]],
    *,
    after: int,
    next_cursor: int | None,
) -> ObservationOutcome:
    signals: list[OutcomeSignal] = []
    if _task_status_failed(task.get("status")):
        signals.append(
            OutcomeSignal(
                source="task_status",
                state="failed",
                detail="Mythic task lifecycle reported failure",
            )
        )

    response_error_ids = [
        int(row.get("id") or 0)
        for row in rows
        if bool(row.get("is_error"))
    ]
    if response_error_ids:
        signals.append(
            OutcomeSignal(
                source="response_error",
                state="failed",
                response_ids=response_error_ids,
                detail="One or more Mythic responses set is_error=true",
            )
        )

    signals.extend(
        signal
        for result in normalized_results
        if (signal := _structured_outcome_signal(result)) is not None
    )
    signals = _compact_outcome_signals(signals)

    total_response_count = int(task.get("response_count") or 0)
    task_scope = (
        after == 0
        and next_cursor is None
        and len(rows) >= total_response_count
    )
    has_task_failure = any(
        signal.source == "task_status" and signal.state == "failed"
        for signal in signals
    )
    has_failure = any(signal.state == "failed" for signal in signals)
    has_success = any(signal.state == "succeeded" for signal in signals)
    if has_task_failure:
        state = "failed"
    elif has_failure and has_success:
        state = "partial"
    elif has_failure:
        state = "failed"
    elif not bool(task.get("completed")):
        state = "pending"
    elif has_success:
        state = "succeeded"
    else:
        # Mythic's terminal "success" means the task lifecycle completed; it
        # does not prove that an arbitrary command achieved its requested goal.
        state = "completed"

    return ObservationOutcome(
        state=state,
        scope="task" if task_scope else "page",
        assessment_after=after,
        assessment_next_cursor=next_cursor,
        assessed_response_count=len(rows),
        total_response_count=total_response_count,
        signals=signals,
    )


def _lifecycle_outcome(status: Any, terminal: bool) -> ObservationOutcome:
    normalized = str(status or "").strip().casefold()
    if (
        normalized in {"error", "failed", "canceled", "cancelled"}
        or normalized.startswith("error:")
    ):
        state = "failed"
    elif normalized in {"success", "succeeded", "complete", "completed"}:
        state = "succeeded"
    elif terminal:
        state = "completed"
    else:
        state = "pending"
    return ObservationOutcome(state=state)


async def _observe_once(
    context: MythicContext,
    handle: str,
    after: int,
    limit: int,
    structured_offset: int,
    structured_limit: int,
    text_cursor: str,
    text_limit: int,
) -> Observation:
    from mythicmcp.tools.tasks import _decode_response_text

    if ":" not in handle:
        raise V2ToolError(
            "handle must be task:<id>, payload:<uuid>, event:<id>, "
            "or callback:<id>"
        )
    kind, raw_id = handle.split(":", 1)
    operation_id = _require_operation(context)
    if kind == "task":
        try:
            task_id = int(raw_id)
        except ValueError as exc:
            raise V2ToolError("Invalid task handle") from exc

        text_continuation = None
        if text_cursor:
            try:
                text_continuation = decode_text_cursor(text_cursor)
            except TextCursorError as exc:
                raise V2ToolError(str(exc)) from exc
            if text_continuation.task_id != task_id:
                raise V2ToolError(
                    "Text cursor does not belong to the requested task"
                )

        result = await _gql(
            context,
            TASK_OBSERVE_QUERY,
            {
                "id": task_id,
                "operation_id": operation_id,
                "after": after,
                "limit": limit + 1,
            },
        )
        tasks = result.get("task", [])
        task = tasks[0] if tasks else None
        if not task:
            raise V2ToolError("Task was not found")
        rows = result.get("response", [])
        outer_visible = rows[:limit]
        visible = outer_visible
        if text_continuation is not None:
            visible = [
                row
                for row in outer_visible
                if int(row.get("id") or 0) == text_continuation.response_id
            ]
            if not visible:
                raise V2ToolError(
                    "Text cursor response is not in the requested outer page; "
                    "repeat the same after and limit values"
                )

        items: list[dict[str, Any]] = []
        normalized_results: list[dict[str, Any]] = []
        browser_definitions = result.get("custombrowser", [])
        prepared_rows: list[
            tuple[dict[str, Any], str, dict[str, Any] | None]
        ] = []
        for row in outer_visible:
            response_id = int(row.get("id") or 0)
            decoded_text = _decode_response_text(row.get("response_text", ""))
            normalized = normalize_structured_output(
                decoded_text,
                response_id,
                str(task.get("command_name") or ""),
                browser_definitions,
            )
            prepared_rows.append((row, decoded_text, normalized))

        visible_response_ids = {
            int(row.get("id") or 0)
            for row in visible
        }
        all_normalized_results = [
            normalized
            for _, _, normalized in prepared_rows
            if normalized is not None
        ]
        for row, decoded_text, normalized in prepared_rows:
            response_id = int(row.get("id") or 0)
            if response_id not in visible_response_ids:
                continue
            item = {
                "id": row.get("id"),
                "cursor": row.get("id"),
                "sequence_number": row.get("sequence_number"),
                "response": decoded_text,
                "is_error": bool(row.get("is_error")),
                "timestamp": row.get("timestamp"),
            }
            if normalized is not None:
                if text_continuation is not None:
                    raise V2ToolError(
                        "Text cursor does not reference plain-text output"
                    )
                item["response"] = (
                    f"[structured {normalized['kind']} output normalized; "
                    f"{normalized['raw_size_bytes']} raw bytes omitted]"
                )
                item["structured_kind"] = normalized["kind"]
                item["raw_response_omitted"] = True
                normalized_results.append(normalized)
            elif (
                text_continuation is not None
                or len(decoded_text) > TEXT_PAGING_THRESHOLD_CHARS
            ):
                text_offset = (
                    text_continuation.offset
                    if text_continuation is not None
                    else 0
                )
                try:
                    text_content, text_page = page_text(
                        decoded_text,
                        task_id=task_id,
                        response_id=response_id,
                        offset=text_offset,
                        limit=text_limit,
                    )
                except TextCursorError as exc:
                    raise V2ToolError(str(exc)) from exc
                item["response"] = text_content
                item["text_paged"] = True
                item["text_page"] = text_page
            items.append(item)

        merged_results = merge_structured_results(normalized_results)
        paged_results = paginate_structured_results(
            merged_results,
            structured_offset,
            structured_limit,
        )
        structured_results = [
            StructuredResult.model_validate(item)
            for item in paged_results
        ]
        next_cursor = (
            int(outer_visible[-1].get("id") or after)
            if len(rows) > limit and outer_visible
            else None
        )
        outcome = _task_outcome(
            task,
            outer_visible,
            all_normalized_results,
            after=after,
            next_cursor=next_cursor,
        )
        return Observation(
            handle=handle,
            kind="task",
            status=task.get("status", ""),
            terminal=bool(task.get("completed")),
            data=task,
            items=items,
            structured_results=structured_results,
            outcome=outcome,
            next_cursor=next_cursor,
        )
    if kind == "payload":
        result = await _gql(
            context,
            PAYLOAD_OBSERVE_QUERY,
            {"uuid": raw_id, "operation_id": operation_id},
        )
        rows = result.get("payload", [])
        if not rows:
            raise V2ToolError("Payload was not found in the current operation")
        payload = rows[0]
        phase = payload.get("build_phase", "")
        terminal = phase not in {"", "building"}
        payload["build_diagnostics_omitted"] = True
        payload["build_diagnostics_omitted_reason"] = (
            "Mythic build logs can contain generated credentials and resolved "
            "C2 configuration"
        )
        return Observation(
            handle=handle,
            kind="payload",
            status=phase,
            terminal=terminal,
            data=payload,
            outcome=_lifecycle_outcome(phase, terminal),
        )
    if kind in {"event", "eventgroupinstance"}:
        try:
            event_id = int(raw_id)
        except ValueError as exc:
            raise V2ToolError("Invalid event handle") from exc
        result = await _gql(
            context,
            EVENT_OBSERVE_QUERY,
            {"id": event_id, "operation_id": operation_id},
        )
        events = result.get("eventgroupinstance", [])
        event = events[0] if events else None
        if not event:
            raise V2ToolError("Event instance was not found in the current operation")
        status = str(event.get("status") or "")
        terminal = status.lower() in {
            "completed",
            "complete",
            "error",
            "failed",
            "cancelled",
            "canceled",
        }
        steps = event.pop("eventstepinstances", []) or []
        return Observation(
            handle=handle,
            kind="event",
            status=status,
            terminal=terminal,
            data=event,
            items=steps[:limit],
            outcome=_lifecycle_outcome(status, terminal),
        )
    if kind == "callback":
        try:
            callback_id = int(raw_id)
        except ValueError as exc:
            raise V2ToolError("Invalid callback handle") from exc
        result = await _gql(
            context,
            CALLBACK_OBSERVE_QUERY,
            {"id": callback_id, "operation_id": operation_id},
        )
        callbacks = result.get("callback", [])
        callback = callbacks[0] if callbacks else None
        if not callback:
            raise V2ToolError(
                "Callback was not found in the current operation"
            )
        agent_type = (
            ((callback.get("payload") or {}).get("payloadtype") or {}).get(
                "name", ""
            )
        )
        data = {
            "id": callback.get("id"),
            "display_id": callback.get("display_id"),
            "host": callback.get("host", ""),
            "user": callback.get("user", ""),
            "os": callback.get("os", ""),
            "architecture": callback.get("architecture", ""),
            "agent_type": agent_type,
            **callback_liveness_data(callback),
        }
        return Observation(
            handle=handle,
            kind="callback",
            status=callback_liveness_status(callback),
            terminal=False,
            data=data,
        )
    raise V2ToolError("Unsupported handle type")


async def observe(
    context: MythicContext,
    handle: str,
    after: int = 0,
    limit: int = 100,
    wait_seconds: int = 0,
    structured_offset: int = 0,
    structured_limit: int = DEFAULT_STRUCTURED_PAGE_SIZE,
    text_cursor: str = "",
    text_limit: int = DEFAULT_TEXT_PAGE_CHARS,
) -> Observation:
    if after < 0:
        raise V2ToolError("after cannot be negative")
    if limit < 1 or limit > 500:
        raise V2ToolError("limit must be between 1 and 500")
    if wait_seconds < 0 or wait_seconds > 30:
        raise V2ToolError("wait_seconds must be between 0 and 30")
    if structured_offset < 0:
        raise V2ToolError("structured_offset cannot be negative")
    if structured_limit < 1 or structured_limit > MAX_STRUCTURED_PAGE_SIZE:
        raise V2ToolError(
            f"structured_limit must be between 1 and {MAX_STRUCTURED_PAGE_SIZE}"
        )
    if text_limit < 1 or text_limit > MAX_TEXT_PAGE_CHARS:
        raise V2ToolError(
            f"text_limit must be between 1 and {MAX_TEXT_PAGE_CHARS}"
        )
    if text_cursor and not handle.startswith("task:"):
        raise V2ToolError("text_cursor is only valid for task handles")
    deadline = time.monotonic() + wait_seconds
    while True:
        result = await _observe_once(
            context,
            handle,
            after,
            limit,
            structured_offset,
            structured_limit,
            text_cursor,
            text_limit,
        )
        if (
            result.kind == "callback"
            or result.terminal
            or result.items
            or result.structured_results
            or time.monotonic() >= deadline
        ):
            return result
        await asyncio.sleep(1)
