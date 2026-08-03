"""Progressive, GraphQL-backed Mythic capability discovery.

Capabilities are returned as data and routed through the static v0.2 tool surface.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import quote, unquote, urlparse

from pydantic import BaseModel, Field

from mythicmcp.callback_liveness import (
    callback_liveness_data,
    callback_liveness_status,
)

if TYPE_CHECKING:
    from mythic import mythic_classes


TargetType = Literal["callback", "payload_type", "c2_profile", "service"]
DiscoveryScope = Literal["target_types", "targets", "capabilities"]


class DiscoveryItem(BaseModel):
    """Small target or capability record returned during browsing."""

    id: str
    item_type: str
    name: str
    description: str = ""
    target_type: str = ""
    target_id: str = ""
    available: bool = True
    executable: bool = False
    executor: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class DiscoveryResponse(BaseModel):
    """One page of progressive discovery results."""

    scope: DiscoveryScope
    target_type: str = ""
    target_id: str = ""
    items: list[DiscoveryItem]
    count: int
    next_offset: int | None = None
    retrieved_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )


class GraphQLBinding(BaseModel):
    """Verified GraphQL action mapping for a capability."""

    operation_type: Literal["query", "mutation", "subscription"]
    field: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    dynamic_resolvers: list[str] = Field(default_factory=list)
    observe_with: list[str] = Field(default_factory=list)


class CapabilityDescription(BaseModel):
    """Normalized capability schema and its GraphQL binding."""

    id: str
    kind: str
    name: str
    description: str = ""
    target_type: str
    target_id: str
    executable: bool
    executor: str | None = None
    input_schema: dict[str, Any] = Field(default_factory=dict)
    graphql: GraphQLBinding | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    retrieved_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )


TARGET_TYPES: dict[str, tuple[str, str]] = {
    "callback": ("Callbacks", "Active callbacks in the current operation"),
    "payload_type": ("Payload types", "Installed agent and wrapper payload types"),
    "c2_profile": ("C2 profiles", "Installed command-and-control profiles"),
    "service": (
        "Consuming services",
        "Registered eventing, logging, webhook, and scripting services",
    ),
}


CALLBACK_TARGETS_QUERY = """
query DiscoverCallbacks($operation_id: Int!, $search: String!, $limit: Int!, $offset: Int!) {
  callback(
    where: {
      operation_id: {_eq: $operation_id},
      active: {_eq: true},
      _or: [
        {host: {_ilike: $search}},
        {user: {_ilike: $search}},
        {domain: {_ilike: $search}},
        {description: {_ilike: $search}}
      ]
    },
    order_by: {id: asc},
    limit: $limit,
    offset: $offset
  ) {
    id display_id active dead host user domain os architecture
    last_checkin current_time sleep_info
    payload { payloadtype { name } }
  }
}
"""


PAYLOAD_TYPE_TARGETS_QUERY = """
query DiscoverPayloadTypes($search: String!, $limit: Int!, $offset: Int!) {
  payloadtype(
    where: {deleted: {_eq: false}, name: {_ilike: $search}},
    order_by: {name: asc},
    limit: $limit,
    offset: $offset
  ) {
    id name note agent_type container_running supported_os wrapper
    supports_dynamic_loading
  }
}
"""


C2_PROFILE_TARGETS_QUERY = """
query DiscoverC2Profiles($search: String!, $limit: Int!, $offset: Int!) {
  c2profile(
    where: {deleted: {_eq: false}, name: {_ilike: $search}},
    order_by: {name: asc},
    limit: $limit,
    offset: $offset
  ) {
    id name description container_running running is_p2p is_server_routed semver
  }
}
"""


SERVICE_TARGETS_QUERY = """
query DiscoverServices($search: String!, $limit: Int!, $offset: Int!) {
  consuming_container(
    where: {deleted: {_eq: false}, name: {_ilike: $search}},
    order_by: {name: asc},
    limit: $limit,
    offset: $offset
  ) {
    id name description type container_running subscriptions semver
  }
}
"""


CALLBACK_CAPABILITIES_QUERY = """
query DiscoverCallbackCapabilities($callback_id: Int!, $operation_id: Int!) {
  callback(where: {id: {_eq: $callback_id}, operation_id: {_eq: $operation_id}}) {
    id display_id active host
    payload { payloadtype { name } }
    loadedcommands(order_by: {command: {cmd: asc}}) {
      command {
        cmd help_cmd description needs_admin script_only version attributes
        payloadtype { name }
      }
    }
  }
}
"""


PAYLOAD_TYPE_CAPABILITIES_QUERY = """
query DiscoverPayloadTypeCapabilities($name: String!) {
  payloadtype(where: {name: {_eq: $name}, deleted: {_eq: false}}) {
    id name note container_running supported_os wrapper supports_dynamic_loading
    commands(where: {deleted: {_eq: false}}) { cmd }
    payloadtypec2profiles {
      c2profile { name container_running running }
    }
  }
}
"""


C2_PROFILE_QUERY = """
query ReadC2Profile($name: String!) {
  c2profile(where: {name: {_eq: $name}, deleted: {_eq: false}}) {
    id name description container_running running is_p2p
    c2profileparameters(
      where: {deleted: {_eq: false}},
      order_by: {ui_position: asc}
    ) {
      name description parameter_type default_value required randomize choices
      verifier_regex ui_position
    }
  }
}
"""

C2_INSTANCE_DISCOVERY_QUERY = """
query DiscoverSavedC2Instances($name: String!, $operation_id: Int!) {
  c2profile(where: {name: {_eq: $name}, deleted: {_eq: false}}) {
    id
    c2profileparametersinstances(
      where: {
        operation_id: {_eq: $operation_id},
        instance_name: {_is_null: false}
      },
      distinct_on: instance_name,
      order_by: {instance_name: asc}
    ) {
      instance_name
    }
  }
}
"""

C2_INSTANCE_DESCRIPTION_QUERY = """
query DescribeSavedC2Instance(
  $name: String!,
  $instance_name: String!,
  $operation_id: Int!
) {
  c2profileparametersinstance(
    where: {
      operation_id: {_eq: $operation_id},
      instance_name: {_eq: $instance_name},
      c2profile: {name: {_eq: $name}, deleted: {_eq: false}},
      c2profileparameter: {deleted: {_eq: false}}
    },
    order_by: {c2_profile_parameters_id: asc}
  ) {
    c2profileparameter { name parameter_type }
  }
}
"""



SERVICE_QUERY = """
query ReadService($name: String!) {
  consuming_container(where: {name: {_eq: $name}, deleted: {_eq: false}}) {
    id name description type container_running subscriptions semver
  }
}
"""


PAYLOAD_BUILD_DESCRIPTION_QUERY = """
query DescribePayloadBuild($name: String!) {
  payloadtype(where: {name: {_eq: $name}, deleted: {_eq: false}}) {
    id name note container_running supported_os wrapper
    supports_multiple_c2_in_build supports_multiple_c2_instances_in_build
    buildparameters(
      where: {deleted: {_eq: false}},
      order_by: [{group_name: asc}, {ui_position: asc}]
    ) {
      name description parameter_type default_value required choices
      dynamic_query_function verifier_regex supported_os group_name ui_position
    }
    commands(where: {deleted: {_eq: false}}) {
      cmd
    }
    payloadtypec2profiles {
      c2profile {
        name description container_running running
        c2profileparameters(
          where: {deleted: {_eq: false}},
          order_by: {ui_position: asc}
        ) {
          name description parameter_type default_value required randomize choices
          verifier_regex ui_position
        }
      }
    }
  }
}
"""


C2_ACTIONS: dict[str, dict[str, Any]] = {
    "save-instance": {
        "name": "Save reusable profile instance",
        "description": (
            "Create or update an operation-scoped reusable parameter instance "
            "for the selected C2 profile"
        ),
        "operation_type": "mutation",
        "field": "create_c2_instance",
        "schema": {},
        "arguments": {
            "instance_name": "$input.instance_name",
            "c2_instance": "$json_encoded_input.c2_profile_parameters",
            "c2profile_id": "$target.c2_profile_id",
        },
    },
    "start-stop": {
        "name": "Start or stop profile",
        "description": "Start or stop the selected C2 profile container",
        "operation_type": "mutation",
        "field": "startStopProfile",
        "schema": {
            "type": "object",
            "properties": {"action": {"type": "string", "enum": ["start", "stop"]}},
            "required": ["action"],
            "additionalProperties": False,
        },
        "arguments": {"id": "$target.c2_profile_id", "action": "$input.action"},
    },
    "host-file": {
        "name": "Manage hosted file",
        "description": "Host or remove a file through the selected C2 profile",
        "operation_type": "mutation",
        "field": "c2HostFile",
        "schema": {
            "type": "object",
            "properties": {
                "file_uuid": {"type": "string"},
                "host_url": {"type": "string"},
                "remove": {"type": "boolean", "default": False},
                "alert_on_download": {"type": "boolean", "default": False},
            },
            "required": ["file_uuid", "host_url"],
            "additionalProperties": False,
        },
        "arguments": {
            "c2_id": "$target.c2_profile_id",
            "file_uuid": "$input.file_uuid",
            "host_url": "$input.host_url",
            "remove": "$input.remove",
            "alert_on_download": "$input.alert_on_download",
        },
    },
    "config-check": {
        "name": "Check payload C2 configuration",
        "description": "Validate the C2 configuration on a payload",
        "operation_type": "query",
        "field": "config_check",
        "schema": {
            "type": "object",
            "properties": {"payload_uuid": {"type": "string"}},
            "required": ["payload_uuid"],
            "additionalProperties": False,
        },
        "arguments": {"uuid": "$input.payload_uuid"},
    },
    "redirect-rules": {
        "name": "Generate redirect rules",
        "description": "Generate redirect rules for a payload's C2 configuration",
        "operation_type": "query",
        "field": "redirect_rules",
        "schema": {
            "type": "object",
            "properties": {"payload_uuid": {"type": "string"}},
            "required": ["payload_uuid"],
            "additionalProperties": False,
        },
        "arguments": {"uuid": "$input.payload_uuid"},
    },
    "get-ioc": {
        "name": "Get C2 indicators",
        "description": "Get C2 indicators for a payload",
        "operation_type": "query",
        "field": "c2GetIOC",
        "schema": {
            "type": "object",
            "properties": {"payload_uuid": {"type": "string"}},
            "required": ["payload_uuid"],
            "additionalProperties": False,
        },
        "arguments": {"uuid": "$input.payload_uuid"},
    },
    "sample-message": {
        "name": "Generate sample C2 message",
        "description": "Generate a sample message for a payload's C2 configuration",
        "operation_type": "query",
        "field": "c2SampleMessage",
        "schema": {
            "type": "object",
            "properties": {"payload_uuid": {"type": "string"}},
            "required": ["payload_uuid"],
            "additionalProperties": False,
        },
        "arguments": {"uuid": "$input.payload_uuid"},
    },
}


class DiscoveryError(Exception):
    """Raised for invalid or unresolved discovery requests."""


def capability_id(*parts: Any) -> str:
    """Build an opaque, URL-safe capability identifier."""
    return "mythic://" + "/".join(quote(str(part), safe="") for part in parts)


def _parse_json(value: Any, fallback: Any) -> Any:
    if value in (None, ""):
        return fallback
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return value


def _subscriptions(value: Any) -> list[dict[str, Any]]:
    parsed = _parse_json(value, [])
    if isinstance(parsed, dict):
        parsed = [parsed]
    if not isinstance(parsed, list):
        return []
    return [
        entry if isinstance(entry, dict) else {"name": str(entry)}
        for entry in parsed
    ]


def parameter_default(value: Any, schema: dict[str, Any]) -> Any:
    """Normalize a Mythic default without violating its JSON Schema type."""
    if schema.get("type") == "string":
        return value if isinstance(value, str) else str(value)
    if value == "" and schema.get("type") == "object":
        return {}
    if value == "" and schema.get("type") == "array":
        return []
    return _parse_json(value, value)


def resolver_descriptor(
    kind: Literal["dynamic_choices", "typed_array"],
    parameter_name: str,
    parameter_group: str = "",
    required_context: list[str] | None = None,
) -> dict[str, Any]:
    """Describe an invocable resolver without exposing its GraphQL document."""
    request: dict[str, Any] = {
        "kind": kind,
        "parameter_name": parameter_name,
    }
    if parameter_group:
        request["parameter_group"] = parameter_group
    descriptor: dict[str, Any] = {"kind": kind, "request": request}
    if required_context:
        descriptor["required_context"] = required_context
    return descriptor


def parameter_schema(parameter_type: str, choices: Any = None) -> dict[str, Any]:
    """Normalize a Mythic parameter type into a JSON Schema fragment."""
    normalized = parameter_type.lower().replace("_", "").replace("-", "")
    values = _parse_json(choices, [])
    if normalized in {"number", "integer"}:
        return {"type": "integer"}
    if normalized in {"boolean", "bool"}:
        return {"type": "boolean"}
    if normalized in {"choosemultiple", "array", "typedarray", "filemultiple"}:
        items: dict[str, Any] = {"type": "string"}
        if isinstance(values, list) and values:
            items["enum"] = values
        return {"type": "array", "items": items}
    if normalized in {"dictionary", "credentialjson", "agentconnect", "linkinfo"}:
        return {"type": "object"}
    schema: dict[str, Any] = {"type": "string"}
    if normalized in {"chooseone", "choosetwo"} and isinstance(values, list) and values:
        schema["enum"] = values
    return schema



def c2_parameter_object_schema(
    parameters: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build a reusable object schema from live C2 parameter definitions."""
    properties: dict[str, Any] = {}
    required: list[str] = []
    for parameter in parameters:
        schema = parameter_schema(
            parameter.get("parameter_type", ""),
            parameter.get("choices"),
        )
        normalized = (
            str(parameter.get("parameter_type") or "")
            .lower()
            .replace("_", "")
            .replace("-", "")
        )
        if normalized == "typedarray":
            schema = {
                "type": "array",
                "items": {
                    "type": "array",
                    "items": {"type": "string"},
                },
            }
        schema["description"] = parameter.get("description") or ""
        if parameter.get("default_value") is not None:
            schema["default"] = parameter_default(
                parameter.get("default_value"), schema
            )
        if parameter.get("randomize"):
            schema["x-mythic-randomize"] = True
        if parameter.get("verifier_regex"):
            schema["pattern"] = parameter["verifier_regex"]
        name = parameter.get("name")
        if not name:
            continue
        properties[name] = schema
        if parameter.get("required"):
            required.append(name)
    result: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        result["required"] = required
    return result

