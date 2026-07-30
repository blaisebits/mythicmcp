"""Lossless paging helpers for large plain-text Mythic task responses."""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass


DEFAULT_TEXT_PAGE_CHARS = 8192
MAX_TEXT_PAGE_CHARS = 65536
TEXT_PAGING_THRESHOLD_CHARS = 8192
_CURSOR_PREFIX = "text1."


class TextCursorError(ValueError):
    """Raised when a text continuation cursor is invalid."""


@dataclass(frozen=True)
class TextCursor:
    task_id: int
    response_id: int
    offset: int


def encode_text_cursor(task_id: int, response_id: int, offset: int) -> str:
    """Encode an opaque response-specific continuation cursor."""

    payload = json.dumps(
        {
            "v": 1,
            "task_id": task_id,
            "response_id": response_id,
            "offset": offset,
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    encoded = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
    return f"{_CURSOR_PREFIX}{encoded}"


def decode_text_cursor(value: str) -> TextCursor:
    """Decode and validate an opaque text continuation cursor."""

    if not value.startswith(_CURSOR_PREFIX):
        raise TextCursorError("Invalid text cursor")
    encoded = value[len(_CURSOR_PREFIX) :]
    try:
        padding = "=" * (-len(encoded) % 4)
        payload = json.loads(
            base64.urlsafe_b64decode(encoded + padding).decode("utf-8")
        )
        if (
            not isinstance(payload, dict)
            or payload.get("v") != 1
            or not isinstance(payload.get("task_id"), int)
            or not isinstance(payload.get("response_id"), int)
            or not isinstance(payload.get("offset"), int)
            or payload["task_id"] < 1
            or payload["response_id"] < 1
            or payload["offset"] < 0
        ):
            raise TextCursorError("Invalid text cursor")
        return TextCursor(
            task_id=payload["task_id"],
            response_id=payload["response_id"],
            offset=payload["offset"],
        )
    except TextCursorError:
        raise
    except Exception as exc:
        raise TextCursorError("Invalid text cursor") from exc


def page_text(
    text: str,
    *,
    task_id: int,
    response_id: int,
    offset: int,
    limit: int = DEFAULT_TEXT_PAGE_CHARS,
) -> tuple[str, dict[str, object]]:
    """Return one exact Unicode-safe, preferably line-aligned text window."""

    if offset < 0:
        raise ValueError("offset cannot be negative")
    if limit < 1 or limit > MAX_TEXT_PAGE_CHARS:
        raise ValueError(
            f"limit must be between 1 and {MAX_TEXT_PAGE_CHARS}"
        )
    total_chars = len(text)
    if offset > total_chars:
        raise TextCursorError("Text cursor is past the end of the response")

    hard_end = min(total_chars, offset + limit)
    end = hard_end
    if hard_end < total_chars:
        minimum_break = offset + max(1, limit // 2)
        newline = text.rfind("\n", minimum_break, hard_end + 1)
        if newline >= minimum_break:
            end = newline + 1
    content = text[offset:end]
    next_cursor = (
        encode_text_cursor(task_id, response_id, end)
        if end < total_chars
        else None
    )
    metadata: dict[str, object] = {
        "response_id": response_id,
        "offset_chars": offset,
        "returned_chars": len(content),
        "total_chars": total_chars,
        "total_bytes": len(text.encode("utf-8")),
        "remaining_chars": max(0, total_chars - end),
        "next_text_cursor": next_cursor,
        "content_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }
    return content, metadata
