# GraphQL Capability Discovery

MythicMCP exposes a fixed MCP tool surface. Deployment-specific targets and capabilities are returned as data; they are not dynamically registered MCP tools or resources.

## Hierarchy

```text
mythic_status()
  -> authentication + current operation + accessible operations

mythic_discover(scope="target_types")
  -> callback | payload_type | c2_profile | service

mythic_discover(scope="targets", target_type="callback")
  -> mythic://callback/42

mythic_discover(
    scope="capabilities",
    target_type="callback",
    target_id="42"
)
  -> mythic://callback/42/command/apollo/shell

mythic_describe(
    capability_id="mythic://callback/42/command/apollo/shell"
)
  -> normalized input schema + fixed executor binding
```

Capability IDs are opaque references. Every describe and execute request re-queries Mythic. The ID is not an authorization grant or cached proof that the target remains available.

## Target Types

### Callback

Targets are active callbacks in the current operation. Capabilities are the commands currently loaded on each callback, including commands supplied by augment services.

Descriptions preserve:

- raw CLI versus structured arguments
- Mythic parameter groups as JSON Schema `oneOf`
- required/default/static-choice metadata
- command source payload type
- dynamic-query and typed-array resolvers

Execution routes through `mythic_task` and returns `task:<id>`.

### Payload Type

Targets are installed payload types. Each exposes a build capability described from supported operating systems, build parameters, compatible C2 profiles, commands, and wrapper metadata.

Execution routes through `mythic_build` and returns `payload:<uuid>`.

### C2 Profile

Targets are installed C2 profiles. Profile-specific parameters remain data, while executable actions use a fixed vocabulary:

- start or stop a profile
- host or remove a file
- check a payload configuration
- generate redirect rules
- get indicators
- get a sample message

Payload actions verify current-operation ownership and profile association. Hosted-file actions verify current-operation file ownership.

### Service

Targets are registered consuming services. Subscriptions are advertisements and remain non-executable unless Mythic exposes a specific authenticated GraphQL action. The current generic executable action is the consuming-service test webhook.

## Dynamic Values

Dynamic resolution stays inside `mythic_describe`:

```text
mythic_describe(
  capability_id="<callback-command>",
  resolve={
    "kind": "dynamic_choices",
    "parameter_name": "assembly_name",
    "parameter_group": "Default",
    "arguments": {"partial": "values"}
  }
)
```

Use `kind="typed_array"` and pass `input_array` as an array of strings only for typed-array parameters. Use `kind="dynamic_choices"`, `parameter_name`, and `selected_os` for dynamic payload build parameters.

Each dynamic parameter advertises an exact request template in `x-mythic-resolvers`. Resolved choices are inserted into the parameter schema and returned under `metadata.resolution`. This reuses one discovery tool instead of adding resolver-specific MCP tools.

## Static Tool Surface

| Tool | Role |
|---|---|
| `mythic_status` | Authenticate and inspect operation context |
| `mythic_select_operation` | Change the authenticated user's current operation |
| `mythic_discover` | Browse live targets and capabilities |
| `mythic_describe` | Inspect and optionally resolve one capability |
| `mythic_task` | Submit a callback command |
| `mythic_build` | Start a payload build |
| `mythic_c2` | Run an allowlisted C2 action |
| `mythic_file` | Transfer or list operation files |
| `mythic_service` | Run an executable service action |
| `mythic_observe` | Read asynchronous task, build, or event state |

## Boundary Rules

- Mythic user API tokens are required.
- Callback discovery, description, and tasking are scoped to the current operation.
- Payload, task, event, and file reads include current-operation checks.
- Callers cannot supply GraphQL.
- Mutations use fixed documents and re-described capability metadata.
- Service subscriptions do not become executable merely because they are advertised.
