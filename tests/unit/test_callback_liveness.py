from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mythicmcp.callback_liveness import (
    callback_liveness_data,
    callback_liveness_status,
)
from mythicmcp.connection import MythicConfig, MythicContext
from mythicmcp.v2_tools import V2ToolError, observe


def _context() -> MythicContext:
    return MythicContext(
        mythic=MagicMock(current_operation_id=4),
        config=MythicConfig(
            server_url="https://mythic.example:7443",
            api_token="token",
        ),
        user_id=7,
        current_operation_name="test",
    )


def _row(**overrides: object) -> dict:
    row = {
        "id": 49,
        "display_id": 2,
        "active": True,
        "dead": False,
        "host": "WORKSTATION",
        "user": "operator",
        "os": "Windows",
        "architecture": "x64",
        "last_checkin": "2026-08-03T16:44:13.169842",
        "current_time": "2026-08-03 16:44:15.125934+00",
        "sleep_info": "",
        "payload": {"payloadtype": {"name": "apollo"}},
    }
    row.update(overrides)
    return row


def test_computes_age_only_from_mythic_timestamps() -> None:
    result = callback_liveness_data(_row())

    assert result["last_checkin"] == "2026-08-03T16:44:13.169842"
    assert result["mythic_server_time"] == "2026-08-03 16:44:15.125934+00"
    assert result["checkin_age_seconds"] == 1.956092
    assert result["checkin_age_source"] == "mythic_server"
    assert result["checkin_age_anomaly"] is False
    assert result["sleep_info"] == ""
    assert result["sleep_info_available"] is False


def test_preserves_agent_defined_sleep_info_without_parsing_it() -> None:
    sleep_info = (
        '{"http":{"interval":10,"jitter":23,'
        '"killdate":"2027-07-30T00:00:00Z"}}'
    )

    result = callback_liveness_data(_row(sleep_info=sleep_info))

    assert result["sleep_info"] == sleep_info
    assert result["sleep_info_available"] is True


@pytest.mark.parametrize(
    ("active", "dead", "expected"),
    [
        (False, False, "inactive"),
        (False, True, "inactive"),
        (True, True, "reported_dead"),
        (True, False, "active_unverified"),
    ],
)
def test_liveness_status_is_conservative(
    active: bool,
    dead: bool,
    expected: str,
) -> None:
    assert callback_liveness_status(
        _row(active=active, dead=dead)
    ) == expected


def test_negative_age_is_returned_as_an_anomaly() -> None:
    result = callback_liveness_data(
        _row(
            last_checkin="2026-08-03T16:44:16Z",
            current_time="2026-08-03T16:44:15Z",
        )
    )

    assert result["checkin_age_seconds"] == -1.0
    assert result["checkin_age_anomaly"] is True


@pytest.mark.parametrize(
    ("last_checkin", "server_time"),
    [
        (None, "2026-08-03T16:44:15Z"),
        ("invalid", "2026-08-03T16:44:15Z"),
        ("2026-08-03T16:44:13Z", None),
        ("2026-08-03T16:44:13Z", "invalid"),
    ],
)
def test_missing_or_invalid_timing_is_explicitly_unavailable(
    last_checkin: object,
    server_time: object,
) -> None:
    result = callback_liveness_data(
        _row(last_checkin=last_checkin, current_time=server_time)
    )

    assert result["checkin_age_seconds"] is None
    assert result["checkin_age_source"] == "unavailable"
    assert result["checkin_age_anomaly"] is False


@pytest.mark.asyncio
async def test_observes_callback_with_operation_scoped_server_time() -> None:
    query = AsyncMock(return_value={"callback": [_row()]})

    with patch("mythic.mythic.execute_custom_query", query):
        result = await observe(
            _context(),
            "callback:49",
            wait_seconds=30,
        )

    assert result.handle == "callback:49"
    assert result.kind == "callback"
    assert result.status == "active_unverified"
    assert result.terminal is False
    assert result.outcome is None
    assert result.data["agent_type"] == "apollo"
    assert result.data["checkin_age_seconds"] == 1.956092
    assert result.data["sleep_info_available"] is False
    assert query.await_count == 1
    assert query.await_args.kwargs["variables"] == {
        "id": 49,
        "operation_id": 4,
    }
    graphql = query.await_args.kwargs["query"]
    assert "operation_id: {_eq: $operation_id}" in graphql
    assert "last_checkin current_time sleep_info" in graphql


@pytest.mark.asyncio
async def test_observes_mythic_reported_dead_callback() -> None:
    query = AsyncMock(return_value={"callback": [_row(dead=True)]})

    with patch("mythic.mythic.execute_custom_query", query):
        result = await observe(_context(), "callback:49")

    assert result.status == "reported_dead"
    assert result.data["mythic_reported_dead"] is True


@pytest.mark.asyncio
async def test_callback_observation_is_operation_scoped() -> None:
    query = AsyncMock(return_value={"callback": []})

    with patch("mythic.mythic.execute_custom_query", query):
        with pytest.raises(V2ToolError, match="current operation"):
            await observe(_context(), "callback:49")


@pytest.mark.asyncio
async def test_rejects_invalid_callback_handle() -> None:
    with pytest.raises(V2ToolError, match="Invalid callback handle"):
        await observe(_context(), "callback:not-an-id")
