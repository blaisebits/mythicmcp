---
name: mythic-operations
description: Operate a Mythic C2 deployment through MythicMCP's static tools. Use for checking Mythic connectivity and operation context, discovering callbacks or deployment-specific capabilities, tasking callbacks, building payloads, managing C2 actions and files, invoking consuming services, or observing asynchronous Mythic work.
---

# Mythic Operations

Use MythicMCP's fixed tool surface to discover live capabilities, inspect their schemas, execute only the selected semantic action, and observe results.

## Start and Scope

1. Call `mythic_status`.
2. Read `current_operation_id` and `operations`.
3. If the requested work belongs to another operation, call `mythic_select_operation` with an accessible ID.
4. Re-run `mythic_status` after changing operations when the context matters.

Do not guess an operation. Do not change operations unless the request requires it.

## Discover a Capability

Walk the hierarchy progressively:

1. `mythic_discover(scope="target_types")`
2. `mythic_discover(scope="targets", target_type="<type>")`
3. `mythic_discover(scope="capabilities", target_type="<type>", target_id="<id>")`
4. `mythic_describe(capability_id="<opaque-id>")`

Supported target types are `callback`, `payload_type`, `c2_profile`, and `service`.

Use `search`, `limit`, and `offset` to narrow or page results. Treat returned target and capability IDs as opaque. Never construct or alter a capability ID. Discover again when callbacks, loaded commands, payload types, C2 profiles, or services may have changed.

Read the description before execution:

- `executable=false` means metadata only.
- `executor` names the semantic tool to call.
- `input_schema` defines accepted values and required fields.
- `oneOf` represents Mythic parameter groups; select one group and pass its `x-mythic-parameter-group`.
- `dynamic_resolvers` indicate values that depend on current Mythic state. Prefer values returned by the description and refresh the description if stale.
- `restrictions` and metadata may narrow OS, callback, payload, or profile applicability.

Resolve live values by calling `mythic_describe` again with the exact request advertised in the parameter's `x-mythic-resolvers` entry:

- Dynamic command choice: `{"kind": "dynamic_choices", "parameter_name": "name", "arguments": {...}, "parameter_group": "Default"}`
- Typed array: `{"kind": "typed_array", "parameter_name": "name", "input_array": ["value"], "parameter_group": "Default"}`
- Dynamic build choice: `{"kind": "dynamic_choices", "parameter_name": "name", "selected_os": "Windows"}`

The `kind` discriminator is mandatory. Do not send fields from another resolver kind: in particular, never include `input_array` in a `dynamic_choices` request. Resolved choices are inserted into the parameter schema as `enum` or `oneOf` and are also recorded in `metadata.resolution`. Resolve one parameter per call.

## Execute

### Callback Commands

Call `mythic_task` with the described callback-command capability.

- Pass a string for raw CLI-style arguments.
- Pass an object for structured command arguments.
- Pass `parameter_group` when the schema contains multiple groups.
- Pass Mythic file UUIDs in `files` only when the schema expects files.
- Pass `token_id` only when explicitly needed.

The result is a `task:<id>` handle. Task submission is asynchronous.

### Payload Builds

Call `mythic_build` with a described payload-build capability and an arguments object matching its schema. `build_parameters` may be an object keyed by parameter name. The result is a `payload:<uuid>` handle.

Do not invent C2 or build parameters. Use the values and constraints returned by `mythic_describe`.

### C2 Actions

Call `mythic_c2` only for a described executable C2 capability. Supported actions are fixed and allowlisted by the server.

Payload-based actions require a payload UUID. The server verifies that the payload belongs to the current operation and uses the selected profile.

### Consuming Services

Call `mythic_service` only when `mythic_describe` marks the service capability executable. Subscriptions without an authenticated GraphQL action are descriptive and cannot be invoked.

## Files

Use `mythic_file` directly:

- `action="upload"`: provide `filename` and exactly one of base64 `content` or `file_path`.
- `action="download"`: provide `file_uuid`.
- `action="list_uploaded"`: list files uploaded to Mythic.
- `action="list_downloaded"`: list files received from callbacks.

Transfers through MCP are capped at 25 MiB. Do not expose file contents unnecessarily.

## Observe

Pass returned handles to `mythic_observe`:

- `task:<id>` for task state and response output
- `payload:<uuid>` for build state and artifacts
- `event:<id>` for eventing execution

For task output, start with `after=0`; `after` is a stable response-ID cursor and `limit` bounds the outer response page. For each outer page, start with `structured_offset=0` and inspect `structured_results` before `items`. Known CustomBrowser, file-browser, and process outputs are normalized losslessly while their bulky raw JSON is omitted from `items`.

Consume every non-null structured `next_offset` by repeating the same outer `after` and `limit` with the new `structured_offset`. `structured_limit` defaults to 25 and may be 1 through 500; it is only a per-call bound, not data loss. Use `total_items`, `offset`, `returned_items`, `omitted_items`, `remaining_items`, `next_offset`, and `truncated` to track completeness.

Small plain-text responses remain inline. A large plain-text item has `text_paged=true`, contains one exact character window in `response`, and provides `text_page.next_text_cursor`, character/byte counts, remaining characters, and a full-content SHA-256. Consume each non-null text cursor by repeating the same task handle and outer `after`/`limit` with `text_cursor` set to that value. A continuation call returns only the selected response row, so retain unrelated outer items and the outer `next_cursor` from the initial page. Keep `text_limit` bounded (8192 by default, up to 65536); pages prefer newline boundaries and concatenate exactly. Exhaust every structured and text continuation for the outer page before advancing `after=next_cursor`. Use `wait_seconds` only for short polling; it is capped at 30 seconds.

Stop polling when `terminal=true`. Report status, errors, and relevant output without leaking credentials or unrelated operation data.

## Safety

- Use the user's Mythic API-token permissions as the boundary.
- Confirm the current operation before mutations.
- Do not submit tasks, builds, C2 changes, uploads, or service actions unless the user requested that state change.
- Never submit caller-authored GraphQL; only use the exposed semantic tools.
- Re-discover and describe instead of guessing when metadata is missing or uncertain.
- Surface safe errors and ask for direction when a required target, parameter group, dynamic value, or operation cannot be determined.