async def _query(
    mythic_instance: mythic_classes.Mythic,
    document: str,
    variables: dict[str, Any],
) -> dict[str, Any]:
    from mythic import mythic

    return await mythic.execute_custom_query(
        mythic=mythic_instance,
        query=document,
        variables=variables,
    )


def _paged(
    scope: DiscoveryScope,
    items: list[DiscoveryItem],
    limit: int,
    offset: int,
    target_type: str = "",
    query_offset_applied: bool = False,
) -> DiscoveryResponse:
    if query_offset_applied:
        visible = items[:limit]
        has_more = len(items) > limit
    else:
        visible = items[offset : offset + limit]
        has_more = len(items) > offset + limit
    return DiscoveryResponse(
        scope=scope,
        target_type=target_type,
        items=visible,
        count=len(visible),
        next_offset=offset + limit if has_more else None,
    )


async def discover(
    mythic_instance: mythic_classes.Mythic,
    scope: DiscoveryScope = "target_types",
    target_type: TargetType | str = "",
    target_id: str = "",
    search: str = "",
    limit: int = 50,
    offset: int = 0,
) -> DiscoveryResponse:
    """Browse Mythic target types, concrete targets, then capabilities."""
    if limit < 1 or limit > 100:
        raise DiscoveryError("limit must be between 1 and 100")
    if offset < 0:
        raise DiscoveryError("offset cannot be negative")
    if scope == "target_types":
        items = [
            DiscoveryItem(
                id=capability_id("target-type", key),
                item_type="target_type",
                name=value[0],
                description=value[1],
                target_type=key,
            )
            for key, value in TARGET_TYPES.items()
        ]
        return _paged("target_types", items, limit, offset)
    if target_type not in TARGET_TYPES:
        raise DiscoveryError(
            f"target_type must be one of: {', '.join(TARGET_TYPES)}"
        )
    if scope == "capabilities":
        if not target_id:
            raise DiscoveryError("target_id is required for capability discovery")
        items = await _discover_capabilities(
            mythic_instance, target_type, target_id, search
        )
        response = _paged("capabilities", items, limit, offset, target_type)
        response.target_id = target_id
        return response
    if scope != "targets":
        raise DiscoveryError("scope must be target_types, targets, or capabilities")

    variables = {
        "search": f"%{search.strip()}%",
        "limit": limit + 1,
        "offset": offset,
    }
    operation_id = getattr(mythic_instance, "current_operation_id", 0)
    if target_type == "callback":
        if not operation_id:
            raise DiscoveryError("Set a current operation before browsing callbacks")
        variables["operation_id"] = operation_id
        result = await _query(mythic_instance, CALLBACK_TARGETS_QUERY, variables)
        items = [_callback_target(row) for row in result.get("callback", [])]
    elif target_type == "payload_type":
        result = await _query(
            mythic_instance, PAYLOAD_TYPE_TARGETS_QUERY, variables
        )
        items = [_payload_type_target(row) for row in result.get("payloadtype", [])]
    elif target_type == "c2_profile":
        result = await _query(
            mythic_instance, C2_PROFILE_TARGETS_QUERY, variables
        )
        items = [_c2_target(row) for row in result.get("c2profile", [])]
    else:
        result = await _query(mythic_instance, SERVICE_TARGETS_QUERY, variables)
        items = [_service_target(row) for row in result.get("consuming_container", [])]
    return _paged(
        "targets",
        items,
        limit,
        offset,
        target_type,
        query_offset_applied=True,
    )


