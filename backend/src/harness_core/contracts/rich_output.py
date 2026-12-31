"""Rich Content v2 protocol contract: ``:::otaku-ui-v2`` single-line JSON blocks.

ADR-0049 adds a second, opt-in Rich Content protocol.  v1
(:mod:`harness_core.contracts.genui_output`) stays byte-stable; this module is purely
additive and is only consulted when a Run advertises ``genui.spec_version == 2``.

The module owns the server side of the protocol:

* strict parsing/validation of the single-line JSON wire format (node whitelist,
  bounded sizes, HTTPS host allowlist);
* the deterministic history projection that replaces protocol lines with a summary
  before an assistant turn is replayed into later model calls;
* the static instruction text injected for v2 Runs (no extra model call);
* ``ui_selection`` re-validation against an already committed assistant body.

Security: the validator only accepts the documented node whitelist and bounded sizes;
model output never grants identity or authority, and rich entities never enter the
authorization chain.
"""

from __future__ import annotations

import ipaddress
import json
import math
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Any
from urllib.parse import urlsplit

from .context import InstructionComponent, InstructionComponentKind
from .genui_output import (
    GENUI_RUN_OPTION_KEY,
    GenuiSelectionError,
    GenuiSelectionSnapshot,
    is_valid_genui_date,
)
from .markdown_fences import iter_markdown_lines as _iter_markdown_lines
from .protocol_fragments import strip_leaked_protocol_fragments as _strip_leaked_protocol_fragments
from .rich_schema_generated import (  # noqa: F401 - re-exported protocol constants
    GENUI_SUPPORTED_SPEC_VERSIONS,
    RICH_ACTIONS,
    RICH_BUTTON_VARIANTS,
    RICH_CHART_KINDS,
    RICH_CHILD_LIMITS,
    RICH_COMPARISON_MAX_COLUMNS,
    RICH_COMPARISON_MAX_ROWS,
    RICH_COMPARISON_MIN_COLUMNS,
    RICH_CONTAINER_TYPES,
    RICH_CONTENT_TYPES,
    RICH_CONTROL_CHARACTERS,
    RICH_CONTROL_TYPES,
    RICH_DATE_PATTERN,
    RICH_GAPS,
    RICH_GRID_COLUMNS,
    RICH_HEADING_LEVELS,
    RICH_HTML_TAG_PATTERN,
    RICH_ID_PATTERN,
    RICH_IMAGE_ASPECTS,
    RICH_INSTRUCTION_COMPONENT_ID,
    RICH_INSTRUCTION_COMPONENT_VERSION,
    RICH_MAX_BUTTON_LABEL_LENGTH,
    RICH_MAX_CAROUSEL_LABEL_LENGTH,
    RICH_MAX_CHART_LABEL_LENGTH,
    RICH_MAX_CHART_SERIES,
    RICH_MAX_CHART_SOURCE_LENGTH,
    RICH_MAX_CHART_TITLE_LENGTH,
    RICH_MAX_CHART_UNIT_LENGTH,
    RICH_MAX_CHILDREN,
    RICH_MAX_COLLECTION_TITLE_LENGTH,
    RICH_MAX_CONTROL_LABEL_LENGTH,
    RICH_MAX_CREDIT_LENGTH,
    RICH_MAX_DATE_LENGTH,
    RICH_MAX_DEFAULT_VALUES,
    RICH_MAX_DEPTH,
    RICH_MAX_DESCRIPTION_LENGTH,
    RICH_MAX_EPISODES,
    RICH_MAX_FACT_LABEL_LENGTH,
    RICH_MAX_FACT_VALUE_LENGTH,
    RICH_MAX_GENRE_LENGTH,
    RICH_MAX_GENRES,
    RICH_MAX_HISTORY_SUMMARY_CHARS,
    RICH_MAX_ID_LENGTH,
    RICH_MAX_IMAGE_ALT_LENGTH,
    RICH_MAX_IMAGE_CAPTION_LENGTH,
    RICH_MAX_ITEMS,
    RICH_MAX_KNOWLEDGE_POINT_LENGTH,
    RICH_MAX_KNOWLEDGE_POINTS,
    RICH_MAX_KNOWLEDGE_SOURCE_LENGTH,
    RICH_MAX_KNOWLEDGE_SUMMARY_LENGTH,
    RICH_MAX_KNOWLEDGE_TITLE_LENGTH,
    RICH_MAX_LABEL_LENGTH,
    RICH_MAX_LINE_BYTES,
    RICH_MAX_MEDIA_CAST,
    RICH_MAX_MEDIA_DIRECTORS,
    RICH_MAX_MEDIA_ORIGINAL_TITLE_LENGTH,
    RICH_MAX_MEDIA_RECOMMENDATION_LENGTH,
    RICH_MAX_MEDIA_SOURCE_NAME_LENGTH,
    RICH_MAX_MEDIA_STATUS_LENGTH,
    RICH_MAX_MEDIA_TITLE_LENGTH,
    RICH_MAX_NODES,
    RICH_MAX_OPTION_COUNT,
    RICH_MAX_OPTION_DESCRIPTION_LENGTH,
    RICH_MAX_OPTION_LABEL_LENGTH,
    RICH_MAX_OVERVIEW_LENGTH,
    RICH_MAX_PERSON_FACTS,
    RICH_MAX_PERSON_NAME_LENGTH,
    RICH_MAX_PERSON_ROLE_LENGTH,
    RICH_MAX_PERSON_SUMMARY_LENGTH,
    RICH_MAX_PERSON_WORKS,
    RICH_MAX_PROVIDER_ID_LENGTH,
    RICH_MAX_RATING_SOURCE_LENGTH,
    RICH_MAX_ROW_CHILDREN,
    RICH_MAX_SECTION_TITLE_LENGTH,
    RICH_MAX_SECTIONS,
    RICH_MAX_SELECTION_VALUES,
    RICH_MAX_SOURCES,
    RICH_MAX_STAT_ITEMS,
    RICH_MAX_STAT_LABEL_LENGTH,
    RICH_MAX_STAT_UNIT_LENGTH,
    RICH_MAX_STAT_VALUE_LENGTH,
    RICH_MAX_STEP_DESCRIPTION_LENGTH,
    RICH_MAX_STEP_TITLE_LENGTH,
    RICH_MAX_STEPS,
    RICH_MAX_SUMMARY_LENGTH,
    RICH_MAX_SUMMARY_TEXT_LENGTH,
    RICH_MAX_TABLE_CELL_LENGTH,
    RICH_MAX_TABLE_COLUMN_LABEL_LENGTH,
    RICH_MAX_TEXT_LENGTH,
    RICH_MAX_TIMELINE_DATE_LENGTH,
    RICH_MAX_TIMELINE_DESCRIPTION_LENGTH,
    RICH_MAX_TIMELINE_ITEMS,
    RICH_MAX_TIMELINE_TITLE_LENGTH,
    RICH_MAX_TITLE_LENGTH,
    RICH_MAX_URL_LENGTH,
    RICH_MAX_WORK_META_LENGTH,
    RICH_MAX_WORK_TITLE_LENGTH,
    RICH_MAX_YEAR,
    RICH_MEDIA_ITEM_FIELDS,
    RICH_MEDIA_LAYOUTS,
    RICH_MEDIA_SOURCE_NAMES,
    RICH_MEDIA_TYPES,
    RICH_MIN_YEAR,
    RICH_NODE_FIELDS,
    RICH_NODE_TYPES,
    RICH_OUTPUT_PREFIX,
    RICH_PROVIDER_ID_PATTERN,
    RICH_PROVIDERS,
    RICH_SPEC_VERSION,
    RICH_SPLIT_RATIOS,
    RICH_SUBOBJECT_FIELDS,
    RICH_TABLE_MAX_COLUMNS,
    RICH_TABLE_MAX_ROWS,
    RICH_TEXT_TONES,
    RICH_URL_HOSTS,
    RICH_VALUE_PATTERN,
)

# Node field tables and sub-object tables are generated once from the canonical
# schema; keep local aliases so validators stay readable.
_STACK_FIELDS = RICH_NODE_FIELDS["Stack"]
_ROW_FIELDS = RICH_NODE_FIELDS["Row"]
_GRID_FIELDS = RICH_NODE_FIELDS["Grid"]
_CAROUSEL_FIELDS = RICH_NODE_FIELDS["Carousel"]
_SPLIT_VIEW_FIELDS = RICH_NODE_FIELDS["SplitView"]
_DIVIDER_FIELDS = RICH_NODE_FIELDS["Divider"]
_HEADING_FIELDS = RICH_NODE_FIELDS["Heading"]
_TEXT_FIELDS = RICH_NODE_FIELDS["Text"]
_IMAGE_FIELDS = RICH_NODE_FIELDS["Image"]
_MEDIA_COLLECTION_FIELDS = RICH_NODE_FIELDS["MediaCollection"]
_MEDIA_DETAIL_FIELDS = RICH_NODE_FIELDS["MediaDetail"]
_COMPARISON_TABLE_FIELDS = RICH_NODE_FIELDS["ComparisonTable"]
_DATA_TABLE_FIELDS = RICH_NODE_FIELDS["DataTable"]
_CHART_FIELDS = RICH_NODE_FIELDS["Chart"]
_TIMELINE_FIELDS = RICH_NODE_FIELDS["Timeline"]
_PROCESS_STEPS_FIELDS = RICH_NODE_FIELDS["ProcessSteps"]
_PERSON_PROFILE_FIELDS = RICH_NODE_FIELDS["PersonProfile"]
_KNOWLEDGE_CARD_FIELDS = RICH_NODE_FIELDS["KnowledgeCard"]
_STATS_FIELDS = RICH_NODE_FIELDS["Stats"]
_CHOICE_GROUP_FIELDS = RICH_NODE_FIELDS["ChoiceGroup"]
_DATE_PICKER_FIELDS = RICH_NODE_FIELDS["DatePicker"]
_BUTTON_FIELDS = RICH_NODE_FIELDS["Button"]
_CHOICE_OPTION_FIELDS = RICH_SUBOBJECT_FIELDS["choiceOption"]
_RATING_FIELDS = RICH_SUBOBJECT_FIELDS["rating"]
_TABLE_COLUMN_FIELDS = RICH_SUBOBJECT_FIELDS["tableColumn"]
_TABLE_ROW_FIELDS = RICH_SUBOBJECT_FIELDS["tableRow"]
_SECTION_FIELDS = RICH_SUBOBJECT_FIELDS["section"]
_TIMELINE_ITEM_FIELDS = RICH_SUBOBJECT_FIELDS["timelineItem"]
_PROCESS_STEP_FIELDS = RICH_SUBOBJECT_FIELDS["processStep"]
_PERSON_FACT_FIELDS = RICH_SUBOBJECT_FIELDS["personFact"]
_PERSON_WORK_FIELDS = RICH_SUBOBJECT_FIELDS["personWork"]
_STAT_FIELDS = RICH_SUBOBJECT_FIELDS["stat"]
_CHART_SERIES_FIELDS = RICH_SUBOBJECT_FIELDS["chartSeries"]

