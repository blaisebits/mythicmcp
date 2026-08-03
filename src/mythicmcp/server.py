"""Static v0.2 MCP server for Mythic."""

from __future__ import annotations

import logging
import sys
from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from mcp.shared.exceptions import McpError
from mcp.types import ErrorData

from mythicmcp.capabilities import (
    CapabilityDescription,
    DiscoveryError,
    DiscoveryResponse,
)
from mythicmcp.connection import (
    ConfigurationError,
    MythicAuthenticationError,
    MythicConnectionError,
    mythic_lifespan,
)
from mythicmcp.v2_models import (
    ExecutionHandle,
    FileResult,
    ImmediateResult,
    Observation,
    OperationSelectionResponse,
    ResolutionRequest,
    StatusResponse,
)
from mythicmcp.v2_tools import (
    V2ToolError,
    create_build,
    create_task,
    describe_capability,
    discover_capabilities,
    get_status,
    observe,
    run_c2_action,
    run_file_action,
    run_service_action,
    select_operation,
)


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)
logging.getLogger("gql").setLevel(logging.WARNING)

mcp = FastMCP("MythicMCP", lifespan=mythic_lifespan)


def _context(ctx: Context):
    return ctx.request_context.lifespan_context


def _as_mcp_error(exc: Exception) -> McpError:
    if isinstance(exc, (V2ToolError, DiscoveryError)):
        message = str(exc)
    else:
        logger.exception("Unexpected v0.2 tool failure")
        message = f"Unexpected error: {type(exc).__name__}"
    return McpError(ErrorData(code=-1, message=message))


@mcp.tool()
async def mythic_status(ctx: Context) -> StatusResponse:
    """Verify Mythic authentication and show operation context.

    Start here. Returns the current operation, accessible operations, and the
    complete static MythicMCP tool surface. Authentication uses the configured
    user's Mythic API token.
    """
    try:
        return await get_status(_context(ctx))
    except Exception as exc:
        raise _as_mcp_error(exc) from exc


@mcp.tool()
async def mythic_discover(
    ctx: Context,
    scope: str = "target_types",
    target_type: str = "",
    target_id: str = "",
    search: str = "",
    limit: int = 50,
    offset: int = 0,
) -> DiscoveryResponse:
    """Progressively discover Mythic targets and their live capabilities.

    Use scope `target_types`, then `targets`, then `capabilities`. Supported
    target types are callback, payload_type, c2_profile, and service.
    Capability results are data, not dynamically registered MCP tools. Pass a
    returned capability ID to mythic_describe before execution.
    """
    try:
        return await discover_capabilities(
            _context(ctx),
            scope,
            target_type,
            target_id,
            search,
            limit,
            offset,
        )
    except Exception as exc:
        raise _as_mcp_error(exc) from exc


@mcp.tool()
async def mythic_describe(
    ctx: Context,
    capability_id: str,
    resolve: ResolutionRequest | None = None,
) -> CapabilityDescription:
    """Describe one discovered capability from live Mythic metadata.

    Returns a normalized input schema, parameter groups, dynamic resolver
    requirements, restrictions, and the semantic executor to call next. Pass
    a discriminated `resolve` request with kind `dynamic_choices` or
    `typed_array` to fetch live values into the parameter schema and
    metadata.resolution. Description revalidates the capability against the
    current Mythic state.
    """
    try:
        resolution = resolve.model_dump() if resolve is not None else None
        return await describe_capability(
            _context(ctx), capability_id, resolution
        )
    except Exception as exc:
        raise _as_mcp_error(exc) from exc


@mcp.tool()
async def mythic_select_operation(
    ctx: Context,
    operation_id: int,
) -> OperationSelectionResponse:
    """Select the Mythic operation used by subsequent tool calls.

    Use mythic_status to list accessible operation IDs. This changes the
    current operation for the authenticated Mythic user.
    """
    try:
        return await select_operation(_context(ctx), operation_id)
    except Exception as exc:
        raise _as_mcp_error(exc) from exc


@mcp.tool()
async def mythic_task(
    ctx: Context,
    capability_id: str,
    arguments: str | dict[str, Any],
    parameter_group: str = "",
    files: list[str] | None = None,
    token_id: int | None = None,
) -> ExecutionHandle:
    """Submit a discovered callback command and return a task handle.

    Call mythic_describe first. Pass raw text for CLI commands or an object for
    structured commands. Do not JSON-encode objects; MythicMCP selects Mythic's
    string or dictionary parser from the described input schema. Use
    parameter_group when the description contains multiple parameter groups.
    This tool does not wait for task completion; pass its `task:<id>` handle to
    mythic_observe.
    """
    try:
        return await create_task(
            _context(ctx),
            capability_id,
            arguments,
            parameter_group,
            files,
            token_id,
        )
    except Exception as exc:
        raise _as_mcp_error(exc) from exc


