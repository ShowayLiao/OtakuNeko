"""Rich content output v2 contract tests (ADR-0049 / rich-content-v2).

The fixtures under ``docs/frontend-qa/deepseek/v3/fixtures`` are the shared
cross-stack contract: the backend parser must agree with them, keep v1 lines
untouched, and never parse fenced/indented protocol text.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from harness_core.contracts.context import InstructionComponentKind, TrustLabel
from harness_core.contracts.genui_output import GENUI_OUTPUT_PREFIX, GenuiSelectionError
from harness_core.contracts.rich_output import (
    GENUI_SUPPORTED_SPEC_VERSIONS,
    RICH_INSTRUCTION_COMPONENT_ID,
    RICH_INSTRUCTION_COMPONENT_VERSION,
    RICH_MAX_HISTORY_SUMMARY_CHARS,
    RICH_MAX_LINE_BYTES,
    RICH_MAX_SUMMARY_LENGTH,
    RICH_MEDIA_DETAIL_EXAMPLE_LINE,
    RICH_OUTPUT_EXAMPLE_LINE,
    RICH_OUTPUT_PREFIX,
    RICH_SPEC_VERSION,
    RichChoiceGroup,
    RichErrorCode,
    RichTextPart,
    build_rich_instruction,
    collect_rich_controls,
    encode_rich_document,
    genui_run_option_for,
    is_rich_line,
    iter_rich_blocks,
    parse_rich_lines,
    project_rich_history_content,
    resolve_rich_selection,
    rich_instruction_component,
    summarize_rich_block,
    supported_genui_spec_version,
    validate_rich_line,
    validate_rich_root,
)

_FIXTURES = (
    Path(__file__).resolve().parents[4] / "docs" / "frontend-qa" / "deepseek" / "v3" / "fixtures"
)


def _load_fixture(name: str) -> dict[str, Any]:
    return json.loads((_FIXTURES / name).read_text(encoding="utf-8"))


def _iter_nodes(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, dict):
        if isinstance(value.get("type"), str):
            yield value
        for item in value.values():
            yield from _iter_nodes(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_nodes(item)


def _node_types(root: dict[str, Any]) -> set[str]:
    return {node["type"] for node in _iter_nodes(root)}


def _iter_mappings(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from _iter_mappings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_mappings(item)


def _media_count(root: dict[str, Any]) -> int:
    return sum(
        1 for node in _iter_mappings(root) if {"provider", "provider_id", "media_type"} <= set(node)
    )


def _media_source_names(root: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for node in _iter_nodes(root):
        if node.get("type") == "MediaCollection":
            names.extend(item["source_name"] for item in node["items"])
        elif node.get("type") == "MediaDetail":
            names.append(node["item"]["source_name"])
    return names


def _validated_root(line: str) -> dict[str, Any]:
    result = validate_rich_line(line)
    assert result.ok, result.reason
    assert result.document is not None
    return result.document.root


_POSITIVE_CASES: list[dict[str, Any]] = _load_fixture("rich-positive.json")["cases"]
_NEGATIVE_CASES: list[dict[str, Any]] = _load_fixture("rich-negative.json")["cases"]

_TEXT_LINE = encode_rich_document({"type": "Text", "text": "前情提要"})

_INTERACTIVE_ROOT: dict[str, Any] = {
    "type": "Stack",
    "children": [
        {
            "type": "ChoiceGroup",
            "id": "genre",
            "label": "类型",
            "multiple": True,
            "options": [
                {"value": "scifi", "label": "科幻"},
                {"value": "drama", "label": "剧情"},
            ],
        },
        {
            "type": "Button",
            "label": "加入输入框",
            "action": "addSelectionToComposer",
            "sources": ["genre"],
        },
    ],
}
_INTERACTIVE_LINE = encode_rich_document(_INTERACTIVE_ROOT)

_DATE_ROOT: dict[str, Any] = {
    "type": "Stack",
    "children": [
        {
            "type": "DatePicker",
            "id": "day",
            "label": "日期",
            "defaultValue": "2024-06-01",
            "min": "2024-01-01",
            "max": "2024-12-31",
        },
        {
            "type": "Button",
            "label": "加入输入框",
            "action": "addSelectionToComposer",
            "sources": ["day"],
        },
    ],
}
_DATE_LINE = encode_rich_document(_DATE_ROOT)


# --- shared fixtures -------------------------------------------------------


@pytest.mark.parametrize("case", _POSITIVE_CASES, ids=lambda case: case["name"])
def test_positive_fixtures_are_valid(case: dict[str, Any]) -> None:
    expect = case["expect"]
    result = validate_rich_line(case["line"])
    assert result.ok, result.reason
    assert result.document is not None
    assert expect["ok"] is True
    root = result.document.root
    assert root["type"] == expect["rootType"]
    assert set(expect.get("containsTypes", ())) <= _node_types(root)
    if "mediaCount" in expect:
        assert _media_count(root) == expect["mediaCount"]
    if "mediaSourceNames" in expect:
        assert _media_source_names(root) == expect["mediaSourceNames"]
    if "rowCount" in expect:
        assert len(root["rows"]) == expect["rowCount"]
    if "interactive" in expect:
        interactive = bool(_node_types(root) & {"ChoiceGroup", "DatePicker", "Button"})
        assert interactive is expect["interactive"]


@pytest.mark.parametrize("case", _NEGATIVE_CASES, ids=lambda case: case["name"])
def test_negative_fixtures_return_expected_error(case: dict[str, Any]) -> None:
    expected = case["expect"]["error"]
    result = validate_rich_line(case["line"])
    assert result.ok is False
    assert result.error is not None
    assert result.error.value == expected
    assert result.reason


def test_mixed_fixture_parses_two_blocks_and_keeps_prose() -> None:
    content = (_FIXTURES / "rich-mixed.md").read_text(encoding="utf-8")
    parsed = parse_rich_lines(content)
    assert [block.root["type"] for block in parsed.blocks] == ["Stack", "ComparisonTable"]
    assert [block.index for block in parsed.blocks] == [0, 1]
    assert parsed.errors == ()
    assert "这是块之前的普通 Markdown 正文" in parsed.text
    assert "卡片之后继续输出正文" in parsed.text
    for block in parsed.blocks:
        assert "不应解析" not in json.dumps(block.root, ensure_ascii=False)


# --- wire format -----------------------------------------------------------


def test_encode_round_trip_is_one_compact_protocol_line() -> None:
    root = _validated_root(_POSITIVE_CASES[0]["line"])
    line = encode_rich_document(root)
    assert line.startswith(RICH_OUTPUT_PREFIX)
    assert "\n" not in line
    payload = json.loads(line[len(RICH_OUTPUT_PREFIX) :])
    assert payload["specVersion"] == RICH_SPEC_VERSION == 2
    assert payload["root"] == root
    assert is_rich_line(line)
    assert validate_rich_line(line).ok


def test_unknown_top_level_field_is_rejected() -> None:
    payload = {"specVersion": 2, "root": {"type": "Text", "text": "x"}, "extra": 1}
    line = RICH_OUTPUT_PREFIX + json.dumps(payload, separators=(",", ":"))
    result = validate_rich_line(line)
    assert result.error is RichErrorCode.FIELD_UNKNOWN


def test_line_over_the_byte_limit_is_rejected() -> None:
    root = {"type": "Text", "text": "a" * RICH_MAX_LINE_BYTES}
    result = validate_rich_line(encode_rich_document(root))
    assert result.error is RichErrorCode.LIMIT_EXCEEDED


def test_source_name_is_derived_from_provider_only_when_omitted() -> None:
    for provider, expected in (("tmdb", "TMDB"), ("bangumi", "Bangumi"), ("local", "本地")):
        result = validate_rich_root(
            {
                "type": "MediaCollection",
                "items": [
                    {
                        "provider": provider,
                        "provider_id": "id-1",
                        "media_type": "movie",
                        "title": "示例",
                    }
                ],
            }
        )
        assert result.ok
        assert result.document is not None
        assert result.document.root["items"][0]["source_name"] == expected

    explicit = validate_rich_root(
        {
            "type": "MediaDetail",
            "item": {
                "provider": "tmdb",
                "provider_id": "603",
                "media_type": "movie",
                "title": "黑客帝国",
                "source_name": "TMDB 官方",
            },
        }
    )
    assert explicit.document is not None
    assert explicit.document.root["item"]["source_name"] == "TMDB 官方"

    for invalid in ("", "   ", None, 1):
        rejected = validate_rich_root(
            {
                "type": "MediaCollection",
                "items": [
                    {
                        "provider": "tmdb",
                        "provider_id": "603",
                        "media_type": "movie",
                        "title": "黑客帝国",
                        "source_name": invalid,
                    }
                ],
            }
        )
        assert rejected.error is RichErrorCode.FIELD_INVALID


def test_trailing_characters_after_complete_root_object_are_discarded() -> None:
    valid_root = {
        "type": "MediaCollection",
        "items": [
            {"provider": "tmdb", "provider_id": "603", "media_type": "movie", "title": "黑客帝国"}
        ],
    }
    baseline = encode_rich_document(valid_root)
    for suffix in ("}", "}}", " trailing text", ' {"ignored":true}', "\t,note"):
        result = validate_rich_line(baseline + suffix)
        assert result.ok, result.reason
        assert result.document is not None
        assert result.document.root["items"][0]["source_name"] == "TMDB"
        assert _media_count(result.document.root) == 1


def test_movie_episodes_are_normalized_away_while_tv_and_anime_keep_them() -> None:
    def collection(media_type: str, episodes: Any) -> dict[str, Any]:
        return {
            "type": "MediaCollection",
            "items": [
                {
                    "provider": "bangumi",
                    "provider_id": "604826",
                    "media_type": media_type,
                    "title": "超辉夜姬！",
                    "episodes": episodes,
                }
            ],
        }

    movie = validate_rich_root(collection("movie", 1))
    assert movie.ok, movie.reason
    assert movie.document is not None
    assert "episodes" not in movie.document.root["items"][0]

    for media_type, episodes in (("tv", 12), ("anime", 13)):
        keep = validate_rich_root(collection(media_type, episodes))
        assert keep.ok, keep.reason
        assert keep.document is not None
        assert keep.document.root["items"][0]["episodes"] == episodes

    for invalid in (0, 5001, True, "1", 1.5):
        for media_type in ("movie", "tv"):
            rejected = validate_rich_root(collection(media_type, invalid))
            assert rejected.ok is False
            assert rejected.error is RichErrorCode.FIELD_INVALID


def test_trailing_rule_does_not_repair_malformed_or_invalid_roots() -> None:
    truncated = f'{RICH_OUTPUT_PREFIX}{{"specVersion":2,"root":{{"type":"Text","text":"未结束'
    assert validate_rich_line(truncated).error is RichErrorCode.INVALID_JSON
    missing_close = (
        f'{RICH_OUTPUT_PREFIX}{{"specVersion":2,"root":{{"type":"Text","text":"x"}} trailing'
    )
    assert validate_rich_line(missing_close).error is RichErrorCode.INVALID_JSON
    unknown_field = (
        f"{RICH_OUTPUT_PREFIX}"
        '{"specVersion":2,"root":{"type":"Text","text":"x","html":"<b>x</b>"}}}'
    )
    assert validate_rich_line(unknown_field).error is RichErrorCode.FIELD_UNKNOWN


def test_trailing_rule_handles_braces_and_escapes_inside_strings() -> None:
    root = {"type": "Text", "text": '含 "}": 与 \\\\ 的正文'}
    baseline = encode_rich_document(root)
    result = validate_rich_line(baseline + "} extra")
    assert result.ok, result.reason
    assert result.document is not None
    assert result.document.root["text"] == root["text"]


def test_recoverable_media_line_parses_and_history_projection_hides_tail() -> None:
    baseline = encode_rich_document(
        {
            "type": "MediaCollection",
            "items": [
                {
                    "provider": "bangumi",
                    "provider_id": "400602",
                    "media_type": "anime",
                    "title": "葬送的芙莉莲",
                }
            ],
        }
    )
    line_with_tail = baseline + "} 尾部垃圾"
    content = f"前文\n{line_with_tail}\n后文"
    parsed = parse_rich_lines(content)
    assert len(parsed.blocks) == 1
    assert parsed.blocks[0].root["items"][0]["source_name"] == "Bangumi"
    assert "尾部垃圾" not in parsed.text
    projected = project_rich_history_content(content)
    assert "尾部垃圾" not in projected
    assert "[富内容：" in projected
    assert "葬送的芙莉莲" in projected


def test_shorthand_table_columns_and_rows_are_normalized() -> None:
    table = validate_rich_root(
        {
            "type": "DataTable",
            "title": "状态分布",
            "columns": ["状态", "条目数"],
            "rows": [["看完", "5"], ["想看", "3"]],
        }
    )
    assert table.document is not None
    assert table.document.root == {
        "type": "DataTable",
        "title": "状态分布",
        "columns": [
            {"key": "col1", "label": "状态"},
            {"key": "col2", "label": "条目数"},
        ],
        "rows": [{"cells": ["看完", "5"]}, {"cells": ["想看", "3"]}],
    }

    comparison = validate_rich_root(
        {
            "type": "ComparisonTable",
            "columns": ["方案", {"key": "cost", "label": "成本"}],
            "rows": [["A", "低"], {"cells": ["B", "中"], "highlight": True}],
        }
    )
    assert comparison.document is not None
    assert comparison.document.root["columns"] == [
        {"key": "col1", "label": "方案"},
        {"key": "cost", "label": "成本"},
    ]
    assert comparison.document.root["rows"] == [
        {"cells": ["A", "低"]},
        {"cells": ["B", "中"], "highlight": True},
    ]


def test_person_profile_string_facts_and_works_are_normalized() -> None:
    profile = validate_rich_root(
        {
            "type": "PersonProfile",
            "name": "示例人物",
            "facts": ["1987 年出生", {"label": "职业", "value": "导演"}, {"value": "无标签"}],
            "works": ["作品甲", {"title": "作品乙", "meta": "导演"}],
        }
    )
    assert profile.document is not None
    assert profile.document.root["facts"] == [
        {"value": "1987 年出生"},
        {"label": "职业", "value": "导演"},
        {"value": "无标签"},
    ]
    assert profile.document.root["works"] == [
        {"title": "作品甲"},
        {"title": "作品乙", "meta": "导演"},
    ]
    empty_profile = validate_rich_root(
        {"type": "PersonProfile", "name": "示例人物", "facts": [], "works": []}
    )
    assert empty_profile.document is not None
    assert empty_profile.document.root["facts"] == []
    assert empty_profile.document.root["works"] == []
    empty_knowledge = validate_rich_root({"type": "KnowledgeCard", "title": "要点", "points": []})
    assert empty_knowledge.document is not None
    assert empty_knowledge.document.root["points"] == []


def test_numeric_option_values_and_value_sources_are_normalized_to_control_ids() -> None:
    line = encode_rich_document(
        {
            "type": "Stack",
            "children": [
                {
                    "type": "ChoiceGroup",
                    "id": "next_watch",
                    "label": "看哪一部？",
                    "multiple": True,
                    "options": [
                        {"value": "604826", "label": "作品甲"},
                        {"value": "400602", "label": "作品乙"},
                    ],
                    "defaultValue": ["400602"],
                },
                {
                    "type": "DatePicker",
                    "id": "watch_date",
                    "label": "开始日期",
                    "min": "2026-12-14",
                    "max": "2027-01-31",
                },
                {
                    "type": "Button",
                    "label": "加入输入框草稿",
                    "action": "addSelectionToComposer",
                    "sources": ["604826", "400602"],
                },
            ],
        }
    )
    result = validate_rich_line(line)
    assert result.ok, result.reason
    assert result.document is not None
    root = result.document.root
    assert [option.value for option in result.document.controls["next_watch"].options] == [
        "604826",
        "400602",
    ]
    assert root["children"][0]["defaultValue"] == ["400602"]
    assert root["children"][2]["sources"] == ["next_watch"]
    assert result.document.buttons[0].sources == ("next_watch",)
    snapshot = resolve_rich_selection(
        line, block_index=0, control_id="next_watch", values=["604826"]
    )
    assert snapshot.title == "看哪一部？"
    assert snapshot.subtitle == "作品甲"


def test_no_fixed_per_answer_block_count_cap() -> None:
    line = encode_rich_document({"type": "Text", "text": "x"})
    count = 25
    invalid = RICH_OUTPUT_PREFIX + '{"specVersion":3,"root":{"type":"Text","text":"bad"}}'
    content = "\n".join([line] * count + [invalid])
    parsed = parse_rich_lines(content)
    assert len(parsed.blocks) == count
    assert [block.index for block in parsed.blocks] == list(range(count))
    assert len(parsed.errors) == 1
    assert parsed.errors[0].code is RichErrorCode.VERSION_INVALID
    assert len(parsed.parts) == count + 1
    assert parsed.parts[-1].code is RichErrorCode.VERSION_INVALID


def test_history_summary_has_total_budget_without_hiding_all_blocks() -> None:
    item = {
        "provider": "tmdb",
        "provider_id": "603",
        "media_type": "movie",
        "title": "很长的媒体标题" * 20,
        "source_name": "TMDB",
    }
    line = encode_rich_document(
        {"type": "MediaCollection", "items": [dict(item, provider_id=str(i)) for i in range(12)]}
    )
    block_summary = summarize_rich_block(validate_rich_line(line).document.root)  # type: ignore[union-attr]
    assert len(block_summary) == RICH_MAX_SUMMARY_LENGTH

    block_count = 20
    content = "前文\n" + "\n".join([line] * block_count) + "\n后文"
    projected = project_rich_history_content(content)
    projected_lines = projected.split("\n")
    assert projected_lines[0] == "前文"
    assert projected_lines[-1] == "后文"
    assert RICH_OUTPUT_PREFIX not in projected
    assert projected == project_rich_history_content(content)

    summary_lines = [text for text in projected_lines if text.startswith("[富内容：")]
    full_summaries = [text for text in summary_lines if text == block_summary]
    markers = [text for text in summary_lines if "因摘要预算省略" in text]
    assert len(markers) == 1
    assert len(full_summaries) >= 1
    assert len(full_summaries) < block_count
    assert sum(len(text) for text in summary_lines) <= RICH_MAX_HISTORY_SUMMARY_CHARS
    omitted = block_count - len(full_summaries)
    assert markers[0] == f"[富内容：另有 {omitted} 个块因摘要预算省略]"
    # All valid blocks still parse; the budget only affects model-facing history.
    assert len(parse_rich_lines("\n".join([line] * block_count)).blocks) == block_count


def test_fenced_and_indented_protocol_lines_are_not_parsed() -> None:
    line = encode_rich_document({"type": "Text", "text": "不应解析"})
    content = f"```ts\n{line}\n```\n  {line}\n{line}"
    parsed = parse_rich_lines(content)
    assert len(parsed.blocks) == 1
    assert parsed.blocks[0].root["text"] == "不应解析"
    assert line in parsed.text


def test_fence_state_machine_matches_frontend_rules() -> None:
    line = encode_rich_document({"type": "Text", "text": "围栏内示例"})
    # Four-backtick fence embedding a shorter ```js line: three backticks cannot
    # close the four-backtick fence, so the protocol line stays inert text.
    four = f"````markdown\n```js\n{line}\n```\n````\n后文"
    parsed_four = parse_rich_lines(four)
    assert parsed_four.blocks == ()
    assert parsed_four.errors == ()
    assert line in parsed_four.text
    # A ```js line inside a backtick fence carries info text and is not a closer.
    info = f"```\n```js\n{line}\n```"
    parsed_info = parse_rich_lines(info)
    assert parsed_info.blocks == ()
    assert parsed_info.errors == ()
    assert line in parsed_info.text
    # Tilde fence ignores backtick lines; mixed marker does not close it.
    tilde = f"~~~\n```\n{line}\n~~~"
    parsed_tilde = parse_rich_lines(tilde)
    assert parsed_tilde.blocks == ()
    assert line in parsed_tilde.text
    # Four-space indented backticks are an indented code example, not a fence:
    # the column-0 protocol line after it is a real block.
    indented = f"正文\n    ```\n{line}\n    ```\n"
    parsed_indented = parse_rich_lines(indented)
    assert len(parsed_indented.blocks) == 1
    assert parsed_indented.blocks[0].root["text"] == "围栏内示例"
    assert parsed_indented.errors == ()


def test_fenced_example_card_with_same_control_id_does_not_shadow_real_card() -> None:
    def card(label: str) -> str:
        return encode_rich_document(
            {
                "type": "Stack",
                "children": [
                    {
                        "type": "ChoiceGroup",
                        "id": "genre",
                        "label": label,
                        "multiple": False,
                        "options": [
                            {"value": "scifi", "label": "科幻"},
                            {"value": "drama", "label": "剧情"},
                        ],
                    },
                    {
                        "type": "Button",
                        "label": "加入",
                        "action": "addSelectionToComposer",
                        "sources": ["genre"],
                    },
                ],
            }
        )

    example_line = card("代码示例卡片")
    real_line = card("真实卡片")
    content = f"示例：\n```\n{example_line}\n```\n\n{real_line}"
    parsed = parse_rich_lines(content)
    assert len(parsed.blocks) == 1
    assert parsed.blocks[0].index == 0
    assert parsed.blocks[0].root["children"][0]["label"] == "真实卡片"
    assert parsed.blocks[0].source_line == real_line
    assert example_line in parsed.text
    snapshot = resolve_rich_selection(content, block_index=0, control_id="genre", values=["scifi"])
    assert snapshot.title == "真实卡片"
    assert snapshot.subtitle == "科幻"
    assert snapshot.projected_text == "真实卡片：科幻"


def test_disabled_parse_returns_the_original_text() -> None:
    content = f"正文\n{_INTERACTIVE_LINE}\n结尾"
    parsed = parse_rich_lines(content, enabled=False)
    assert parsed.blocks == ()
    assert parsed.parts == (RichTextPart(text=content),)
    assert parsed.text == content


def test_iter_rich_blocks_uses_protocol_order() -> None:
    content = f"{_TEXT_LINE}\n{_INTERACTIVE_LINE}"
    blocks = list(iter_rich_blocks(content))
    assert [block.index for block in blocks] == [0, 1]


# --- security limits -------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://image.tmdb.org/t/p/w500/a.jpg",
        "https://evil.example/a.jpg",
        "https://image.tmdb.org@evil.example/a.jpg",
        "https://127.0.0.1/a.jpg",
        "data:image/png;base64,AAAA",
        "javascript:alert(1)",
        "https://image.tmdb.org/" + "a" * 2048,
        "https://image.tmdb.org:8443/t/p/w500/a.jpg",
        "https://image.tmdb.org./t/p/w500/a.jpg",
        "https://image.tmdb.org.evil.example/t/p/w500/a.jpg",
        "https://evilimage.tmdb.org/t/p/w500/a.jpg",
        "https://user@cdn.image.tmdb.org/t/p/w500/a.jpg",
    ],
)
def test_unsafe_urls_are_blocked(url: str) -> None:
    result = validate_rich_root({"type": "Image", "url": url, "alt": "封面"})
    assert result.error is RichErrorCode.URL_BLOCKED


def test_allowlisted_https_image_url_is_accepted() -> None:
    result = validate_rich_root(
        {
            "type": "Image",
            "url": "https://image.tmdb.org/t/p/w500/a.jpg",
            "alt": "封面",
        }
    )
    assert result.ok


def test_url_allowlist_accepts_exact_hosts_subdomains_and_explicit_default_port() -> None:
    for url in (
        "https://image.tmdb.org/t/p/w500/a.jpg",
        "https://IMAGE.TMDB.ORG/t/p/w500/a.jpg",
        "https://cdn.image.tmdb.org/t/p/w500/a.jpg",
        "https://a.b.image.tmdb.org/t/p/w500/a.jpg",
        "https://image.tmdb.org:443/t/p/w500/a.jpg",
        "https://www.themoviedb.org/movie/603",
        "https://tmdb.themoviedb.org/movie/603",
        "https://cdn.bangumi.tv/a.jpg",
        "https://lain.bgm.tv/pic/1.jpg",
    ):
        result = validate_rich_root({"type": "Image", "url": url, "alt": "封面"})
        assert result.ok, f"{url}: {result.reason}"


# --- controls, summary and history projection ------------------------------


def test_collect_controls_exposes_choice_group_and_button() -> None:
    controls = collect_rich_controls(_INTERACTIVE_ROOT)
    control = controls.controls["genre"]
    assert isinstance(control, RichChoiceGroup)
    assert control.multiple is True
    assert [option.value for option in control.options] == ["scifi", "drama"]
    assert controls.buttons[0].sources == ("genre",)


def test_summary_is_deterministic_and_bounded() -> None:
    root = _validated_root(_POSITIVE_CASES[0]["line"])
    summary = summarize_rich_block(root)
    assert summary == summarize_rich_block(root)
    assert summary.startswith("[富内容：")
    assert len(summary) <= RICH_MAX_SUMMARY_LENGTH
    assert "黑客帝国/tmdb:603" in summary


def test_history_projection_replaces_protocol_lines_and_keeps_prose() -> None:
    content = f"开头正文\n{_INTERACTIVE_LINE}\n结尾正文"
    projected = project_rich_history_content(content)
    lines = projected.split("\n")
    assert lines[0] == "开头正文"
    assert lines[-1] == "结尾正文"
    assert RICH_OUTPUT_PREFIX not in projected
    assert "[富内容：" in projected
    assert projected == project_rich_history_content(projected)
    bad = RICH_OUTPUT_PREFIX + "{not json"
    assert project_rich_history_content(f"前\n{bad}\n后") == "前\n[富内容：无效块]\n后"
    fenced = f"```\n{_INTERACTIVE_LINE}\n```"
    assert project_rich_history_content(fenced) == fenced


def test_v1_protocol_lines_are_not_v2_parsed() -> None:
    v1_line = ':::otaku-ui-v1 {"specVersion":1,"root":{"type":"Text","text":"旧"}}'
    content = f"正文\n{v1_line}"
    parsed = parse_rich_lines(content)
    assert parsed.blocks == ()
    assert v1_line in parsed.text
    assert project_rich_history_content(content) == content
    assert GENUI_OUTPUT_PREFIX != RICH_OUTPUT_PREFIX


# --- ui_selection resolution ----------------------------------------------


def test_resolve_rich_selection_uses_v2_block_indices() -> None:
    content = f"{_TEXT_LINE}\n{_INTERACTIVE_LINE}"
    snapshot = resolve_rich_selection(
        content, block_index=1, control_id="genre", values=["scifi", "drama"]
    )
    assert snapshot.title == "类型"
    assert snapshot.subtitle == "科幻、剧情"
    assert snapshot.projected_text == "类型：科幻、剧情"


def test_resolve_rich_selection_rejects_bad_targets() -> None:
    content = f"{_TEXT_LINE}\n{_INTERACTIVE_LINE}"
    cases: list[dict[str, Any]] = [
        {"block_index": 0, "control_id": "genre", "values": ["scifi"], "code": "control_id"},
        {"block_index": 5, "control_id": "genre", "values": ["scifi"], "code": "block_index"},
        {"block_index": 1, "control_id": "other", "values": ["scifi"], "code": "control_id"},
        {"block_index": 1, "control_id": "genre", "values": [], "code": "values"},
        {"block_index": 1, "control_id": "genre", "values": ["action"], "code": "values"},
    ]
    for case in cases:
        with pytest.raises(GenuiSelectionError) as raised:
            resolve_rich_selection(
                content,
                block_index=case["block_index"],
                control_id=case["control_id"],
                values=case["values"],
            )
        assert raised.value.args[0] == case["code"]


def test_resolve_rich_selection_supports_date_picker() -> None:
    snapshot = resolve_rich_selection(
        _DATE_LINE, block_index=0, control_id="day", values=["2024-06-15"]
    )
    assert snapshot.title == "日期"
    assert snapshot.projected_text == "日期：2024-06-15"
    with pytest.raises(GenuiSelectionError) as raised:
        resolve_rich_selection(_DATE_LINE, block_index=0, control_id="day", values=["2023-12-31"])
    assert raised.value.args[0] == "values"


# --- instruction and run options ------------------------------------------


def test_instruction_component_is_trusted_extension_protocol() -> None:
    component = rich_instruction_component()
    assert component.component_id == RICH_INSTRUCTION_COMPONENT_ID
    assert component.version == RICH_INSTRUCTION_COMPONENT_VERSION
    assert component.kind is InstructionComponentKind.EXTENSION_PROTOCOL
    assert component.trust is TrustLabel.TRUSTED_INSTRUCTION
    content = build_rich_instruction()
    assert content == component.content
    assert RICH_OUTPUT_PREFIX in content
    assert "tmdb_search" in content
    assert "addSelectionToComposer" in content
    assert validate_rich_line(RICH_OUTPUT_EXAMPLE_LINE).ok
    assert validate_rich_line(RICH_MEDIA_DETAIL_EXAMPLE_LINE).ok
    assert RICH_OUTPUT_EXAMPLE_LINE.startswith(RICH_OUTPUT_PREFIX)
    assert RICH_MEDIA_DETAIL_EXAMPLE_LINE.startswith(RICH_OUTPUT_PREFIX)
    assert RICH_OUTPUT_EXAMPLE_LINE in content
    assert RICH_MEDIA_DETAIL_EXAMPLE_LINE in content
    collection_doc = validate_rich_line(RICH_OUTPUT_EXAMPLE_LINE).document
    detail_doc = validate_rich_line(RICH_MEDIA_DETAIL_EXAMPLE_LINE).document
    assert collection_doc is not None and detail_doc is not None
    assert collection_doc.root["type"] == "MediaCollection"
    assert collection_doc.root["items"][0]["source_name"]
    assert detail_doc.root["type"] == "MediaDetail"
    assert detail_doc.root["item"]["source_name"]
    assert "媒体卡片最多 6 项、字段尽量简短，超过 6 项改用纯文本列表" in content
    assert "尾部禁止多余字符" in content
    assert "每个协议行必须只输出一个完整 JSON 对象" in content
    assert "columns 1-8[{key,label}]" in content
    assert "MediaDetail{item,sections?≤8}" in content
    assert "facts?≤10[{label?,value}]" in content
    assert "works?≤10[{title,meta?}]" in content
    assert "KnowledgeCard{title,summary?,points?≤8(每条≤200)[文本],source?}" in content
    assert "Stats{items 1-6}" in content
    assert "host 只能是下列域或其子域" in content
    assert "Timeline{title?,items 1-12[{date?,title,description?}]}" in content
    assert "ProcessSteps{title?,steps 1-12[{title,description?}]}" in content
    assert "Timeline.items 与 ProcessSteps.steps 也可用字符串数组" in content
    assert "不能写选项 value" in content
    assert "movie/book/manga/game/music 必须完全省略" in content
    assert "一条回答可包含多个块，不设固定块数上限" in content
    assert "每答 ≤6 块" not in content
    assert "一条回答最多 6 块" not in content
    assert component.version == "6"


def test_knowledge_card_points_boundary_and_instruction_discloses_limit() -> None:
    eight = validate_rich_root(
        {"type": "KnowledgeCard", "title": "要点", "points": [f"要点{index}" for index in range(8)]}
    )
    assert eight.ok, eight.reason
    nine = validate_rich_root(
        {"type": "KnowledgeCard", "title": "要点", "points": [f"要点{index}" for index in range(9)]}
    )
    assert nine.error is RichErrorCode.LIMIT_EXCEEDED
    overlong = validate_rich_root({"type": "KnowledgeCard", "title": "要点", "points": ["x" * 201]})
    assert overlong.error is RichErrorCode.FIELD_INVALID
    content = build_rich_instruction()
    assert "KnowledgeCard{title,summary?,points?≤8(每条≤200)[文本],source?}" in content


def test_supported_spec_versions_and_run_options() -> None:
    assert GENUI_SUPPORTED_SPEC_VERSIONS == (1, 2)
    assert supported_genui_spec_version({}) is None
    assert supported_genui_spec_version({"genui": {"spec_version": 1}}) == 1
    assert supported_genui_spec_version({"genui": {"spec_version": 2}}) == 2
    for bad in (
        {"genui": {"spec_version": 3}},
        {"genui": {"spec_version": True}},
        {"genui": {"spec_version": 1, "extra": 1}},
        {"genui": {"spec_version": "2"}},
        {"genui": "v2"},
    ):
        with pytest.raises(ValueError):
            supported_genui_spec_version(bad)
    assert genui_run_option_for(1) == {"genui": {"spec_version": 1}}
    assert genui_run_option_for(2) == {"genui": {"spec_version": 2}}
    with pytest.raises(ValueError):
        genui_run_option_for(3)