def _callback_target(row: dict[str, Any]) -> DiscoveryItem:
    agent = ((row.get("payload") or {}).get("payloadtype") or {}).get("name", "")
    liveness = callback_liveness_data(row)
    return DiscoveryItem(
        id=capability_id("callback", row["id"]),
        item_type="callback",
        name=f"{row.get('host') or 'unknown'} ({row.get('user') or 'unknown'})",
        description=f"Active {agent} callback",
        target_type="callback",
        target_id=str(row["id"]),
        available=bool(row.get("active")),
        metadata={
            "callback_id": row["id"],
            "display_id": row.get("display_id"),
            "agent_type": agent,
            "os": row.get("os", ""),
            "architecture": row.get("architecture", ""),
            "domain": row.get("domain", ""),
            "observation_handle": f"callback:{row['id']}",
            "liveness_status": callback_liveness_status(row),
            **liveness,
        },
    )


def _payload_type_target(row: dict[str, Any]) -> DiscoveryItem:
    return DiscoveryItem(
        id=capability_id("payload-type", row["name"]),
        item_type="payload_type",
        name=row["name"],
        description=row.get("note") or row.get("agent_type") or "",
        target_type="payload_type",
        target_id=row["name"],
        available=bool(row.get("container_running")),
        metadata={
            "payload_type_id": row["id"],
            "supported_os": row.get("supported_os") or [],
            "wrapper": bool(row.get("wrapper")),
            "supports_dynamic_loading": bool(row.get("supports_dynamic_loading")),
        },
    )


