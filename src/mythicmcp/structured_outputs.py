"""Lossless normalization and paging for structured Mythic task responses."""

from __future__ import annotations

import copy
import json
from typing import Any, Iterable

DEFAULT_STRUCTURED_PAGE_SIZE = 25
MAX_STRUCTURED_PAGE_SIZE = 500


def _browser_definition(
    browser_name: str,
    definitions: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    return next(
        (
            definition
            for definition in definitions
            if str(definition.get("name") or "") == browser_name
        ),
        {},
    )


def _flatten_key_value_metadata(metadata: Any) -> Any:
    """Flatten Mythic Key/Value metadata without discarding fields or values."""

    entries: list[Any]
    if isinstance(metadata, list):
        entries = metadata
    elif (
        isinstance(metadata, dict)
        and set(metadata) == {"value"}
        and isinstance(metadata["value"], list)
    ):
        entries = metadata["value"]
    else:
        return metadata
    if not all(
        isinstance(entry, dict) and set(entry) == {"Key", "Value"}
        for entry in entries
    ):
        return metadata

    flattened: dict[str, Any] = {}
    duplicate_keys: set[str] = set()
    for entry in entries:
        raw_key = entry["Key"]
        if raw_key is None:
            continue
        key = str(raw_key)
        if not key:
            continue
        value = entry["Value"]
        if key not in flattened:
            flattened[key] = value
        elif key in duplicate_keys:
            flattened[key].append(value)
        else:
            flattened[key] = [flattened[key], value]
            duplicate_keys.add(key)
    return flattened


def _join_path(parent: str, name: str, separator: str) -> str:
    if not parent:
        return name
    if not name:
        return parent
    if parent.endswith(separator):
        return f"{parent}{name}"
    return f"{parent}{separator}{name}"


def _build_result(
    *,
    kind: str,
    response_id: int,
    summary: dict[str, Any],
    items: list[dict[str, Any]],
    raw_size_bytes: int,
) -> dict[str, Any]:
    total = len(items)
    return {
        "kind": kind,
        "source_response_ids": [response_id],
        "summary": summary,
        "items": items,
        "total_items": total,
        "offset": 0,
        "returned_items": total,
        "omitted_items": 0,
        "remaining_items": 0,
        "next_offset": None,
        "truncated": False,
        "raw_size_bytes": raw_size_bytes,
    }


def _custom_browser_result(
    payload: dict[str, Any],
    response_id: int,
    definitions: Iterable[dict[str, Any]],
    raw_size: int,
) -> dict[str, Any]:
    browser_name = str(payload.get("browser_name") or "")
    definition = _browser_definition(browser_name, definitions)
    separator = str(definition.get("separator") or "\\")
    entries = payload.get("entries")
    if not isinstance(entries, list):
        entries = []

    normalized: list[dict[str, Any]] = []

    def append_rows(values: list[Any], parent_path: str, depth: int) -> None:
        for value in values:
            if not isinstance(value, dict):
                normalized.append(
                    {
                        "value": value,
                        "path": parent_path,
                        "parent_path": parent_path,
                        "depth": depth,
                    }
                )
                continue

            children = value.get("children")
            row = {
                key: item
                for key, item in value.items()
                if key != "children"
            }
            if "metadata" in row:
                row["metadata"] = _flatten_key_value_metadata(row["metadata"])
            name = str(value.get("name") or "")
            normalized_parent = (
                str(value.get("parent_path") or "")
                if depth == 0
                else parent_path
            )
            path = str(value.get("display_path") or "") or _join_path(
                normalized_parent,
                name,
                separator,
            )
            row["path"] = path
            row["parent_path"] = normalized_parent
            row["depth"] = depth
            normalized.append(row)

            if isinstance(children, list):
                append_rows(children, path, depth + 1)
            elif children is not None:
                append_rows([children], path, depth + 1)

    append_rows(entries, "", 0)
    summary = {
        key: value
        for key, value in payload.items()
        if key != "entries"
    }
    summary["root_entries"] = len(entries)
    summary["child_entries"] = max(0, len(normalized) - len(entries))
    visible_columns = definition.get("default_visible_columns")
    summary["visible_columns"] = (
        list(visible_columns) if isinstance(visible_columns, list) else []
    )
    return _build_result(
        kind="custom_browser",
        response_id=response_id,
        summary=summary,
        items=normalized,
        raw_size_bytes=raw_size,
    )


def _process_result(
    payload: list[Any],
    response_id: int,
    raw_size: int,
) -> dict[str, Any]:
    items = [
        dict(item) if isinstance(item, dict) else {"value": item}
        for item in payload
    ]
    fields = sorted(
        {
            str(key)
            for item in payload
            if isinstance(item, dict)
            for key in item
        }
    )
    return _build_result(
        kind="process_list",
        response_id=response_id,
        summary={"process_count": len(payload), "fields": fields},
        items=items,
        raw_size_bytes=raw_size,
    )


def _file_browser_result(
    payload: dict[str, Any],
    response_id: int,
    raw_size: int,
) -> dict[str, Any]:
    files = payload.get("files")
    if not isinstance(files, list):
        files = []
    normalized = [
        dict(item) if isinstance(item, dict) else {"value": item}
        for item in files
    ]
    parent = str(payload.get("parent_path") or "")
    name = str(payload.get("name") or "")
    summary = {
        key: value
        for key, value in payload.items()
        if key != "files"
    }
    summary["path"] = _join_path(parent, name, "\\")
    summary["file_count"] = sum(
        1
        for item in files
        if isinstance(item, dict) and bool(item.get("is_file"))
    )
    summary["directory_count"] = sum(
        1
        for item in files
        if isinstance(item, dict) and not bool(item.get("is_file"))
    )
    return _build_result(
        kind="file_browser",
        response_id=response_id,
        summary=summary,
        items=normalized,
        raw_size_bytes=raw_size,
    )


def normalize_structured_output(
    text: str,
    response_id: int,
    command_name: str,
    browser_definitions: Iterable[dict[str, Any]] = (),
) -> dict[str, Any] | None:
    """Return a lossless normalized result for a recognized response shape."""

    try:
        payload = json.loads(text)
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    raw_size = len(text.encode("utf-8", errors="replace"))
    if isinstance(payload, dict):
        if isinstance(payload.get("browser_name"), str) and isinstance(
            payload.get("entries"),
            list,
        ):
            return _custom_browser_result(
                payload,
                response_id,
                browser_definitions,
                raw_size,
            )
        if isinstance(payload.get("files"), list) and {
            "host",
            "parent_path",
            "name",
        }.issubset(payload):
            return _file_browser_result(payload, response_id, raw_size)
    if isinstance(payload, list):
        is_process_list = command_name == "ps" or (
            bool(payload)
            and all(
                isinstance(item, dict) and "process_id" in item
                for item in payload
            )
        )
        if is_process_list:
            return _process_result(payload, response_id, raw_size)
    return None


def merge_structured_results(
    results: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Merge every normalized item across response chunks without data loss."""

    merged: dict[tuple[str, str, str], dict[str, Any]] = {}
    order: list[tuple[str, str, str]] = []
    for original in results:
        result = copy.deepcopy(original)
        summary = result["summary"]
        if result["kind"] == "file_browser":
            key = (
                result["kind"],
                str(summary.get("host") or ""),
                str(summary.get("path") or ""),
            )
        else:
            key = (
                result["kind"],
                str(summary.get("browser_name") or ""),
                str(summary.get("host") or ""),
            )
        if key not in merged:
            merged[key] = result
            order.append(key)
            continue

        current = merged[key]
        current["source_response_ids"].extend(result["source_response_ids"])
        current["raw_size_bytes"] += result["raw_size_bytes"]
        current["items"].extend(result["items"])
        current["summary"]["source_responses"] = len(
            current["source_response_ids"]
        )
        for count_key in (
            "process_count",
            "file_count",
            "directory_count",
            "root_entries",
            "child_entries",
        ):
            if count_key in current["summary"] or count_key in summary:
                current["summary"][count_key] = int(
                    current["summary"].get(count_key) or 0
                ) + int(summary.get(count_key) or 0)

    complete = [merged[key] for key in order]
    for result in complete:
        total = len(result["items"])
        result.update(
            {
                "total_items": total,
                "offset": 0,
                "returned_items": total,
                "omitted_items": 0,
                "remaining_items": 0,
                "next_offset": None,
                "truncated": False,
            }
        )
    return complete


def paginate_structured_results(
    results: Iterable[dict[str, Any]],
    offset: int = 0,
    limit: int = DEFAULT_STRUCTURED_PAGE_SIZE,
) -> list[dict[str, Any]]:
    """Return a bounded page while retaining metadata needed to recover all items."""

    if offset < 0:
        raise ValueError("offset cannot be negative")
    if limit < 1 or limit > MAX_STRUCTURED_PAGE_SIZE:
        raise ValueError(
            f"limit must be between 1 and {MAX_STRUCTURED_PAGE_SIZE}"
        )

    pages: list[dict[str, Any]] = []
    for original in results:
        page = copy.deepcopy(original)
        complete_items = page["items"]
        total = len(complete_items)
        page_items = complete_items[offset : offset + limit]
        returned = len(page_items)
        remaining = max(0, total - (offset + returned))
        page["items"] = page_items
        page["total_items"] = total
        page["offset"] = offset
        page["returned_items"] = returned
        page["omitted_items"] = max(0, total - returned)
        page["remaining_items"] = remaining
        page["next_offset"] = offset + returned if remaining > 0 else None
        page["truncated"] = total > returned
        pages.append(page)
    return pages
