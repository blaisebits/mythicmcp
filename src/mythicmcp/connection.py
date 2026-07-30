"""API-token-only Mythic connection lifecycle for the v0.2 server."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, AsyncIterator
from urllib.parse import urlparse, urlunparse

from mythic import mythic, mythic_utilities

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP
    from mythic import mythic_classes


class ConfigurationError(Exception):
    """Raised for invalid v0.2 configuration."""


class MythicConnectionError(Exception):
    """Raised when Mythic cannot be reached."""


class MythicAuthenticationError(Exception):
    """Raised when the configured user API token is rejected."""


@dataclass(frozen=True)
class MythicConfig:
    server_url: str
    api_token: str
    timeout: int = 30

    @property
    def safe_server_url(self) -> str:
        parsed = urlparse(self.server_url)
        netloc = (
            f"{parsed.hostname}:{parsed.port}"
            if parsed.port
            else parsed.hostname or ""
        )
        return urlunparse(parsed._replace(netloc=netloc))


@dataclass
class MythicContext:
    mythic: mythic_classes.Mythic
    config: MythicConfig
    user_id: int
    current_operation_name: str | None = None


def load_config() -> MythicConfig:
    server_url = os.environ.get("MYTHIC_SERVER_URL", "").strip()
    api_token = os.environ.get("MYTHIC_API_TOKEN", "").strip()
    if not server_url:
        raise ConfigurationError("MYTHIC_SERVER_URL is required")
    if not api_token:
        raise ConfigurationError("MYTHIC_API_TOKEN is required")
    try:
        timeout = int(os.environ.get("MYTHIC_TIMEOUT", "30"))
    except ValueError as exc:
        raise ConfigurationError("MYTHIC_TIMEOUT must be an integer") from exc
    if timeout < 1 or timeout > 300:
        raise ConfigurationError("MYTHIC_TIMEOUT must be between 1 and 300")
    parsed = urlparse(server_url)
    try:
        parsed.port
    except ValueError as exc:
        raise ConfigurationError("MYTHIC_SERVER_URL has an invalid port") from exc
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ConfigurationError("MYTHIC_SERVER_URL must be an HTTP(S) URL")
    if parsed.username or parsed.password:
        raise ConfigurationError(
            "MYTHIC_SERVER_URL must not contain credentials"
        )
    if parsed.query or parsed.fragment or parsed.path not in {"", "/"}:
        raise ConfigurationError(
            "MYTHIC_SERVER_URL must be an origin without a path"
        )
    return MythicConfig(server_url=server_url.rstrip("/"), api_token=api_token, timeout=timeout)


async def connect_to_mythic(config: MythicConfig) -> MythicContext:
    parsed = urlparse(config.server_url)
    try:
        instance = await mythic.login(
            server_ip=parsed.hostname,
            server_port=parsed.port or (7443 if parsed.scheme == "https" else 7444),
            ssl=parsed.scheme == "https",
            apitoken=config.api_token,
            timeout=config.timeout,
        )
        me = await mythic_utilities.http_post(
            mythic=instance,
            url=f"{config.server_url}/api/v1.4/me_webhook",
            data={},
        )
    except Exception as exc:
        message = str(exc).lower()
        if "401" in message or "403" in message or "unauthorized" in message:
            raise MythicAuthenticationError(
                "Mythic rejected MYTHIC_API_TOKEN"
            ) from exc
        raise MythicConnectionError(
            f"Unable to connect to Mythic at {config.safe_server_url}"
        ) from exc

    if me.get("status") != "success" or not me.get("user_id"):
        raise MythicAuthenticationError("Mythic rejected MYTHIC_API_TOKEN")

    operation_id = int(me.get("current_operation_id") or 0)
    instance.current_operation_id = operation_id
    return MythicContext(
        mythic=instance,
        config=config,
        user_id=int(me["user_id"]),
        current_operation_name=me.get("current_operation") or None,
    )


@asynccontextmanager
async def mythic_lifespan(_: FastMCP) -> AsyncIterator[MythicContext]:
    context = await connect_to_mythic(load_config())
    yield context