def _c2_target(row: dict[str, Any]) -> DiscoveryItem:
    return DiscoveryItem(
        id=capability_id("c2-profile", row["name"]),
        item_type="c2_profile",
        name=row["name"],
        description=row.get("description") or "",
        target_type="c2_profile",
        target_id=row["name"],
        available=bool(row.get("container_running")),
        metadata={
            "c2_profile_id": row["id"],
            "running": bool(row.get("running")),
            "is_p2p": bool(row.get("is_p2p")),
            "is_server_routed": bool(row.get("is_server_routed")),
            "semver": row.get("semver", ""),
        },
    )


def _service_target(row: dict[str, Any]) -> DiscoveryItem:
    return DiscoveryItem(
        id=capability_id("service", row["name"]),
        item_type="service",
        name=row["name"],
        description=row.get("description") or "",
        target_type="service",
        target_id=row["name"],
        available=bool(row.get("container_running")),
        metadata={
            "service_id": row["id"],
            "service_type": row.get("type", ""),
            "subscription_count": len(_subscriptions(row.get("subscriptions"))),
            "semver": row.get("semver", ""),
        },
    )


async def _discover_capabilities(
    mythic_instance: mythic_classes.Mythic,
    target_type: str,
    target_id: str,
    search: str,
) -> list[DiscoveryItem]:
    needle = search.lower().strip()
    if target_type == "callback":
        try:
            callback_id = int(target_id)
        except ValueError as exc:
            raise DiscoveryError("callback target_id must be an integer") from exc
        operation_id = getattr(mythic_instance, "current_operation_id", 0)
        if not operation_id:
            raise DiscoveryError("Set a current operation before browsing callbacks")
        result = await _query(
            mythic_instance,
            CALLBACK_CAPABILITIES_QUERY,
            {"callback_id": callback_id, "operation_id": operation_id},
        )
        rows = result.get("callback", [])
        if not rows:
            raise DiscoveryError(f"Callback {callback_id} was not found")
        callback = rows[0]
        native = ((callback.get("payload") or {}).get("payloadtype") or {}).get(
            "name", ""
        )
        items = []
        for entry in callback.get("loadedcommands") or []:
            command = entry.get("command") or {}
            name = command.get("cmd", "")
            source = (command.get("payloadtype") or {}).get("name", "")
            haystack = f"{name} {source} {command.get('description', '')}".lower()
            if needle and needle not in haystack:
                continue
            items.append(
                DiscoveryItem(
                    id=capability_id(
                        "callback", callback_id, "command", source, name
                    ),
                    item_type="callback_command",
                    name=name,
                    description=command.get("description")
                    or command.get("help_cmd")
                    or "",
                    target_type="callback",
                    target_id=str(callback_id),
                    available=bool(callback.get("active")),
                    executable=True,
                    executor="mythic_task",
                    metadata={
                        "source": source,
                        "native": source == native,
                        "needs_admin": bool(command.get("needs_admin")),
                        "script_only": bool(command.get("script_only")),
                        "version": command.get("version", 0),
                        "usage": command.get("help_cmd", ""),
                    },
                )
            )
        return items
    if target_type == "payload_type":
        result = await _query(
            mythic_instance, PAYLOAD_TYPE_CAPABILITIES_QUERY, {"name": target_id}
        )
        rows = result.get("payloadtype", [])
        if not rows:
            raise DiscoveryError(f"Payload type '{target_id}' was not found")
        row = rows[0]
        return [
            DiscoveryItem(
                id=capability_id("payload-type", target_id, "build"),
                item_type="payload_build",
                name=f"Build {target_id} payload",
                description=row.get("note") or "Create and build a payload",
                target_type="payload_type",
                target_id=target_id,
                available=bool(row.get("container_running")),
                executable=True,
                executor="mythic_build",
                metadata={
                    "wrapper": bool(row.get("wrapper")),
                    "supported_os": row.get("supported_os") or [],
                    "compatible_c2_profiles": [
                        (entry.get("c2profile") or {}).get("name")
                        for entry in row.get("payloadtypec2profiles") or []
                        if (entry.get("c2profile") or {}).get("name")
                    ],
                    "command_count": len(row.get("commands") or []),
                },
            )
        ]
    if target_type == "c2_profile":
        result = await _query(mythic_instance, C2_PROFILE_QUERY, {"name": target_id})
        rows = result.get("c2profile", [])
        if not rows:
            raise DiscoveryError(f"C2 profile '{target_id}' was not found")
        row = rows[0]
        items = [
            DiscoveryItem(
                id=capability_id(
                    "c2-profile", target_id, "action", action_name
                ),
                item_type="c2_action",
                name=action["name"],
                description=action["description"],
                target_type="c2_profile",
                target_id=target_id,
                available=bool(row.get("container_running")),
                executable=True,
                executor="mythic_c2",
                metadata={
                    "c2_profile_id": row["id"],
                    "graphql_field": action["field"],
                },
            )
            for action_name, action in C2_ACTIONS.items()
            if not needle
            or needle
            in f"{action_name} {action['name']} {action['description']}".lower()
        ]
        operation_id = getattr(mythic_instance, "current_operation_id", 0)
        if operation_id:
            instance_result = await _query(
                mythic_instance,
                C2_INSTANCE_DISCOVERY_QUERY,
                {"name": target_id, "operation_id": operation_id},
            )
            instance_profiles = instance_result.get("c2profile", [])
            if instance_profiles:
                for instance in (
                    instance_profiles[0].get("c2profileparametersinstances")
                    or []
                ):
                    instance_name = instance.get("instance_name")
                    if not instance_name:
                        continue
                    if needle and needle not in (
                        f"{instance_name} {target_id} saved reusable instance"
                    ).lower():
                        continue
                    items.append(
                        DiscoveryItem(
                            id=capability_id(
                                "c2-profile",
                                target_id,
                                "instance",
                                instance_name,
                            ),
                            item_type="c2_instance",
                            name=instance_name,
                            description=(
                                f"Saved {target_id} parameter instance in the "
                                "current operation"
                            ),
                            target_type="c2_profile",
                            target_id=target_id,
                            available=True,
                            executable=False,
                            metadata={
                                "c2_profile": target_id,
                                "instance_name": instance_name,
                            },
                        )
                    )
        return items

    result = await _query(mythic_instance, SERVICE_QUERY, {"name": target_id})
    rows = result.get("consuming_container", [])
    if not rows:
        raise DiscoveryError(f"Service '{target_id}' was not found")
    row = rows[0]
    items = [
        DiscoveryItem(
            id=capability_id("service", target_id, "test"),
            item_type="service_test",
            name=f"Test {row.get('type', 'service')} integration",
            description="Send Mythic's standard test message to this service category",
            target_type="service",
            target_id=target_id,
            available=bool(row.get("container_running")),
            executable=True,
            executor="mythic_service",
            metadata={
                "service_type": row.get("type", ""),
                "graphql_field": "consumingServicesTestWebhook",
            },
        )
    ]
    for subscription in _subscriptions(row.get("subscriptions")):
        name = str(
            subscription.get("name")
            or subscription.get("function_name")
            or "subscription"
        )
        description = str(subscription.get("description") or "")
        if needle and needle not in f"{name} {description}".lower():
            continue
        items.append(
            DiscoveryItem(
                id=capability_id(
                    "service", target_id, "subscription", name
                ),
                item_type="service_subscription",
                name=name,
                description=description,
                target_type="service",
                target_id=target_id,
                available=bool(row.get("container_running")),
                executable=False,
                metadata={
                    "reason": (
                        "Mythic advertises this subscription but exposes no "
                        "generic invocation action"
                    )
                },
            )
        )
    return items


