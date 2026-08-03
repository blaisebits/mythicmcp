"""Server-relative callback timing and liveness helpers."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def _parse_mythic_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    normalized = value.strip().replace(" ", "T", 1)
    if normalized.endswith("Z"):
        normalized = f"{normalized[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def callback_liveness_data(row: dict[str, Any]) -> dict[str, Any]:
    """Return auditable liveness data derived only from Mythic timestamps."""

    last_checkin = row.get("last_checkin")
    server_time = row.get("current_time")
    parsed_last_checkin = _parse_mythic_timestamp(last_checkin)
    parsed_server_time = _parse_mythic_timestamp(server_time)
    age_seconds = None
    timing_anomaly = False
    if parsed_last_checkin is not None and parsed_server_time is not None:
        age_seconds = round(
            (parsed_server_time - parsed_last_checkin).total_seconds(),
            6,
        )
        timing_anomaly = age_seconds < 0

    sleep_info = row.get("sleep_info")
    sleep_info = sleep_info if isinstance(sleep_info, str) else ""
    return {
        "active": bool(row.get("active")),
        "mythic_reported_dead": bool(row.get("dead")),
        "last_checkin": last_checkin,
        "mythic_server_time": server_time,
        "checkin_age_seconds": age_seconds,
        "checkin_age_source": (
            "mythic_server" if age_seconds is not None else "unavailable"
        ),
        "checkin_age_anomaly": timing_anomaly,
        "sleep_info": sleep_info,
        "sleep_info_available": bool(sleep_info.strip()),
    }


def callback_liveness_status(row: dict[str, Any]) -> str:
    """Return a conservative state without guessing from agent sleep formats."""

    if not bool(row.get("active")):
        return "inactive"
    if bool(row.get("dead")):
        return "reported_dead"
    return "active_unverified"