_MEDIA_ITEM_FIELDS = RICH_MEDIA_ITEM_FIELDS
_CONTROL_CHARACTER_PATTERN = RICH_CONTROL_CHARACTERS
_HTML_TAG_PATTERN = RICH_HTML_TAG_PATTERN


class RichErrorCode(StrEnum):
    """Machine-readable degradation reason for one v2 protocol line."""

    INVALID_JSON = "json_invalid"
    VERSION_INVALID = "version_invalid"
    UNKNOWN_TYPE = "unknown_type"
    FIELD_UNKNOWN = "field_unknown"
    FIELD_REQUIRED = "field_required"
    FIELD_INVALID = "field_invalid"
    DEPTH_EXCEEDED = "depth_exceeded"
    LIMIT_EXCEEDED = "limit_exceeded"
    URL_BLOCKED = "url_blocked"
    SOURCE_INVALID = "source_invalid"


class _Invalid(Exception):
    """Internal validation failure carrying a machine-readable code."""

    def __init__(self, code: RichErrorCode, reason: str) -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason


def encode_rich_document(root: Mapping[str, Any]) -> str:
    """Encode a validated root node as one compact v2 protocol line.

    The caller owns validity (the static instruction example is validated by tests);
    this helper exists so instruction text and tests share one canonical encoding.
    """

    payload = {"specVersion": RICH_SPEC_VERSION, "root": dict(root)}
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return RICH_OUTPUT_PREFIX + encoded


RICH_INSTRUCTION_EXAMPLE_ROOT: dict[str, Any] = {
    "type": "MediaCollection",
    "title": "推荐一部科幻电影",
    "items": [
        {
            "provider": "tmdb",
            "provider_id": "603",
            "media_type": "movie",
            "title": "黑客帝国",
            "source_name": "TMDB",
            "source_url": "https://www.themoviedb.org/movie/603",
            "poster_url": "https://image.tmdb.org/t/p/w500/abc.jpg",
            "rating": {"value": 8.7, "scale": 10, "source": "TMDB"},
        }
    ],
}
RICH_OUTPUT_EXAMPLE_LINE = encode_rich_document(RICH_INSTRUCTION_EXAMPLE_ROOT)
RICH_INSTRUCTION_MEDIA_DETAIL_EXAMPLE_ROOT: dict[str, Any] = {
    "type": "MediaDetail",
    "item": {
        "provider": "tmdb",
        "provider_id": "603",
        "media_type": "movie",
        "title": "黑客帝国",
        "source_name": "TMDB",
        "source_url": "https://www.themoviedb.org/movie/603",
        "poster_url": "https://image.tmdb.org/t/p/w500/abc.jpg",
        "rating": {"value": 8.7, "scale": 10, "source": "TMDB"},
    },
    "sections": [{"title": "简介", "text": "程序员尼奥发现现实是被机器构建的虚拟世界。"}],
}
RICH_MEDIA_DETAIL_EXAMPLE_LINE = encode_rich_document(RICH_INSTRUCTION_MEDIA_DETAIL_EXAMPLE_ROOT)

RICH_DECISION_RULES = (
    "自动决策：需阻塞确认或拍板→优先调用 ask_user 工具；"
    "可选草稿方案→交互卡片（ChoiceGroup/DatePicker+Button）；"
    "推荐具体作品→MediaCollection 或 MediaDetail；推荐人物→PersonProfile；"
    "方案/参数对比→ComparisonTable；量化数据→Chart 或 DataTable；"
    "步骤/历程→ProcessSteps 或 Timeline；复杂信息→容器组合。"
)

_RICH_V2_INTRO = (
    (
        "只有在确实能提升可读性时才使用富内容卡片；简单事实、解释、计划与闲聊保持普通 "
        "Markdown，不要生成卡片。"
    ),
    "",
    RICH_DECISION_RULES,
    "",
    (
        "线协议：在回答正文中用一个独占行（行首无缩进、不得放在代码围栏内）输出紧凑 JSON，"
        '格式为 `:::otaku-ui-v2 {"specVersion":2,"root":<节点>}`；该行之后换行继续普通正文。'
        "每个协议行必须只输出一个完整 JSON 对象，根对象的结束 `}` 之后立即换行，"
        "尾部禁止多余字符（包括额外的 `}`、逗号、注释、解释文字或第二个对象）。"
        "一条回答可包含多个块，不设固定块数上限；按内容需要拆分，每个块仍须独立合法且简洁。"
    ),
    "",
    "可用节点（仅以下，禁止未知类型/未知字段）：",
)

RICH_SHARED_NODE_RULES = (
    (
        "- 容器：Stack{children 1-12,gap? 0|4|8|12|16}、Row{children 1-8,gap?}、"
        "Grid{children 1-12,columns? 1-4}、Carousel{children 1-12,label?}、"
        "SplitView{children 恰好2,ratio? 50:50|40:60|60:40}"
    ),
    (
        "- 内容：Heading{text,level? 2|3|4}、Text{text,tone? default|secondary}、Divider、"
        "Image{url,alt,caption?,aspect? poster|wide|square}、"
        "MediaCollection{items 1-12,title?,layout? grid|carousel|list}、"
        "MediaDetail{item,sections?≤8}、"
        "ComparisonTable{title?,columns 2-6[{key,label}],rows 1-20[{cells:[文本],highlight?}]}、"
        "DataTable{title?,columns 1-8[{key,label}],rows 1-50[{cells:[文本]}]}、"
        "Chart{kind bar|line|pie,series 1-12[{label,value}],title?,unit?,source?≤80}、"
        "Timeline{title?,items 1-12[{date?,title,description?}]}、"
        "ProcessSteps{title?,steps 1-12[{title,description?}]}、"
        "PersonProfile{name,role?,avatar_url?,summary?,facts?≤10[{label?,value}],"
        "works?≤10[{title,meta?}]}、"
        "KnowledgeCard{title,summary?,points?≤8(每条≤200)[文本],source?}、Stats{items 1-6}"
    ),
    (
        "- 交互：ChoiceGroup{id,label?,multiple,options 1-20[{value,label,description?}],"
        "defaultValue?}、DatePicker{id,label?,defaultValue?,min?,max?}、"
        'Button{label,action:"addSelectionToComposer",sources:[控件id] 1-6}'
    ),
    (
        "结构优先级：优先使用上面的规范对象结构。兼容简写：表格的 columns 可用文本数组、"
        "rows 可用二维文本数组；PersonProfile 的 facts/works 可用字符串数组，统一归一化后再渲染。"
        "Timeline.items 与 ProcessSteps.steps 也可用字符串数组（自动作为 title）。"
        "ChoiceGroup 的 option.value 可用数字或字母开头的标识（如作品 ID），"
        "但 Button.sources 必须写同块控件 id（如 next_watch），不能写选项 value。"
    ),
    "",
    (
        "媒体数据必须真实：推荐或介绍作品前先调用工具 tmdb_search、tmdb_discover、"
        "tmdb_get_work、tmdb_get_season、tmdb_get_episode、bangumi_api、bangumi_reviews，"
        "只用返回字段并省略未用可选字段；工具可能以 tool_0/tool_1 编号暴露，按描述匹配函数名；"
        "无结果则改纯 Markdown，禁止编造数据。"
    ),
    ("禁止回显 `[富内容：…]` 占位摘要或孤立的 `:::` 行作为新卡片；资料不足改写可读文字说明。"),
    (
        "MediaItem 必填 provider(tmdb|bangumi|local)、provider_id、"
        "media_type(movie|tv|anime|book|manga|game|music)、title，"
        "显式填 source_name（TMDB/Bangumi/本地，不依赖兜底）；"
        "可选 original_title、poster_url、backdrop_url、year、genres、"
        "rating{value 0-10,scale 10,source}、overview、directors、cast、"
        "episodes(仅tv/anime；movie/book/manga/game/music 必须完全省略)、"
        "status、source_url、recommendation(≤240)。"
    ),
    ("媒体卡片最多 6 项、字段尽量简短，超过 6 项改用纯文本列表，避免 JSON 截断。"),
    "",
    (
        "限制：单行 ≤48KiB、深度 ≤6、节点 ≤80、容器 children ≤12、"
        "文本 ≤600、标题 ≤160、选项 ≤20、按钮来源 ≤6；URL 仅允许 https，且 host 只能是下列域"
        "或其子域：image.tmdb.org、www.themoviedb.org、themoviedb.org、lain.bgm.tv、"
        "api.bgm.tv、bgm.tv、bangumi.tv；禁止 HTML/CSS/脚本/事件属性/未知字段；"
        "字符串不得含控制字符。"
    ),
    "",
    (
        "交互语义：按钮只把选择加入输入框草稿，用户需自行确认发送；不得声称已发送、"
        "已获授权、已批准或代替用户做最终确认。"
    ),
    "",
    "示例仅展示格式，不得直接复制其中的作品数据；实际回答必须使用工具返回的数据。",
)

_RICH_INSTRUCTION_LINES: tuple[str, ...] = (
    *_RICH_V2_INTRO,
    *RICH_SHARED_NODE_RULES,
    "示例 1（MediaCollection，含 source_name）：",
    RICH_OUTPUT_EXAMPLE_LINE,
    "",
    "示例 2（MediaDetail，含 source_name）：",
    RICH_MEDIA_DETAIL_EXAMPLE_LINE,
    "",
    (
        "输出前自检：specVersion 必须为 2；root 为单个节点对象；JSON 紧凑且单行；"
        "每个协议行只含一个完整 JSON 对象，根对象 `}` 后立即换行，尾部禁止任何字符；"
        "不把协议行放进围栏，不在 JSON 后追加注释或解释性文字；媒体项显式带 source_name，"
        "movie 项不得含 episodes；超过 6 项改用纯文本列表。"
    ),
)


def build_rich_instruction() -> str:
    """Return the static v2 instruction injected only for ``spec_version=2`` Runs."""

    return RICH_OUTPUT_INSTRUCTION


RICH_OUTPUT_INSTRUCTION = "\n".join(_RICH_INSTRUCTION_LINES)
"""Single source of truth for the v2 EXTENSION_PROTOCOL instruction text."""


@dataclass(frozen=True, slots=True)
class RichChoiceOption:
    value: str
    label: str
    description: str | None = None


@dataclass(frozen=True, slots=True)
class RichChoiceGroup:
    control_id: str
    multiple: bool
    options: tuple[RichChoiceOption, ...]
    label: str | None = None
    default_values: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RichDatePicker:
    control_id: str
    label: str | None = None
    default_value: str | None = None
    min_date: str | None = None
    max_date: str | None = None


RichControl = RichChoiceGroup | RichDatePicker


@dataclass(frozen=True, slots=True)
class RichButton:
    label: str
    action: str
    sources: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RichControlSet:
    """Controls and buttons collected from one validated block."""

    controls: Mapping[str, RichControl] = field(default_factory=dict)
    buttons: tuple[RichButton, ...] = ()