async def describe(
    mythic_instance: mythic_classes.Mythic,
    capability: str,
) -> CapabilityDescription:
    """Describe an executable capability using live GraphQL metadata."""
    parsed = urlparse(capability)
    if parsed.scheme != "mythic":
        raise DiscoveryError("capability must start with mythic://")
    parts = [
        unquote(parsed.netloc),
        *[unquote(part) for part in parsed.path.split("/") if part],
    ]
    if len(parts) == 5 and parts[0] == "callback" and parts[2] == "command":
        return await _describe_callback_command(
            mythic_instance, capability, parts
        )
    if len(parts) == 3 and parts[0] == "payload-type" and parts[2] == "build":
        return await _describe_payload_build(
            mythic_instance, capability, parts[1]
        )
    if len(parts) == 4 and parts[0] == "c2-profile" and parts[2] == "action":
        return await _describe_c2_action(
            mythic_instance, capability, parts[1], parts[3]
        )
    if len(parts) == 4 and parts[0] == "c2-profile" and parts[2] == "instance":
        return await _describe_c2_instance(
            mythic_instance, capability, parts[1], parts[3]
        )
    if len(parts) == 3 and parts[0] == "service" and parts[2] == "test":
        return await _describe_service_test(
            mythic_instance, capability, parts[1]
        )
    if len(parts) == 4 and parts[0] == "service" and parts[2] == "subscription":
        return await _describe_subscription(
            mythic_instance, capability, parts[1], parts[3]
        )
    raise DiscoveryError("Unsupported or malformed capability identifier")


