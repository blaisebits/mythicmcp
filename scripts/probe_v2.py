#!/usr/bin/env python3
"""Read-only live probe for the v0.2 static MythicMCP surface."""

from __future__ import annotations

import asyncio
import json

from mythicmcp.connection import connect_to_mythic, load_config
from mythicmcp.v2_tools import (
    describe_capability,
    discover_capabilities,
    get_status,
)


async def main() -> None:
    """Validate auth and browse every live discovery branch."""
    context = await connect_to_mythic(load_config())
    status = await get_status(context)
    output: dict[str, object] = {
        "authenticated": True,
        "current_operation_id": status.current_operation_id,
        "accessible_operation_count": len(status.operations),
        "static_tools": status.tools,
        "branches": {},
    }

    branches: dict[str, object] = {}
    for target_type in ("callback", "payload_type", "c2_profile", "service"):
        targets = await discover_capabilities(
            context,
            "targets",
            target_type,
            "",
            "",
            10,
            0,
        )
        branch: dict[str, object] = {
            "target_count": targets.count,
            "sample_targets": [target.name for target in targets.items[:3]],
        }
        if targets.items:
            capabilities = await discover_capabilities(
                context,
                "capabilities",
                target_type,
                targets.items[0].target_id,
                "",
                20,
                0,
            )
            branch["capability_count"] = capabilities.count
            executable = next(
                (
                    capability
                    for capability in capabilities.items
                    if capability.executable
                ),
                None,
            )
            if executable:
                detail = await describe_capability(context, executable.id)
                branch["sample"] = {
                    "kind": detail.kind,
                    "executor": detail.executor,
                    "dynamic_resolvers": (
                        detail.graphql.dynamic_resolvers
                        if detail.graphql
                        else []
                    ),
                }
        branches[target_type] = branch

    output["branches"] = branches
    print(json.dumps(output))


if __name__ == "__main__":
    asyncio.run(main())