@dataclass(frozen=True, slots=True)
class RichDocument:
    """One validated v2 payload: canonical root plus collected interaction metadata."""

    root: dict[str, Any]
    controls: Mapping[str, RichControl] = field(default_factory=dict)
    buttons: tuple[RichButton, ...] = ()


@dataclass(frozen=True, slots=True)
class RichBlock:
    index: int
    source_line: str
    document: RichDocument

    @property
    def spec_version(self) -> int:
        return RICH_SPEC_VERSION

    @property
    def root(self) -> dict[str, Any]:
        return self.document.root

    @property
    def controls(self) -> Mapping[str, RichControl]:
        return self.document.controls

    @property
    def buttons(self) -> tuple[RichButton, ...]:
        return self.document.buttons


@dataclass(frozen=True, slots=True)
class RichLineError:
    line_number: int
    code: RichErrorCode


@dataclass(frozen=True, slots=True)
class RichTextPart:
    text: str


@dataclass(frozen=True, slots=True)
class RichInvalidPart:
    line_number: int
    code: RichErrorCode


RichPart = RichTextPart | RichBlock | RichInvalidPart


@dataclass(frozen=True, slots=True)
class RichParseResult:
    """Parsed answer: interleaved plain-text parts, valid blocks and degradations."""

    parts: tuple[RichPart, ...] = ()

    @property
    def blocks(self) -> tuple[RichBlock, ...]:
        return tuple(part for part in self.parts if isinstance(part, RichBlock))

    @property
    def errors(self) -> tuple[RichInvalidPart, ...]:
        return tuple(part for part in self.parts if isinstance(part, RichInvalidPart))

    @property
    def has_blocks(self) -> bool:
        return bool(self.blocks)

    @property
    def text(self) -> str:
        return "\n".join(part.text for part in self.parts if isinstance(part, RichTextPart))


@dataclass(frozen=True, slots=True)
class RichLineResult:
    document: RichDocument | None = None
    error: RichErrorCode | None = None
    reason: str = ""

    @property
    def ok(self) -> bool:
        return self.document is not None


@dataclass(frozen=True, slots=True)
class RichValidationResult:
    """Outcome of ``validate_rich_root``: document on success, code+reason on failure."""

    document: RichDocument | None = None
    error: RichErrorCode | None = None
    reason: str = ""

    @property
    def ok(self) -> bool:
        return self.document is not None


@dataclass(slots=True)
class _WalkState:
    nodes: int = 0
    controls: dict[str, RichControl] = field(default_factory=dict)
    buttons: list[RichButton] = field(default_factory=list)
    button_nodes: list[dict[str, Any]] = field(default_factory=list)


def is_rich_line(line: str) -> bool:
    """Only unindented protocol lines count; quoted/indented text stays prose."""

    return line.startswith(RICH_OUTPUT_PREFIX)


def _line_body(raw: str) -> str:
    return raw[:-1] if raw.endswith("\r") else raw


def _reject_unknown_fields(raw: Mapping[str, Any], allowed: frozenset[str], path: str) -> None:
    for key in raw:
        if key not in allowed:
            raise _Invalid(RichErrorCode.FIELD_UNKNOWN, f"{path} has unknown field {key!r}")


def _require_present(raw: Mapping[str, Any], key: str, path: str) -> Any:
    if key not in raw:
        raise _Invalid(RichErrorCode.FIELD_REQUIRED, f"{path}.{key} is required")
    return raw[key]


def _reject_unsafe_text(text: str, path: str, *, allow_empty: bool = False) -> None:
    if not allow_empty and not text:
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} must not be empty")
    if _CONTROL_CHARACTER_PATTERN.search(text) is not None:
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} must not contain control characters")
    if _HTML_TAG_PATTERN.search(text) is not None:
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} must not contain HTML")


def _require_text(value: Any, path: str, *, maximum: int) -> str:
    if not isinstance(value, str):
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} must be a string")
    text = value.strip()
    _reject_unsafe_text(text, path)
    if len(text) > maximum:
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} exceeds {maximum} characters")
    return text


def _optional_text(raw: Mapping[str, Any], key: str, path: str, *, maximum: int) -> str | None:
    if key not in raw:
        return None
    return _require_text(raw[key], f"{path}.{key}", maximum=maximum)


def _require_cell(value: Any, path: str) -> str:
    if not isinstance(value, str):
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} must be a string")
    cell = value.strip()
    _reject_unsafe_text(cell, path, allow_empty=True)
    if len(cell) > RICH_MAX_TABLE_CELL_LENGTH:
        raise _Invalid(
            RichErrorCode.FIELD_INVALID,
            f"{path} exceeds {RICH_MAX_TABLE_CELL_LENGTH} characters",
        )
    return cell


def _require_id(value: Any, path: str) -> str:
    if not isinstance(value, str) or RICH_ID_PATTERN.fullmatch(value) is None:
        raise _Invalid(
            RichErrorCode.FIELD_INVALID,
            f"{path} must match {RICH_ID_PATTERN.pattern}",
        )
    return value


def _require_option_value(value: Any, path: str) -> str:
    if not isinstance(value, str) or RICH_VALUE_PATTERN.fullmatch(value) is None:
        raise _Invalid(
            RichErrorCode.FIELD_INVALID,
            f"{path} must match {RICH_VALUE_PATTERN.pattern}",
        )
    return value


def _require_provider_id(value: Any, path: str) -> str:
    provider_id = _require_text(value, path, maximum=RICH_MAX_PROVIDER_ID_LENGTH)
    if RICH_PROVIDER_ID_PATTERN.fullmatch(provider_id) is None:
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} must be a visible ASCII identifier")
    return provider_id


def _require_enum(value: Any, allowed: frozenset[str], path: str) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise _Invalid(
            RichErrorCode.FIELD_INVALID,
            f"{path} must be one of {sorted(allowed)}",
        )
    return value


def _require_bool(value: Any, path: str) -> bool:
    if not isinstance(value, bool):
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} must be a boolean")
    return value


def _require_int(
    value: Any,
    path: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} must be an integer")
    if minimum is not None and value < minimum:
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} must be at least {minimum}")
    if maximum is not None and value > maximum:
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} must be at most {maximum}")
    return value


def _require_number(value: Any, path: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} must be finite")
    return number


def _require_list(value: Any, path: str, *, minimum: int, maximum: int) -> list[Any]:
    if not isinstance(value, list):
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} must be an array")
    if len(value) < minimum:
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} needs at least {minimum} items")
    if len(value) > maximum:
        raise _Invalid(RichErrorCode.LIMIT_EXCEEDED, f"{path} allows at most {maximum} items")
    return value


def _require_exact_list(value: Any, path: str, *, length: int) -> list[Any]:
    if not isinstance(value, list) or len(value) != length:
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} must contain exactly {length} items")
    return value


def _require_url(value: Any, path: str) -> str:
    if not isinstance(value, str):
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} must be a string")
    url = value.strip()
    if not url:
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} must not be empty")
    if len(url) > RICH_MAX_URL_LENGTH:
        raise _Invalid(
            RichErrorCode.URL_BLOCKED,
            f"{path} exceeds {RICH_MAX_URL_LENGTH} characters",
        )
    if _CONTROL_CHARACTER_PATTERN.search(url) is not None or re.search(r"\s", url):
        raise _Invalid(RichErrorCode.URL_BLOCKED, f"{path} must be a single safe URL")
    try:
        parsed = urlsplit(url)
    except ValueError:
        raise _Invalid(RichErrorCode.URL_BLOCKED, f"{path} is not a valid URL") from None
    if parsed.scheme != "https":
        raise _Invalid(RichErrorCode.URL_BLOCKED, f"{path} must use https")
    if parsed.username is not None or parsed.password is not None:
        raise _Invalid(RichErrorCode.URL_BLOCKED, f"{path} must not embed credentials")
    host = parsed.hostname
    if host is None or not any(
        host == allowed or host.endswith(f".{allowed}") for allowed in RICH_URL_HOSTS
    ):
        raise _Invalid(RichErrorCode.URL_BLOCKED, f"{path} host is not in the allowlist")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise _Invalid(RichErrorCode.URL_BLOCKED, f"{path} must not use an IP literal")
    try:
        port = parsed.port
    except ValueError:
        raise _Invalid(RichErrorCode.URL_BLOCKED, f"{path} has an invalid port") from None
    if port is not None and port != 443:
        raise _Invalid(RichErrorCode.URL_BLOCKED, f"{path} must use the default https port")
    return url


def _require_date(value: Any, path: str) -> str:
    if not isinstance(value, str) or not is_valid_genui_date(value):
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} must be a real YYYY-MM-DD date")
    return value


def _optional_date(raw: Mapping[str, Any], key: str, path: str) -> str | None:
    if key not in raw:
        return None
    return _require_date(raw[key], f"{path}.{key}")


def _require_children(
    raw: Mapping[str, Any],
    path: str,
    depth: int,
    state: _WalkState,
    *,
    minimum: int,
    maximum: int,
) -> list[dict[str, Any]]:
    children_value = _require_present(raw, "children", path)
    children = _require_list(
        children_value,
        f"{path}.children",
        minimum=minimum,
        maximum=maximum,
    )
    return [
        _validate_node(child, depth + 1, state, f"{path}.children[{index}]")
        for index, child in enumerate(children)
    ]


def _optional_gap(raw: Mapping[str, Any], path: str) -> int | None:
    if "gap" not in raw:
        return None
    gap = _require_int(raw["gap"], f"{path}.gap")
    if gap not in RICH_GAPS:
        raise _Invalid(
            RichErrorCode.FIELD_INVALID,
            f"{path}.gap must be one of {sorted(RICH_GAPS)}",
        )
    return gap


def _optional_columns(raw: Mapping[str, Any], path: str) -> int | None:
    if "columns" not in raw:
        return None
    columns = _require_int(raw["columns"], f"{path}.columns")
    if columns not in RICH_GRID_COLUMNS:
        raise _Invalid(
            RichErrorCode.FIELD_INVALID,
            f"{path}.columns must be one of {sorted(RICH_GRID_COLUMNS)}",
        )
    return columns


def _optional_string_list(
    raw: Mapping[str, Any],
    key: str,
    path: str,
    *,
    maximum_items: int,
    maximum_length: int,
) -> list[str] | None:
    if key not in raw:
        return None
    items = _require_list(
        raw[key],
        f"{path}.{key}",
        minimum=0,
        maximum=maximum_items,
    )
    return [
        _require_text(item, f"{path}.{key}[{index}]", maximum=maximum_length)
        for index, item in enumerate(items)
    ]


