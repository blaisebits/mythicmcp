"""Tests for strict Mythic origin validation."""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest

from mythicmcp.connection import ConfigurationError, load_config


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("https://user:pass@mythic.test:7443", "must not contain credentials"),
        ("https://mythic.test:7443/path", "without a path"),
        ("https://mythic.test:bad", "invalid port"),
    ],
)
def test_rejects_non_origin_server_urls(url: str, message: str) -> None:
    with patch.dict(
        os.environ,
        {
            "MYTHIC_SERVER_URL": url,
            "MYTHIC_API_TOKEN": "token",
        },
        clear=True,
    ):
        with pytest.raises(ConfigurationError, match=message):
            load_config()
