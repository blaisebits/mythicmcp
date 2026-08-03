# MythicMCP

MythicMCP is a local stdio MCP server for the [Mythic](https://github.com/its-a-feature/Mythic) C2 framework.

Version 0.2 uses ten stable, reusable tools. Agent commands, payload builders, C2 actions, and consuming-service functions are discovered from the connected Mythic deployment as data instead of becoming hundreds of dynamically generated MCP tools.

## Requirements

- Python 3.10+
- [`uv`](https://docs.astral.sh/uv/)
- access to Mythic
- a Mythic user API token

## Install

```bash
uv tool install git+https://github.com/blaisebits/mythicmcp
```

Upgrade:

```bash
uv tool install --upgrade git+https://github.com/blaisebits/mythicmcp
```

## Configure

```bash
export MYTHIC_SERVER_URL="https://mythic.local:7443"
export MYTHIC_API_TOKEN="your-user-api-token"
export MYTHIC_TIMEOUT=30
```

`MYTHIC_SERVER_URL` and `MYTHIC_API_TOKEN` are required. Username/password login is intentionally unsupported: the API token preserves the authenticated user's Mythic permissions and operation access.

Example MCP client configuration:

```json
{
  "mcpServers": {
    "mythic": {
      "command": "mythicmcp",
      "env": {
        "MYTHIC_SERVER_URL": "https://mythic.local:7443",
        "MYTHIC_API_TOKEN": "your-user-api-token"
      }
    }
  }
}
```

See [`.mcp.json.example`](./.mcp.json.example) for a local example.

## Tools

| Tool | Purpose |
|---|---|
| `mythic_status` | Validate auth and list operation context and the static tool surface |
| `mythic_select_operation` | Select an accessible operation for subsequent calls |
| `mythic_discover` | Browse target types, targets, and live capabilities |
| `mythic_describe` | Return one capability's normalized schema and execution binding |
| `mythic_task` | Submit a discovered callback command and return `task:<id>` |
| `mythic_build` | Start a discovered payload build and return `payload:<uuid>` |
| `mythic_c2` | Run an allowlisted discovered C2-profile action |
| `mythic_file` | Upload, download, or list operation files |
| `mythic_service` | Run an executable consuming-service action |
| `mythic_observe` | Observe asynchronous handles or callback liveness; page structured and large plain-text output losslessly |

The MCP tool list is fixed. `mythic_discover` queries the live deployment, so the capabilities returned for callbacks, payload types, C2 profiles, and services can change without restarting MythicMCP.

## Typical Flow

1. Call `mythic_status`.
2. If needed, call `mythic_select_operation`.
3. Call `mythic_discover` with `scope="target_types"`.
4. Select a type and discover `targets`.
5. Select a target and discover `capabilities`.
6. Pass a capability ID to `mythic_describe`.
7. Call the returned semantic executor.
8. Pass asynchronous handles to `mythic_observe`.

Callback discovery also returns a `callback:<id>` observation handle with a Mythic-server-relative check-in age that is independent of the MCP host clock.

For task handles, consume every structured `next_offset` and large-text `next_text_cursor` for the current outer response page before advancing `after=next_cursor`. Structured limits and text character windows bound each call without truncating the underlying output.

Capability IDs are opaque. Mutation tools describe the capability again before execution, preventing stale or fabricated bindings from bypassing current Mythic metadata.

Reusable C2 instances are discovered beneath their C2 profile. Describe and execute the profile's `save-instance` capability to create or update one, then pass its opaque instance ID through a payload build's `c2_instances` mode. Saved parameter values remain server-side and are resolved only inside the selected operation immediately before the build.

More detail:

- [Discovery hierarchy](./docs/discovery-hierarchy.md)
- [GraphQL tool contracts](./docs/graphql-tool-contracts.md)

## Security Properties

- API-token-only authentication
- no shared Mythic identity
- no caller-supplied GraphQL
- fixed, reviewed GraphQL documents for mutations
- operation checks before task, build, file, C2, and observation workflows
- C2 payload/profile association checks
- safe MCP errors without credentials or raw upstream responses
- 25 MiB MCP file-transfer limit

Mythic remains the source of truth for authorization. MythicMCP cannot grant access the API token does not possess.

## Development

```bash
uv sync --all-extras
uv run pytest tests/unit -q
uv build
```

Optional live discovery probes:

```bash
python scripts/probe_v2.py
```

The probes load local environment configuration and are read-only.

## License

BSD 3-Clause. See [LICENSE](./LICENSE).