def _validate_container(
    raw: Mapping[str, Any],
    depth: int,
    state: _WalkState,
    path: str,
) -> dict[str, Any]:
    node_type = raw.get("type")
    if not isinstance(node_type, str):
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path}.type must be a string")
    if node_type == "Stack":
        _reject_unknown_fields(raw, _STACK_FIELDS, path)
        children = _require_children(raw, path, depth, state, minimum=1, maximum=RICH_MAX_CHILDREN)
        result: dict[str, Any] = {"type": node_type, "children": children}
        gap = _optional_gap(raw, path)
        if gap is not None:
            result["gap"] = gap
        return result
    if node_type == "Row":
        _reject_unknown_fields(raw, _ROW_FIELDS, path)
        children = _require_children(
            raw, path, depth, state, minimum=1, maximum=RICH_MAX_ROW_CHILDREN
        )
        result = {"type": node_type, "children": children}
        gap = _optional_gap(raw, path)
        if gap is not None:
            result["gap"] = gap
        return result
    if node_type == "Grid":
        _reject_unknown_fields(raw, _GRID_FIELDS, path)
        children = _require_children(raw, path, depth, state, minimum=1, maximum=RICH_MAX_CHILDREN)
        result = {"type": node_type, "children": children}
        gap = _optional_gap(raw, path)
        if gap is not None:
            result["gap"] = gap
        columns = _optional_columns(raw, path)
        if columns is not None:
            result["columns"] = columns
        return result
    if node_type == "Carousel":
        _reject_unknown_fields(raw, _CAROUSEL_FIELDS, path)
        children = _require_children(raw, path, depth, state, minimum=1, maximum=RICH_MAX_CHILDREN)
        result = {"type": node_type, "children": children}
        label = _optional_text(raw, "label", path, maximum=RICH_MAX_CAROUSEL_LABEL_LENGTH)
        if label is not None:
            result["label"] = label
        return result
    _reject_unknown_fields(raw, _SPLIT_VIEW_FIELDS, path)
    children = _require_children(raw, path, depth, state, minimum=2, maximum=2)
    result = {"type": node_type, "children": children}
    if "ratio" in raw:
        result["ratio"] = _require_enum(raw["ratio"], RICH_SPLIT_RATIOS, f"{path}.ratio")
    return result


def _validate_heading(
    raw: Mapping[str, Any], depth: int, state: _WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _HEADING_FIELDS, path)
    result: dict[str, Any] = {
        "type": "Heading",
        "text": _require_text(
            _require_present(raw, "text", path),
            f"{path}.text",
            maximum=RICH_MAX_TITLE_LENGTH,
        ),
    }
    if "level" in raw:
        level = _require_int(raw["level"], f"{path}.level")
        if level not in RICH_HEADING_LEVELS:
            raise _Invalid(
                RichErrorCode.FIELD_INVALID,
                f"{path}.level must be one of {sorted(RICH_HEADING_LEVELS)}",
            )
        result["level"] = level
    return result


def _validate_text(
    raw: Mapping[str, Any], depth: int, state: _WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _TEXT_FIELDS, path)
    result: dict[str, Any] = {
        "type": "Text",
        "text": _require_text(
            _require_present(raw, "text", path),
            f"{path}.text",
            maximum=RICH_MAX_TEXT_LENGTH,
        ),
    }
    if "tone" in raw:
        result["tone"] = _require_enum(raw["tone"], RICH_TEXT_TONES, f"{path}.tone")
    return result


def _validate_divider(
    raw: Mapping[str, Any], depth: int, state: _WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _DIVIDER_FIELDS, path)
    return {"type": "Divider"}


def _validate_image(
    raw: Mapping[str, Any], depth: int, state: _WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _IMAGE_FIELDS, path)
    result: dict[str, Any] = {
        "type": "Image",
        "url": _require_url(_require_present(raw, "url", path), f"{path}.url"),
        "alt": _require_text(
            _require_present(raw, "alt", path),
            f"{path}.alt",
            maximum=RICH_MAX_IMAGE_ALT_LENGTH,
        ),
    }
    caption = _optional_text(raw, "caption", path, maximum=RICH_MAX_IMAGE_CAPTION_LENGTH)
    if caption is not None:
        result["caption"] = caption
    if "aspect" in raw:
        result["aspect"] = _require_enum(raw["aspect"], RICH_IMAGE_ASPECTS, f"{path}.aspect")
    return result


def _validate_rating(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} must be an object")
    _reject_unknown_fields(value, _RATING_FIELDS, path)
    number = _require_number(_require_present(value, "value", path), f"{path}.value")
    if number < 0 or number > 10:
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path}.value must be between 0 and 10")
    scale = _require_int(_require_present(value, "scale", path), f"{path}.scale")
    if scale != 10:
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path}.scale must be 10")
    return {
        "value": number,
        "scale": scale,
        "source": _require_text(
            _require_present(value, "source", path),
            f"{path}.source",
            maximum=RICH_MAX_RATING_SOURCE_LENGTH,
        ),
    }


def _validate_media_item(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} must be an object")
    _reject_unknown_fields(value, _MEDIA_ITEM_FIELDS, path)
    media_type = _require_enum(
        _require_present(value, "media_type", path),
        RICH_MEDIA_TYPES,
        f"{path}.media_type",
    )
    provider = _require_enum(
        _require_present(value, "provider", path),
        RICH_PROVIDERS,
        f"{path}.provider",
    )
    source_name = _optional_text(
        value, "source_name", path, maximum=RICH_MAX_MEDIA_SOURCE_NAME_LENGTH
    )
    result: dict[str, Any] = {
        "provider": provider,
        "provider_id": _require_provider_id(
            _require_present(value, "provider_id", path), f"{path}.provider_id"
        ),
        "media_type": media_type,
        "title": _require_text(
            _require_present(value, "title", path),
            f"{path}.title",
            maximum=RICH_MAX_MEDIA_TITLE_LENGTH,
        ),
        "source_name": source_name
        if source_name is not None
        else RICH_MEDIA_SOURCE_NAMES[provider],
    }
    original_title = _optional_text(
        value, "original_title", path, maximum=RICH_MAX_MEDIA_TITLE_LENGTH
    )
    if original_title is not None:
        result["original_title"] = original_title
    for key in ("poster_url", "backdrop_url", "source_url"):
        if key in value:
            result[key] = _require_url(value[key], f"{path}.{key}")
    if "year" in value:
        result["year"] = _require_int(
            value["year"],
            f"{path}.year",
            minimum=RICH_MIN_YEAR,
            maximum=RICH_MAX_YEAR,
        )
    genres = _optional_string_list(
        value,
        "genres",
        path,
        maximum_items=RICH_MAX_GENRES,
        maximum_length=RICH_MAX_GENRE_LENGTH,
    )
    if genres is not None:
        result["genres"] = genres
    if "rating" in value:
        result["rating"] = _validate_rating(value["rating"], f"{path}.rating")
    overview = _optional_text(value, "overview", path, maximum=RICH_MAX_OVERVIEW_LENGTH)
    if overview is not None:
        result["overview"] = overview
    for key in ("directors", "cast"):
        credits = _optional_string_list(
            value,
            key,
            path,
            maximum_items=(RICH_MAX_MEDIA_DIRECTORS if key == "directors" else RICH_MAX_MEDIA_CAST),
            maximum_length=RICH_MAX_CREDIT_LENGTH,
        )
        if credits is not None:
            result[key] = credits
    if "episodes" in value:
        episodes = _require_int(
            value["episodes"],
            f"{path}.episodes",
            minimum=1,
            maximum=RICH_MAX_EPISODES,
        )
        # Provider listings often expose eps=1 for films. Validate the shape but
        # omit the inapplicable optional field so a valid movie card still renders.
        if media_type in {"tv", "anime"}:
            result["episodes"] = episodes
    status = _optional_text(value, "status", path, maximum=RICH_MAX_MEDIA_STATUS_LENGTH)
    if status is not None:
        result["status"] = status
    recommendation = _optional_text(
        value, "recommendation", path, maximum=RICH_MAX_DESCRIPTION_LENGTH
    )
    if recommendation is not None:
        result["recommendation"] = recommendation
    return result


def _validate_media_collection(
    raw: Mapping[str, Any], depth: int, state: _WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _MEDIA_COLLECTION_FIELDS, path)
    items = _require_list(
        _require_present(raw, "items", path),
        f"{path}.items",
        minimum=1,
        maximum=RICH_MAX_ITEMS,
    )
    result: dict[str, Any] = {
        "type": "MediaCollection",
        "items": [
            _validate_media_item(item, f"{path}.items[{index}]") for index, item in enumerate(items)
        ],
    }
    title = _optional_text(raw, "title", path, maximum=RICH_MAX_COLLECTION_TITLE_LENGTH)
    if title is not None:
        result["title"] = title
    if "layout" in raw:
        result["layout"] = _require_enum(raw["layout"], RICH_MEDIA_LAYOUTS, f"{path}.layout")
    return result


def _validate_media_detail(
    raw: Mapping[str, Any], depth: int, state: _WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _MEDIA_DETAIL_FIELDS, path)
    result: dict[str, Any] = {
        "type": "MediaDetail",
        "item": _validate_media_item(_require_present(raw, "item", path), f"{path}.item"),
    }
    if "sections" in raw:
        sections = _require_list(
            raw["sections"],
            f"{path}.sections",
            minimum=0,
            maximum=RICH_MAX_SECTIONS,
        )
        result["sections"] = [
            _validate_section(section, f"{path}.sections[{index}]")
            for index, section in enumerate(sections)
        ]
    return result


def _validate_section(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} must be an object")
    _reject_unknown_fields(value, _SECTION_FIELDS, path)
    return {
        "title": _require_text(
            _require_present(value, "title", path),
            f"{path}.title",
            maximum=RICH_MAX_SECTION_TITLE_LENGTH,
        ),
        "text": _require_text(
            _require_present(value, "text", path),
            f"{path}.text",
            maximum=RICH_MAX_TEXT_LENGTH,
        ),
    }


def _require_table_columns(
    raw: Mapping[str, Any],
    path: str,
    *,
    minimum: int,
    maximum: int,
) -> list[dict[str, str]]:
    columns = _require_list(
        _require_present(raw, "columns", path),
        f"{path}.columns",
        minimum=minimum,
        maximum=maximum,
    )
    canonical: list[dict[str, str]] = []
    seen: set[str] = set()
    for index, column in enumerate(columns):
        column_path = f"{path}.columns[{index}]"
        if isinstance(column, str):
            key = f"col{index + 1}"
            suffix = 2
            while key in seen:
                key = f"col{index + 1}_{suffix}"
                suffix += 1
            label = _require_text(
                column,
                column_path,
                maximum=RICH_MAX_TABLE_COLUMN_LABEL_LENGTH,
            )
        else:
            if not isinstance(column, Mapping):
                raise _Invalid(
                    RichErrorCode.FIELD_INVALID,
                    f"{column_path} must be a string or an object",
                )
            _reject_unknown_fields(column, _TABLE_COLUMN_FIELDS, column_path)
            key = _require_id(_require_present(column, "key", column_path), f"{column_path}.key")
            label = _require_text(
                _require_present(column, "label", column_path),
                f"{column_path}.label",
                maximum=RICH_MAX_TABLE_COLUMN_LABEL_LENGTH,
            )
        if key in seen:
            raise _Invalid(
                RichErrorCode.FIELD_INVALID,
                f"{column_path}.key duplicates {key!r}",
            )
        seen.add(key)
        canonical.append({"key": key, "label": label})
    return canonical


