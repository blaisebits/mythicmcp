# AGENTS.md

If a local developer has a private overlay at `./.agents/AGENTS.md`, read that too and treat it as environment-specific guidance layered on top of this file.

Guidance for Codex when working in this repository. Responses should be concise.

## Project Overview

MythicMCP is a local stdio MCP server for the Mythic C2 Framework. Version 0.2 exposes a fixed, small tool surface backed by Mythic's authenticated GraphQL and REST APIs.

The agent/plugin tool-generation system was removed. Do not restore dynamic MCP tool registration or add one MCP tool per Mythic command. Commands and service functions vary by deployment and must be discovered as data through `mythic_discover`, described through `mythic_describe`, then routed through a semantic executor.

## Architecture

- `server.py` registers exactly ten stable MCP tools.
- `capabilities.py` implements progressive target/capability discovery from live Mythic metadata.
- `v2_tools.py` maps described capabilities to bounded GraphQL actions.
- `connection.py` owns API-token-only configuration, authentication validation, and operation context.
- `v2_models.py` contains public response contracts.
- Modules under `tools/` are internal GraphQL/REST helpers, not independently registered MCP tools.

Keep capability IDs opaque and revalidate them before mutations. Never accept caller-supplied GraphQL. Add executable actions only through fixed, reviewed documents and explicit validation.

## Authentication and Boundaries

Require `MYTHIC_SERVER_URL` and a Mythic user API token in `MYTHIC_API_TOKEN`. Do not add username/password fallback or a shared privileged identity.

The token's Mythic permissions are the authorization boundary. Use the authenticated user ID for operation selection. Scope payload, event, and other object lookups to the current operation where the API permits it.

Never log, persist, or return credentials or bearer tokens. Errors returned to MCP clients must be concise and must not contain secrets, raw upstream responses, or stack traces.

## Discovery Workflow

The expected agent flow is:

1. `mythic_status`
2. `mythic_select_operation` when needed
3. `mythic_discover` with `target_types`, `targets`, then `capabilities`
4. `mythic_describe` for the selected capability
5. `mythic_task`, `mythic_build`, `mythic_c2`, or `mythic_service`
6. `mythic_observe` for returned asynchronous handles or callback liveness

File transfer is handled by `mythic_file`. Preserve the 25 MiB MCP transfer limit unless a deliberate transport design replaces it.

## Reference Materials

The gitignored `/refs/` directory contains:

- `refs/Mythic-3.4.0.5/` - Mythic core, GraphQL schema, and UI call patterns
- `refs/Mythic_Scripting/` - Python `mythic` async scripting library
- `refs/agents/` - reference agents such as Apollo, Arachne, and Poseidon

Read any relevant nested `AGENTS.md` before using a reference implementation.

## Development

Use normal git branches and focused commits. Preserve unrelated working-tree changes.

Key paths:

- `src/mythicmcp/` - server and integration code
- `tests/unit/` - offline unit tests
- `tests/integration/` - opt-in live Mythic tests
- `scripts/` - release and live probing helpers
- `skills/mythic-operations/` - operator workflow guidance for agents

Use Python 3.10+, `mcp>=1.26.0`, `mythic>=0.2.10`, Pydantic 2, and the locked dependency set.

## Testing

Unit tests must not require live Mythic. Mock the Mythic scripting boundary rather than network internals.

Integration probes must be read-only by default, opt-in, and driven by local environment configuration. Do not print secrets or assume a particular operation, callback, payload, or target.

Before handoff, run:

```powershell
$env:PYTHONPATH='src'
.\.venv\Scripts\python.exe -m pytest tests\unit -q
uv build
```

Do not delete or rebuild `.venv` while another process is using it.

## Release

Run the platform release preflight before a tag:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\release_check.ps1
```

```bash
bash scripts/release_check.sh
```

Preserve the current GitHub workflow security choices: no `pull_request` trigger without review, separate verification/publication jobs, `uv sync --locked`, disabled Git hooks, non-persisted checkout credentials, and read-only permissions outside publication.
