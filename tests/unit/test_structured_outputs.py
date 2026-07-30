import json

import pytest

from mythicmcp.structured_outputs import (
    DEFAULT_STRUCTURED_PAGE_SIZE,
    MAX_STRUCTURED_PAGE_SIZE,
    merge_structured_results,
    normalize_structured_output,
    paginate_structured_results,
)


def test_plain_text_is_not_normalized() -> None:
    assert normalize_structured_output("hello", 1, "shell") is None
    assert normalize_structured_output('{"message":"hello"}', 1, "shell") is None


def test_custom_browser_is_lossless_and_flattens_key_value_metadata() -> None:
    long_value = "x" * 400
    nested_value = {"levels": [{"name": "one"}, {"name": "two"}]}
    metadata = [
        {"Key": "DistinguishedName", "Value": "DC=ludus,DC=domain"},
        {"Key": "objectclass", "Value": "top"},
        {"Key": "objectclass", "Value": "domainDNS"},
        {"Key": "long", "Value": long_value},
        {"Key": "nested", "Value": nested_value},
        *[
            {"Key": f"extra-{index:02d}", "Value": index}
            for index in range(10)
        ],
    ]
    payload = {
        "browser_name": "ldap_browser",
        "host": "DC=ludus,DC=domain",
        "set_as_user_output": True,
        "wrapper_metadata": {"complete": True},
        "entries": [
            {
                "name": "DC=ludus",
                "parent_path": "DC=domain",
                "custom_root_field": {"preserved": True},
                "metadata": metadata,
                "children": [
                    {
                        "name": "child",
                        "custom_child_field": [1, 2, 3],
                        "metadata": {"unchanged": {"deep": [1, 2, 3]}},
                    },
                    "unexpected-child",
                ],
            }
        ],
    }

    result = normalize_structured_output(
        json.dumps(payload),
        20,
        "ldap_query",
        [
            {
                "name": "ldap_browser",
                "separator": "\\",
                "default_visible_columns": ["DistinguishedName"],
                "columns": [{"key": "value"}],
            }
        ],
    )

    assert result is not None
    assert result["kind"] == "custom_browser"
    assert result["returned_items"] == result["total_items"] == 3
    assert result["omitted_items"] == 0
    assert result["truncated"] is False
    assert result["summary"]["set_as_user_output"] is True
    assert result["summary"]["wrapper_metadata"] == {"complete": True}
    assert result["summary"]["root_entries"] == 1
    assert result["summary"]["child_entries"] == 2
    root, child, malformed = result["items"]
    assert "children" not in root
    assert root["custom_root_field"] == {"preserved": True}
    assert root["path"] == "DC=domain\\DC=ludus"
    assert root["depth"] == 0
    assert root["metadata"]["objectclass"] == ["top", "domainDNS"]
    assert root["metadata"]["long"] == long_value
    assert root["metadata"]["nested"] == nested_value
    assert len(root["metadata"]) == 14
    assert child["custom_child_field"] == [1, 2, 3]
    assert child["metadata"] == {"unchanged": {"deep": [1, 2, 3]}}
    assert child["parent_path"] == root["path"]
    assert child["depth"] == 1
    assert malformed == {
        "value": "unexpected-child",
        "path": root["path"],
        "parent_path": root["path"],
        "depth": 1,
    }


def test_wrapped_key_value_metadata_and_malformed_metadata_are_preserved() -> None:
    wrapped = normalize_structured_output(
        json.dumps(
            {
                "browser_name": "registry_browser",
                "host": "WORKSTATION",
                "entries": [
                    {
                        "name": "TEMP",
                        "metadata": {
                            "value": [
                                {"Key": "type", "Value": "REG_SZ"},
                                {"Key": "value", "Value": "C:\\Temp"},
                            ]
                        },
                    }
                ],
            }
        ),
        21,
        "reg_query",
    )
    malformed_metadata = [
        {"Key": "name", "Value": "expected"},
        {"Key": "unexpected"},
    ]
    malformed = normalize_structured_output(
        json.dumps(
            {
                "browser_name": "custom",
                "host": "host",
                "entries": [
                    {"name": "entry", "metadata": malformed_metadata}
                ],
            }
        ),
        22,
        "custom",
    )

    assert wrapped is not None
    assert wrapped["items"][0]["metadata"] == {
        "type": "REG_SZ",
        "value": "C:\\Temp",
    }
    assert malformed is not None
    assert malformed["items"][0]["metadata"] == malformed_metadata


