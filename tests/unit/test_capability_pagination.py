"""Tests for discovery paging across static and query-backed catalogs."""

from mythicmcp.capabilities import DiscoveryItem, _paged


def _items(count: int) -> list[DiscoveryItem]:
    return [
        DiscoveryItem(id=str(index), item_type="test", name=str(index))
        for index in range(count)
    ]


def test_in_memory_catalog_applies_offset() -> None:
    result = _paged("capabilities", _items(5), limit=2, offset=2)

    assert [item.id for item in result.items] == ["2", "3"]
    assert result.next_offset == 4


def test_query_backed_catalog_does_not_apply_offset_twice() -> None:
    result = _paged(
        "targets",
        _items(3),
        limit=2,
        offset=4,
        query_offset_applied=True,
    )

    assert [item.id for item in result.items] == ["0", "1"]
    assert result.next_offset == 6