def _require_table_rows(
    raw: Mapping[str, Any],
    path: str,
    *,
    width: int,
    maximum: int,
    allow_highlight: bool,
) -> list[dict[str, Any]]:
    rows = _require_list(
        _require_present(raw, "rows", path),
        f"{path}.rows",
        minimum=1,
        maximum=maximum,
    )
    allowed = _TABLE_ROW_FIELDS if allow_highlight else frozenset({"cells"})
    canonical: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        row_path = f"{path}.rows[{index}]"
        if isinstance(row, Mapping):
            _reject_unknown_fields(row, allowed, row_path)
            cells_path = f"{row_path}.cells"
            cells = _require_exact_list(
                _require_present(row, "cells", row_path),
                cells_path,
                length=width,
            )
            highlight_present = "highlight" in row
            highlight = row.get("highlight")
        elif isinstance(row, list):
            cells_path = row_path
            cells = _require_exact_list(row, row_path, length=width)
            highlight_present = False
            highlight = None
        else:
            raise _Invalid(
                RichErrorCode.FIELD_INVALID,
                f"{row_path} must be an object or an array",
            )
        canonical_row: dict[str, Any] = {
            "cells": [
                _require_cell(cell, f"{cells_path}[{cell_index}]")
                for cell_index, cell in enumerate(cells)
            ]
        }
        if highlight_present:
            canonical_row["highlight"] = _require_bool(highlight, f"{row_path}.highlight")
        canonical.append(canonical_row)
    return canonical


def _validate_comparison_table(
    raw: Mapping[str, Any], depth: int, state: _WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _COMPARISON_TABLE_FIELDS, path)
    columns = _require_table_columns(
        raw,
        path,
        minimum=RICH_COMPARISON_MIN_COLUMNS,
        maximum=RICH_COMPARISON_MAX_COLUMNS,
    )
    result: dict[str, Any] = {
        "type": "ComparisonTable",
        "columns": columns,
        "rows": _require_table_rows(
            raw,
            path,
            width=len(columns),
            maximum=RICH_COMPARISON_MAX_ROWS,
            allow_highlight=True,
        ),
    }
    title = _optional_text(raw, "title", path, maximum=RICH_MAX_LABEL_LENGTH)
    if title is not None:
        result["title"] = title
    return result


def _validate_data_table(
    raw: Mapping[str, Any], depth: int, state: _WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _DATA_TABLE_FIELDS, path)
    columns = _require_table_columns(raw, path, minimum=1, maximum=RICH_TABLE_MAX_COLUMNS)
    result: dict[str, Any] = {
        "type": "DataTable",
        "columns": columns,
        "rows": _require_table_rows(
            raw,
            path,
            width=len(columns),
            maximum=RICH_TABLE_MAX_ROWS,
            allow_highlight=False,
        ),
    }
    title = _optional_text(raw, "title", path, maximum=RICH_MAX_LABEL_LENGTH)
    if title is not None:
        result["title"] = title
    return result


def _validate_chart(
    raw: Mapping[str, Any], depth: int, state: _WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _CHART_FIELDS, path)
    series = _require_list(
        _require_present(raw, "series", path),
        f"{path}.series",
        minimum=1,
        maximum=RICH_MAX_CHART_SERIES,
    )
    canonical_series: list[dict[str, Any]] = []
    for index, point in enumerate(series):
        point_path = f"{path}.series[{index}]"
        if not isinstance(point, Mapping):
            raise _Invalid(RichErrorCode.FIELD_INVALID, f"{point_path} must be an object")
        _reject_unknown_fields(point, _CHART_SERIES_FIELDS, point_path)
        canonical_series.append(
            {
                "label": _require_text(
                    _require_present(point, "label", point_path),
                    f"{point_path}.label",
                    maximum=RICH_MAX_CHART_LABEL_LENGTH,
                ),
                "value": _require_number(
                    _require_present(point, "value", point_path),
                    f"{point_path}.value",
                ),
            }
        )
    result: dict[str, Any] = {
        "type": "Chart",
        "kind": _require_enum(
            _require_present(raw, "kind", path), RICH_CHART_KINDS, f"{path}.kind"
        ),
        "series": canonical_series,
    }
    title = _optional_text(raw, "title", path, maximum=RICH_MAX_CHART_TITLE_LENGTH)
    if title is not None:
        result["title"] = title
    unit = _optional_text(raw, "unit", path, maximum=RICH_MAX_CHART_UNIT_LENGTH)
    if unit is not None:
        result["unit"] = unit
    source = _optional_text(raw, "source", path, maximum=RICH_MAX_CHART_SOURCE_LENGTH)
    if source is not None:
        result["source"] = source
    return result


def _validate_timeline(
    raw: Mapping[str, Any], depth: int, state: _WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _TIMELINE_FIELDS, path)
    items = _require_list(
        _require_present(raw, "items", path),
        f"{path}.items",
        minimum=1,
        maximum=RICH_MAX_TIMELINE_ITEMS,
    )
    canonical_items: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        item_path = f"{path}.items[{index}]"
        if isinstance(item, str):
            canonical_items.append(
                {
                    "title": _require_text(
                        item,
                        item_path,
                        maximum=RICH_MAX_TIMELINE_TITLE_LENGTH,
                    )
                }
            )
            continue
        if not isinstance(item, Mapping):
            raise _Invalid(
                RichErrorCode.FIELD_INVALID,
                f"{item_path} must be a string or an object",
            )
        _reject_unknown_fields(item, _TIMELINE_ITEM_FIELDS, item_path)
        canonical_item: dict[str, Any] = {
            "title": _require_text(
                _require_present(item, "title", item_path),
                f"{item_path}.title",
                maximum=RICH_MAX_TIMELINE_TITLE_LENGTH,
            )
        }
        date = _optional_text(item, "date", item_path, maximum=RICH_MAX_TIMELINE_DATE_LENGTH)
        if date is not None:
            canonical_item["date"] = date
        description = _optional_text(
            item,
            "description",
            item_path,
            maximum=RICH_MAX_TIMELINE_DESCRIPTION_LENGTH,
        )
        if description is not None:
            canonical_item["description"] = description
        canonical_items.append(canonical_item)
    result: dict[str, Any] = {"type": "Timeline", "items": canonical_items}
    title = _optional_text(raw, "title", path, maximum=RICH_MAX_LABEL_LENGTH)
    if title is not None:
        result["title"] = title
    return result


def _validate_process_steps(
    raw: Mapping[str, Any], depth: int, state: _WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _PROCESS_STEPS_FIELDS, path)
    steps = _require_list(
        _require_present(raw, "steps", path),
        f"{path}.steps",
        minimum=1,
        maximum=RICH_MAX_STEPS,
    )
    canonical_steps: list[dict[str, Any]] = []
    for index, step in enumerate(steps):
        step_path = f"{path}.steps[{index}]"
        if isinstance(step, str):
            canonical_steps.append(
                {
                    "title": _require_text(
                        step,
                        step_path,
                        maximum=RICH_MAX_STEP_TITLE_LENGTH,
                    )
                }
            )
            continue
        if not isinstance(step, Mapping):
            raise _Invalid(
                RichErrorCode.FIELD_INVALID,
                f"{step_path} must be a string or an object",
            )
        _reject_unknown_fields(step, _PROCESS_STEP_FIELDS, step_path)
        canonical_step: dict[str, Any] = {
            "title": _require_text(
                _require_present(step, "title", step_path),
                f"{step_path}.title",
                maximum=RICH_MAX_STEP_TITLE_LENGTH,
            )
        }
        description = _optional_text(
            step,
            "description",
            step_path,
            maximum=RICH_MAX_STEP_DESCRIPTION_LENGTH,
        )
        if description is not None:
            canonical_step["description"] = description
        canonical_steps.append(canonical_step)
    result: dict[str, Any] = {"type": "ProcessSteps", "steps": canonical_steps}
    title = _optional_text(raw, "title", path, maximum=RICH_MAX_LABEL_LENGTH)
    if title is not None:
        result["title"] = title
    return result


def _validate_person_profile(
    raw: Mapping[str, Any], depth: int, state: _WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _PERSON_PROFILE_FIELDS, path)
    result: dict[str, Any] = {
        "type": "PersonProfile",
        "name": _require_text(
            _require_present(raw, "name", path),
            f"{path}.name",
            maximum=RICH_MAX_PERSON_NAME_LENGTH,
        ),
    }
    role = _optional_text(raw, "role", path, maximum=RICH_MAX_PERSON_ROLE_LENGTH)
    if role is not None:
        result["role"] = role
    if "avatar_url" in raw:
        result["avatar_url"] = _require_url(raw["avatar_url"], f"{path}.avatar_url")
    summary = _optional_text(raw, "summary", path, maximum=RICH_MAX_PERSON_SUMMARY_LENGTH)
    if summary is not None:
        result["summary"] = summary
    if "facts" in raw:
        facts = _require_list(
            raw["facts"],
            f"{path}.facts",
            minimum=0,
            maximum=RICH_MAX_PERSON_FACTS,
        )
        result["facts"] = [
            _validate_person_fact(fact, f"{path}.facts[{index}]")
            for index, fact in enumerate(facts)
        ]
    if "works" in raw:
        works = _require_list(
            raw["works"],
            f"{path}.works",
            minimum=0,
            maximum=RICH_MAX_PERSON_WORKS,
        )
        result["works"] = [
            _validate_person_work(work, f"{path}.works[{index}]")
            for index, work in enumerate(works)
        ]
    return result


def _validate_person_fact(value: Any, path: str) -> dict[str, str]:
    if isinstance(value, str):
        return {
            "value": _require_text(
                value,
                path,
                maximum=RICH_MAX_FACT_VALUE_LENGTH,
            )
        }
    if not isinstance(value, Mapping):
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} must be a string or an object")
    _reject_unknown_fields(value, _PERSON_FACT_FIELDS, path)
    result: dict[str, str] = {
        "value": _require_text(
            _require_present(value, "value", path),
            f"{path}.value",
            maximum=RICH_MAX_FACT_VALUE_LENGTH,
        )
    }
    label = _optional_text(value, "label", path, maximum=RICH_MAX_FACT_LABEL_LENGTH)
    if label is not None:
        result = {"label": label, **result}
    return result


