"""GenUI 交互输出协议 v1：输出行解析、严格校验、指令组件与历史摘要。

本模块只把模型回答正文中的协议行解析成确定性的展示数据与引用目标：

- 模型输出不可信，卡片 JSON 只是数据，不授予身份、权限或审批；
- 解析器不执行任何动作，也不触发工具，服务端对 ``ui_selection`` 的授权
  由应用层按“已提交 assistant 正文 + 当前会话”重新校验；
- 行号/块序号只统计通过校验的块，非法行不占序号（前后端同一 fixture 约束）；
- 历史投影（``project_genui_history_content``）移除协议行并追加确定性摘要，
  存储的 ``content``/摘要 digest 不变。

wire 规范：``docs/contracts/genui-interactive-output-v1.md``；词表与上限与
``docs/frontend-qa/deepseek/v2/fixtures/genui-primitives.json`` 同步。
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from enum import StrEnum
from typing import Any

from .context import InstructionComponent, InstructionComponentKind
from .markdown_fences import iter_markdown_lines as _iter_markdown_lines
from .rich_schema_generated import RICH_CONTROL_CHARACTERS, RICH_HTML_TAG_PATTERN

GENUI_SPEC_VERSION = 1
GENUI_OUTPUT_PREFIX = ":::otaku-ui-v1 "
GENUI_INSTRUCTION_COMPONENT_ID = "genui-output-v1"
GENUI_INSTRUCTION_COMPONENT_VERSION = "1"
GENUI_RUN_OPTION_KEY = "genui"
"""RunRequest.run_options 中的 per-Run 启用事实：``{"genui": {"spec_version": 1}}``。"""

GENUI_MAX_LINE_BYTES = 16_384
GENUI_MAX_BLOCKS_PER_ANSWER = 6
GENUI_MAX_DEPTH = 6
GENUI_MAX_NODES = 60
GENUI_MAX_CHILDREN = 12
GENUI_MAX_SOURCES = 6
GENUI_MAX_OPTIONS = 20
GENUI_MAX_DEFAULTS = 20
GENUI_MAX_SELECTION_VALUES = 20
GENUI_MAX_TEXT_LENGTH = 600
GENUI_MAX_HEADING_LENGTH = 160
GENUI_MAX_LABEL_LENGTH = 120
GENUI_MAX_OPTION_LABEL_LENGTH = 80
GENUI_MAX_ID_LENGTH = 64
GENUI_MAX_SUMMARY_TEXT_LENGTH = 40

GENUI_ID_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
GENUI_VALUE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
GENUI_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")

GENUI_GAPS = frozenset({0, 4, 8, 12, 16})
GENUI_GRID_COLUMNS = frozenset({1, 2, 3, 4})
GENUI_HEADING_LEVELS = frozenset({2, 3, 4})
GENUI_TEXT_TONES = frozenset({"default", "secondary"})
GENUI_ACTIONS = frozenset({"addSelectionToComposer"})
GENUI_BUTTON_VARIANTS = frozenset({"primary", "default"})
GENUI_CONTAINER_TYPES = frozenset({"Stack", "Row", "Grid"})
GENUI_CONTROL_TYPES = frozenset({"ChoiceGroup", "DatePicker"})
GENUI_LEAF_TYPES = frozenset({"Heading", "Text", "Divider", "ChoiceGroup", "DatePicker", "Button"})
GENUI_NODE_TYPES = GENUI_CONTAINER_TYPES | GENUI_LEAF_TYPES

GENUI_OUTPUT_INSTRUCTION = "\n".join(
    (
        (
            "若用户明确需要多选、单选、日期或有限选项，你可以用交互卡片让用户确认；"
            "普通解释、计划、事实问答不要生成卡片。"
        ),
        "",
        (
            "可用原语（仅以下九种，禁止其他类型）：Stack、Row、Grid、Heading、Text、"
            "Divider、ChoiceGroup、DatePicker、Button。"
        ),
        (
            "约束：根节点必须是 Stack；id 需满足 [A-Za-z][A-Za-z0-9_-]{0,63} 且同块唯一；"
            "ChoiceGroup 选项不超过 20 个且 value 唯一；日期必须为真实日历日期并可用 "
            "min/max 限定；按钮 action 只能是 addSelectionToComposer，sources 只能引用"
            "同块内 ChoiceGroup/DatePicker 的 id；禁止 HTML、脚本、外部 URL、自由 CSS 与"
            "自定义属性；嵌套不超过 6 层、单块不超过 60 节点与 16 KiB。"
        ),
        "",
        "输出：在回答正文中用一个独占行（行首无缩进、不要在代码围栏内）输出紧凑 JSON：",
        (
            ':::otaku-ui-v1 {"specVersion":1,"root":{"type":"Stack","children":['
            '{"type":"Heading","text":"先确认偏好"},'
            '{"type":"ChoiceGroup","id":"genre","label":"电影类型","multiple":true,'
            '"options":[{"value":"mystery","label":"悬疑"},{"value":"scifi","label":"科幻"}]},'
            '{"type":"Button","label":"加入输入框","action":"addSelectionToComposer",'
            '"sources":["genre"]}]}}'
        ),
        "该行之后换行继续普通正文；一条回答最多 6 块。",
        "",
        (
            "卡片按钮只把选择加入输入框草稿，用户需自行确认发送；不得声称已发送、"
            "已获授权、已批准或代替用户做最终确认。"
        ),
    )
)
"""Run 级稳定指令文本（wire 规范原文，仅启用 Run 注入）。"""


class GenuiErrorCode(StrEnum):
    """协议行的可机器判定错误；错误码同时用于前后端降级与 fixture 断言。"""

    INVALID_JSON = "invalid_json"
    INVALID_SPEC_VERSION = "invalid_spec_version"
    UNSUPPORTED_SPEC_VERSION = "unsupported_spec_version"
    UNKNOWN_PROP = "unknown_prop"
    UNKNOWN_TYPE = "unknown_type"
    ROOT_NOT_STACK = "root_not_stack"
    INVALID_VALUE = "invalid_value"
    LINE_TOO_LONG = "line_too_long"
    TEXT_TOO_LONG = "text_too_long"
    LABEL_TOO_LONG = "label_too_long"
    ID_INVALID = "id_invalid"
    DUPLICATE_ID = "duplicate_id"
    MAX_NODES_EXCEEDED = "max_nodes_exceeded"
    MAX_CHILDREN_EXCEEDED = "max_children_exceeded"
    DEPTH_EXCEEDED = "depth_exceeded"
    MAX_OPTIONS_EXCEEDED = "max_options_exceeded"
    INVALID_OPTION = "invalid_option"
    INVALID_DEFAULT = "invalid_default"
    UNKNOWN_SOURCE = "unknown_source"
    UNKNOWN_ACTION = "unknown_action"
    INVALID_DATE = "invalid_date"


class GenuiSelectionError(ValueError):
    """``ui_selection`` 无法按已提交正文重新校验；调用方映射为 ``reference_ui_invalid``。"""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class GenuiChoiceOption:
    value: str
    label: str


@dataclass(frozen=True, slots=True)
class GenuiChoiceGroup:
    """单/多选控件；``options`` 顺序即展示顺序。"""

    control_id: str
    multiple: bool
    options: tuple[GenuiChoiceOption, ...]
    label: str | None = None
    default_values: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class GenuiDatePicker:
    control_id: str
    label: str | None = None
    default_value: str | None = None
    min_date: str | None = None
    max_date: str | None = None


GenuiControl = GenuiChoiceGroup | GenuiDatePicker


@dataclass(frozen=True, slots=True)
class GenuiButton:
    label: str
    action: str
    sources: tuple[str, ...]
    variant: str | None = None


@dataclass(frozen=True, slots=True)
class GenuiBlock:
    """一条通过校验的卡片块；``index`` 只在合法块之间递增（从 0 开始）。"""

    index: int
    source_line: str
    root: dict[str, Any] = field(repr=False)
    controls: dict[str, GenuiControl] = field(repr=False)
    buttons: tuple[GenuiButton, ...] = ()

    @property
    def spec_version(self) -> int:
        return GENUI_SPEC_VERSION

    def control(self, control_id: str) -> GenuiControl | None:
        return self.controls.get(control_id)


@dataclass(frozen=True, slots=True)
class GenuiLineError:
    """一条被拒绝的协议行；``line_number`` 是正文内的 1 起行号。"""

    line_number: int
    code: GenuiErrorCode


@dataclass(frozen=True, slots=True)
class GenuiAnswer:
    """整条回答的解析结果：正文（已移除协议行）+ 合法块 + 拒绝行。"""

    text: str
    blocks: tuple[GenuiBlock, ...]
    errors: tuple[GenuiLineError, ...]

    @property
    def has_blocks(self) -> bool:
        return bool(self.blocks)


@dataclass(frozen=True, slots=True)
class GenuiLineResult:
    """单行校验结果；``block.index`` 在整答解析时再按顺序赋值。"""

    block: GenuiBlock | None = None
    error: GenuiErrorCode | None = None

    @property
    def ok(self) -> bool:
        return self.block is not None


@dataclass(frozen=True, slots=True)
class GenuiSelectionSnapshot:
    """``ui_selection`` 通过重新授权后的冻结展示快照与模型可读投影。"""

    title: str
    subtitle: str
    projected_text: str


@dataclass(slots=True)
class _WalkState:
    nodes: int
    controls: dict[str, GenuiControl]
    buttons: list[GenuiButton]
    error: GenuiErrorCode | None = None


class _InvalidLine(Exception):
    def __init__(self, code: GenuiErrorCode) -> None:
        super().__init__(code.value)
        self.code = code


def is_genui_line(line: str) -> bool:
    """仅识别行首无缩进的协议行；缩进/引用块内的同样文本保持普通正文。"""

    return line.startswith(GENUI_OUTPUT_PREFIX)


def is_valid_genui_date(value: Any) -> bool:
    """``YYYY-MM-DD`` 且必须是真实存在的日历日期（含闰年）。"""

    if not isinstance(value, str) or GENUI_DATE_PATTERN.fullmatch(value) is None:
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _utf8_length(text: str) -> int:
    return len(text.encode("utf-8"))


def _require_plain_mapping(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping) or isinstance(value, (str, bytes)):
        raise _InvalidLine(GenuiErrorCode.INVALID_VALUE)
    return dict(value)


def _reject_extra_fields(value: Mapping[str, Any], allowed: Iterable[str]) -> None:
    allowed_set = set(allowed)
    for key in value:
        if key not in allowed_set:
            raise _InvalidLine(GenuiErrorCode.UNKNOWN_PROP)


def _check_text(state: _WalkState, value: Any, max_length: int, error: GenuiErrorCode) -> str:
    if not isinstance(value, str) or not value or not value.strip():
        raise _InvalidLine(GenuiErrorCode.INVALID_VALUE)
    if RICH_CONTROL_CHARACTERS.search(value) is not None:
        raise _InvalidLine(GenuiErrorCode.INVALID_VALUE)
    if RICH_HTML_TAG_PATTERN.search(value) is not None:
        raise _InvalidLine(GenuiErrorCode.INVALID_VALUE)
    if len(value) > max_length:
        raise _InvalidLine(error)
    return value


def _check_id(value: Any) -> str:
    if not isinstance(value, str) or GENUI_ID_PATTERN.fullmatch(value) is None:
        raise _InvalidLine(GenuiErrorCode.ID_INVALID)
    return value


def _check_value(value: Any) -> str:
    if not isinstance(value, str) or GENUI_VALUE_PATTERN.fullmatch(value) is None:
        raise _InvalidLine(GenuiErrorCode.INVALID_VALUE)
    return value


def _check_optional_label(value: Any) -> str | None:
    if value is None:
        return None
    return _check_text(_NO_STATE, value, GENUI_MAX_LABEL_LENGTH, GenuiErrorCode.LABEL_TOO_LONG)


_NO_STATE = _WalkState(nodes=0, controls={}, buttons=[])


def _walk_choice_group(state: _WalkState, raw: Mapping[str, Any]) -> GenuiChoiceGroup:
    control_id = _check_id(raw.get("id"))
    if control_id in state.controls:
        raise _InvalidLine(GenuiErrorCode.DUPLICATE_ID)
    label = _check_optional_label(raw.get("label"))
    multiple = raw.get("multiple")
    if not isinstance(multiple, bool):
        raise _InvalidLine(GenuiErrorCode.INVALID_VALUE)
    raw_options = raw.get("options")
    if not isinstance(raw_options, list) or not raw_options:
        raise _InvalidLine(GenuiErrorCode.INVALID_OPTION)
    if len(raw_options) > GENUI_MAX_OPTIONS:
        raise _InvalidLine(GenuiErrorCode.MAX_OPTIONS_EXCEEDED)
    options: list[GenuiChoiceOption] = []
    seen_values: set[str] = set()
    for raw_option in raw_options:
        option = _require_plain_mapping(raw_option)
        _reject_extra_fields(option, ("value", "label"))
        value = _check_value(option.get("value"))
        if value in seen_values:
            raise _InvalidLine(GenuiErrorCode.INVALID_OPTION)
        seen_values.add(value)
        option_label = _check_text(
            state,
            option.get("label"),
            GENUI_MAX_OPTION_LABEL_LENGTH,
            GenuiErrorCode.LABEL_TOO_LONG,
        )
        options.append(GenuiChoiceOption(value=value, label=option_label))

    default_values: tuple[str, ...] = ()
    raw_default = raw.get("defaultValue")
    if raw_default is not None:
        if not isinstance(raw_default, list):
            raise _InvalidLine(GenuiErrorCode.INVALID_DEFAULT)
        if not raw_default or len(raw_default) > GENUI_MAX_DEFAULTS:
            raise _InvalidLine(GenuiErrorCode.INVALID_DEFAULT)
        defaults: list[str] = []
        for item in raw_default:
            value = _check_value(item)
            if value not in seen_values or value in defaults:
                raise _InvalidLine(GenuiErrorCode.INVALID_DEFAULT)
            defaults.append(value)
        if not multiple and len(defaults) > 1:
            raise _InvalidLine(GenuiErrorCode.INVALID_DEFAULT)
        default_values = tuple(defaults)

    control = GenuiChoiceGroup(
        control_id=control_id,
        multiple=multiple,
        options=tuple(options),
        label=label,
        default_values=default_values,
    )
    state.controls[control_id] = control
    return control


def _walk_date_picker(state: _WalkState, raw: Mapping[str, Any]) -> GenuiDatePicker:
    control_id = _check_id(raw.get("id"))
    if control_id in state.controls:
        raise _InvalidLine(GenuiErrorCode.DUPLICATE_ID)
    label = _check_optional_label(raw.get("label"))

    default_value = raw.get("defaultValue")
    min_date = raw.get("min")
    max_date = raw.get("max")
    for candidate in (default_value, min_date, max_date):
        if candidate is not None and not is_valid_genui_date(candidate):
            raise _InvalidLine(GenuiErrorCode.INVALID_DATE)
    if isinstance(min_date, str) and isinstance(max_date, str) and min_date > max_date:
        raise _InvalidLine(GenuiErrorCode.INVALID_VALUE)
    if isinstance(default_value, str) and (
        (isinstance(min_date, str) and default_value < min_date)
        or (isinstance(max_date, str) and default_value > max_date)
    ):
        raise _InvalidLine(GenuiErrorCode.INVALID_VALUE)

    control = GenuiDatePicker(
        control_id=control_id,
        label=label,
        default_value=default_value if isinstance(default_value, str) else None,
        min_date=min_date if isinstance(min_date, str) else None,
        max_date=max_date if isinstance(max_date, str) else None,
    )
    state.controls[control_id] = control
    return control


def _walk_button(state: _WalkState, raw: Mapping[str, Any]) -> dict[str, Any]:
    label = _check_text(
        state,
        raw.get("label"),
        GENUI_MAX_LABEL_LENGTH,
        GenuiErrorCode.LABEL_TOO_LONG,
    )
    action = raw.get("action")
    if not isinstance(action, str) or action not in GENUI_ACTIONS:
        raise _InvalidLine(GenuiErrorCode.UNKNOWN_ACTION)
    raw_sources = raw.get("sources")
    if not isinstance(raw_sources, list) or not raw_sources:
        raise _InvalidLine(GenuiErrorCode.INVALID_VALUE)
    if len(raw_sources) > GENUI_MAX_SOURCES:
        raise _InvalidLine(GenuiErrorCode.INVALID_VALUE)
    sources: list[str] = []
    for item in raw_sources:
        source_id = _check_id(item)
        if source_id in sources:
            raise _InvalidLine(GenuiErrorCode.INVALID_VALUE)
        sources.append(source_id)
    variant = raw.get("variant")
    if variant is not None and (
        not isinstance(variant, str) or variant not in GENUI_BUTTON_VARIANTS
    ):
        raise _InvalidLine(GenuiErrorCode.INVALID_VALUE)
    button = GenuiButton(
        label=label,
        action=action,
        sources=tuple(sources),
        variant=variant if isinstance(variant, str) else None,
    )
    state.buttons.append(button)
    node: dict[str, Any] = {"type": "Button", "label": label, "action": action, "sources": sources}
    if button.variant is not None:
        node["variant"] = button.variant
    return node


def _walk_node(state: _WalkState, raw: Any, depth: int) -> dict[str, Any]:
    value = _require_plain_mapping(raw)
    node_type = value.get("type")
    if not isinstance(node_type, str) or node_type not in GENUI_NODE_TYPES:
        raise _InvalidLine(GenuiErrorCode.UNKNOWN_TYPE)
    _reject_extra_fields(value, _ALLOWED_PROPS[node_type])
    if depth > GENUI_MAX_DEPTH:
        raise _InvalidLine(GenuiErrorCode.DEPTH_EXCEEDED)
    state.nodes += 1
    if state.nodes > GENUI_MAX_NODES:
        raise _InvalidLine(GenuiErrorCode.MAX_NODES_EXCEEDED)

    if node_type in GENUI_CONTAINER_TYPES:
        raw_children = value.get("children")
        if not isinstance(raw_children, list) or not raw_children:
            raise _InvalidLine(GenuiErrorCode.INVALID_VALUE)
        if len(raw_children) > GENUI_MAX_CHILDREN:
            raise _InvalidLine(GenuiErrorCode.MAX_CHILDREN_EXCEEDED)
        gap = value.get("gap")
        if gap is not None and (
            not isinstance(gap, int) or isinstance(gap, bool) or gap not in GENUI_GAPS
        ):
            raise _InvalidLine(GenuiErrorCode.INVALID_VALUE)
        node: dict[str, Any] = {"type": node_type}
        if gap is not None:
            node["gap"] = gap
        if node_type == "Grid":
            columns = value.get("columns")
            if (
                not isinstance(columns, int)
                or isinstance(columns, bool)
                or columns not in GENUI_GRID_COLUMNS
            ):
                raise _InvalidLine(GenuiErrorCode.INVALID_VALUE)
            node["columns"] = columns
        node["children"] = [_walk_node(state, child, depth + 1) for child in raw_children]
        return node

    if node_type == "Heading":
        level = value.get("level")
        if level is not None and (
            not isinstance(level, int)
            or isinstance(level, bool)
            or level not in GENUI_HEADING_LEVELS
        ):
            raise _InvalidLine(GenuiErrorCode.INVALID_VALUE)
        text = _check_text(
            state, value.get("text"), GENUI_MAX_HEADING_LENGTH, GenuiErrorCode.TEXT_TOO_LONG
        )
        node = {"type": "Heading", "text": text}
        if level is not None:
            node["level"] = level
        return node

    if node_type == "Text":
        text = _check_text(
            state, value.get("text"), GENUI_MAX_TEXT_LENGTH, GenuiErrorCode.TEXT_TOO_LONG
        )
        tone = value.get("tone")
        if tone is not None and (not isinstance(tone, str) or tone not in GENUI_TEXT_TONES):
            raise _InvalidLine(GenuiErrorCode.INVALID_VALUE)
        node = {"type": "Text", "text": text}
        if tone is not None:
            node["tone"] = tone
        return node

    if node_type == "Divider":
        return {"type": "Divider"}

    if node_type == "ChoiceGroup":
        control = _walk_choice_group(state, value)
        node = {
            "type": "ChoiceGroup",
            "id": control.control_id,
            "multiple": control.multiple,
            "options": [{"value": o.value, "label": o.label} for o in control.options],
        }
        if control.label is not None:
            node["label"] = control.label
        if control.default_values:
            node["defaultValue"] = list(control.default_values)
        return node

    if node_type == "DatePicker":
        date_picker = _walk_date_picker(state, value)
        node = {"type": "DatePicker", "id": date_picker.control_id}
        if date_picker.label is not None:
            node["label"] = date_picker.label
        if date_picker.default_value is not None:
            node["defaultValue"] = date_picker.default_value
        if date_picker.min_date is not None:
            node["min"] = date_picker.min_date
        if date_picker.max_date is not None:
            node["max"] = date_picker.max_date
        return node

    return _walk_button(state, value)


_ALLOWED_PROPS: dict[str, tuple[str, ...]] = {
    "Stack": ("type", "gap", "children"),
    "Row": ("type", "gap", "children"),
    "Grid": ("type", "columns", "gap", "children"),
    "Heading": ("type", "text", "level"),
    "Text": ("type", "text", "tone"),
    "Divider": ("type",),
    "ChoiceGroup": ("type", "id", "label", "multiple", "options", "defaultValue"),
    "DatePicker": ("type", "id", "label", "defaultValue", "min", "max"),
    "Button": ("type", "label", "action", "sources", "variant"),
}


def validate_genui_line(line: str) -> GenuiLineResult:
    """校验一整行（含 ``:::otaku-ui-v1 `` 前缀），返回合法块或错误码。"""

    if _utf8_length(line) > GENUI_MAX_LINE_BYTES:
        return GenuiLineResult(error=GenuiErrorCode.LINE_TOO_LONG)
    if not is_genui_line(line):
        return GenuiLineResult(error=GenuiErrorCode.INVALID_VALUE)
    payload_text = line[len(GENUI_OUTPUT_PREFIX) :]
    try:
        payload: Any = json.loads(payload_text)
    except (ValueError, TypeError):
        return GenuiLineResult(error=GenuiErrorCode.INVALID_JSON)
    try:
        block = _validate_payload(payload)
    except _InvalidLine as invalid:
        return GenuiLineResult(error=invalid.code)
    return GenuiLineResult(block=replace(block, source_line=line))


def _validate_payload(payload: Any) -> GenuiBlock:
    if not isinstance(payload, Mapping) or isinstance(payload, (str, bytes)):
        raise _InvalidLine(GenuiErrorCode.INVALID_VALUE)
    value = dict(payload)
    _reject_extra_fields(value, ("specVersion", "root"))
    spec_version = value.get("specVersion")
    if isinstance(spec_version, bool) or not isinstance(spec_version, int):
        raise _InvalidLine(GenuiErrorCode.INVALID_SPEC_VERSION)
    if spec_version != GENUI_SPEC_VERSION:
        raise _InvalidLine(GenuiErrorCode.UNSUPPORTED_SPEC_VERSION)
    raw_root = value.get("root")
    if not isinstance(raw_root, Mapping) or raw_root.get("type") != "Stack":
        raise _InvalidLine(GenuiErrorCode.ROOT_NOT_STACK)
    state = _WalkState(nodes=0, controls={}, buttons=[])
    root = _walk_node(state, raw_root, 1)
    if root.get("type") != "Stack":
        raise _InvalidLine(GenuiErrorCode.ROOT_NOT_STACK)
    control_ids = set(state.controls)
    for button in state.buttons:
        for source in button.sources:
            if source not in control_ids:
                raise _InvalidLine(GenuiErrorCode.UNKNOWN_SOURCE)
    return GenuiBlock(
        index=-1,
        source_line="",
        root=root,
        controls=dict(state.controls),
        buttons=tuple(state.buttons),
    )


def _strip_protocol_lines(content: str) -> str:
    kept: list[str] = []
    for _, body, in_code in _iter_markdown_lines(content):
        if not in_code and is_genui_line(body):
            continue
        kept.append(body)
    return "\n".join(kept)


def parse_genui_answer(content: str) -> GenuiAnswer:
    """解析整条回答：合法块按出现顺序编号，坏行/超限行不占块序号。"""

    blocks: list[GenuiBlock] = []
    errors: list[GenuiLineError] = []
    for line_number, body, in_code in _iter_markdown_lines(content):
        if in_code or not is_genui_line(body):
            continue
        result = validate_genui_line(body)
        if result.block is not None:
            if len(blocks) >= GENUI_MAX_BLOCKS_PER_ANSWER:
                continue
            blocks.append(replace(result.block, index=len(blocks)))
        elif result.error is not None:
            errors.append(GenuiLineError(line_number=line_number, code=result.error))
    return GenuiAnswer(
        text=_strip_protocol_lines(content),
        blocks=tuple(blocks),
        errors=tuple(errors),
    )


def _truncate_summary_text(text: str) -> str:
    if len(text) <= GENUI_MAX_SUMMARY_TEXT_LENGTH:
        return text
    return text[: GENUI_MAX_SUMMARY_TEXT_LENGTH - 1] + "…"


def _describe_node(node: Mapping[str, Any]) -> str:
    node_type = node.get("type")
    if node_type == "Heading":
        return f'Heading("{_truncate_summary_text(str(node.get("text", "")))}")'
    if node_type == "Text":
        return f'Text("{_truncate_summary_text(str(node.get("text", "")))}")'
    if node_type == "Divider":
        return "Divider"
    if node_type == "ChoiceGroup":
        label = node.get("label") or node.get("id") or "选项"
        options = node.get("options")
        values = (
            "、".join(
                str(option.get("label", "")) for option in options if isinstance(option, Mapping)
            )
            if isinstance(options, list)
            else ""
        )
        mode = "多选" if node.get("multiple") is True else "单选"
        return f'ChoiceGroup("{label}",{mode}:{values})'
    if node_type == "DatePicker":
        label = node.get("label") or node.get("id") or "日期"
        minimum = node.get("min")
        maximum = node.get("max")
        if minimum and maximum:
            return f'DatePicker("{label}",{minimum}..{maximum})'
        if minimum:
            return f'DatePicker("{label}",≥{minimum})'
        if maximum:
            return f'DatePicker("{label}",≤{maximum})'
        return f'DatePicker("{label}")'
    if node_type == "Button":
        return f"Button({node.get('label', '')})"
    return str(node_type)


def _describe_block(block: GenuiBlock) -> str:
    parts: list[str] = []
    pending = list(block.root.get("children") or [])
    while pending:
        node = pending.pop(0)
        if not isinstance(node, Mapping):
            continue
        parts.append(_describe_node(node))
        children = node.get("children")
        if isinstance(children, list):
            pending[0:0] = [child for child in children if isinstance(child, Mapping)]
    body = "; ".join(parts)
    return f"Stack>{body}" if body else "Stack"


def describe_genui_blocks(blocks: Iterable[GenuiBlock]) -> str:
    """确定性控件摘要（模型历史用）；没有合法块时给出 invalid 标记。"""

    descriptions = [_describe_block(block) for block in blocks]
    if not descriptions:
        return "[interactive ui v1: invalid]"
    return "[interactive ui v1: " + "; ".join(descriptions) + "]"


def project_genui_history_content(content: str) -> str:
    """启用条目的模型历史投影：移除协议行并追加确定性摘要。

    正文里没有协议行时（纯文本回答）原样返回，不追加 invalid 标记。
    """

    answer = parse_genui_answer(content)
    if not answer.blocks and not answer.errors:
        # No real protocol line was parsed (inline mentions and fenced/indented
        # examples are ordinary prose): keep the content byte-identical.
        return content
    body = answer.text.strip("\n")
    summary = describe_genui_blocks(answer.blocks)
    if not body:
        return summary
    return f"{body}\n{summary}"


def genui_instruction_component() -> InstructionComponent:
    """固定版本化的 Run 级指令组件；仅当该 Run 的 ``genui_spec_version == 1`` 时注入。"""

    return InstructionComponent(
        component_id=GENUI_INSTRUCTION_COMPONENT_ID,
        kind=InstructionComponentKind.EXTENSION_PROTOCOL,
        version=GENUI_INSTRUCTION_COMPONENT_VERSION,
        content=GENUI_OUTPUT_INSTRUCTION,
    )


def genui_run_option() -> dict[str, dict[str, int]]:
    """服务端归一化后的 per-Run 启用事实（进入 ``RunRequest.run_options``）。"""

    return {GENUI_RUN_OPTION_KEY: {"spec_version": GENUI_SPEC_VERSION}}


def genui_spec_version_from_run_options(run_options: Mapping[str, Any]) -> int | None:
    """读取并校验持久化的 per-Run 启用事实；缺失即未启用。"""

    raw = run_options.get(GENUI_RUN_OPTION_KEY)
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise ValueError("genui run option must be an object")
    if set(raw) - {"spec_version"}:
        raise ValueError("genui run option has unknown fields")
    version = raw.get("spec_version")
    if isinstance(version, bool) or version != GENUI_SPEC_VERSION:
        raise ValueError("genui spec_version must be 1")
    return GENUI_SPEC_VERSION


def resolve_genui_selection(
    content: str,
    *,
    block_index: int,
    control_id: str,
    values: Sequence[str],
) -> GenuiSelectionSnapshot:
    """按已提交正文重新解析并授权一个 ``ui_selection``。

    只信任服务端保存的 assistant 正文；客户端提供的块序号/控件/值必须与
    重新解析的结果一致，否则抛出 :class:`GenuiSelectionError`，由应用层
    统一映射为 ``reference_ui_invalid``。
    """

    if isinstance(block_index, bool) or not isinstance(block_index, int) or block_index < 0:
        raise GenuiSelectionError("block_index")
    answer = parse_genui_answer(content)
    if block_index >= len(answer.blocks):
        raise GenuiSelectionError("block_index")
    block = answer.blocks[block_index]
    selected = tuple(values)
    if not selected or len(selected) > GENUI_MAX_SELECTION_VALUES:
        raise GenuiSelectionError("values")
    if len(set(selected)) != len(selected):
        raise GenuiSelectionError("values")
    control = block.control(control_id)
    if control is None:
        raise GenuiSelectionError("control_id")
    if not any(
        button.action == "addSelectionToComposer" and control_id in button.sources
        for button in block.buttons
    ):
        raise GenuiSelectionError("control_not_submittable")

    if isinstance(control, GenuiChoiceGroup):
        allowed = {option.value: option.label for option in control.options}
        if any(value not in allowed for value in selected):
            raise GenuiSelectionError("values")
        if not control.multiple and len(selected) != 1:
            raise GenuiSelectionError("values")
        title = control.label or "选项"
        subtitle = "、".join(allowed[value] for value in selected)
        return GenuiSelectionSnapshot(
            title=title,
            subtitle=subtitle,
            projected_text=f"{title}：{subtitle}",
        )

    if len(selected) != 1:
        raise GenuiSelectionError("values")
    value = selected[0]
    if not is_valid_genui_date(value):
        raise GenuiSelectionError("values")
    if control.min_date is not None and value < control.min_date:
        raise GenuiSelectionError("values")
    if control.max_date is not None and value > control.max_date:
        raise GenuiSelectionError("values")
    title = control.label or "日期"
    return GenuiSelectionSnapshot(
        title=title,
        subtitle=value,
        projected_text=f"{title}：{value}",
    )


__all__ = [
    "GENUI_ACTIONS",
    "GENUI_BUTTON_VARIANTS",
    "GENUI_CONTAINER_TYPES",
    "GENUI_CONTROL_TYPES",
    "GENUI_GAPS",
    "GENUI_GRID_COLUMNS",
    "GENUI_HEADING_LEVELS",
    "GENUI_ID_PATTERN",
    "GENUI_INSTRUCTION_COMPONENT_ID",
    "GENUI_INSTRUCTION_COMPONENT_VERSION",
    "GENUI_LEAF_TYPES",
    "GENUI_MAX_BLOCKS_PER_ANSWER",
    "GENUI_MAX_CHILDREN",
    "GENUI_MAX_DEFAULTS",
    "GENUI_MAX_DEPTH",
    "GENUI_MAX_HEADING_LENGTH",
    "GENUI_MAX_ID_LENGTH",
    "GENUI_MAX_LABEL_LENGTH",
    "GENUI_MAX_LINE_BYTES",
    "GENUI_MAX_NODES",
    "GENUI_MAX_OPTION_LABEL_LENGTH",
    "GENUI_MAX_OPTIONS",
    "GENUI_MAX_SELECTION_VALUES",
    "GENUI_MAX_SOURCES",
    "GENUI_MAX_TEXT_LENGTH",
    "GENUI_NODE_TYPES",
    "GENUI_OUTPUT_INSTRUCTION",
    "GENUI_OUTPUT_PREFIX",
    "GENUI_RUN_OPTION_KEY",
    "GENUI_SPEC_VERSION",
    "GENUI_TEXT_TONES",
    "GENUI_VALUE_PATTERN",
    "GenuiAnswer",
    "GenuiBlock",
    "GenuiButton",
    "GenuiChoiceGroup",
    "GenuiChoiceOption",
    "GenuiControl",
    "GenuiDatePicker",
    "GenuiErrorCode",
    "GenuiLineError",
    "GenuiLineResult",
    "GenuiSelectionError",
    "GenuiSelectionSnapshot",
    "describe_genui_blocks",
    "genui_instruction_component",
    "genui_run_option",
    "genui_spec_version_from_run_options",
    "is_genui_line",
    "is_valid_genui_date",
    "parse_genui_answer",
    "project_genui_history_content",
    "resolve_genui_selection",
    "validate_genui_line",
]