async def _describe_callback_command(
    mythic_instance: mythic_classes.Mythic,
    capability: str,
    parts: list[str],
) -> CapabilityDescription:
    from mythicmcp.tools.commands import get_callback_command

    try:
        callback_id = int(parts[1])
    except ValueError as exc:
        raise DiscoveryError("Invalid callback capability identifier") from exc
    source, command_name = parts[3], parts[4]
    response = await get_callback_command(
        mythic_instance, callback_id, command_name, source
    )
    command = response.command
    if command.argument_mode == "cli":
        schema = {"type": "string", "description": command.execution_notes}
        input_mode = "raw_cli"
        parser_mode = "string"
        example_input: str | dict[str, Any] = command.example_arguments
    else:
        schema = command_parameter_groups_schema(command.parameters)
        input_mode = "structured_object"
        parser_mode = "dictionary"
        parsed_example = _parse_json(command.example_arguments, {})
        example_input = parsed_example if isinstance(parsed_example, dict) else {}
    dynamic = []
    if any(parameter.dynamic_query_function for parameter in command.parameters):
        dynamic.append("dynamic_query_function")
    if any(parameter.type.lower() == "typedarray" for parameter in command.parameters):
        dynamic.append("typedarray_parse_function")
    return CapabilityDescription(
        id=capability,
        kind="callback_command",
        name=command.command_name,
        description=command.description,
        target_type="callback",
        target_id=str(callback_id),
        executable=True,
        executor="mythic_task",
        input_schema=schema,
        graphql=GraphQLBinding(
            operation_type="mutation",
            field="createTask",
            arguments={
                "callback_id": "$target.callback_display_id",
                "command": command.command_name,
                "payload_type": source,
                "params": "$serialized_input",
                "tasking_location": "$derived_tasking_location",
                "parameter_group_name": "$selected_parameter_group",
            },
            dynamic_resolvers=dynamic,
            observe_with=["task_by_pk", "response"],
        ),
        metadata={
            "source": source,
            "callback_display_id": response.display_id,
            "argument_mode": command.argument_mode,
            "usage": command.usage,
            "execution_usage": command.execution_usage,
            "input_mode": input_mode,
            "parser_mode": parser_mode,
            "example_arguments": command.example_arguments,
            "example_input": example_input,
            "attributes": command.attributes,
        },
    )


def command_parameter_groups_schema(parameters: list[Any]) -> dict[str, Any]:
    """Preserve Mythic parameter groups as JSON Schema alternatives."""
    groups: dict[str, list[Any]] = {}
    for parameter in parameters:
        groups.setdefault(parameter.parameter_group_name or "Default", []).append(
            parameter
        )
    group_schemas = []
    for group_name, members in groups.items():
        properties: dict[str, Any] = {}
        required = []
        for parameter in members:
            schema = parameter_schema(parameter.type, parameter.choices)
            resolvers = []
            if parameter.type.lower() == "typedarray":
                schema["x-mythic-resolver"] = "typedarray_parse_function"
                resolvers.append(
                    resolver_descriptor(
                        "typed_array",
                        parameter.name,
                        group_name,
                        ["input_array"],
                    )
                )
            schema["description"] = parameter.description
            schema["x-mythic-name"] = parameter.name
            schema["x-mythic-cli-name"] = parameter.cli_name
            schema["x-mythic-display-name"] = parameter.display_name
            schema["x-mythic-ui-position"] = parameter.ui_position
            if parameter.default_value not in ("", None):
                schema["default"] = _parse_json(
                    parameter.default_value, parameter.default_value
                )
            if parameter.dynamic_query_function:
                schema["x-mythic-dynamic-query"] = (
                    parameter.dynamic_query_function
                )
                resolvers.append(
                    resolver_descriptor(
                        "dynamic_choices",
                        parameter.name,
                        group_name,
                    )
                )
            if resolvers:
                schema["x-mythic-resolvers"] = resolvers
            if parameter.choices_are_all_commands:
                schema["x-mythic-choices"] = "all_commands"
            elif parameter.choices_are_loaded_commands:
                schema["x-mythic-choices"] = "loaded_commands"
            properties[parameter.name] = schema
            if parameter.required:
                required.append(parameter.name)
        group_schema: dict[str, Any] = {
            "type": "object",
            "title": group_name,
            "properties": properties,
            "additionalProperties": False,
            "x-mythic-parameter-group": group_name,
        }
        if required:
            group_schema["required"] = required
        group_schemas.append(group_schema)
    if not group_schemas:
        return {"type": "object", "properties": {}, "additionalProperties": False}
    if len(group_schemas) == 1:
        return group_schemas[0]
    return {"oneOf": group_schemas}


