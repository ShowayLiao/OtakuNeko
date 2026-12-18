"""GenUI v1 输出协议契约测试（ADR-0048 / genui-interactive-output-v1）。

覆盖：协议行识别、正负例 fixture、正文保留、块序号规则、超限、UTF-8 行限、
选择快照重校验、versioned 指令组件、per-Run 启用事实与历史投影。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from harness_core.contracts.context import InstructionComponentKind
from harness_core.contracts.genui_output import (
    GENUI_INSTRUCTION_COMPONENT_ID,
    GENUI_INSTRUCTION_COMPONENT_VERSION,
    GENUI_MAX_BLOCKS_PER_ANSWER,
    GENUI_MAX_OPTIONS,
    GENUI_MAX_SELECTION_VALUES,
    GENUI_OUTPUT_INSTRUCTION,
    GENUI_OUTPUT_PREFIX,
    GENUI_RUN_OPTION_KEY,
    GENUI_SPEC_VERSION,
    GenuiErrorCode,
    GenuiSelectionError,
    describe_genui_blocks,
    genui_instruction_component,
    genui_run_option,
    genui_spec_version_from_run_options,
    is_genui_line,
    is_valid_genui_date,
    parse_genui_answer,
    project_genui_history_content,
    resolve_genui_selection,
    validate_genui_line,
)

REPO_ROOT = Path(__file__).resolve().parents[4]
DOC_CASES = (
    REPO_ROOT / "docs" / "frontend-qa" / "deepseek" / "v2" / "fixtures" / "genui-output-cases.json"
)


def _line(payload: dict[str, Any]) -> str:
    return GENUI_OUTPUT_PREFIX + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _stack(*children: dict[str, Any]) -> dict[str, Any]:
    return {"specVersion": 1, "root": {"type": "Stack", "children": list(children)}}


GENRE_BLOCK = _stack(
    {"type": "Heading", "text": "先确认偏好", "level": 3},
    {
        "type": "ChoiceGroup",
        "id": "genre",
        "label": "电影类型",
        "multiple": True,
        "options": [
            {"value": "mystery", "label": "悬疑"},
            {"value": "scifi", "label": "科幻"},
            {"value": "comedy", "label": "喜剧"},
        ],
    },
    {
        "type": "Button",
        "label": "加入输入框",
        "action": "addSelectionToComposer",
        "sources": ["genre"],
    },
)
DAY_BLOCK = _stack(
    {
        "type": "DatePicker",
        "id": "day",
        "label": "观影日期",
        "min": "2027-01-01",
        "max": "2027-01-31",
    },
    {
        "type": "Button",
        "label": "加入输入框",
        "action": "addSelectionToComposer",
        "sources": ["day"],
    },
)


def _doc_cases() -> dict[str, Any]:
    if not DOC_CASES.is_file():
        pytest.skip("genui-output-cases.json missing")
    return json.loads(DOC_CASES.read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", _doc_cases()["positive"], ids=lambda case: case["name"])
def test_documented_positive_cases_produce_expected_blocks(case: dict[str, Any]) -> None:
    body = "\n".join(case["lines"]) if "lines" in case else case["line"]
    parsed = parse_genui_answer(body)
    assert not parsed.errors
    assert len(parsed.blocks) == case["blocks"]
    assert [block.index for block in parsed.blocks] == list(range(case["blocks"]))
    assert GENUI_OUTPUT_PREFIX not in parsed.text


@pytest.mark.parametrize("case", _doc_cases()["negative"], ids=lambda case: case["name"])
def test_documented_negative_cases_are_rejected(case: dict[str, Any]) -> None:
    result = validate_genui_line(case["line"])
    assert result.block is None
    assert result.error is not None
    assert result.error.value == case["error"]
    parsed = parse_genui_answer(case["line"])
    assert not parsed.blocks
    assert [error.code.value for error in parsed.errors] == [case["error"]]


def test_choice_block_validates_and_indexes_controls() -> None:
    result = validate_genui_line(_line(GENRE_BLOCK))
    assert result.ok and result.block is not None
    assert result.block.index == -1  # 单行校验不分配块序号；整答解析时才按顺序编号
    assert set(result.block.controls) == {"genre"}
    assert result.block.buttons[0].sources == ("genre",)
    parsed = parse_genui_answer(_line(GENRE_BLOCK))
    assert parsed.blocks[0].index == 0


def test_two_blocks_keep_display_order_and_body_stays_complete() -> None:
    body = (
        "先选喜欢的类型。\n"
        + _line(GENRE_BLOCK)
        + "\n可以再选一天。\n"
        + _line(DAY_BLOCK)
        + "\n尾文"
    )
    parsed = parse_genui_answer(body)
    assert [block.index for block in parsed.blocks] == [0, 1]
    assert not parsed.errors
    assert parsed.text == "先选喜欢的类型。\n可以再选一天。\n尾文"


def test_rejected_line_is_reported_without_stealing_the_next_block_index() -> None:
    bad = _line({"specVersion": 2, "root": {"type": "Stack", "children": []}})
    body = "前文\n" + _line(GENRE_BLOCK) + "\n中间\n" + bad + "\n后文\n" + _line(DAY_BLOCK)
    parsed = parse_genui_answer(body)
    assert [block.index for block in parsed.blocks] == [0, 1]
    assert [(error.line_number, error.code) for error in parsed.errors] == [
        (4, GenuiErrorCode.UNSUPPORTED_SPEC_VERSION)
    ]
    assert (
        "中间" in parsed.text and "后文" in parsed.text and GENUI_OUTPUT_PREFIX not in parsed.text
    )


def test_fenced_and_indented_protocol_lines_stay_plain_text() -> None:
    payload = _line(GENRE_BLOCK)
    body = "示例：\n```\n" + payload + "\n```\n\n    " + payload
    parsed = parse_genui_answer(body)
    assert not parsed.blocks
    assert parsed.text == body
    assert payload in parsed.text
    assert not is_genui_line("  " + payload)
    assert is_genui_line(payload)


def _fence_card(title: str, value: str) -> str:
    return _line(
        _stack(
            {"type": "Heading", "text": title},
            {
                "type": "ChoiceGroup",
                "id": "genre",
                "label": "类型",
                "multiple": False,
                "options": [{"value": value, "label": "选项"}],
            },
            {
                "type": "Button",
                "label": "加入输入框",
                "action": "addSelectionToComposer",
                "sources": ["genre"],
            },
        )
    )


def test_v1_indented_closing_fence_does_not_parse_code_example_or_lose_real_card() -> None:
    # CommonMark: a four-space indented fence line is code content, not a
    # closing fence. The later unindented fence closes the block; only the
    # real card after it may occupy block index 0.
    example = _fence_card("Example", "example")
    real = _fence_card("Real", "real")
    body = "```\n" + example + "\n    ```\n```\n" + real
    parsed = parse_genui_answer(body)
    assert len(parsed.blocks) == 1
    assert parsed.blocks[0].index == 0
    assert parsed.blocks[0].root["children"][0]["text"] == "Real"
    snapshot = resolve_genui_selection(body, block_index=0, control_id="genre", values=["real"])
    assert snapshot.title == "类型"
    assert snapshot.subtitle == "选项"
    with pytest.raises(GenuiSelectionError):
        resolve_genui_selection(body, block_index=0, control_id="genre", values=["example"])


def test_v1_tab_indented_fence_is_not_an_opener_and_protocol_line_stays_parseable() -> None:
    example = _fence_card("Example", "example")
    body = "\t```\n" + example + "\n"
    parsed = parse_genui_answer(body)
    assert len(parsed.blocks) == 1
    assert parsed.blocks[0].root["children"][0]["text"] == "Example"


def test_v1_longer_fence_with_inner_backticks_keeps_example_inert() -> None:
    example = _fence_card("Example", "example")
    real = _fence_card("Real", "real")
    body = "````markdown\n```js\nconst x = 1;\n" + example + "\n````\n" + real
    parsed = parse_genui_answer(body)
    assert [block.root["children"][0]["text"] for block in parsed.blocks] == ["Real"]


def test_more_than_six_blocks_are_ignored_after_the_limit() -> None:
    body = "\n".join(
        _line(_stack({"type": "Text", "text": f"block-{index}"})) for index in range(7)
    )
    parsed = parse_genui_answer(body)
    assert len(parsed.blocks) == GENUI_MAX_BLOCKS_PER_ANSWER == 6
    assert not parsed.errors


def test_utf8_line_limit_counts_bytes_not_code_points() -> None:
    line = GENUI_OUTPUT_PREFIX + "中" * 6000
    assert len(line) < 16384 < len(line.encode("utf-8"))
    result = validate_genui_line(line)
    assert result.error is GenuiErrorCode.LINE_TOO_LONG


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (
            _stack(
                *(
                    {
                        "type": "Grid",
                        "columns": 2,
                        "children": [{"type": "Text", "text": "x"} for _ in range(5)],
                    }
                    for _ in range(12)
                )
            ),
            GenuiErrorCode.MAX_NODES_EXCEEDED,
        ),
        (_stack(*([{"type": "Text", "text": "x"}] * 13)), GenuiErrorCode.MAX_CHILDREN_EXCEEDED),
        (
            _stack(
                {
                    "type": "ChoiceGroup",
                    "id": "c",
                    "multiple": False,
                    "options": [
                        {"value": f"v{index}", "label": f"l{index}"}
                        for index in range(GENUI_MAX_OPTIONS + 1)
                    ],
                }
            ),
            GenuiErrorCode.MAX_OPTIONS_EXCEEDED,
        ),
        (_stack({"type": "Text", "text": "x", "tone": "danger"}), GenuiErrorCode.INVALID_VALUE),
        (_stack({"type": "Text", "text": "x"}, {"type": "Row"}), GenuiErrorCode.INVALID_VALUE),
        (
            _stack(
                {"type": "DatePicker", "id": "d", "defaultValue": "2027-02-29"},
                {
                    "type": "Button",
                    "label": "加入",
                    "action": "addSelectionToComposer",
                    "sources": ["d"],
                },
            ),
            GenuiErrorCode.INVALID_DATE,
        ),
        (
            _stack(
                {
                    "type": "Button",
                    "label": "加入",
                    "action": "addSelectionToComposer",
                    "sources": [],
                }
            ),
            GenuiErrorCode.INVALID_VALUE,
        ),
    ],
)
def test_structural_limits_reject_whole_line(
    payload: dict[str, Any], expected: GenuiErrorCode
) -> None:
    result = validate_genui_line(_line(payload))
    assert result.block is None
    assert result.error is expected


@pytest.mark.parametrize(
    "payload",
    [
        _stack({"type": "Heading", "text": "<script>alert(1)</script>"}),
        _stack({"type": "Heading", "text": "<ScRiPt>alert(1)</sCrIpT>"}),
        _stack({"type": "Text", "text": "<img src=x onerror=alert(1)>"}),
        _stack({"type": "Text", "text": "<b>bold</b>"}),
        _stack({"type": "Heading", "text": "a\x00b"}),
        _stack({"type": "Heading", "text": "a\x1b[31mb"}),
        _stack({"type": "Text", "text": "a\nb"}),
        _stack({"type": "Text", "text": "a\tb"}),
        _stack({"type": "Text", "text": "a\x7fb"}),
        _stack({"type": "Text", "text": "   "}),
        _stack({"type": "Text", "text": "\t\n"}),
        _stack(
            {
                "type": "ChoiceGroup",
                "id": "c",
                "label": "<b>选</b>",
                "multiple": False,
                "options": [{"value": "a", "label": "A"}],
            }
        ),
        _stack(
            {
                "type": "ChoiceGroup",
                "id": "c",
                "multiple": False,
                "options": [{"value": "a", "label": "<script>x</script>"}],
            }
        ),
        _stack({"type": "DatePicker", "id": "day", "label": "\x00"}),
        _stack(
            {
                "type": "ChoiceGroup",
                "id": "c",
                "multiple": False,
                "options": [{"value": "a", "label": "A"}],
            },
            {
                "type": "Button",
                "label": "<b>加入</b>",
                "action": "addSelectionToComposer",
                "sources": ["c"],
            },
        ),
    ],
)
def test_unsafe_or_blank_text_is_rejected_with_invalid_value(payload: dict[str, Any]) -> None:
    result = validate_genui_line(_line(payload))
    assert result.block is None
    assert result.error is GenuiErrorCode.INVALID_VALUE


def test_comparison_text_with_angle_brackets_and_whitespace_is_preserved() -> None:
    payload = _stack(
        {"type": "Heading", "text": "a < b and c > d"},
        {"type": "Text", "text": "  保留 首尾空格  "},
        {
            "type": "ChoiceGroup",
            "id": "c",
            "label": "选 a < b 还是 a > b",
            "multiple": False,
            "options": [
                {"value": "a", "label": "a < b"},
                {"value": "b", "label": "x > y"},
            ],
        },
        {"type": "DatePicker", "id": "day", "label": "日期"},
        {
            "type": "Button",
            "label": "加入 a < b",
            "action": "addSelectionToComposer",
            "sources": ["c", "day"],
        },
    )
    result = validate_genui_line(_line(payload))
    assert result.ok, result.error
    assert result.block is not None
    children = result.block.root["children"]
    assert children[0]["text"] == "a < b and c > d"
    assert children[1]["text"] == "  保留 首尾空格  "
    assert children[2]["label"] == "选 a < b 还是 a > b"
    assert children[2]["options"][0]["label"] == "a < b"
    assert children[3]["label"] == "日期"
    assert children[4]["label"] == "加入 a < b"


def test_calendar_dates_must_be_real() -> None:
    assert is_valid_genui_date("2028-02-29")
    assert not is_valid_genui_date("2027-02-29")
    assert not is_valid_genui_date("2027-1-1")
    assert not is_valid_genui_date(20270101)


def test_selection_snapshot_is_rebuilt_from_committed_body() -> None:
    body = "先选喜欢的类型。\n" + _line(GENRE_BLOCK) + "\n选好后确认。"
    snapshot = resolve_genui_selection(
        body, block_index=0, control_id="genre", values=["mystery", "scifi"]
    )
    assert snapshot.title == "电影类型"
    assert snapshot.subtitle == "悬疑、科幻"
    assert snapshot.projected_text == "电影类型：悬疑、科幻"
    date_snapshot = resolve_genui_selection(
        "正文\n" + _line(DAY_BLOCK), block_index=0, control_id="day", values=["2027-01-12"]
    )
    assert date_snapshot.projected_text == "观影日期：2027-01-12"


@pytest.mark.parametrize(
    ("block_index", "control_id", "values", "code"),
    [
        (3, "genre", ["mystery"], "block_index"),
        (0, "missing", ["mystery"], "control_id"),
        (0, "genre", [], "values"),
        (0, "genre", ["mystery", "mystery"], "values"),
        (0, "genre", ["mystery", "missing"], "values"),
        (0, "genre", ["mystery"] * (GENUI_MAX_SELECTION_VALUES + 1), "values"),
    ],
)
def test_selection_rejects_tampered_identity(
    block_index: int, control_id: str, values: list[str], code: str
) -> None:
    body = _line(GENRE_BLOCK)
    with pytest.raises(GenuiSelectionError) as raised:
        resolve_genui_selection(body, block_index=block_index, control_id=control_id, values=values)
    assert raised.value.code == code


def test_selection_requires_button_coverage_and_date_bounds() -> None:
    uncovered = _stack({"type": "DatePicker", "id": "day"})
    with pytest.raises(GenuiSelectionError) as raised:
        resolve_genui_selection(
            _line(uncovered), block_index=0, control_id="day", values=["2027-01-12"]
        )
    assert raised.value.code == "control_not_submittable"
    for value in ("2027-02-01", "2026-12-31", "2027-02-29"):
        with pytest.raises(GenuiSelectionError) as raised:
            resolve_genui_selection(
                _line(DAY_BLOCK), block_index=0, control_id="day", values=[value]
            )
        assert raised.value.code == "values"


def test_history_projection_drops_protocol_lines_and_appends_summary() -> None:
    body = "先选喜欢的类型。\n" + _line(GENRE_BLOCK) + "\n选好后确认。"
    projected = project_genui_history_content(body)
    assert GENUI_OUTPUT_PREFIX not in projected
    assert "先选喜欢的类型。" in projected and "选好后确认。" in projected
    assert projected.startswith("先选喜欢的类型。")
    assert proposed_summary(projected) == describe_genui_blocks(parse_genui_answer(body).blocks)
    assert "电影类型" in projected and "悬疑" in projected
    assert project_genui_history_content("普通正文") == "普通正文"


def proposed_summary(projected: str) -> str:
    return projected.rsplit("\n", 1)[-1]


def test_history_projection_marks_enabled_but_invalid_body() -> None:
    assert (
        project_genui_history_content(_line({"specVersion": 2, "root": {}}))
        == "[interactive ui v1: invalid]"
    )


@pytest.mark.parametrize(
    "body",
    [
        "协议前缀是 :::otaku-ui-v1 ，必须行首无缩进。",
        "示例：\n```\n" + _line(GENRE_BLOCK) + "\n```",
        "示例：\n~~~\n" + _line(GENRE_BLOCK) + "\n~~~",
        "示例：\n    " + _line(GENRE_BLOCK),
        "\n协议前缀是 :::otaku-ui-v1 \n",
    ],
)
def test_history_projection_keeps_prose_without_protocol_lines_unchanged(body: str) -> None:
    parsed = parse_genui_answer(body)
    assert parsed.blocks == ()
    assert parsed.errors == ()
    assert project_genui_history_content(body) == body


def test_history_projection_still_summarizes_real_protocol_line_with_inline_mention() -> None:
    body = "协议 :::otaku-ui-v1 的示例：\n" + _line(GENRE_BLOCK) + "\n尾文"
    projected = project_genui_history_content(body)
    assert projected == (
        "协议 :::otaku-ui-v1 的示例：\n尾文\n"
        + describe_genui_blocks(parse_genui_answer(body).blocks)
    )
    assert _line(GENRE_BLOCK) not in projected


def test_instruction_component_is_versioned_extension_protocol() -> None:
    component = genui_instruction_component()
    assert component.component_id == GENUI_INSTRUCTION_COMPONENT_ID == "genui-output-v1"
    assert component.version == GENUI_INSTRUCTION_COMPONENT_VERSION == "1"
    assert component.kind is InstructionComponentKind.EXTENSION_PROTOCOL
    assert component.content == GENUI_OUTPUT_INSTRUCTION
    assert GENUI_OUTPUT_PREFIX.strip() in component.content
    assert "addSelectionToComposer" in component.content


def test_run_option_round_trips_and_rejects_unknown_values() -> None:
    assert genui_run_option() == {GENUI_RUN_OPTION_KEY: {"spec_version": 1}}
    assert genui_spec_version_from_run_options(genui_run_option()) == GENUI_SPEC_VERSION
    assert genui_spec_version_from_run_options({}) is None
    for bad in (
        {"genui": {"spec_version": 2}},
        {"genui": {"spec_version": True}},
        {"genui": {"spec_version": 1, "extra": 1}},
        {"genui": "1"},
    ):
        with pytest.raises(ValueError):
            genui_spec_version_from_run_options(bad)