@mcp.tool()
async def mythic_build(
    ctx: Context,
    capability_id: str,
    arguments: dict[str, Any],
) -> ExecutionHandle:
    """Start a discovered payload build and return a payload handle.

    Call mythic_describe first to obtain OS, C2, command, and build-parameter
    requirements. This tool returns immediately; pass the `payload:<uuid>`
    handle to mythic_observe.
    Provide exactly one of inline `c2_profiles` or discovered saved
    `c2_instances`; saved values are resolved in the current operation.
    """
    try:
        return await create_build(_context(ctx), capability_id, arguments)
    except Exception as exc:
        raise _as_mcp_error(exc) from exc


@mcp.tool()
async def mythic_c2(
    ctx: Context,
    capability_id: str,
    arguments: dict[str, Any],
) -> ImmediateResult:
    """Run a discovered C2-profile action.

    Supported actions are discovered from MythicMCP's fixed, verified C2
    vocabulary. Payload-based actions verify the payload belongs to the current
    operation and uses the selected profile.
    The `save-instance` capability creates or updates operation-scoped reusable
    C2 settings without returning their saved values.
    """
    try:
        return await run_c2_action(_context(ctx), capability_id, arguments)
    except Exception as exc:
        raise _as_mcp_error(exc) from exc


@mcp.tool()
async def mythic_file(
    ctx: Context,
    action: str,
    filename: str = "",
    content: str = "",
    file_path: str = "",
    file_uuid: str = "",
) -> FileResult:
    """Upload, download, or list files associated with the current operation.

    Actions: `upload`, `download`, `list_uploaded`, and `list_downloaded`.
    Upload accepts exactly one of base64 `content` or local `file_path`.
    Download requires `file_uuid`. MCP transfer size is capped at 25 MiB.
    """
    try:
        return await run_file_action(
            _context(ctx),
            action,
            filename,
            content,
            file_path,
            file_uuid,
        )
    except Exception as exc:
        raise _as_mcp_error(exc) from exc


@mcp.tool()
async def mythic_service(
    ctx: Context,
    capability_id: str,
    arguments: dict[str, Any] | None = None,
) -> ImmediateResult:
    """Run an explicitly executable consuming-service capability.

    Service subscriptions discovered as descriptive metadata remain
    non-executable unless Mythic exposes an authenticated GraphQL action.
    """
    try:
        return await run_service_action(
            _context(ctx), capability_id, arguments or {}
        )
    except Exception as exc:
        raise _as_mcp_error(exc) from exc


@mcp.tool()
async def mythic_observe(
    ctx: Context,
    handle: str,
    after: int = 0,
    limit: int = 100,
    wait_seconds: int = 0,
    structured_offset: int = 0,
    structured_limit: int = 25,
    text_cursor: str = "",
    text_limit: int = 8192,
) -> Observation:
    """Observe task output, payload builds, eventing, or callback liveness.

    Accepts `task:<id>`, `payload:<uuid>`, `event:<id>`, and
    `callback:<id>` handles. Callback observations calculate check-in age
    from Mythic's server time and last-checkin time, never the MCP host clock.
    Agent-defined sleep information is returned as optional evidence and is
    not parsed into a universal timeout. `after`
    and `limit` page outer task responses by stable response ID. For each outer
    page, `structured_offset` and `structured_limit` page lossless normalized
    CustomBrowser, file-browser, and process-list items. Large plain-text rows
    are returned as lossless, line-aware character windows; follow each nested
    `next_text_cursor` with the same outer `after` and `limit`. Exhaust all text
    and structured continuations before advancing `after=next_cursor`.
    `text_limit` defaults to 8192 characters and accepts up to 65536. Small and
    unrecognized responses remain inline. Payload observations intentionally
    omit build messages, stdout, and stderr because Mythic build logs can
    contain generated credentials and resolved C2 configuration. Optional
    waiting is capped at 30 seconds.
    """
    try:
        return await observe(
            _context(ctx),
            handle,
            after,
            limit,
            wait_seconds,
            structured_offset,
            structured_limit,
            text_cursor,
            text_limit,
        )
    except Exception as exc:
        raise _as_mcp_error(exc) from exc


CONFIGURATION_GUIDANCE = """
MythicMCP requires:
  MYTHIC_SERVER_URL=https://mythic.example:7443
  MYTHIC_API_TOKEN=<user API token>
"""


def main() -> None:
    logger.info("Starting MythicMCP v0.2 static server")
    try:
        mcp.run()
    except (ConfigurationError, MythicAuthenticationError, MythicConnectionError) as exc:
        print(f"\nError: {exc}\n", file=sys.stderr)
        print(CONFIGURATION_GUIDANCE, file=sys.stderr)
        raise SystemExit(1) from exc
    except ExceptionGroup as group:
        for exc in group.exceptions:
            if isinstance(
                exc,
                (ConfigurationError, MythicAuthenticationError, MythicConnectionError),
            ):
                print(f"\nError: {exc}\n", file=sys.stderr)
                print(CONFIGURATION_GUIDANCE, file=sys.stderr)
                raise SystemExit(1) from exc
        raise


if __name__ == "__main__":
    main()
