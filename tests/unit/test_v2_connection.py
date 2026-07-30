"""Tests for the API-token-only v0.2 connection lifecycle."""

from __future__ import annotations

import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mythicmcp.connection import (
    ConfigurationError,
    MythicAuthenticationError,
    MythicConfig,
    connect_to_mythic,
    load_config,
)


def test_load_config_requires_user_api_token() -> None:
    with patch.dict(
        os.environ,
        {"MYTHIC_SERVER_URL": "https://mythic.test:7443"},
        clear=True,
    ):
        with pytest.raises(ConfigurationError, match="MYTHIC_API_TOKEN"):
            load_config()


def test_load_config_rejects_username_password_fallback() -> None:
    with patch.dict(
        os.environ,
        {
            "MYTHIC_SERVER_URL": "https://mythic.test:7443",
            "MYTHIC_USERNAME": "operator",
            "MYTHIC_PASSWORD": "secret",
        },
        clear=True,
    ):
        with pytest.raises(ConfigurationError, match="MYTHIC_API_TOKEN"):
            load_config()


def test_load_config_validates_url_and_timeout() -> None:
    with patch.dict(
        os.environ,
        {
            "MYTHIC_SERVER_URL": "mythic.test",
            "MYTHIC_API_TOKEN": "token",
            "MYTHIC_TIMEOUT": "301",
        },
        clear=True,
    ):
        with pytest.raises(ConfigurationError):
            load_config()


@pytest.mark.asyncio
async def test_connect_validates_token_with_me_webhook() -> None:
    instance = MagicMock()
    instance.current_operation_id = 0
    with (
        patch(
            "mythicmcp.connection.mythic.login",
            new=AsyncMock(return_value=instance),
        ) as login,
        patch(
            "mythicmcp.connection.mythic_utilities.http_post",
            new=AsyncMock(
                return_value={
                    "status": "success",
                    "user_id": 7,
                    "current_operation_id": 12,
                    "current_operation": "lab",
                }
            ),
        ) as post,
    ):
        context = await connect_to_mythic(
            MythicConfig("https://mythic.test:7443", "user-token")
        )

    assert context.user_id == 7
    assert context.mythic.current_operation_id == 12
    assert context.current_operation_name == "lab"
    assert login.await_args.kwargs["apitoken"] == "user-token"
    assert "me_webhook" in post.await_args.kwargs["url"]


@pytest.mark.asyncio
async def test_connect_rejects_token_when_me_webhook_fails() -> None:
    with (
        patch(
            "mythicmcp.connection.mythic.login",
            new=AsyncMock(return_value=MagicMock()),
        ),
        patch(
            "mythicmcp.connection.mythic_utilities.http_post",
            new=AsyncMock(return_value={"status": "error", "error": "denied"}),
        ),
    ):
        with pytest.raises(MythicAuthenticationError):
            await connect_to_mythic(
                MythicConfig("https://mythic.test:7443", "bad-token")
            )