def _validate_person_work(value: Any, path: str) -> dict[str, str]:
    if isinstance(value, str):
        return {
            "title": _require_text(
                value,
                path,
                maximum=RICH_MAX_WORK_TITLE_LENGTH,
            )
        }
    if not isinstance(value, Mapping):
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} must be a string or an object")
    _reject_unknown_fields(value, _PERSON_WORK_FIELDS, path)
    work: dict[str, str] = {
        "title": _require_text(
            _require_present(value, "title", path),
            f"{path}.title",
            maximum=RICH_MAX_WORK_TITLE_LENGTH,
        )
    }
    meta = _optional_text(value, "meta", path, maximum=RICH_MAX_WORK_META_LENGTH)
    if meta is not None:
        work["meta"] = meta
    return work


def _validate_knowledge_card(
    raw: Mapping[str, Any], depth: int, state: _WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _KNOWLEDGE_CARD_FIELDS, path)
    result: dict[str, Any] = {
        "type": "KnowledgeCard",
        "title": _require_text(
            _require_present(raw, "title", path),
            f"{path}.title",
            maximum=RICH_MAX_KNOWLEDGE_TITLE_LENGTH,
        ),
    }
    summary = _optional_text(raw, "summary", path, maximum=RICH_MAX_KNOWLEDGE_SUMMARY_LENGTH)
    if summary is not None:
        result["summary"] = summary
    if "points" in raw:
        points = _require_list(
            raw["points"],
            f"{path}.points",
            minimum=0,
            maximum=RICH_MAX_KNOWLEDGE_POINTS,
        )
        result["points"] = [
            _require_text(
                point,
                f"{path}.points[{index}]",
                maximum=RICH_MAX_KNOWLEDGE_POINT_LENGTH,
            )
            for index, point in enumerate(points)
        ]
    source = _optional_text(raw, "source", path, maximum=RICH_MAX_KNOWLEDGE_SOURCE_LENGTH)
    if source is not None:
        result["source"] = source
    return result


def _validate_stats(
    raw: Mapping[str, Any], depth: int, state: _WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _STATS_FIELDS, path)
    items = _require_list(
        _require_present(raw, "items", path),
        f"{path}.items",
        minimum=1,
        maximum=RICH_MAX_STAT_ITEMS,
    )
    canonical: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        item_path = f"{path}.items[{index}]"
        if not isinstance(item, Mapping):
            raise _Invalid(RichErrorCode.FIELD_INVALID, f"{item_path} must be an object")
        _reject_unknown_fields(item, _STAT_FIELDS, item_path)
        stat: dict[str, Any] = {
            "label": _require_text(
                _require_present(item, "label", item_path),
                f"{item_path}.label",
                maximum=RICH_MAX_STAT_LABEL_LENGTH,
            ),
            "value": _require_text(
                _require_present(item, "value", item_path),
                f"{item_path}.value",
                maximum=RICH_MAX_STAT_VALUE_LENGTH,
            ),
        }
        unit = _optional_text(item, "unit", item_path, maximum=RICH_MAX_STAT_UNIT_LENGTH)
        if unit is not None:
            stat["unit"] = unit
        canonical.append(stat)
    return {"type": "Stats", "items": canonical}


def _choice_defaults(
    raw: Mapping[str, Any],
    path: str,
    *,
    multiple: bool,
    allowed: set[str],
) -> tuple[str, ...]:
    if "defaultValue" not in raw:
        return ()
    value = raw["defaultValue"]
    if isinstance(value, str):
        raw_values: list[Any] = [value]
    elif isinstance(value, list):
        raw_values = value
    else:
        raise _Invalid(
            RichErrorCode.FIELD_INVALID,
            f"{path}.defaultValue must be a string or an array",
        )
    if len(raw_values) > RICH_MAX_DEFAULT_VALUES:
        raise _Invalid(
            RichErrorCode.FIELD_INVALID,
            f"{path}.defaultValue allows at most {RICH_MAX_DEFAULT_VALUES} values",
        )
    selected: list[str] = []
    for index, item in enumerate(raw_values):
        item_path = f"{path}.defaultValue[{index}]"
        selected_value = _require_option_value(item, item_path)
        if selected_value not in allowed:
            raise _Invalid(
                RichErrorCode.FIELD_INVALID,
                f"{item_path} is not one of the ChoiceGroup options",
            )
        if selected_value in selected:
            raise _Invalid(RichErrorCode.FIELD_INVALID, f"{item_path} duplicates a default value")
        selected.append(selected_value)
    if not multiple and len(selected) > 1:
        raise _Invalid(
            RichErrorCode.FIELD_INVALID,
            f"{path}.defaultValue allows at most one value when multiple is false",
        )
    return tuple(selected)


def _validate_choice_group(
    raw: Mapping[str, Any], depth: int, state: _WalkState, path: str
) -> dict[str, Any]:
    del depth
    _reject_unknown_fields(raw, _CHOICE_GROUP_FIELDS, path)
    control_id = _require_id(_require_present(raw, "id", path), f"{path}.id")
    if control_id in state.controls:
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path}.id duplicates control {control_id!r}")
    options_raw = _require_list(
        _require_present(raw, "options", path),
        f"{path}.options",
        minimum=1,
        maximum=RICH_MAX_OPTION_COUNT,
    )
    options: list[RichChoiceOption] = []
    option_values: set[str] = set()
    for index, option in enumerate(options_raw):
        option_path = f"{path}.options[{index}]"
        if not isinstance(option, Mapping):
            raise _Invalid(RichErrorCode.FIELD_INVALID, f"{option_path} must be an object")
        _reject_unknown_fields(option, _CHOICE_OPTION_FIELDS, option_path)
        option_value = _require_option_value(
            _require_present(option, "value", option_path),
            f"{option_path}.value",
        )
        if option_value in option_values:
            raise _Invalid(
                RichErrorCode.FIELD_INVALID,
                f"{option_path}.value duplicates {option_value!r}",
            )
        option_values.add(option_value)
        options.append(
            RichChoiceOption(
                value=option_value,
                label=_require_text(
                    _require_present(option, "label", option_path),
                    f"{option_path}.label",
                    maximum=RICH_MAX_OPTION_LABEL_LENGTH,
                ),
                description=_optional_text(
                    option,
                    "description",
                    option_path,
                    maximum=RICH_MAX_OPTION_DESCRIPTION_LENGTH,
                ),
            )
        )
    multiple = _require_bool(_require_present(raw, "multiple", path), f"{path}.multiple")
    label = _optional_text(raw, "label", path, maximum=RICH_MAX_CONTROL_LABEL_LENGTH)
    defaults = _choice_defaults(raw, path, multiple=multiple, allowed=option_values)
    state.controls[control_id] = RichChoiceGroup(
        control_id=control_id,
        multiple=multiple,
        options=tuple(options),
        label=label,
        default_values=defaults,
    )
    canonical: dict[str, Any] = {
        "type": "ChoiceGroup",
        "id": control_id,
        "multiple": multiple,
        "options": [
            {
                "value": option.value,
                "label": option.label,
                **({"description": option.description} if option.description is not None else {}),
            }
            for option in options
        ],
    }
    if label is not None:
        canonical["label"] = label
    if defaults:
        canonical["defaultValue"] = list(defaults) if multiple else defaults[0]
    return canonical


def _validate_date_picker(
    raw: Mapping[str, Any], depth: int, state: _WalkState, path: str
) -> dict[str, Any]:
    del depth
    _reject_unknown_fields(raw, _DATE_PICKER_FIELDS, path)
    control_id = _require_id(_require_present(raw, "id", path), f"{path}.id")
    if control_id in state.controls:
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path}.id duplicates control {control_id!r}")
    label = _optional_text(raw, "label", path, maximum=RICH_MAX_CONTROL_LABEL_LENGTH)
    default_value = _optional_date(raw, "defaultValue", path)
    min_date = _optional_date(raw, "min", path)
    max_date = _optional_date(raw, "max", path)
    if min_date is not None and max_date is not None and min_date > max_date:
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path}.min must not be after {path}.max")
    if default_value is not None and min_date is not None and default_value < min_date:
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path}.defaultValue is before {path}.min")
    if default_value is not None and max_date is not None and default_value > max_date:
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path}.defaultValue is after {path}.max")
    state.controls[control_id] = RichDatePicker(
        control_id=control_id,
        label=label,
        default_value=default_value,
        min_date=min_date,
        max_date=max_date,
    )
    canonical: dict[str, Any] = {"type": "DatePicker", "id": control_id}
    if label is not None:
        canonical["label"] = label
    if default_value is not None:
        canonical["defaultValue"] = default_value
    if min_date is not None:
        canonical["min"] = min_date
    if max_date is not None:
        canonical["max"] = max_date
    return canonical


def _validate_button(
    raw: Mapping[str, Any], depth: int, state: _WalkState, path: str
) -> dict[str, Any]:
    del depth
    _reject_unknown_fields(raw, _BUTTON_FIELDS, path)
    label = _require_text(
        _require_present(raw, "label", path),
        f"{path}.label",
        maximum=RICH_MAX_BUTTON_LABEL_LENGTH,
    )
    action = _require_enum(_require_present(raw, "action", path), RICH_ACTIONS, f"{path}.action")
    variant = (
        _require_enum(raw["variant"], RICH_BUTTON_VARIANTS, f"{path}.variant")
        if "variant" in raw
        else None
    )
    sources_raw = _require_list(
        _require_present(raw, "sources", path),
        f"{path}.sources",
        minimum=1,
        maximum=RICH_MAX_SOURCES,
    )
    sources = tuple(
        _require_option_value(source, f"{path}.sources[{index}]")
        for index, source in enumerate(sources_raw)
    )
    if len(set(sources)) != len(sources):
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path}.sources must be unique")
    state.buttons.append(RichButton(label=label, action=action, sources=sources))
    node = {"type": "Button", "label": label, "action": action, "sources": list(sources)}
    if variant is not None:
        node["variant"] = variant
    state.button_nodes.append(node)
    return node


_NODE_VALIDATORS: dict[str, Callable[[Mapping[str, Any], int, _WalkState, str], dict[str, Any]]] = {
    "Stack": _validate_container,
    "Row": _validate_container,
    "Grid": _validate_container,
    "Carousel": _validate_container,
    "SplitView": _validate_container,
    "Heading": _validate_heading,
    "Text": _validate_text,
    "Divider": _validate_divider,
    "Image": _validate_image,
    "MediaCollection": _validate_media_collection,
    "MediaDetail": _validate_media_detail,
    "ComparisonTable": _validate_comparison_table,
    "DataTable": _validate_data_table,
    "Chart": _validate_chart,
    "Timeline": _validate_timeline,
    "ProcessSteps": _validate_process_steps,
    "PersonProfile": _validate_person_profile,
    "KnowledgeCard": _validate_knowledge_card,
    "Stats": _validate_stats,
    "ChoiceGroup": _validate_choice_group,
    "DatePicker": _validate_date_picker,
    "Button": _validate_button,
}


