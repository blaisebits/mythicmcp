from __future__ import annotations

import hashlib

import pytest

from mythicmcp.text_outputs import (
    MAX_TEXT_PAGE_CHARS,
    TextCursorError,
    decode_text_cursor,
    encode_text_cursor,
    page_text,
)


def test_cursor_round_trip_and_rejects_invalid_values() -> None:
    encoded = encode_text_cursor(1356, 40001, 8192)

    assert decode_text_cursor(encoded).task_id == 1356
    assert decode_text_cursor(encoded).response_id == 40001
    assert decode_text_cursor(encoded).offset == 8192
    with pytest.raises(TextCursorError, match="Invalid text cursor"):
        decode_text_cursor("not-a-cursor")


def test_line_aware_pages_reconstruct_unicode_text_exactly() -> None:
    text = "".join(
        f"row-{index:03d} café Δ {'x' * 17}\n"
        for index in range(40)
    )
    recovered = ""
    offset = 0
    page_count = 0

    while True:
        content, metadata = page_text(
            text,
            task_id=1356,
            response_id=40001,
            offset=offset,
            limit=111,
        )
        recovered += content
        page_count += 1
        cursor = metadata["next_text_cursor"]
        if cursor is None:
            break
        decoded = decode_text_cursor(str(cursor))
        assert decoded.task_id == 1356
        assert decoded.response_id == 40001
        offset = decoded.offset

    assert page_count > 1
    assert recovered == text
    assert metadata["content_sha256"] == hashlib.sha256(
        text.encode("utf-8")
    ).hexdigest()
    assert metadata["remaining_chars"] == 0


def test_long_single_line_uses_hard_character_boundaries() -> None:
    text = "λ" * 1000

    first, metadata = page_text(
        text,
        task_id=1,
        response_id=2,
        offset=0,
        limit=123,
    )

    assert first == "λ" * 123
    assert metadata["returned_chars"] == 123
    assert metadata["total_chars"] == 1000
    assert metadata["total_bytes"] == 2000
    assert metadata["next_text_cursor"] is not None


@pytest.mark.parametrize(
    ("offset", "limit", "message"),
    [
        (-1, 10, "offset cannot be negative"),
        (0, 0, "limit must be between"),
        (0, MAX_TEXT_PAGE_CHARS + 1, "limit must be between"),
    ],
)
def test_page_text_rejects_invalid_ranges(
    offset: int,
    limit: int,
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        page_text(
            "text",
            task_id=1,
            response_id=2,
            offset=offset,
            limit=limit,
        )


def test_page_text_rejects_cursor_past_end() -> None:
    with pytest.raises(TextCursorError, match="past the end"):
        page_text(
            "short",
            task_id=1,
            response_id=2,
            offset=6,
            limit=10,
        )
