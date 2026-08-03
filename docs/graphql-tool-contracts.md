# MCP-to-GraphQL Contracts

These contracts were verified against the development Mythic schema on 2026-07-28. MythicMCP uses fixed GraphQL documents; deployment-specific values come from discovery responses.

## Context

```python
mythic_status() -> StatusResponse
mythic_select_operation(operation_id: int) -> OperationSelectionResponse
```

Startup validates `MYTHIC_API_TOKEN` through Mythic's `me_webhook`. Operation selection calls `updateCurrentOperation` with the authenticated user's server-returned user ID.

## Discovery

```python
mythic_discover(
    scope: Literal["target_types", "targets", "capabilities"],
    target_type: Literal["callback", "payload_type", "c2_profile", "service"] = "",
    target_id: str = "",
    search: str = "",
    limit: int = 50,
    offset: int = 0,
) -> DiscoveryResponse
```

Live queries use:

- `callback` and `callback.loadedcommands.command`
- `payloadtype`, `buildparameters`, and `payloadtypec2profiles`
- `c2profile`, `c2profileparameters`, and current-operation `c2profileparametersinstance` rows
- `consuming_container` and subscriptions

```python
mythic_describe(
    capability_id: str,
    resolve: DynamicChoiceResolution | TypedArrayResolution | None = None,
) -> CapabilityDescription
```

`resolve` supports one live parameter resolution at a time:

| Capability | Required resolution fields | GraphQL action |
|---|---|---|
| Callback dynamic choice | `kind="dynamic_choices"`, `parameter_name`; optional `arguments`, `parameter_group` | `dynamic_query_function` |
| Callback typed array | `kind="typed_array"`, `parameter_name`, `input_array`; optional `parameter_group` | `typedarray_parse_function` |
| Payload build choice | `kind="dynamic_choices"`, `parameter_name`, `selected_os` | `dynamicQueryBuildParameterFunction` |

`kind` is a discriminator and both variants reject unrelated fields. Dynamic choices are inserted into the resolved parameter schema as `enum` or `oneOf` and are also recorded in `metadata.resolution`.

## Task

```python
mythic_task(
    capability_id: str,
    arguments: str | dict,
    parameter_group: str = "",
    files: list[str] | None = None,
    token_id: int | None = None,
) -> ExecutionHandle
```

The callback and loaded command are revalidated in the current operation, then tasking calls `createTask`. Raw string arguments use `tasking_location="command_line"` so Mythic invokes the command's string parser. Structured objects are JSON-encoded once and use `tasking_location="mcp"` so Mythic invokes the command's dictionary parser. The parser location is derived internally and is not caller-controlled. The tool returns `task:<internal-id>` without waiting.

## Build

```python
mythic_build(
    capability_id: str,
    arguments: dict,
) -> ExecutionHandle
```

The payload type is re-described. A dictionary-form `build_parameters` value is normalized to Mythic's name/value list. The complete payload definition is serialized once and passed to `createPayload(payloadDefinition: String!)`.

Arguments provide exactly one C2 mode: inline `c2_profiles`, or `c2_instances` containing opaque IDs returned by C2-profile capability discovery. Saved-instance IDs are decoded and revalidated against the selected operation and payload compatibility immediately before submission. Mythic stores instances as parameter rows, so the server converts their saved values back to the live parameter types and expands them into the inline `c2_profiles` representation required by `createPayload`.

Payload-type flags restricting multiple profiles or multiple instances of the same profile are enforced for both modes.

The tool returns `payload:<uuid>` without waiting.

## C2

```python
mythic_c2(
    capability_id: str,
    arguments: dict,
) -> ImmediateResult
```

Allowlisted fields:

| Action | GraphQL field |
|---|---|
| Save reusable instance | `create_c2_instance` |
| Start/stop | `startStopProfile` |
| Host/remove file | `c2HostFile` |
| Configuration check | `config_check` |
| Redirect rules | `redirect_rules` |
| Indicators | `c2GetIOC` |
| Sample message | `c2SampleMessage` |

`save-instance` derives its schema from live C2 parameters and calls Mythic's synchronous upsert action. Discovery and descriptions return names and parameter metadata but never saved values. List, description, resolution, and any future deletion query must include the selected `operation_id` explicitly.