def _validate_node(raw: Any, depth: int, state: _WalkState, path: str) -> dict[str, Any]:
    if depth > RICH_MAX_DEPTH:
        raise _Invalid(
            RichErrorCode.DEPTH_EXCEEDED,
            f"{path} exceeds max depth {RICH_MAX_DEPTH}",
        )
    if not isinstance(raw, Mapping):
        raise _Invalid(RichErrorCode.FIELD_INVALID, f"{path} must be an object")
    node_type = raw.get("type")
    if not isinstance(node_type, str) or node_type not in RICH_NODE_TYPES:
        raise _Invalid(
            RichErrorCode.UNKNOWN_TYPE,
            f"{path}.type {node_type!r} is not a supported v2 node type",
        )
    state.nodes += 1
    if state.nodes > RICH_MAX_NODES:
        raise _Invalid(
            RichErrorCode.LIMIT_EXCEEDED,
            f"block exceeds {RICH_MAX_NODES} nodes",
        )
    # ChoiceGroup/DatePicker use `id` as their required control identity; every
    # other node may carry an optional generic node id (frontend already allows
    # it and registry/layout never depend on it).
    uses_control_id = node_type in RICH_CONTROL_TYPES
    node_id = _require_id(raw["id"], f"{path}.id") if not uses_control_id and "id" in raw else None
    payload = (
        {key: value for key, value in raw.items() if key != "id"} if node_id is not None else raw
    )
    validator = _NODE_VALIDATORS[node_type]
    canonical = validator(payload, depth, state, path)
    if node_id is not None:
        canonical["id"] = node_id
    return canonical


def _normalize_button_sources(state: _WalkState) -> None:
    referenced: set[str] = set()
    for index, (button, node) in enumerate(zip(state.buttons, state.button_nodes, strict=True)):
        normalized: list[str] = []
        for raw_source in button.sources:
            canonical_source = raw_source
            if canonical_source not in state.controls:
                owners = [
                    control_id
                    for control_id, control in state.controls.items()
                    if isinstance(control, RichChoiceGroup)
                    and any(option.value == raw_source for option in control.options)
                ]
                if not owners:
                    raise _Invalid(
                        RichErrorCode.SOURCE_INVALID,
                        f"button source {raw_source!r} is not a control in the same block",
                    )
                if len(owners) > 1:
                    raise _Invalid(
                        RichErrorCode.SOURCE_INVALID,
                        f"button source {raw_source!r} matches options in multiple controls",
                    )
                canonical_source = owners[0]
            if canonical_source not in normalized:
                normalized.append(canonical_source)
        for source_id in normalized:
            if source_id not in state.controls:
                raise _Invalid(
                    RichErrorCode.SOURCE_INVALID,
                    f"button source {source_id!r} is not a control in the same block",
                )
            if source_id in referenced:
                raise _Invalid(
                    RichErrorCode.SOURCE_INVALID,
                    f"control {source_id!r} is referenced by multiple buttons",
                )
            referenced.add(source_id)
        node["sources"] = list(normalized)
        state.buttons[index] = RichButton(
            label=button.label,
            action=button.action,
            sources=tuple(normalized),
        )


def _validate_payload(payload: Any) -> RichDocument:
    if not isinstance(payload, Mapping):
        raise _Invalid(RichErrorCode.FIELD_INVALID, "payload must be a JSON object")
    _reject_unknown_fields(payload, frozenset({"specVersion", "root"}), "payload")
    version = _require_present(payload, "specVersion", "payload")
    if isinstance(version, bool) or not isinstance(version, int):
        raise _Invalid(RichErrorCode.VERSION_INVALID, "payload.specVersion must be integer 2")
    if version != RICH_SPEC_VERSION:
        raise _Invalid(
            RichErrorCode.VERSION_INVALID,
            f"payload.specVersion must be {RICH_SPEC_VERSION}",
        )
    root = _require_present(payload, "root", "payload")
    state = _WalkState()
    canonical_root = _validate_node(root, 1, state, "root")
    _normalize_button_sources(state)
    return RichDocument(
        root=canonical_root,
        controls=MappingProxyType(dict(state.controls)),
        buttons=tuple(state.buttons),
    )


def validate_rich_line(line: str) -> RichLineResult:
    """Validate one protocol line without needing the surrounding answer."""

    try:
        byte_length = len(line.encode("utf-8"))
    except UnicodeEncodeError:
        return RichLineResult(error=RichErrorCode.FIELD_INVALID, reason="line is not valid UTF-8")
    if byte_length > RICH_MAX_LINE_BYTES:
        return RichLineResult(
            error=RichErrorCode.LIMIT_EXCEEDED,
            reason=f"line exceeds {RICH_MAX_LINE_BYTES} bytes",
        )
    if not line.startswith(RICH_OUTPUT_PREFIX):
        return RichLineResult(
            error=RichErrorCode.FIELD_INVALID,
            reason="line must start with the v2 protocol prefix",
        )
    raw_payload = line[len(RICH_OUTPUT_PREFIX) :]
    try:
        if raw_payload.lstrip().startswith("{"):
            # Only the first complete JSON object is authoritative. Trailing
            # characters after that object are ignored; malformed/unclosed
            # objects still fail closed and are never patched.
            payload, _end = json.JSONDecoder().raw_decode(raw_payload.lstrip())
        else:
            payload = json.loads(raw_payload)
    except json.JSONDecodeError:
        return RichLineResult(error=RichErrorCode.INVALID_JSON, reason="payload must be valid JSON")
    try:
        document = _validate_payload(payload)
    except _Invalid as error:
        return RichLineResult(error=error.code, reason=error.reason)
    return RichLineResult(document=document)


def validate_rich_root(root: Any) -> RichValidationResult:
    """Validate one root node (fixture/API convenience); returns document or code."""

    state = _WalkState()
    try:
        canonical_root = _validate_node(root, 1, state, "root")
        _normalize_button_sources(state)
    except _Invalid as error:
        return RichValidationResult(error=error.code, reason=error.reason)
    return RichValidationResult(
        document=RichDocument(
            root=canonical_root,
            controls=MappingProxyType(dict(state.controls)),
            buttons=tuple(state.buttons),
        )
    )


def _flush_text(parts: list[RichPart], lines: list[str]) -> None:
    if lines:
        parts.append(RichTextPart(text="\n".join(lines)))
        lines.clear()


def parse_rich_lines(text: str, *, enabled: bool = True) -> RichParseResult:
    """Split an answer into text parts, valid v2 blocks and per-line degradations.

    Only unindented, non-fenced protocol lines are parsed.  Invalid lines never
    consume a block index and are removed from the plain-text parts (the raw JSON
    is not replayed); every valid block is kept in protocol order (no fixed
    per-answer block count; each line remains bounded by its own limits).
    """

    if not isinstance(text, str):
        raise TypeError("text must be a str")
    if not enabled:
        return RichParseResult(parts=(RichTextPart(text=text),))
    parts: list[RichPart] = []
    text_lines: list[str] = []
    block_index = 0
    for line_number, raw, inside_fence in _iter_markdown_lines(text):
        body = _line_body(raw)
        if inside_fence or not is_rich_line(body):
            text_lines.append(raw)
            continue
        result = validate_rich_line(body)
        if result.document is None:
            _flush_text(parts, text_lines)
            parts.append(
                RichInvalidPart(
                    line_number=line_number,
                    code=result.error or RichErrorCode.FIELD_INVALID,
                )
            )
            continue
        _flush_text(parts, text_lines)
        parts.append(
            RichBlock(
                index=block_index,
                source_line=body,
                document=result.document,
            )
        )
        block_index += 1
    _flush_text(parts, text_lines)
    return RichParseResult(parts=tuple(parts))


def iter_rich_blocks(text: str) -> Iterator[RichBlock]:
    """Yield only the valid v2 blocks of an answer, in protocol order."""

    yield from parse_rich_lines(text).blocks


def collect_rich_controls(root: Mapping[str, Any]) -> RichControlSet:
    """Collect controls/buttons from a (already canonical) root node.

    Raises :class:`ValueError` when the node does not validate; callers normally
    validate first and use :attr:`RichDocument.controls` directly.
    """

    result = validate_rich_root(root)
    if result.document is None:
        raise ValueError(f"invalid rich root: {result.error.value if result.error else '?'}")
    return RichControlSet(controls=result.document.controls, buttons=result.document.buttons)


def _truncate(text: str, maximum: int) -> str:
    if len(text) <= maximum:
        return text
    return text[: maximum - 1] + "…"


def _describe_media_entity(item: Mapping[str, Any]) -> str:
    title = item.get("title", "?")
    provider = item.get("provider", "?")
    provider_id = item.get("provider_id", "?")
    return f"{title}/{provider}:{provider_id}"


def _first_mapping_title(items: Any) -> Any:
    if isinstance(items, list) and items and isinstance(items[0], Mapping):
        return items[0].get("title")
    return "?"


def _describe_node(node: Mapping[str, Any], depth: int = 0) -> str:
    node_type = node.get("type")
    if not isinstance(node_type, str):
        return "Unknown"
    if node_type in RICH_CONTAINER_TYPES:
        if depth >= 2:
            return f"{node_type}(…)"
        children = node.get("children")
        child_list = children if isinstance(children, list) else []
        inner = "；".join(
            _describe_node(child, depth + 1) for child in child_list if isinstance(child, Mapping)
        )
        label = node.get("label")
        head = f"{node_type}《{label}》" if isinstance(label, str) and label else node_type
        return f"{head}({inner})"
    if node_type == "MediaCollection":
        items = node.get("items")
        item_list = items if isinstance(items, list) else []
        entities = "；".join(
            _describe_media_entity(item) for item in item_list if isinstance(item, Mapping)
        )
        title = node.get("title")
        head = (
            f"MediaCollection《{title}》" if isinstance(title, str) and title else "MediaCollection"
        )
        return f"{head}({len(item_list)})：{entities}"
    if node_type == "MediaDetail":
        item = node.get("item")
        entity = _describe_media_entity(item) if isinstance(item, Mapping) else "?"
        return f"MediaDetail：{entity}"
    if node_type == "ComparisonTable":
        columns = node.get("columns")
        column_list = columns if isinstance(columns, list) else []
        labels = "/".join(
            str(column.get("label", "?")) for column in column_list if isinstance(column, Mapping)
        )
        rows = node.get("rows")
        row_count = len(rows) if isinstance(rows, list) else 0
        title = node.get("title")
        head = (
            f"ComparisonTable《{title}》" if isinstance(title, str) and title else "ComparisonTable"
        )
        return f"{head}：{labels}，{row_count} 行"
    if node_type == "DataTable":
        columns = node.get("columns")
        column_count = len(columns) if isinstance(columns, list) else 0
        rows = node.get("rows")
        row_count = len(rows) if isinstance(rows, list) else 0
        title = node.get("title")
        head = f"DataTable《{title}》" if isinstance(title, str) and title else "DataTable"
        return f"{head}：{column_count} 列 × {row_count} 行"
    if node_type == "Chart":
        kind = node.get("kind", "?")
        series = node.get("series")
        series_list = series if isinstance(series, list) else []
        labels = "/".join(
            str(point.get("label", "?")) for point in series_list if isinstance(point, Mapping)
        )
        title = node.get("title")
        head = f"Chart({kind}" + (f"，{title}" if isinstance(title, str) and title else "")
        return f"{head}：{labels})"
    if node_type == "Timeline":
        items = node.get("items")
        item_list = items if isinstance(items, list) else []
        first = _first_mapping_title(item_list)
        return f"Timeline：{len(item_list)} 项，首项 {first}"
    if node_type == "ProcessSteps":
        steps = node.get("steps")
        step_list = steps if isinstance(steps, list) else []
        first = _first_mapping_title(step_list)
        return f"ProcessSteps：{len(step_list)} 步，首步 {first}"
    if node_type == "PersonProfile":
        name = node.get("name", "?")
        role = node.get("role")
        return f"PersonProfile({name}" + (f"，{role})" if isinstance(role, str) and role else ")")
    if node_type == "KnowledgeCard":
        return f"KnowledgeCard({node.get('title', '?')})"
    if node_type == "Stats":
        items = node.get("items")
        item_list = items if isinstance(items, list) else []
        parts = [
            f"{item.get('label', '?')}={item.get('value', '?')}"
            for item in item_list
            if isinstance(item, Mapping)
        ]
        return f"Stats({'；'.join(parts)})"
    if node_type == "Heading":
        return f"Heading({_truncate(str(node.get('text', '?')), 40)})"
    if node_type == "Text":
        return f"Text({_truncate(str(node.get('text', '?')), 40)})"
    if node_type == "Image":
        return f"Image({_truncate(str(node.get('alt', '?')), 40)})"
    if node_type == "Divider":
        return "Divider"
    if node_type == "ChoiceGroup":
        options = node.get("options")
        option_list = options if isinstance(options, list) else []
        labels = "、".join(
            str(option.get("label", "?")) for option in option_list if isinstance(option, Mapping)
        )
        label = node.get("label")
        head = str(label) if isinstance(label, str) and label else str(node.get("id", "?"))
        return f"ChoiceGroup({head}：{labels})"
    if node_type == "DatePicker":
        label = node.get("label")
        head = str(label) if isinstance(label, str) and label else str(node.get("id", "?"))
        return f"DatePicker({head})"
    if node_type == "Button":
        return f"Button({node.get('label', '?')})"
    return f"{node_type}"