async def _describe_payload_build(
    mythic_instance: mythic_classes.Mythic,
    capability: str,
    payload_type_name: str,
) -> CapabilityDescription:
    result = await _query(
        mythic_instance,
        PAYLOAD_BUILD_DESCRIPTION_QUERY,
        {"name": payload_type_name},
    )
    rows = result.get("payloadtype", [])
    if not rows:
        raise DiscoveryError(f"Payload type '{payload_type_name}' was not found")
    row = rows[0]
    compatible_c2_profiles = [
        (entry.get("c2profile") or {}).get("name")
        for entry in row.get("payloadtypec2profiles") or []
        if (entry.get("c2profile") or {}).get("name")
    ]
    c2_profile_schemas = []
    for entry in row.get("payloadtypec2profiles") or []:
        profile = entry.get("c2profile") or {}
        profile_name = profile.get("name")
        if not profile_name:
            continue
        c2_properties: dict[str, Any] = {}
        c2_required = []
        for parameter in profile.get("c2profileparameters") or []:
            schema = parameter_schema(
                parameter.get("parameter_type", ""), parameter.get("choices")
            )
            schema["description"] = parameter.get("description") or ""
            if parameter.get("default_value") is not None:
                schema["default"] = parameter_default(
                    parameter.get("default_value"), schema
                )
            if parameter.get("randomize"):
                schema["x-mythic-randomize"] = True
            if parameter.get("verifier_regex"):
                schema["pattern"] = parameter["verifier_regex"]
            c2_properties[parameter["name"]] = schema
            if parameter.get("required"):
                c2_required.append(parameter["name"])
        c2_parameter_schema: dict[str, Any] = {
            "type": "object",
            "properties": c2_properties,
            "additionalProperties": False,
        }
        if c2_required:
            c2_parameter_schema["required"] = c2_required
        c2_profile_schemas.append(
            {
                "type": "object",
                "properties": {
                    "c2_profile": {
                        "type": "string",
                        "enum": [profile_name],
                    },
                    "c2_profile_parameters": c2_parameter_schema,
                },
                "required": ["c2_profile", "c2_profile_parameters"],
                "additionalProperties": False,
            }
        )
    command_names = [
        command.get("cmd")
        for command in row.get("commands") or []
        if command.get("cmd")
    ]
    properties: dict[str, Any] = {}
    required = []
    dynamic = []
    for parameter in row.get("buildparameters") or []:
        schema = parameter_schema(
            parameter.get("parameter_type", ""), parameter.get("choices")
        )
        schema["description"] = parameter.get("description") or ""
        if parameter.get("default_value") is not None:
            schema["default"] = parameter_default(
                parameter.get("default_value"), schema
            )
        if parameter.get("dynamic_query_function"):
            schema["x-mythic-dynamic-query"] = parameter["dynamic_query_function"]
            schema["x-mythic-resolvers"] = [
                resolver_descriptor(
                    "dynamic_choices",
                    parameter["name"],
                    required_context=["selected_os"],
                )
            ]
            dynamic.append("dynamicQueryBuildParameterFunction")
        if parameter.get("verifier_regex"):
            schema["pattern"] = parameter["verifier_regex"]
        properties[parameter["name"]] = schema
        if parameter.get("required"):
            required.append(parameter["name"])
    build_schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        build_schema["required"] = required
    input_schema = {
        "type": "object",
        "properties": {
            "selected_os": {
                "type": "string",
                "enum": row.get("supported_os") or [],
            },
            "filename": {"type": "string"},
            "description": {"type": "string", "default": ""},
            "commands": {
                "type": "array",
                "items": {"type": "string", "enum": command_names},
            },
            "c2_profiles": {
                "type": "array",
                "items": {"oneOf": c2_profile_schemas},
            },
            "c2_instances": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "properties": {
                        "instance_id": {
                            "type": "string",
                            "description": (
                                "Opaque ID discovered beneath a compatible C2 profile"
                            ),
                        }
                    },
                    "required": ["instance_id"],
                    "additionalProperties": False,
                },
            },
            "build_parameters": build_schema,
        },
        "required": [
            "selected_os",
            "filename",
            "build_parameters",
        ],
        "oneOf": [
            {
                "required": ["c2_profiles"],
                "not": {"required": ["c2_instances"]},
            },
            {
                "required": ["c2_instances"],
                "not": {"required": ["c2_profiles"]},
            },
        ],
        "additionalProperties": False,
    }
    return CapabilityDescription(
        id=capability,
        kind="payload_build",
        name=f"Build {payload_type_name} payload",
        description=row.get("note") or "",
        target_type="payload_type",
        target_id=payload_type_name,
        executable=True,
        executor="mythic_build",
        input_schema=input_schema,
        graphql=GraphQLBinding(
            operation_type="mutation",
            field="createPayload",
            arguments={"payloadDefinition": "$json_encoded_input"},
            dynamic_resolvers=sorted(set(dynamic)),
            observe_with=["payload"],
        ),
        metadata={
            "payload_type_id": row["id"],
            "wrapper": bool(row.get("wrapper")),
            "compatible_c2_profiles": compatible_c2_profiles,
            "supports_multiple_c2_in_build": bool(
                row.get("supports_multiple_c2_in_build")
            ),
            "supports_multiple_c2_instances_in_build": bool(
                row.get("supports_multiple_c2_instances_in_build")
            ),
        },
    )