def test_process_results_are_lossless_and_recoverable_across_pages() -> None:
    long_command = "a" * 350
    processes = [
        {
            "process_id": index,
            "parent_process_id": 1,
            "name": f"process-{index}.exe",
            "company_name": "preserved",
            "command_line": long_command,
            "nested": {"signers": ["one", "two", "three"]},
        }
        for index in range(32)
    ]
    processes.append("unexpected-process-entry")
    normalized = normalize_structured_output(
        json.dumps(processes),
        23,
        "ps",
    )

    assert normalized is not None
    assert normalized["total_items"] == 33
    assert normalized["returned_items"] == 33
    assert normalized["omitted_items"] == 0
    assert normalized["items"][0]["company_name"] == "preserved"
    assert normalized["items"][0]["command_line"] == long_command
    assert normalized["items"][0]["nested"] == {
        "signers": ["one", "two", "three"]
    }
    assert normalized["items"][-1] == {"value": "unexpected-process-entry"}

    recovered: list[int] = []
    offset = 0
    first_page = None
    while True:
        page = paginate_structured_results([normalized], offset, 10)[0]
        if first_page is None:
            first_page = page
        recovered.extend(
            item["process_id"]
            for item in page["items"]
            if "process_id" in item
        )
        if page["next_offset"] is None:
            break
        offset = page["next_offset"]

    assert recovered == list(range(32))
    assert first_page is not None
    assert first_page["offset"] == 0
    assert first_page["returned_items"] == 10
    assert first_page["omitted_items"] == 23
    assert first_page["remaining_items"] == 23
    assert first_page["next_offset"] == 10
    assert first_page["truncated"] is True
    assert offset == 30


def test_empty_ps_result_is_still_classified() -> None:
    result = normalize_structured_output("[]", 24, "ps")

    assert result is not None
    assert result["kind"] == "process_list"
    assert result["total_items"] == 0
    assert result["returned_items"] == 0


def test_file_browser_chunks_merge_losslessly_before_paging() -> None:
    first_payload = {
        "host": "WORKSTATION",
        "parent_path": "C:\\Windows",
        "name": "Temp",
        "is_file": False,
        "success": True,
        "wrapper": {"source": "first"},
        "files": [
            {
                "name": f"file-{index}",
                "is_file": True,
                "size": index,
                "permissions": [{"account": "SYSTEM", "rights": ["all"]}],
                "extra": {"index": index},
            }
            for index in range(20)
        ],
    }
    second_payload = {
        "host": "WORKSTATION",
        "parent_path": "C:\\Windows",
        "name": "Temp",
        "is_file": False,
        "success": True,
        "files": [
            {
                "name": f"dir-{index}",
                "is_file": False,
                "size": 0,
                "custom": [index, {"nested": True}],
            }
            for index in range(10)
        ]
        + ["unexpected-file-entry"],
    }
    first = normalize_structured_output(json.dumps(first_payload), 25, "ls")
    second = normalize_structured_output(json.dumps(second_payload), 26, "ls")

    assert first is not None
    assert second is not None
    merged = merge_structured_results([first, second])

    assert len(merged) == 1
    result = merged[0]
    assert result["source_response_ids"] == [25, 26]
    assert result["summary"]["source_responses"] == 2
    assert result["summary"]["file_count"] == 20
    assert result["summary"]["directory_count"] == 10
    assert result["summary"]["wrapper"] == {"source": "first"}
    assert result["total_items"] == 31
    assert result["returned_items"] == 31
    assert result["items"][0]["permissions"] == [
        {"account": "SYSTEM", "rights": ["all"]}
    ]
    assert result["items"][20]["custom"] == [0, {"nested": True}]
    assert result["items"][-1] == {"value": "unexpected-file-entry"}

    first_page = paginate_structured_results([result])[0]
    second_page = paginate_structured_results(
        [result],
        offset=first_page["next_offset"],
    )[0]
    assert first_page["returned_items"] == DEFAULT_STRUCTURED_PAGE_SIZE
    assert first_page["next_offset"] == DEFAULT_STRUCTURED_PAGE_SIZE
    assert second_page["offset"] == DEFAULT_STRUCTURED_PAGE_SIZE
    assert second_page["returned_items"] == 6
    assert second_page["remaining_items"] == 0
    assert second_page["next_offset"] is None
    assert first_page["items"] + second_page["items"] == result["items"]


@pytest.mark.parametrize(
    ("offset", "limit", "message"),
    [
        (-1, DEFAULT_STRUCTURED_PAGE_SIZE, "offset cannot be negative"),
        (0, 0, "limit must be between"),
        (0, MAX_STRUCTURED_PAGE_SIZE + 1, "limit must be between"),
    ],
)
def test_structured_page_arguments_are_validated(
    offset: int,
    limit: int,
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        paginate_structured_results([], offset, limit)