UUID-based payload actions verify operation ownership and C2-profile association. Hosted-file actions verify operation ownership before mutation.

## File

```python
mythic_file(
    action: Literal["upload", "download", "list_uploaded", "list_downloaded"],
    filename: str = "",
    content: str = "",
    file_path: str = "",
    file_uuid: str = "",
) -> FileResult
```

Upload accepts exactly one of base64 `content` or local `file_path`. Download metadata is filtered by file UUID and current operation before REST retrieval. MCP transfers are capped at 25 MiB.

## Service

```python
mythic_service(
    capability_id: str,
    arguments: dict | None = None,
) -> ImmediateResult
```

Only a described executable service-test capability can call `consumingServicesTestWebhook`. Subscription metadata is never converted into caller-authored GraphQL.

## Observe

```python
mythic_observe(
    handle: str,
    after: int = 0,
    limit: int = 100,
    wait_seconds: int = 0,
    structured_offset: int = 0,
    structured_limit: int = 25,
    text_cursor: str = "",
    text_limit: int = 8192,
) -> Observation
```

Handle routing:

- `task:<id>` queries a task through its callback's current-operation relationship and pages responses by stable response ID.
- `payload:<uuid>` filters payloads by UUID and current operation.
- `event:<id>` filters event group instances by ID and current operation.
- `callback:<id>` filters a callback by ID and current operation and returns a
  fresh liveness snapshot.

Callback discovery advertises an `observation_handle` and includes the same
server-relative timing snapshot. Mythic's computed `current_time` and stored
`last_checkin` are returned together, and MythicMCP appends
`checkin_age_seconds = current_time - last_checkin`. Both source timestamps are
preserved as `mythic_server_time` and `last_checkin`. The calculation never
uses the MCP host clock. A negative age is retained and marked with
`checkin_age_anomaly=true` instead of being clamped.

Callback `status` is conservative: `inactive`, `reported_dead`, or
`active_unverified`. The payload container owns Mythic's `dead` assessment.
Agent-defined `sleep_info` is returned with `sleep_info_available` but is not
parsed into a universal timeout because formats and semantics vary by agent
and C2 profile.

For task handles, known CustomBrowser, file-browser, and process response JSON is normalized losslessly into `structured_results`; the bulky raw JSON is replaced by a concise marker in `items`. `after` and `limit` page outer response records. Within each outer page, `structured_offset` and `structured_limit` page every normalized result independently; the inner limit defaults to 25, accepts 1 through 500, and never discards data. Each result reports `total_items`, `offset`, `returned_items`, `omitted_items`, `remaining_items`, `next_offset`, and `truncated`. `raw_size_bytes` records the omitted raw response size, while `source_response_ids` identifies the response records merged into the result. Large plain-text rows are paged losslessly after decoding: the item contains one line-aware character window in `response`, `text_paged=true`, and `text_page` metadata with counts, a full-content SHA-256, and an opaque `next_text_cursor`. Repeat the same handle and outer `after`/`limit` with that `text_cursor`; the continuation response contains only the selected response row, so retain unrelated outer items and the initial outer `next_cursor`. `text_limit` defaults to 8192 characters and accepts 1 through 65536. Exhaust all structured and text continuations before advancing `after=next_cursor`. Small plain-text responses remain inline.

Every observation preserves Mythic's raw lifecycle `status` and separately
returns an `outcome`. Task outcomes use only explicit evidence: a failing task
status, `response.is_error=true`, or structured output containing
`success=false`, a non-empty `error`, or `success=true`. Arbitrary plain text is
never classified by keyword. `failed` means explicit failure with no successful
sub-result, while `partial` preserves mixed success and failure; an explicit
failing task lifecycle still makes the task `failed`. `succeeded` means the
assessed scope has explicit success and no failure. `completed` means the task
is terminal but its semantic result is not known, and `pending` means it is
nonterminal.

`signals` identifies the evidence and response IDs. `scope=task` means the
current call assessed every response from ID zero; `scope=page` means callers
must accumulate signals while following `assessment_next_cursor`. The
`assessment_after`, assessed and total counts, and continuation cursor make
that page scope explicit without requiring an unbounded task-global query.

`wait_seconds` is optional short polling capped at 30 seconds. Callback
observations are immediate snapshots. The GraphQL calls remain bounded.