def summarize_rich_block(root: Mapping[str, Any]) -> str:
    """Deterministic ≤600-char history summary for one validated v2 block."""

    summary = f"[富内容：{_describe_node(root)}]"
    return _truncate(summary, RICH_MAX_SUMMARY_LENGTH)


def project_rich_history_content(content: str) -> str:
    """Replace v2 protocol lines with deterministic summaries; keep prose untouched.

    There is no fixed block-count cap, but all generated rich summaries /
    placeholders in one assistant entry share a total character budget so a
    long answer cannot make the model-facing history grow without bound.
    Ordinary Markdown prose is never charged to this budget.  Valid blocks over
    budget collapse into one deterministic omission marker (the raw JSON is
    never replayed); frontend rendering and reference resolution still see all
    blocks from the authoritative body.
    """

    rows = list(_iter_markdown_lines(content))
    protocol_lines = sum(
        1
        for _line_number, raw, inside_fence in rows
        if not inside_fence and is_rich_line(_line_body(raw))
    )
    # Reserve room for the largest possible omission marker (one digit per
    # protocol line, the worst case when every block is omitted).
    overflow_marker = (
        f"[富内容：另有 {protocol_lines} 个块因摘要预算省略]" if protocol_lines else ""
    )
    summary_budget = max(0, RICH_MAX_HISTORY_SUMMARY_CHARS - len(overflow_marker))
    lines: list[str] = []
    used_chars = 0
    omitted_blocks = 0
    omission_at: int | None = None
    for _line_number, raw, inside_fence in rows:
        body = _line_body(raw)
        if inside_fence or not is_rich_line(body):
            lines.append(raw)
            continue
        result = validate_rich_line(body)
        candidate = (
            "[富内容：无效块]"
            if result.document is None
            else summarize_rich_block(result.document.root)
        )
        if used_chars + len(candidate) <= summary_budget:
            used_chars += len(candidate)
            lines.append(candidate)
        else:
            if omission_at is None:
                omission_at = len(lines)
            omitted_blocks += 1
    if omitted_blocks:
        assert omission_at is not None
        lines.insert(
            omission_at,
            f"[富内容：另有 {omitted_blocks} 个块因摘要预算省略]",
        )
    projected = "\n".join(lines)
    return _strip_leaked_protocol_fragments(
        projected,
        strip_incomplete_rich_prefixes=(RICH_OUTPUT_PREFIX.rstrip(),),
    )


def resolve_rich_selection(
    content: str,
    *,
    block_index: int,
    control_id: str,
    values: Sequence[str],
) -> GenuiSelectionSnapshot:
    """Re-validate one ``ui_selection`` against a committed v2 assistant body."""

    if isinstance(block_index, bool) or not isinstance(block_index, int) or block_index < 0:
        raise GenuiSelectionError("block_index")
    if not isinstance(control_id, str) or not control_id:
        raise GenuiSelectionError("control_id")
    if isinstance(values, str) or not isinstance(values, Sequence):
        raise GenuiSelectionError("values")
    selected = tuple(values)
    if not selected or len(selected) > RICH_MAX_SELECTION_VALUES:
        raise GenuiSelectionError("values")
    if any(not isinstance(value, str) for value in selected):
        raise GenuiSelectionError("values")
    if len(set(selected)) != len(selected):
        raise GenuiSelectionError("values")
    blocks = parse_rich_lines(content).blocks
    if block_index >= len(blocks):
        raise GenuiSelectionError("block_index")
    block = blocks[block_index]
    control = block.controls.get(control_id)
    if control is None:
        raise GenuiSelectionError("control_id")
    if not any(control_id in button.sources for button in block.buttons):
        raise GenuiSelectionError("control_not_submittable")
    if isinstance(control, RichChoiceGroup):
        option_map = {option.value: option for option in control.options}
        if any(value not in option_map for value in selected):
            raise GenuiSelectionError("values")
        if not control.multiple and len(selected) != 1:
            raise GenuiSelectionError("values")
        subtitle = "、".join(option_map[value].label for value in selected)
        title = control.label if control.label is not None else "选项"
    else:
        if len(selected) != 1:
            raise GenuiSelectionError("values")
        selected_date = selected[0]
        if not is_valid_genui_date(selected_date):
            raise GenuiSelectionError("values")
        if control.min_date is not None and selected_date < control.min_date:
            raise GenuiSelectionError("values")
        if control.max_date is not None and selected_date > control.max_date:
            raise GenuiSelectionError("values")
        subtitle = selected_date
        title = control.label if control.label is not None else "日期"
    return GenuiSelectionSnapshot(
        title=title, subtitle=subtitle, projected_text=f"{title}：{subtitle}"
    )


def rich_instruction_component() -> InstructionComponent:
    """Trusted EXTENSION_PROTOCOL component injected only for spec_version 2."""

    return InstructionComponent(
        component_id=RICH_INSTRUCTION_COMPONENT_ID,
        kind=InstructionComponentKind.EXTENSION_PROTOCOL,
        version=RICH_INSTRUCTION_COMPONENT_VERSION,
        content=build_rich_instruction(),
    )


def genui_run_option_for(spec_version: int) -> dict[str, dict[str, int]]:
    """Build the persisted per-Run enablement fact for a supported spec version."""

    if isinstance(spec_version, bool) or spec_version not in GENUI_SUPPORTED_SPEC_VERSIONS:
        raise ValueError("genui spec_version must be 1 or 2")
    return {GENUI_RUN_OPTION_KEY: {"spec_version": spec_version}}


def supported_genui_spec_version(run_options: Mapping[str, Any]) -> int | None:
    """Read the advertised v1/v2 spec version from frozen ``run_options``."""

    raw = run_options.get(GENUI_RUN_OPTION_KEY)
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise ValueError("genui run option must be an object")
    if set(raw) != {"spec_version"}:
        raise ValueError("genui run option only supports spec_version")
    version = raw.get("spec_version")
    if isinstance(version, bool) or not isinstance(version, int):
        raise ValueError("genui spec_version must be an integer")
    if version not in GENUI_SUPPORTED_SPEC_VERSIONS:
        raise ValueError("genui spec_version must be 1 or 2")
    return version


__all__ = [
    "GENUI_SUPPORTED_SPEC_VERSIONS",
    "RICH_ACTIONS",
    "RICH_CHART_KINDS",
    "RICH_CONTAINER_TYPES",
    "RICH_CONTENT_TYPES",
    "RICH_CONTROL_TYPES",
    "RICH_GRID_COLUMNS",
    "RICH_GAPS",
    "RICH_HEADING_LEVELS",
    "RICH_IMAGE_ASPECTS",
    "RICH_ID_PATTERN",
    "RICH_INSTRUCTION_COMPONENT_ID",
    "RICH_INSTRUCTION_COMPONENT_VERSION",
    "RICH_INSTRUCTION_EXAMPLE_ROOT",
    "RICH_INSTRUCTION_MEDIA_DETAIL_EXAMPLE_ROOT",
    "RICH_MEDIA_DETAIL_EXAMPLE_LINE",
    "RICH_MEDIA_LAYOUTS",
    "RICH_MEDIA_SOURCE_NAMES",
    "RICH_MEDIA_TYPES",
    "RICH_MAX_HISTORY_SUMMARY_CHARS",
    "RICH_MAX_DEPTH",
    "RICH_MAX_LINE_BYTES",
    "RICH_MAX_NODES",
    "RICH_MAX_SELECTION_VALUES",
    "RICH_MAX_SUMMARY_LENGTH",
    "RICH_NODE_TYPES",
    "RICH_OUTPUT_EXAMPLE_LINE",
    "RICH_OUTPUT_INSTRUCTION",
    "RICH_OUTPUT_PREFIX",
    "RICH_PROVIDERS",
    "RICH_SPEC_VERSION",
    "RICH_SPLIT_RATIOS",
    "RICH_TEXT_TONES",
    "RICH_URL_HOSTS",
    "RichBlock",
    "RichButton",
    "RichChoiceGroup",
    "RichChoiceOption",
    "RichControl",
    "RichControlSet",
    "RichDatePicker",
    "RichDocument",
    "RichErrorCode",
    "RichInvalidPart",
    "RichLineError",
    "RichLineResult",
    "RichParseResult",
    "RichPart",
    "RichTextPart",
    "RichValidationResult",
    "build_rich_instruction",
    "collect_rich_controls",
    "encode_rich_document",
    "genui_run_option_for",
    "is_rich_line",
    "iter_rich_blocks",
    "parse_rich_lines",
    "project_rich_history_content",
    "resolve_rich_selection",
    "rich_instruction_component",
    "summarize_rich_block",
    "supported_genui_spec_version",
    "validate_rich_line",
    "validate_rich_root",
]