async def _describe_c2_action(
    mythic_instance: mythic_classes.Mythic,
    capability: str,
    profile_name: str,
    action_name: str,
) -> CapabilityDescription:
    action = C2_ACTIONS.get(action_name)
    if action is None:
        raise DiscoveryError(f"Unknown C2 action '{action_name}'")
    result = await _query(mythic_instance, C2_PROFILE_QUERY, {"name": profile_name})
    rows = result.get("c2profile", [])
    if not rows:
        raise DiscoveryError(f"C2 profile '{profile_name}' was not found")
    row = rows[0]
    input_schema = action["schema"]
    if action_name == "save-instance":
        input_schema = {
            "type": "object",
            "properties": {
                "instance_name": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128,
                },
                "c2_profile_parameters": c2_parameter_object_schema(
                    row.get("c2profileparameters") or []
                ),
            },
            "required": ["instance_name", "c2_profile_parameters"],
            "additionalProperties": False,
        }
    return CapabilityDescription(
        id=capability,
        kind="c2_action",
        name=action["name"],
        description=action["description"],
        target_type="c2_profile",
        target_id=profile_name,
        executable=True,
        executor="mythic_c2",
        input_schema=input_schema,
        graphql=GraphQLBinding(
            operation_type=action["operation_type"],
            field=action["field"],
            arguments=action["arguments"],
        ),
        metadata={
            "c2_profile_id": row["id"],
            "profile_running": bool(row.get("running")),
            "container_running": bool(row.get("container_running")),
        },
    )


async def _describe_c2_instance(
    mythic_instance: mythic_classes.Mythic,
    capability: str,
    profile_name: str,
    instance_name: str,
) -> CapabilityDescription:
    operation_id = getattr(mythic_instance, "current_operation_id", 0)
    if not operation_id:
        raise DiscoveryError(
            "Set a current operation before describing saved C2 instances"
        )
    result = await _query(
        mythic_instance,
        C2_INSTANCE_DESCRIPTION_QUERY,
        {
            "name": profile_name,
            "instance_name": instance_name,
            "operation_id": operation_id,
        },
    )
    rows = result.get("c2profileparametersinstance", [])
    if not rows:
        raise DiscoveryError(
            "Saved C2 instance was not found in the current operation"
        )
    parameter_names = sorted(
        {
            (row.get("c2profileparameter") or {}).get("name")
            for row in rows
            if (row.get("c2profileparameter") or {}).get("name")
        }
    )
    return CapabilityDescription(
        id=capability,
        kind="c2_instance",
        name=instance_name,
        description=(
            f"Operation-scoped reusable parameter instance for {profile_name}"
        ),
        target_type="c2_profile",
        target_id=profile_name,
        executable=False,
        metadata={
            "c2_profile": profile_name,
            "instance_name": instance_name,
            "parameter_names": parameter_names,
            "parameter_count": len(parameter_names),
        },
    )


async def _describe_service_test(
    mythic_instance: mythic_classes.Mythic,
    capability: str,
    service_name: str,
) -> CapabilityDescription:
    result = await _query(mythic_instance, SERVICE_QUERY, {"name": service_name})
    rows = result.get("consuming_container", [])
    if not rows:
        raise DiscoveryError(f"Service '{service_name}' was not found")
    row = rows[0]
    return CapabilityDescription(
        id=capability,
        kind="service_test",
        name=f"Test {row.get('type', 'service')} integration",
        description="Send Mythic's standard test message to this service category",
        target_type="service",
        target_id=service_name,
        executable=True,
        executor="mythic_service",
        input_schema={
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        graphql=GraphQLBinding(
            operation_type="mutation",
            field="consumingServicesTestWebhook",
            arguments={"service_type": row.get("type", "")},
        ),
        metadata={
            "service_id": row["id"],
            "service_type": row.get("type", ""),
            "container_running": bool(row.get("container_running")),
        },
    )


async def _describe_subscription(
    mythic_instance: mythic_classes.Mythic,
    capability: str,
    service_name: str,
    subscription_name: str,
) -> CapabilityDescription:
    result = await _query(mythic_instance, SERVICE_QUERY, {"name": service_name})
    rows = result.get("consuming_container", [])
    if not rows:
        raise DiscoveryError(f"Service '{service_name}' was not found")
    subscription = next(
        (
            entry
            for entry in _subscriptions(rows[0].get("subscriptions"))
            if str(entry.get("name") or entry.get("function_name"))
            == subscription_name
        ),
        None,
    )
    if subscription is None:
        raise DiscoveryError(
            f"Subscription '{subscription_name}' was not found on '{service_name}'"
        )
    return CapabilityDescription(
        id=capability,
        kind="service_subscription",
        name=subscription_name,
        description=str(subscription.get("description") or ""),
        target_type="service",
        target_id=service_name,
        executable=False,
        metadata={
            "reason": (
                "No generic GraphQL invocation action is exposed for service "
                "subscriptions"
            ),
            "subscription": subscription,
        },
    )
