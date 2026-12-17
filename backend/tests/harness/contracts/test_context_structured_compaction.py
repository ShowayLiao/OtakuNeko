"""Structured extraction preserves JSON shape and identifiers instead of byte slicing."""

import json

from harness_core.context.compaction import (
    DeterministicCompactor,
    extractive_summary,
    structured_summary,
)


def test_json_list_is_compacted_by_keeping_the_head_and_marking_the_rest() -> None:
    payload = {
        "endpoint": "get_person_subjects",
        "data": [
            {"id": index, "name": f"person {index}", "summary": "s" * 200} for index in range(120)
        ],
    }
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    summary = structured_summary(text)

    assert summary is not None
    parsed = json.loads(summary)
    assert parsed["endpoint"] == "get_person_subjects"
    assert len(parsed["data"]) == 26
    assert parsed["data"][0]["id"] == 0
    assert parsed["data"][25] == "... 95 more items omitted ..."
    assert len(summary.encode("utf-8")) < len(text.encode("utf-8"))


def test_nested_json_string_is_compacted_in_place() -> None:
    inner = {"data": [{"id": index} for index in range(120)]}
    text = json.dumps(
        {"role": "tool", "content": json.dumps(inner, separators=(",", ":"))},
        separators=(",", ":"),
    )

    summary = extractive_summary(text)

    parsed = json.loads(summary)
    assert isinstance(parsed["content"], str)
    assert "more items omitted" in parsed["content"]
    assert len(summary) < len(text)


def test_plain_text_keeps_the_existing_head_tail_extraction() -> None:
    text = "a" * 96 + "b" * 200

    summary = extractive_summary(text)

    assert summary.startswith("a" * 96)
    assert "[...lossy extract...]" in summary
    assert summary.endswith(text[-64:])


def test_structured_summary_only_applies_to_long_json_payloads() -> None:
    assert structured_summary("plain text needs no structure") is None
    assert structured_summary('{"a": 1}') is None
    assert structured_summary('{"a": 1, "b": [' + "1," * 30 + "]}") is None


def test_compactor_keeps_original_when_summary_is_not_smaller() -> None:
    compactor = DeterministicCompactor()

    assert compactor.policy_version == "extractive-v1"
    assert compactor.compact("[1,2,3]") == "[1,2,3]"
    assert compactor.compact("short") == "short"
