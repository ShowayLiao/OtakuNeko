"""Rich Content v3 protocol contract: ``:::otaku-ui-v3`` single-line JSON blocks.

ADR-0052 (Owner-confirmed OQ-1–OQ-8) introduces an independently negotiated
major version ``specVersion: 3`` alongside read-only v1
(:mod:`harness_core.contracts.genui_output`) and frozen v2.0
(:mod:`harness_core.contracts.rich_output`).

This module lives in ``harness_core`` and has ZERO external dependencies
(Python standard library + sibling ``harness_core.contracts`` modules only).
It owns:

* strict parsing & validation of ``:::otaku-ui-v3`` wire payloads (all 22 v2
  nodes with OQ-6 backward-compatible extensions + ``Navigate``,
  ``ScheduleTimeline``, and 8 extended analytics nodes);
* deterministic history text summarization (<=600 chars/block, 6000-char entry
  budget) and OQ-7 personal-data redaction placeholder helper;
* ``ui_selection`` re-validation against committed v3 assistant entries;
* the static ``rich-ui-v3`` ``EXTENSION_PROTOCOL`` instruction component;
* multi-version negotiation helpers ``GENUI_V3_SUPPORTED_SPEC_VERSIONS``,
  ``genui_v3_run_option_for``, and ``supported_genui_v3_spec_version``.

Trust boundary: model output never grants identity, permissions, or verified
``committed`` state. Model-supplied ``serverVerified`` on ``ScheduleTimeline``
is rejected fail-closed as ``field_unknown``; server-side receipt binding lives
in the application/backend layer.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from types import MappingProxyType
from typing import Any

from .context import InstructionComponent, InstructionComponentKind
from .genui_output import (
    GENUI_RUN_OPTION_KEY,
    GenuiSelectionError,
    GenuiSelectionSnapshot,
    is_valid_genui_date,
)
from .markdown_fences import iter_markdown_lines as _iter_markdown_lines
from .protocol_fragments import strip_leaked_protocol_fragments as _strip_leaked_protocol_fragments
from .rich_output import (
    RICH_DECISION_RULES,
    RICH_INSTRUCTION_EXAMPLE_ROOT,
    RICH_INSTRUCTION_MEDIA_DETAIL_EXAMPLE_ROOT,
    RICH_SHARED_NODE_RULES,
    RichBlock,
    RichButton,
    RichChoiceGroup,
    RichChoiceOption,
    RichControl,
    RichDatePicker,
    RichDocument,
    RichErrorCode,
    RichInvalidPart,
    RichLineResult,
    RichParseResult,
    RichPart,
    RichTextPart,
    RichValidationResult,
    validate_rich_root,
)
from .rich_output import (
    _describe_node as _describe_v2_node,
)
from .rich_output import (
    _require_table_columns as _v2_require_table_columns,
)
from .rich_output import (
    _require_table_rows as _v2_require_table_rows,
)
from .rich_schema_generated import (
    RICH_ACTIONS,
    RICH_BUTTON_VARIANTS,
    RICH_CHART_KINDS,
    RICH_CHILD_LIMITS,
    RICH_COMPARISON_MAX_COLUMNS,
    RICH_COMPARISON_MAX_ROWS,
    RICH_COMPARISON_MIN_COLUMNS,
    RICH_CONTAINER_TYPES,
    RICH_CONTROL_CHARACTERS,
    RICH_CONTROL_TYPES,
    RICH_DATE_PATTERN,
    RICH_GAPS,
    RICH_GRID_COLUMNS,
    RICH_HTML_TAG_PATTERN,
    RICH_ID_PATTERN,
    RICH_MAX_BUTTON_LABEL_LENGTH,
    RICH_MAX_CAROUSEL_LABEL_LENGTH,
    RICH_MAX_CHART_LABEL_LENGTH,
    RICH_MAX_CHART_SERIES,
    RICH_MAX_CHART_SOURCE_LENGTH,
    RICH_MAX_CHART_TITLE_LENGTH,
    RICH_MAX_CHART_UNIT_LENGTH,
    RICH_MAX_CONTROL_LABEL_LENGTH,
    RICH_MAX_DEFAULT_VALUES,
    RICH_MAX_DEPTH,
    RICH_MAX_HISTORY_SUMMARY_CHARS,
    RICH_MAX_LINE_BYTES,
    RICH_MAX_NODES,
    RICH_MAX_OPTION_COUNT,
    RICH_MAX_OPTION_DESCRIPTION_LENGTH,
    RICH_MAX_OPTION_LABEL_LENGTH,
    RICH_MAX_SELECTION_VALUES,
    RICH_MAX_SOURCES,
    RICH_MAX_STAT_ITEMS,
    RICH_MAX_STAT_LABEL_LENGTH,
    RICH_MAX_STAT_UNIT_LENGTH,
    RICH_MAX_STAT_VALUE_LENGTH,
    RICH_MAX_SUMMARY_LENGTH,
    RICH_NODE_TYPES,
    RICH_PROVIDER_ID_PATTERN,
    RICH_SPLIT_RATIOS,
    RICH_VALUE_PATTERN,
)

# ---------------------------------------------------------------------------
# Protocol identity & multi-version negotiation constants
# ---------------------------------------------------------------------------

RICH_V3_SPEC_VERSION = 3
RICH_V3_OUTPUT_PREFIX = ":::otaku-ui-v3 "
RICH_V3_INSTRUCTION_COMPONENT_ID = "rich-ui-v3"
RICH_V3_INSTRUCTION_COMPONENT_VERSION = "3"
GENUI_V3_SUPPORTED_SPEC_VERSIONS: tuple[int, ...] = (1, 2, 3)

RICH_V3_REDACTED_PLACEHOLDER = "[相关记录已清除，快照不可用]"

# ---------------------------------------------------------------------------
# v3 budgets & allowlists (canonical parity with rich-content-v3.schema.json)
# ---------------------------------------------------------------------------

RICH_V3_MAX_LINE_BYTES = RICH_MAX_LINE_BYTES  # 49_152 (48 KiB)
RICH_V3_MAX_DEPTH = RICH_MAX_DEPTH  # 6
RICH_V3_MAX_NODES = RICH_MAX_NODES  # 80
RICH_V3_MAX_SUMMARY_LENGTH = RICH_MAX_SUMMARY_LENGTH  # 600
RICH_V3_MAX_HISTORY_SUMMARY_CHARS = RICH_MAX_HISTORY_SUMMARY_CHARS  # 6000

RICH_V3_NAV_MIN_YEAR = 1970
RICH_V3_NAV_MAX_YEAR = 2100

RICH_V3_ANALYTICS_TITLE_LENGTH = 80
RICH_V3_ANALYTICS_SOURCE_LENGTH = 80
RICH_V3_ANALYTICS_DATE_RANGE_LENGTH = 64
RICH_V3_ANALYTICS_UNIT_LENGTH = 16
RICH_V3_STAT_DELTA_LENGTH = 32

RICH_V3_SCHEDULE_DAYS_MIN = 1
RICH_V3_SCHEDULE_DAYS_MAX = 14
RICH_V3_SCHEDULE_ITEMS_PER_DAY_MAX = 20
RICH_V3_SCHEDULE_TOTAL_ITEMS_MAX = 60
RICH_V3_SCHEDULE_TITLE_LENGTH = 80
RICH_V3_SCHEDULE_QUERIED_AT_LENGTH = 40
RICH_V3_SCHEDULE_DAY_LABEL_LENGTH = 40
RICH_V3_SCHEDULE_TIME_SLOT_LENGTH = 40
RICH_V3_SCHEDULE_ITEM_TITLE_LENGTH = 160
RICH_V3_SCHEDULE_EPISODE_LENGTH = 40
RICH_V3_SCHEDULE_NOTE_LENGTH = 160
RICH_V3_SCHEDULE_DURATION_MIN = 1
RICH_V3_SCHEDULE_DURATION_MAX = 1440

RICH_V3_AREA_SERIES_MIN = 1
RICH_V3_AREA_SERIES_MAX = 6
RICH_V3_AREA_POINTS_MIN = 1
RICH_V3_AREA_POINTS_MAX = 60
RICH_V3_AREA_LABEL_LENGTH = 48

RICH_V3_RADAR_DIMENSIONS_MIN = 3
RICH_V3_RADAR_DIMENSIONS_MAX = 12
RICH_V3_RADAR_SERIES_MIN = 1
RICH_V3_RADAR_SERIES_MAX = 4
RICH_V3_RADAR_LABEL_LENGTH = 48

RICH_V3_CALENDAR_DAYS_MIN = 1
RICH_V3_CALENDAR_DAYS_MAX = 366

RICH_V3_PROGRESS_LABEL_LENGTH = 80

RICH_V3_RATING_BINS_MIN = 1
RICH_V3_RATING_BINS_MAX = 20
RICH_V3_RATING_RANGE_LENGTH = 32

RICH_V3_SCATTER_SERIES_MIN = 1
RICH_V3_SCATTER_SERIES_MAX = 6
RICH_V3_SCATTER_POINTS_PER_SERIES_MAX = 100
RICH_V3_SCATTER_TOTAL_POINTS_MAX = 200
RICH_V3_SCATTER_AXIS_LABEL_LENGTH = 48
RICH_V3_SCATTER_POINT_LABEL_LENGTH = 64

RICH_V3_TAG_CLOUD_MIN = 1
RICH_V3_TAG_CLOUD_MAX = 40
RICH_V3_TAG_LABEL_LENGTH = 40

RICH_V3_PERIODIC_REPORT_SUMMARY_LENGTH = 600
RICH_V3_PERIODIC_REPORT_METRICS_MAX = 8
RICH_V3_PERIODIC_REPORT_MISSING_RANGES_MAX = 12
RICH_V3_PERIODIC_REPORT_MISSING_RANGE_LENGTH = 64
RICH_V3_PERIODIC_REPORT_CHILDREN_MAX = 8

RICH_V3_CHART_ORIENTATIONS: frozenset[str] = frozenset({"horizontal", "vertical"})

RICH_V3_NAVIGATE_TARGETS: frozenset[str] = frozenset(
    {
        "settings",
        "collection",
        "timeline",
        "searchWorks",
        "addWork",
        "addSchedule",
    }
)

RICH_V3_NAVIGATE_MODAL_TARGETS: frozenset[str] = frozenset(
    {
        "searchWorks",
        "addWork",
        "addSchedule",
    }
)

# Exact 14-item allowlist mirroring frontend/src/lib/navigation/restrictedTargets.ts
RICH_V3_SETTINGS_SECTIONS: frozenset[str] = frozenset(
    {
        "models",
        "general.appearance",
        "general.external_links",
        "general.genui",
        "ai.models",
        "ai.styles",
        "ai.memory",
        "ai.memory.learning",
        "ai.web_retrieval",
        "extensions.integrations",
        "data.sources",
        "data.sources.bangumi_public",
        "data.sources.bangumi_account",
        "data.sources.tmdb",
    }
)

RICH_V3_COLLECTION_CATEGORIES: frozenset[str] = frozenset(
    {
        "all",
        "anime",
        "tv",
        "movies",
        "books",
        "games",
    }
)

RICH_V3_SCHEDULE_PROVENANCES: frozenset[str] = frozenset({"plan_preview", "queried", "committed"})
RICH_V3_SCHEDULE_ITEM_STATUSES: frozenset[str] = frozenset({"confirmed", "unconfirmed", "failed"})
RICH_V3_PERIODIC_REPORT_PERIODS: frozenset[str] = frozenset({"month", "year"})

RICH_V3_ANALYTICS_NODE_TYPES: frozenset[str] = frozenset(
    {
        "AreaChart",
        "RadarChart",
        "CalendarHeatmap",
        "WatchProgressBar",
        "RatingDistribution",
        "ScatterChart",
        "TagCloud",
        "PeriodicReport",
    }
)

RICH_V3_NEW_NODE_TYPES: frozenset[str] = (
    frozenset({"Navigate", "ScheduleTimeline"}) | RICH_V3_ANALYTICS_NODE_TYPES
)

RICH_V3_NODE_TYPES: frozenset[str] = RICH_NODE_TYPES | RICH_V3_NEW_NODE_TYPES

RICH_V3_CONTAINER_TYPES: frozenset[str] = RICH_CONTAINER_TYPES | frozenset({"PeriodicReport"})

# OQ-8: PeriodicReport.children forbids nested PeriodicReport, Navigate, and interactive controls.
RICH_V3_PERIODIC_REPORT_FORBIDDEN_TYPES: frozenset[str] = frozenset(
    {
        "PeriodicReport",
        "Navigate",
        "ChoiceGroup",
        "DatePicker",
        "Button",
    }
)

_DANGEROUS_KEYS: frozenset[str] = frozenset({"__proto__", "constructor", "prototype"})

# Allowed field tables for v3 nodes and OQ-6 extended v2 nodes
_NAVIGATE_FIELDS = frozenset({"type", "target", "params"})
_SCHEDULE_TIMELINE_FIELDS = frozenset(
    {"type", "id", "title", "provenance", "queriedAt", "showTimetableLink", "days"}
)
_SCHEDULE_DAY_FIELDS = frozenset({"date", "label", "items"})
_SCHEDULE_ITEM_FIELDS = frozenset(
    {"id", "date", "timeSlot", "title", "episode", "durationMinutes", "status", "note"}
)
_V3_CHART_FIELDS = frozenset(
    {
        "type",
        "id",
        "kind",
        "series",
        "title",
        "unit",
        "source",
        "orientation",
        "dateRange",
        "expandable",
    }
)
_V3_CHART_POINT_FIELDS = frozenset({"label", "value"})
_V3_STATS_FIELDS = frozenset({"type", "id", "items", "title", "source", "dateRange"})
_V3_STAT_ITEM_FIELDS = frozenset({"label", "value", "unit", "delta"})
_V3_COMPARISON_TABLE_FIELDS = frozenset(
    {"type", "id", "title", "columns", "rows", "source", "dateRange", "expandable"}
)
_AREA_CHART_FIELDS = frozenset(
    {"type", "id", "title", "source", "dateRange", "unit", "expandable", "series"}
)
_AREA_SERIES_FIELDS = frozenset({"key", "label", "points"})
_TIME_POINT_FIELDS = frozenset({"label", "value"})
_RADAR_CHART_FIELDS = frozenset(
    {
        "type",
        "id",
        "title",
        "source",
        "dateRange",
        "unit",
        "expandable",
        "dimensions",
        "series",
        "max",
    }
)
_RADAR_DIM_FIELDS = frozenset({"key", "label"})
_RADAR_SERIES_FIELDS = frozenset({"key", "label", "values"})
_CALENDAR_HEATMAP_FIELDS = frozenset(
    {"type", "id", "title", "source", "dateRange", "unit", "expandable", "days"}
)
_CALENDAR_DAY_FIELDS = frozenset({"date", "count"})
_WATCH_PROGRESS_FIELDS = frozenset(
    {"type", "id", "title", "source", "dateRange", "unit", "label", "completed", "total"}
)
_RATING_DIST_FIELDS = frozenset(
    {"type", "id", "title", "source", "dateRange", "unit", "expandable", "bins"}
)
_RATING_BIN_FIELDS = frozenset({"range", "min", "max", "count"})
_SCATTER_CHART_FIELDS = frozenset(
    {
        "type",
        "id",
        "title",
        "source",
        "dateRange",
        "unit",
        "expandable",
        "series",
        "xLabel",
        "yLabel",
        "xUnit",
        "yUnit",
    }
)
_SCATTER_SERIES_FIELDS = frozenset({"key", "label", "points"})
_SCATTER_POINT_FIELDS = frozenset({"x", "y", "label"})
_TAG_CLOUD_FIELDS = frozenset({"type", "id", "title", "source", "dateRange", "unit", "tags"})
_TAG_ITEM_FIELDS = frozenset({"label", "weight"})
_PERIODIC_REPORT_FIELDS = frozenset(
    {
        "type",
        "id",
        "period",
        "title",
        "dateRange",
        "source",
        "summary",
        "metrics",
        "missingRanges",
        "children",
    }
)
_STACK_FIELDS = frozenset({"type", "id", "gap", "children"})
_ROW_FIELDS = frozenset({"type", "id", "gap", "children"})
_GRID_FIELDS = frozenset({"type", "id", "gap", "columns", "children"})
_CAROUSEL_FIELDS = frozenset({"type", "id", "gap", "label", "children"})
_SPLIT_VIEW_FIELDS = frozenset({"type", "id", "gap", "ratio", "children"})
_CHOICE_GROUP_FIELDS = frozenset({"type", "id", "label", "multiple", "options", "defaultValue"})
_CHOICE_OPTION_FIELDS = frozenset({"value", "label", "description"})
_DATE_PICKER_FIELDS = frozenset({"type", "id", "label", "defaultValue", "min", "max"})
_BUTTON_FIELDS = frozenset({"type", "id", "label", "action", "sources", "variant"})

# Pure v2 leaf node types whose schema & rules are byte-identical in v3.
_PASSTHROUGH_V2_LEAF_TYPES: frozenset[str] = frozenset(
    {
        "Divider",
        "Heading",
        "Text",
        "Image",
        "MediaCollection",
        "MediaDetail",
        "DataTable",
        "Timeline",
        "ProcessSteps",
        "PersonProfile",
        "KnowledgeCard",
    }
)


class _InvalidV3(Exception):
    """Internal v3 validation failure carrying a canonical RichErrorCode."""

    def __init__(self, code: RichErrorCode, reason: str) -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason


@dataclass
class _V3WalkState:
    nodes: int = 0
    controls: dict[str, RichControl] = field(default_factory=dict)
    buttons: list[RichButton] = field(default_factory=list)
    button_nodes: list[dict[str, Any]] = field(default_factory=list)
    inside_periodic_report: bool = False


def is_real_calendar_date(
    value: Any,
    *,
    min_year: int = RICH_V3_NAV_MIN_YEAR,
    max_year: int = RICH_V3_NAV_MAX_YEAR,
) -> bool:
    """Validate strict ``YYYY-MM-DD`` real Gregorian calendar date within bounds."""

    if not isinstance(value, str) or RICH_DATE_PATTERN.fullmatch(value) is None:
        return False
    year = int(value[:4])
    if year < min_year or year > max_year:
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def encode_rich_v3_document(root: Mapping[str, Any]) -> str:
    """Encode a validated v3 root node as one compact ``:::otaku-ui-v3`` line."""

    payload = {"specVersion": RICH_V3_SPEC_VERSION, "root": dict(root)}
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return RICH_V3_OUTPUT_PREFIX + encoded


def is_rich_v3_line(line: str) -> bool:
    """Return True only for an unindented v3 protocol line."""

    return line.startswith(RICH_V3_OUTPUT_PREFIX)


def _line_body(raw: str) -> str:
    return raw[:-1] if raw.endswith("\r") else raw


# ---------------------------------------------------------------------------
# Primitive validation helpers
# ---------------------------------------------------------------------------


def _reject_unknown_fields(raw: Mapping[str, Any], allowed: frozenset[str], path: str) -> None:
    for key in raw:
        if not isinstance(key, str) or key in _DANGEROUS_KEYS or key not in allowed:
            raise _InvalidV3(RichErrorCode.FIELD_UNKNOWN, f"{path}.{key} is not allowed")


def _require_present(raw: Mapping[str, Any], key: str, path: str) -> Any:
    if key not in raw:
        raise _InvalidV3(RichErrorCode.FIELD_REQUIRED, f"{path}.{key} is required")
    return raw[key]


def _reject_unsafe_text(text: str, path: str, *, allow_empty: bool = False) -> None:
    if not allow_empty and not text.strip():
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path} must be a non-empty string")
    if RICH_CONTROL_CHARACTERS.search(text) is not None:
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path} must not contain control characters")
    if RICH_HTML_TAG_PATTERN.search(text) is not None:
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path} must not contain raw HTML tags")


def _require_text(value: Any, path: str, *, maximum: int) -> str:
    if not isinstance(value, str):
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path} must be a string")
    _reject_unsafe_text(value, path)
    if len(value) > maximum:
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path} exceeds {maximum} characters")
    return value


def _optional_text(raw: Mapping[str, Any], key: str, path: str, *, maximum: int) -> str | None:
    if key not in raw:
        return None
    return _require_text(raw[key], f"{path}.{key}", maximum=maximum)


def _require_id(value: Any, path: str) -> str:
    if not isinstance(value, str) or RICH_ID_PATTERN.fullmatch(value) is None:
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path} must be a valid identifier")
    return value


def _require_option_value(value: Any, path: str) -> str:
    if not isinstance(value, str) or RICH_VALUE_PATTERN.fullmatch(value) is None:
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path} must be a valid option value")
    return value


def _require_enum(value: Any, allowed: frozenset[str], path: str) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path} has an unsupported value")
    return value


def _require_bool(value: Any, path: str) -> bool:
    if not isinstance(value, bool):
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path} must be a boolean")
    return value


def _require_finite_number(
    value: Any,
    path: str,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
    strictly_positive: bool = False,
) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path} must be a finite number")
    if not math.isfinite(value):
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path} must be a finite number")
    if strictly_positive and value <= 0:
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path} must be strictly positive")
    if minimum is not None and value < minimum:
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path} must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path} must be <= {maximum}")
    return value


def _require_nullable_finite_number(
    value: Any,
    path: str,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
    strictly_positive: bool = False,
) -> int | float | None:
    if value is None:
        return None
    return _require_finite_number(
        value,
        path,
        minimum=minimum,
        maximum=maximum,
        strictly_positive=strictly_positive,
    )


def _require_list(value: Any, path: str, *, minimum: int, maximum: int) -> list[Any]:
    if not isinstance(value, list):
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path} must be an array")
    if len(value) < minimum:
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path} needs at least {minimum} items")
    if len(value) > maximum:
        raise _InvalidV3(RichErrorCode.LIMIT_EXCEEDED, f"{path} allows at most {maximum} items")
    return value


def _require_date(value: Any, path: str) -> str:
    if not is_valid_genui_date(value):
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path} must be a valid YYYY-MM-DD date")
    return str(value)


def _optional_date(raw: Mapping[str, Any], key: str, path: str) -> str | None:
    if key not in raw:
        return None
    return _require_date(raw[key], f"{path}.{key}")


def _attach_analytics_meta(
    raw: Mapping[str, Any],
    result: dict[str, Any],
    path: str,
    *,
    allow_unit: bool = True,
    allow_expandable: bool = True,
) -> None:
    title = _optional_text(raw, "title", path, maximum=RICH_V3_ANALYTICS_TITLE_LENGTH)
    if title is not None:
        result["title"] = title
    source = _optional_text(raw, "source", path, maximum=RICH_V3_ANALYTICS_SOURCE_LENGTH)
    if source is not None:
        result["source"] = source
    date_range = _optional_text(raw, "dateRange", path, maximum=RICH_V3_ANALYTICS_DATE_RANGE_LENGTH)
    if date_range is not None:
        result["dateRange"] = date_range
    if allow_unit:
        unit = _optional_text(raw, "unit", path, maximum=RICH_V3_ANALYTICS_UNIT_LENGTH)
        if unit is not None:
            result["unit"] = unit
    if allow_expandable and "expandable" in raw:
        result["expandable"] = _require_bool(raw["expandable"], f"{path}.expandable")


def _validate_metric_item(item: Any, path: str) -> dict[str, Any]:
    if not isinstance(item, Mapping):
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path} must be an object")
    _reject_unknown_fields(item, _V3_STAT_ITEM_FIELDS, path)
    label = _require_text(
        _require_present(item, "label", path),
        f"{path}.label",
        maximum=RICH_MAX_STAT_LABEL_LENGTH,
    )
    raw_value = _require_present(item, "value", path)
    if isinstance(raw_value, str):
        value: str | int | float = _require_text(
            raw_value, f"{path}.value", maximum=RICH_MAX_STAT_VALUE_LENGTH
        )
    else:
        value = _require_finite_number(raw_value, f"{path}.value")
    canonical: dict[str, Any] = {"label": label, "value": value}
    unit = _optional_text(item, "unit", path, maximum=RICH_MAX_STAT_UNIT_LENGTH)
    if unit is not None:
        canonical["unit"] = unit
    delta = _optional_text(item, "delta", path, maximum=RICH_V3_STAT_DELTA_LENGTH)
    if delta is not None:
        canonical["delta"] = delta
    return canonical


# ---------------------------------------------------------------------------
# v3 node validators
# ---------------------------------------------------------------------------


def _validate_navigate(
    raw: Mapping[str, Any], depth: int, state: _V3WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    # OQ-3: strict top-level ["type", "target", "params"], zero generic `id`!
    _reject_unknown_fields(raw, _NAVIGATE_FIELDS, path)
    target = _require_enum(
        _require_present(raw, "target", path),
        RICH_V3_NAVIGATE_TARGETS,
        f"{path}.target",
    )
    raw_params = raw.get("params")
    params_path = f"{path}.params"
    canonical: dict[str, Any] = {"type": "Navigate", "target": target}
    if "params" not in raw:
        return canonical
    if not isinstance(raw_params, Mapping):
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{params_path} must be an object")
    if target == "settings":
        _reject_unknown_fields(raw_params, frozenset({"section"}), params_path)
        if "section" in raw_params:
            section = _require_enum(
                raw_params["section"],
                RICH_V3_SETTINGS_SECTIONS,
                f"{params_path}.section",
            )
            canonical["params"] = {"section": section}
    elif target == "collection":
        _reject_unknown_fields(raw_params, frozenset({"category"}), params_path)
        if "category" in raw_params:
            category = _require_enum(
                raw_params["category"],
                RICH_V3_COLLECTION_CATEGORIES,
                f"{params_path}.category",
            )
            canonical["params"] = {"category": category}
    elif target == "timeline":
        _reject_unknown_fields(raw_params, frozenset({"date"}), params_path)
        if "date" in raw_params:
            raw_date = raw_params["date"]
            if not is_real_calendar_date(raw_date):
                raise _InvalidV3(
                    RichErrorCode.FIELD_INVALID,
                    f"{params_path}.date must be a real YYYY-MM-DD date in "
                    f"{RICH_V3_NAV_MIN_YEAR}..{RICH_V3_NAV_MAX_YEAR}",
                )
            canonical["params"] = {"date": str(raw_date)}
    else:
        # Modal targets: searchWorks, addWork, addSchedule accept no params keys.
        _reject_unknown_fields(raw_params, frozenset(), params_path)
    return canonical


def _validate_schedule_timeline(
    raw: Mapping[str, Any], depth: int, state: _V3WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    # Rejects model-supplied `serverVerified` and `timetableLinkLabel` as field_unknown!
    _reject_unknown_fields(raw, _SCHEDULE_TIMELINE_FIELDS, path)
    provenance = _require_enum(
        _require_present(raw, "provenance", path),
        RICH_V3_SCHEDULE_PROVENANCES,
        f"{path}.provenance",
    )
    days_raw = _require_list(
        _require_present(raw, "days", path),
        f"{path}.days",
        minimum=RICH_V3_SCHEDULE_DAYS_MIN,
        maximum=RICH_V3_SCHEDULE_DAYS_MAX,
    )
    canonical_days: list[dict[str, Any]] = []
    total_items = 0
    for day_index, day_raw in enumerate(days_raw):
        day_path = f"{path}.days[{day_index}]"
        if not isinstance(day_raw, Mapping):
            raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{day_path} must be an object")
        _reject_unknown_fields(day_raw, _SCHEDULE_DAY_FIELDS, day_path)
        raw_day_date = _require_present(day_raw, "date", day_path)
        if not is_real_calendar_date(raw_day_date):
            raise _InvalidV3(
                RichErrorCode.FIELD_INVALID,
                f"{day_path}.date must be a real YYYY-MM-DD date",
            )
        items_raw = _require_list(
            _require_present(day_raw, "items", day_path),
            f"{day_path}.items",
            minimum=0,
            maximum=RICH_V3_SCHEDULE_ITEMS_PER_DAY_MAX,
        )
        total_items += len(items_raw)
        if total_items > RICH_V3_SCHEDULE_TOTAL_ITEMS_MAX:
            raise _InvalidV3(
                RichErrorCode.LIMIT_EXCEEDED,
                f"{path}.days allows at most {RICH_V3_SCHEDULE_TOTAL_ITEMS_MAX} total items",
            )
        canonical_items: list[dict[str, Any]] = []
        for item_index, item_raw in enumerate(items_raw):
            item_path = f"{day_path}.items[{item_index}]"
            if not isinstance(item_raw, Mapping):
                raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{item_path} must be an object")
            _reject_unknown_fields(item_raw, _SCHEDULE_ITEM_FIELDS, item_path)
            canonical_item: dict[str, Any] = {
                "title": _require_text(
                    _require_present(item_raw, "title", item_path),
                    f"{item_path}.title",
                    maximum=RICH_V3_SCHEDULE_ITEM_TITLE_LENGTH,
                )
            }
            if "id" in item_raw:
                item_id = item_raw["id"]
                if (
                    not isinstance(item_id, str)
                    or RICH_PROVIDER_ID_PATTERN.fullmatch(item_id) is None
                ):
                    raise _InvalidV3(
                        RichErrorCode.FIELD_INVALID,
                        f"{item_path}.id must be visible ASCII <= 64 chars",
                    )
                canonical_item["id"] = item_id
            if "date" in item_raw:
                if not is_real_calendar_date(item_raw["date"]):
                    raise _InvalidV3(
                        RichErrorCode.FIELD_INVALID,
                        f"{item_path}.date must be a real YYYY-MM-DD date",
                    )
                canonical_item["date"] = str(item_raw["date"])
            time_slot = _optional_text(
                item_raw, "timeSlot", item_path, maximum=RICH_V3_SCHEDULE_TIME_SLOT_LENGTH
            )
            if time_slot is not None:
                canonical_item["timeSlot"] = time_slot
            episode = _optional_text(
                item_raw, "episode", item_path, maximum=RICH_V3_SCHEDULE_EPISODE_LENGTH
            )
            if episode is not None:
                canonical_item["episode"] = episode
            if "durationMinutes" in item_raw:
                canonical_item["durationMinutes"] = _require_finite_number(
                    item_raw["durationMinutes"],
                    f"{item_path}.durationMinutes",
                    minimum=RICH_V3_SCHEDULE_DURATION_MIN,
                    maximum=RICH_V3_SCHEDULE_DURATION_MAX,
                )
            if "status" in item_raw:
                canonical_item["status"] = _require_enum(
                    item_raw["status"],
                    RICH_V3_SCHEDULE_ITEM_STATUSES,
                    f"{item_path}.status",
                )
            note = _optional_text(item_raw, "note", item_path, maximum=RICH_V3_SCHEDULE_NOTE_LENGTH)
            if note is not None:
                canonical_item["note"] = note
            canonical_items.append(canonical_item)
        canonical_day: dict[str, Any] = {
            "date": str(raw_day_date),
            "items": canonical_items,
        }
        day_label = _optional_text(
            day_raw, "label", day_path, maximum=RICH_V3_SCHEDULE_DAY_LABEL_LENGTH
        )
        if day_label is not None:
            canonical_day["label"] = day_label
        canonical_days.append(canonical_day)

    result: dict[str, Any] = {
        "type": "ScheduleTimeline",
        "provenance": provenance,
        "days": canonical_days,
    }
    title = _optional_text(raw, "title", path, maximum=RICH_V3_SCHEDULE_TITLE_LENGTH)
    if title is not None:
        result["title"] = title
    queried_at = _optional_text(raw, "queriedAt", path, maximum=RICH_V3_SCHEDULE_QUERIED_AT_LENGTH)
    if queried_at is not None:
        result["queriedAt"] = queried_at
    if "showTimetableLink" in raw:
        result["showTimetableLink"] = _require_bool(
            raw["showTimetableLink"], f"{path}.showTimetableLink"
        )
    return result


def _validate_chart_v3(
    raw: Mapping[str, Any], depth: int, state: _V3WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _V3_CHART_FIELDS, path)
    kind = _require_enum(_require_present(raw, "kind", path), RICH_CHART_KINDS, f"{path}.kind")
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
            raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{point_path} must be an object")
        _reject_unknown_fields(point, _V3_CHART_POINT_FIELDS, point_path)
        label = _require_text(
            _require_present(point, "label", point_path),
            f"{point_path}.label",
            maximum=RICH_MAX_CHART_LABEL_LENGTH,
        )
        raw_val = _require_present(point, "value", point_path)
        if kind == "line":
            # OQ-6: LineTrendChart accepts null for missing values (never zero-fill).
            value: int | float | None = _require_nullable_finite_number(
                raw_val, f"{point_path}.value"
            )
        else:
            value = _require_finite_number(raw_val, f"{point_path}.value")
        canonical_series.append({"label": label, "value": value})

    result: dict[str, Any] = {
        "type": "Chart",
        "kind": kind,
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
    if "orientation" in raw:
        result["orientation"] = _require_enum(
            raw["orientation"], RICH_V3_CHART_ORIENTATIONS, f"{path}.orientation"
        )
    date_range = _optional_text(raw, "dateRange", path, maximum=RICH_V3_ANALYTICS_DATE_RANGE_LENGTH)
    if date_range is not None:
        result["dateRange"] = date_range
    if "expandable" in raw:
        result["expandable"] = _require_bool(raw["expandable"], f"{path}.expandable")
    return result


def _validate_stats_v3(
    raw: Mapping[str, Any], depth: int, state: _V3WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _V3_STATS_FIELDS, path)
    items = _require_list(
        _require_present(raw, "items", path),
        f"{path}.items",
        minimum=1,
        maximum=RICH_MAX_STAT_ITEMS,
    )
    canonical = [_validate_metric_item(item, f"{path}.items[{i}]") for i, item in enumerate(items)]
    result: dict[str, Any] = {"type": "Stats", "items": canonical}
    _attach_analytics_meta(raw, result, path, allow_unit=False, allow_expandable=False)
    return result


def _validate_comparison_table_v3(
    raw: Mapping[str, Any], depth: int, state: _V3WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _V3_COMPARISON_TABLE_FIELDS, path)
    try:
        columns = _v2_require_table_columns(
            raw,
            path,
            minimum=RICH_COMPARISON_MIN_COLUMNS,
            maximum=RICH_COMPARISON_MAX_COLUMNS,
        )
        rows = _v2_require_table_rows(
            raw,
            path,
            width=len(columns),
            maximum=RICH_COMPARISON_MAX_ROWS,
            allow_highlight=True,
        )
    except Exception as error:
        code = getattr(error, "code", RichErrorCode.FIELD_INVALID)
        reason = getattr(error, "reason", str(error))
        raise _InvalidV3(code, reason) from None
    result: dict[str, Any] = {
        "type": "ComparisonTable",
        "columns": columns,
        "rows": rows,
    }
    _attach_analytics_meta(raw, result, path, allow_unit=False, allow_expandable=True)
    return result


def _validate_area_chart(
    raw: Mapping[str, Any], depth: int, state: _V3WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _AREA_CHART_FIELDS, path)
    series_raw = _require_list(
        _require_present(raw, "series", path),
        f"{path}.series",
        minimum=RICH_V3_AREA_SERIES_MIN,
        maximum=RICH_V3_AREA_SERIES_MAX,
    )
    seen_keys: set[str] = set()
    canonical_series: list[dict[str, Any]] = []
    for s_index, item in enumerate(series_raw):
        s_path = f"{path}.series[{s_index}]"
        if not isinstance(item, Mapping):
            raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{s_path} must be an object")
        _reject_unknown_fields(item, _AREA_SERIES_FIELDS, s_path)
        key = _require_id(_require_present(item, "key", s_path), f"{s_path}.key")
        if key in seen_keys:
            raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{s_path}.key duplicates {key!r}")
        seen_keys.add(key)
        label = _require_text(
            _require_present(item, "label", s_path),
            f"{s_path}.label",
            maximum=RICH_V3_AREA_LABEL_LENGTH,
        )
        points_raw = _require_list(
            _require_present(item, "points", s_path),
            f"{s_path}.points",
            minimum=RICH_V3_AREA_POINTS_MIN,
            maximum=RICH_V3_AREA_POINTS_MAX,
        )
        canonical_points: list[dict[str, Any]] = []
        for p_index, pt in enumerate(points_raw):
            p_path = f"{s_path}.points[{p_index}]"
            if not isinstance(pt, Mapping):
                raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{p_path} must be an object")
            _reject_unknown_fields(pt, _TIME_POINT_FIELDS, p_path)
            canonical_points.append(
                {
                    "label": _require_text(
                        _require_present(pt, "label", p_path),
                        f"{p_path}.label",
                        maximum=RICH_V3_AREA_LABEL_LENGTH,
                    ),
                    "value": _require_nullable_finite_number(
                        _require_present(pt, "value", p_path),
                        f"{p_path}.value",
                    ),
                }
            )
        canonical_series.append({"key": key, "label": label, "points": canonical_points})
    result: dict[str, Any] = {"type": "AreaChart", "series": canonical_series}
    _attach_analytics_meta(raw, result, path)
    return result


def _validate_radar_chart(
    raw: Mapping[str, Any], depth: int, state: _V3WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _RADAR_CHART_FIELDS, path)
    dims_raw = _require_list(
        _require_present(raw, "dimensions", path),
        f"{path}.dimensions",
        minimum=RICH_V3_RADAR_DIMENSIONS_MIN,
        maximum=RICH_V3_RADAR_DIMENSIONS_MAX,
    )
    dim_keys: set[str] = set()
    canonical_dims: list[dict[str, str]] = []
    for d_index, dim in enumerate(dims_raw):
        d_path = f"{path}.dimensions[{d_index}]"
        if not isinstance(dim, Mapping):
            raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{d_path} must be an object")
        _reject_unknown_fields(dim, _RADAR_DIM_FIELDS, d_path)
        key = _require_id(_require_present(dim, "key", d_path), f"{d_path}.key")
        if key in dim_keys:
            raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{d_path}.key duplicates {key!r}")
        dim_keys.add(key)
        canonical_dims.append(
            {
                "key": key,
                "label": _require_text(
                    _require_present(dim, "label", d_path),
                    f"{d_path}.label",
                    maximum=RICH_V3_RADAR_LABEL_LENGTH,
                ),
            }
        )
    allowed_dim_keys = frozenset(dim_keys)
    series_raw = _require_list(
        _require_present(raw, "series", path),
        f"{path}.series",
        minimum=RICH_V3_RADAR_SERIES_MIN,
        maximum=RICH_V3_RADAR_SERIES_MAX,
    )
    series_keys: set[str] = set()
    canonical_series: list[dict[str, Any]] = []
    for s_index, item in enumerate(series_raw):
        s_path = f"{path}.series[{s_index}]"
        if not isinstance(item, Mapping):
            raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{s_path} must be an object")
        _reject_unknown_fields(item, _RADAR_SERIES_FIELDS, s_path)
        key = _require_id(_require_present(item, "key", s_path), f"{s_path}.key")
        if key in series_keys:
            raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{s_path}.key duplicates {key!r}")
        series_keys.add(key)
        label = _require_text(
            _require_present(item, "label", s_path),
            f"{s_path}.label",
            maximum=RICH_V3_RADAR_LABEL_LENGTH,
        )
        values_raw = _require_present(item, "values", s_path)
        values_path = f"{s_path}.values"
        if not isinstance(values_raw, Mapping):
            raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{values_path} must be an object")
        _reject_unknown_fields(values_raw, allowed_dim_keys, values_path)
        canonical_values: dict[str, int | float | None] = {}
        for v_key, v_val in values_raw.items():
            canonical_values[str(v_key)] = _require_nullable_finite_number(
                v_val, f"{values_path}.{v_key}", minimum=0
            )
        canonical_series.append({"key": key, "label": label, "values": canonical_values})
    result: dict[str, Any] = {
        "type": "RadarChart",
        "dimensions": canonical_dims,
        "series": canonical_series,
    }
    if "max" in raw:
        result["max"] = _require_finite_number(raw["max"], f"{path}.max", strictly_positive=True)
    _attach_analytics_meta(raw, result, path)
    return result


def _validate_calendar_heatmap(
    raw: Mapping[str, Any], depth: int, state: _V3WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _CALENDAR_HEATMAP_FIELDS, path)
    days_raw = _require_list(
        _require_present(raw, "days", path),
        f"{path}.days",
        minimum=RICH_V3_CALENDAR_DAYS_MIN,
        maximum=RICH_V3_CALENDAR_DAYS_MAX,
    )
    seen_dates: set[str] = set()
    canonical_days: list[dict[str, Any]] = []
    for index, item in enumerate(days_raw):
        item_path = f"{path}.days[{index}]"
        if not isinstance(item, Mapping):
            raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{item_path} must be an object")
        _reject_unknown_fields(item, _CALENDAR_DAY_FIELDS, item_path)
        day_date = _require_date(_require_present(item, "date", item_path), f"{item_path}.date")
        if day_date in seen_dates:
            raise _InvalidV3(
                RichErrorCode.FIELD_INVALID, f"{item_path}.date duplicates {day_date!r}"
            )
        seen_dates.add(day_date)
        count = _require_nullable_finite_number(
            _require_present(item, "count", item_path), f"{item_path}.count", minimum=0
        )
        canonical_days.append({"date": day_date, "count": count})
    result: dict[str, Any] = {"type": "CalendarHeatmap", "days": canonical_days}
    _attach_analytics_meta(raw, result, path)
    return result


def _validate_watch_progress_bar(
    raw: Mapping[str, Any], depth: int, state: _V3WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _WATCH_PROGRESS_FIELDS, path)
    label = _require_text(
        _require_present(raw, "label", path),
        f"{path}.label",
        maximum=RICH_V3_PROGRESS_LABEL_LENGTH,
    )
    completed = _require_finite_number(
        _require_present(raw, "completed", path), f"{path}.completed", minimum=0
    )
    result: dict[str, Any] = {
        "type": "WatchProgressBar",
        "label": label,
        "completed": completed,
    }
    if "total" in raw:
        # Null explicitly signals unknown total (never fabricate percentage).
        result["total"] = _require_nullable_finite_number(
            raw["total"], f"{path}.total", strictly_positive=True
        )
    _attach_analytics_meta(raw, result, path, allow_expandable=False)
    return result


def _validate_rating_distribution(
    raw: Mapping[str, Any], depth: int, state: _V3WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _RATING_DIST_FIELDS, path)
    bins_raw = _require_list(
        _require_present(raw, "bins", path),
        f"{path}.bins",
        minimum=RICH_V3_RATING_BINS_MIN,
        maximum=RICH_V3_RATING_BINS_MAX,
    )
    canonical_bins: list[dict[str, Any]] = []
    for index, item in enumerate(bins_raw):
        item_path = f"{path}.bins[{index}]"
        if not isinstance(item, Mapping):
            raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{item_path} must be an object")
        _reject_unknown_fields(item, _RATING_BIN_FIELDS, item_path)
        bin_range = _require_text(
            _require_present(item, "range", item_path),
            f"{item_path}.range",
            maximum=RICH_V3_RATING_RANGE_LENGTH,
        )
        count = _require_finite_number(
            _require_present(item, "count", item_path), f"{item_path}.count", minimum=0
        )
        canonical_bin: dict[str, Any] = {"range": bin_range, "count": count}
        min_val: int | float | None = None
        max_val: int | float | None = None
        if "min" in item:
            min_val = _require_finite_number(item["min"], f"{item_path}.min")
            canonical_bin["min"] = min_val
        if "max" in item:
            max_val = _require_finite_number(item["max"], f"{item_path}.max")
            canonical_bin["max"] = max_val
        if min_val is not None and max_val is not None and min_val > max_val:
            raise _InvalidV3(
                RichErrorCode.FIELD_INVALID, f"{item_path}.min must not exceed {item_path}.max"
            )
        canonical_bins.append(canonical_bin)
    result: dict[str, Any] = {"type": "RatingDistribution", "bins": canonical_bins}
    _attach_analytics_meta(raw, result, path)
    return result


def _validate_scatter_chart(
    raw: Mapping[str, Any], depth: int, state: _V3WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _SCATTER_CHART_FIELDS, path)
    x_label = _require_text(
        _require_present(raw, "xLabel", path),
        f"{path}.xLabel",
        maximum=RICH_V3_SCATTER_AXIS_LABEL_LENGTH,
    )
    y_label = _require_text(
        _require_present(raw, "yLabel", path),
        f"{path}.yLabel",
        maximum=RICH_V3_SCATTER_AXIS_LABEL_LENGTH,
    )
    series_raw = _require_list(
        _require_present(raw, "series", path),
        f"{path}.series",
        minimum=RICH_V3_SCATTER_SERIES_MIN,
        maximum=RICH_V3_SCATTER_SERIES_MAX,
    )
    seen_keys: set[str] = set()
    total_points = 0
    canonical_series: list[dict[str, Any]] = []
    for s_index, item in enumerate(series_raw):
        s_path = f"{path}.series[{s_index}]"
        if not isinstance(item, Mapping):
            raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{s_path} must be an object")
        _reject_unknown_fields(item, _SCATTER_SERIES_FIELDS, s_path)
        key = _require_id(_require_present(item, "key", s_path), f"{s_path}.key")
        if key in seen_keys:
            raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{s_path}.key duplicates {key!r}")
        seen_keys.add(key)
        label = _require_text(
            _require_present(item, "label", s_path),
            f"{s_path}.label",
            maximum=RICH_V3_SCATTER_AXIS_LABEL_LENGTH,
        )
        points_raw = _require_list(
            _require_present(item, "points", s_path),
            f"{s_path}.points",
            minimum=1,
            maximum=RICH_V3_SCATTER_POINTS_PER_SERIES_MAX,
        )
        total_points += len(points_raw)
        if total_points > RICH_V3_SCATTER_TOTAL_POINTS_MAX:
            raise _InvalidV3(
                RichErrorCode.LIMIT_EXCEEDED,
                f"{path}.series allows at most {RICH_V3_SCATTER_TOTAL_POINTS_MAX} total points",
            )
        canonical_points: list[dict[str, Any]] = []
        for p_index, pt in enumerate(points_raw):
            p_path = f"{s_path}.points[{p_index}]"
            if not isinstance(pt, Mapping):
                raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{p_path} must be an object")
            _reject_unknown_fields(pt, _SCATTER_POINT_FIELDS, p_path)
            canonical_pt: dict[str, Any] = {
                "x": _require_finite_number(_require_present(pt, "x", p_path), f"{p_path}.x"),
                "y": _require_finite_number(_require_present(pt, "y", p_path), f"{p_path}.y"),
            }
            pt_label = _optional_text(
                pt, "label", p_path, maximum=RICH_V3_SCATTER_POINT_LABEL_LENGTH
            )
            if pt_label is not None:
                canonical_pt["label"] = pt_label
            canonical_points.append(canonical_pt)
        canonical_series.append({"key": key, "label": label, "points": canonical_points})
    result: dict[str, Any] = {
        "type": "ScatterChart",
        "xLabel": x_label,
        "yLabel": y_label,
        "series": canonical_series,
    }
    x_unit = _optional_text(raw, "xUnit", path, maximum=RICH_V3_ANALYTICS_UNIT_LENGTH)
    if x_unit is not None:
        result["xUnit"] = x_unit
    y_unit = _optional_text(raw, "yUnit", path, maximum=RICH_V3_ANALYTICS_UNIT_LENGTH)
    if y_unit is not None:
        result["yUnit"] = y_unit
    _attach_analytics_meta(raw, result, path)
    return result


def _validate_tag_cloud(
    raw: Mapping[str, Any], depth: int, state: _V3WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    _reject_unknown_fields(raw, _TAG_CLOUD_FIELDS, path)
    tags_raw = _require_list(
        _require_present(raw, "tags", path),
        f"{path}.tags",
        minimum=RICH_V3_TAG_CLOUD_MIN,
        maximum=RICH_V3_TAG_CLOUD_MAX,
    )
    canonical_tags: list[dict[str, Any]] = []
    for index, item in enumerate(tags_raw):
        item_path = f"{path}.tags[{index}]"
        if not isinstance(item, Mapping):
            raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{item_path} must be an object")
        _reject_unknown_fields(item, _TAG_ITEM_FIELDS, item_path)
        canonical_tags.append(
            {
                "label": _require_text(
                    _require_present(item, "label", item_path),
                    f"{item_path}.label",
                    maximum=RICH_V3_TAG_LABEL_LENGTH,
                ),
                "weight": _require_finite_number(
                    _require_present(item, "weight", item_path),
                    f"{item_path}.weight",
                    strictly_positive=True,
                ),
            }
        )
    result: dict[str, Any] = {"type": "TagCloud", "tags": canonical_tags}
    _attach_analytics_meta(raw, result, path, allow_expandable=False)
    return result


def _validate_periodic_report(
    raw: Mapping[str, Any], depth: int, state: _V3WalkState, path: str
) -> dict[str, Any]:
    _reject_unknown_fields(raw, _PERIODIC_REPORT_FIELDS, path)
    period = _require_enum(
        _require_present(raw, "period", path),
        RICH_V3_PERIODIC_REPORT_PERIODS,
        f"{path}.period",
    )
    title = _require_text(
        _require_present(raw, "title", path),
        f"{path}.title",
        maximum=RICH_V3_ANALYTICS_TITLE_LENGTH,
    )
    date_range = _require_text(
        _require_present(raw, "dateRange", path),
        f"{path}.dateRange",
        maximum=RICH_V3_ANALYTICS_DATE_RANGE_LENGTH,
    )
    source = _require_text(
        _require_present(raw, "source", path),
        f"{path}.source",
        maximum=RICH_V3_ANALYTICS_SOURCE_LENGTH,
    )
    result: dict[str, Any] = {
        "type": "PeriodicReport",
        "period": period,
        "title": title,
        "dateRange": date_range,
        "source": source,
    }
    summary = _optional_text(raw, "summary", path, maximum=RICH_V3_PERIODIC_REPORT_SUMMARY_LENGTH)
    if summary is not None:
        result["summary"] = summary
    if "metrics" in raw:
        metrics_raw = _require_list(
            raw["metrics"],
            f"{path}.metrics",
            minimum=0,
            maximum=RICH_V3_PERIODIC_REPORT_METRICS_MAX,
        )
        result["metrics"] = [
            _validate_metric_item(metric, f"{path}.metrics[{i}]")
            for i, metric in enumerate(metrics_raw)
        ]
    if "missingRanges" in raw:
        ranges_raw = _require_list(
            raw["missingRanges"],
            f"{path}.missingRanges",
            minimum=0,
            maximum=RICH_V3_PERIODIC_REPORT_MISSING_RANGES_MAX,
        )
        result["missingRanges"] = [
            _require_text(
                item,
                f"{path}.missingRanges[{i}]",
                maximum=RICH_V3_PERIODIC_REPORT_MISSING_RANGE_LENGTH,
            )
            for i, item in enumerate(ranges_raw)
        ]
    if "children" in raw:
        children_raw = _require_list(
            raw["children"],
            f"{path}.children",
            minimum=0,
            maximum=RICH_V3_PERIODIC_REPORT_CHILDREN_MAX,
        )
        previous_flag = state.inside_periodic_report
        state.inside_periodic_report = True
        try:
            result["children"] = [
                _validate_node_v3(child, depth + 1, state, f"{path}.children[{i}]")
                for i, child in enumerate(children_raw)
            ]
        finally:
            state.inside_periodic_report = previous_flag
    return result


# ---------------------------------------------------------------------------
# Inherited v2 containers & controls (recursing into v3 node table)
# ---------------------------------------------------------------------------


def _optional_gap(raw: Mapping[str, Any], path: str) -> int | None:
    if "gap" not in raw:
        return None
    value = raw["gap"]
    if isinstance(value, bool) or not isinstance(value, int) or value not in RICH_GAPS:
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path}.gap must be one of 0, 4, 8, 12, 16")
    return value


def _optional_columns(raw: Mapping[str, Any], path: str) -> int | None:
    if "columns" not in raw:
        return None
    value = raw["columns"]
    if isinstance(value, bool) or not isinstance(value, int) or value not in RICH_GRID_COLUMNS:
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path}.columns must be one of 1, 2, 3, 4")
    return value


def _validate_container_v3(
    raw: Mapping[str, Any], depth: int, state: _V3WalkState, path: str
) -> dict[str, Any]:
    node_type = str(raw["type"])
    allowed_map = {
        "Stack": _STACK_FIELDS,
        "Row": _ROW_FIELDS,
        "Grid": _GRID_FIELDS,
        "Carousel": _CAROUSEL_FIELDS,
        "SplitView": _SPLIT_VIEW_FIELDS,
    }
    _reject_unknown_fields(raw, allowed_map[node_type], path)
    max_children = RICH_CHILD_LIMITS[node_type]
    min_children = 2 if node_type == "SplitView" else 1
    children_raw = _require_list(
        _require_present(raw, "children", path),
        f"{path}.children",
        minimum=min_children,
        maximum=max_children,
    )
    children = [
        _validate_node_v3(child, depth + 1, state, f"{path}.children[{i}]")
        for i, child in enumerate(children_raw)
    ]
    result: dict[str, Any] = {"type": node_type, "children": children}
    gap = _optional_gap(raw, path)
    if gap is not None:
        result["gap"] = gap
    if node_type == "Grid":
        columns = _optional_columns(raw, path)
        if columns is not None:
            result["columns"] = columns
    elif node_type == "Carousel":
        label = _optional_text(raw, "label", path, maximum=RICH_MAX_CAROUSEL_LABEL_LENGTH)
        if label is not None:
            result["label"] = label
    elif node_type == "SplitView" and "ratio" in raw:
        result["ratio"] = _require_enum(raw["ratio"], RICH_SPLIT_RATIOS, f"{path}.ratio")
    return result


def _validate_choice_group_v3(
    raw: Mapping[str, Any], depth: int, state: _V3WalkState, path: str
) -> dict[str, Any]:
    del depth
    _reject_unknown_fields(raw, _CHOICE_GROUP_FIELDS, path)
    control_id = _require_id(_require_present(raw, "id", path), f"{path}.id")
    if control_id in state.controls:
        raise _InvalidV3(
            RichErrorCode.FIELD_INVALID, f"{path}.id duplicates control {control_id!r}"
        )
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
            raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{option_path} must be an object")
        _reject_unknown_fields(option, _CHOICE_OPTION_FIELDS, option_path)
        option_value = _require_option_value(
            _require_present(option, "value", option_path),
            f"{option_path}.value",
        )
        if option_value in option_values:
            raise _InvalidV3(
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
    defaults: list[str] = []
    if "defaultValue" in raw:
        raw_default = raw["defaultValue"]
        if isinstance(raw_default, str):
            raw_defaults: list[Any] = [raw_default]
        elif isinstance(raw_default, list):
            raw_defaults = raw_default
        else:
            raise _InvalidV3(
                RichErrorCode.FIELD_INVALID,
                f"{path}.defaultValue must be a string or an array",
            )
        if len(raw_defaults) > RICH_MAX_DEFAULT_VALUES:
            raise _InvalidV3(
                RichErrorCode.FIELD_INVALID,
                f"{path}.defaultValue allows at most {RICH_MAX_DEFAULT_VALUES} values",
            )
        for d_index, item in enumerate(raw_defaults):
            d_val = _require_option_value(item, f"{path}.defaultValue[{d_index}]")
            if d_val not in option_values or d_val in defaults:
                raise _InvalidV3(
                    RichErrorCode.FIELD_INVALID,
                    f"{path}.defaultValue[{d_index}] is invalid or duplicate",
                )
            defaults.append(d_val)
        if not multiple and len(defaults) > 1:
            raise _InvalidV3(
                RichErrorCode.FIELD_INVALID,
                f"{path}.defaultValue allows at most one value when multiple is false",
            )
    state.controls[control_id] = RichChoiceGroup(
        control_id=control_id,
        multiple=multiple,
        options=tuple(options),
        label=label,
        default_values=tuple(defaults),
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


def _validate_date_picker_v3(
    raw: Mapping[str, Any], depth: int, state: _V3WalkState, path: str
) -> dict[str, Any]:
    del depth
    _reject_unknown_fields(raw, _DATE_PICKER_FIELDS, path)
    control_id = _require_id(_require_present(raw, "id", path), f"{path}.id")
    if control_id in state.controls:
        raise _InvalidV3(
            RichErrorCode.FIELD_INVALID, f"{path}.id duplicates control {control_id!r}"
        )
    label = _optional_text(raw, "label", path, maximum=RICH_MAX_CONTROL_LABEL_LENGTH)
    default_value = _optional_date(raw, "defaultValue", path)
    min_date = _optional_date(raw, "min", path)
    max_date = _optional_date(raw, "max", path)
    if min_date is not None and max_date is not None and min_date > max_date:
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path}.min must not be after {path}.max")
    if default_value is not None and min_date is not None and default_value < min_date:
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path}.defaultValue is before {path}.min")
    if default_value is not None and max_date is not None and default_value > max_date:
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path}.defaultValue is after {path}.max")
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


def _validate_button_v3(
    raw: Mapping[str, Any], depth: int, state: _V3WalkState, path: str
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
        _require_option_value(source, f"{path}.sources[{i}]")
        for i, source in enumerate(sources_raw)
    )
    if len(set(sources)) != len(sources):
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path}.sources must be unique")
    state.buttons.append(RichButton(label=label, action=action, sources=sources))
    node: dict[str, Any] = {
        "type": "Button",
        "label": label,
        "action": action,
        "sources": list(sources),
    }
    if variant is not None:
        node["variant"] = variant
    state.button_nodes.append(node)
    return node


def _validate_v2_leaf_passthrough(
    raw: Mapping[str, Any], depth: int, state: _V3WalkState, path: str
) -> dict[str, Any]:
    del depth, state
    v2_result = validate_rich_root(raw)
    if v2_result.document is None:
        raise _InvalidV3(
            v2_result.error or RichErrorCode.FIELD_INVALID,
            v2_result.reason or f"{path} failed v2 leaf validation",
        )
    return dict(v2_result.document.root)


_V3_NODE_VALIDATORS: dict[
    str, Callable[[Mapping[str, Any], int, _V3WalkState, str], dict[str, Any]]
] = {
    "Stack": _validate_container_v3,
    "Row": _validate_container_v3,
    "Grid": _validate_container_v3,
    "Carousel": _validate_container_v3,
    "SplitView": _validate_container_v3,
    "Chart": _validate_chart_v3,
    "Stats": _validate_stats_v3,
    "ComparisonTable": _validate_comparison_table_v3,
    "ChoiceGroup": _validate_choice_group_v3,
    "DatePicker": _validate_date_picker_v3,
    "Button": _validate_button_v3,
    "Navigate": _validate_navigate,
    "ScheduleTimeline": _validate_schedule_timeline,
    "AreaChart": _validate_area_chart,
    "RadarChart": _validate_radar_chart,
    "CalendarHeatmap": _validate_calendar_heatmap,
    "WatchProgressBar": _validate_watch_progress_bar,
    "RatingDistribution": _validate_rating_distribution,
    "ScatterChart": _validate_scatter_chart,
    "TagCloud": _validate_tag_cloud,
    "PeriodicReport": _validate_periodic_report,
}


def _validate_node_v3(raw: Any, depth: int, state: _V3WalkState, path: str) -> dict[str, Any]:
    if depth > RICH_V3_MAX_DEPTH:
        raise _InvalidV3(
            RichErrorCode.DEPTH_EXCEEDED,
            f"{path} exceeds max depth {RICH_V3_MAX_DEPTH}",
        )
    if not isinstance(raw, Mapping):
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, f"{path} must be an object")
    for key in raw:
        if not isinstance(key, str) or key in _DANGEROUS_KEYS:
            raise _InvalidV3(RichErrorCode.FIELD_UNKNOWN, f"{path}.{key} is not allowed")
    node_type = raw.get("type")
    if not isinstance(node_type, str) or node_type not in RICH_V3_NODE_TYPES:
        raise _InvalidV3(
            RichErrorCode.UNKNOWN_TYPE,
            f"{path}.type {node_type!r} is not a supported v3 node type",
        )
    if state.inside_periodic_report and node_type in RICH_V3_PERIODIC_REPORT_FORBIDDEN_TYPES:
        raise _InvalidV3(
            RichErrorCode.FIELD_INVALID,
            f"{path}.type {node_type!r} is not allowed inside PeriodicReport",
        )
    state.nodes += 1
    if state.nodes > RICH_V3_MAX_NODES:
        raise _InvalidV3(
            RichErrorCode.LIMIT_EXCEEDED,
            f"block exceeds {RICH_V3_MAX_NODES} nodes",
        )
    # OQ-3: Navigate forbids generic `id`; ChoiceGroup/DatePicker own their required `id`.
    if node_type == "Navigate":
        return _validate_navigate(raw, depth, state, path)
    if node_type in _PASSTHROUGH_V2_LEAF_TYPES:
        return _validate_v2_leaf_passthrough(raw, depth, state, path)
    uses_control_id = node_type in RICH_CONTROL_TYPES
    node_id = _require_id(raw["id"], f"{path}.id") if not uses_control_id and "id" in raw else None
    payload = (
        {key: value for key, value in raw.items() if key != "id"} if node_id is not None else raw
    )
    validator = _V3_NODE_VALIDATORS[node_type]
    canonical = validator(payload, depth, state, path)
    if node_id is not None:
        canonical["id"] = node_id
    return canonical


def _normalize_button_sources_v3(state: _V3WalkState) -> None:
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
                    raise _InvalidV3(
                        RichErrorCode.SOURCE_INVALID,
                        f"button source {raw_source!r} is not a control in the same block",
                    )
                if len(owners) > 1:
                    raise _InvalidV3(
                        RichErrorCode.SOURCE_INVALID,
                        f"button source {raw_source!r} matches options in multiple controls",
                    )
                canonical_source = owners[0]
            if canonical_source not in normalized:
                normalized.append(canonical_source)
        for source_id in normalized:
            if source_id not in state.controls:
                raise _InvalidV3(
                    RichErrorCode.SOURCE_INVALID,
                    f"button source {source_id!r} is not a control in the same block",
                )
            if source_id in referenced:
                raise _InvalidV3(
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


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"non-standard JSON constant {token!r} is forbidden")


def _validate_payload_v3(payload: Any) -> RichDocument:
    if not isinstance(payload, Mapping):
        raise _InvalidV3(RichErrorCode.FIELD_INVALID, "payload must be a JSON object")
    _reject_unknown_fields(payload, frozenset({"specVersion", "root"}), "payload")
    version = _require_present(payload, "specVersion", "payload")
    if isinstance(version, bool) or not isinstance(version, int):
        raise _InvalidV3(RichErrorCode.VERSION_INVALID, "payload.specVersion must be integer 3")
    if version != RICH_V3_SPEC_VERSION:
        raise _InvalidV3(
            RichErrorCode.VERSION_INVALID,
            f"payload.specVersion must be {RICH_V3_SPEC_VERSION}",
        )
    root = _require_present(payload, "root", "payload")
    state = _V3WalkState()
    canonical_root = _validate_node_v3(root, 1, state, "root")
    _normalize_button_sources_v3(state)
    return RichDocument(
        root=canonical_root,
        controls=MappingProxyType(dict(state.controls)),
        buttons=tuple(state.buttons),
    )


def validate_rich_v3_line(line: str) -> RichLineResult:
    """Validate one ``:::otaku-ui-v3`` line without needing the surrounding answer."""

    try:
        byte_length = len(line.encode("utf-8"))
    except UnicodeEncodeError:
        return RichLineResult(error=RichErrorCode.FIELD_INVALID, reason="line is not valid UTF-8")
    if byte_length > RICH_V3_MAX_LINE_BYTES:
        return RichLineResult(
            error=RichErrorCode.LIMIT_EXCEEDED,
            reason=f"line exceeds {RICH_V3_MAX_LINE_BYTES} bytes",
        )
    if not line.startswith(RICH_V3_OUTPUT_PREFIX):
        return RichLineResult(
            error=RichErrorCode.FIELD_INVALID,
            reason="line must start with the v3 protocol prefix",
        )
    raw_payload = line[len(RICH_V3_OUTPUT_PREFIX) :]
    try:
        if raw_payload.lstrip().startswith("{"):
            decoder = json.JSONDecoder(parse_constant=_reject_json_constant)
            payload, _end = decoder.raw_decode(raw_payload.lstrip())
        else:
            payload = json.loads(raw_payload, parse_constant=_reject_json_constant)
    except (json.JSONDecodeError, ValueError):
        return RichLineResult(error=RichErrorCode.INVALID_JSON, reason="payload must be valid JSON")
    try:
        document = _validate_payload_v3(payload)
    except _InvalidV3 as error:
        return RichLineResult(error=error.code, reason=error.reason)
    return RichLineResult(document=document)


def validate_rich_v3_root(root: Any) -> RichValidationResult:
    """Validate one v3 root node directly; returns document or machine error code."""

    state = _V3WalkState()
    try:
        canonical_root = _validate_node_v3(root, 1, state, "root")
        _normalize_button_sources_v3(state)
    except _InvalidV3 as error:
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


def parse_rich_v3_lines(text: str, *, enabled: bool = True) -> RichParseResult:
    """Split an answer into prose parts, valid v3 blocks, and per-line degradations."""

    if not isinstance(text, str):
        raise TypeError("text must be a str")
    if not enabled:
        return RichParseResult(parts=(RichTextPart(text=text),))
    parts: list[RichPart] = []
    text_lines: list[str] = []
    block_index = 0
    for line_number, raw, inside_fence in _iter_markdown_lines(text):
        body = _line_body(raw)
        if inside_fence or not is_rich_v3_line(body):
            text_lines.append(raw)
            continue
        result = validate_rich_v3_line(body)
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


def iter_rich_v3_blocks(text: str) -> Iterator[RichBlock]:
    """Yield only the valid v3 blocks of an answer, in protocol order."""

    yield from parse_rich_v3_lines(text).blocks


# ---------------------------------------------------------------------------
# Deterministic v3 history summarization & OQ-7 redaction helper
# ---------------------------------------------------------------------------


def _truncate(text: str, maximum: int) -> str:
    if len(text) <= maximum:
        return text
    return text[: maximum - 1] + "…"


def _describe_v3_node(node: Mapping[str, Any], depth: int = 0) -> str:
    node_type = node.get("type")
    if not isinstance(node_type, str):
        return "Unknown"
    if node_type in RICH_CONTAINER_TYPES:
        if depth >= 2:
            return f"{node_type}(…)"
        children = node.get("children")
        child_list = children if isinstance(children, list) else []
        inner = "；".join(
            _describe_v3_node(child, depth + 1)
            for child in child_list
            if isinstance(child, Mapping)
        )
        label = node.get("label")
        head = f"{node_type}《{label}》" if isinstance(label, str) and label else node_type
        return f"{head}({inner})"
    if node_type == "Navigate":
        target = str(node.get("target", "?"))
        params = node.get("params")
        if isinstance(params, Mapping) and params:
            detail = ",".join(f"{k}={v}" for k, v in sorted(params.items()))
            return f"Navigate({target}:{detail})"
        return f"Navigate({target})"
    if node_type == "ScheduleTimeline":
        provenance = str(node.get("provenance", "plan_preview"))
        days = node.get("days")
        day_list = days if isinstance(days, list) else []
        item_count = sum(
            len(d["items"])
            for d in day_list
            if isinstance(d, Mapping) and isinstance(d.get("items"), list)
        )
        title = node.get("title")
        head = (
            f"ScheduleTimeline《{title}》"
            if isinstance(title, str) and title
            else "ScheduleTimeline"
        )
        return f"{head}({provenance}，{len(day_list)} 天/{item_count} 项)"
    if node_type == "AreaChart":
        series = node.get("series")
        s_list = series if isinstance(series, list) else []
        labels = "/".join(str(s.get("label", "?")) for s in s_list if isinstance(s, Mapping))
        title = node.get("title")
        head = f"AreaChart《{title}》" if isinstance(title, str) and title else "AreaChart"
        return f"{head}({labels})"
    if node_type == "RadarChart":
        dims = node.get("dimensions")
        d_list = dims if isinstance(dims, list) else []
        title = node.get("title")
        head = f"RadarChart《{title}》" if isinstance(title, str) and title else "RadarChart"
        return f"{head}({len(d_list)} 维)"
    if node_type == "CalendarHeatmap":
        days = node.get("days")
        day_count = len(days) if isinstance(days, list) else 0
        title = node.get("title")
        head = (
            f"CalendarHeatmap《{title}》" if isinstance(title, str) and title else "CalendarHeatmap"
        )
        return f"{head}({day_count} 天)"
    if node_type == "WatchProgressBar":
        label = node.get("label", "?")
        completed = node.get("completed", "?")
        total = node.get("total")
        progress = f"{completed}/{total}" if total is not None else f"{completed}（总量未知）"
        return f"WatchProgressBar({label}：{progress})"
    if node_type == "RatingDistribution":
        bins = node.get("bins")
        bin_count = len(bins) if isinstance(bins, list) else 0
        title = node.get("title")
        head = (
            f"RatingDistribution《{title}》"
            if isinstance(title, str) and title
            else "RatingDistribution"
        )
        return f"{head}({bin_count} 区间)"
    if node_type == "ScatterChart":
        x_label = node.get("xLabel", "x")
        y_label = node.get("yLabel", "y")
        title = node.get("title")
        head = f"ScatterChart《{title}》" if isinstance(title, str) and title else "ScatterChart"
        return f"{head}({x_label}×{y_label})"
    if node_type == "TagCloud":
        tags = node.get("tags")
        t_list = tags if isinstance(tags, list) else []
        top = "、".join(str(t.get("label", "?")) for t in t_list[:5] if isinstance(t, Mapping))
        return f"TagCloud({len(t_list)} 标签：{top})"
    if node_type == "PeriodicReport":
        period = node.get("period", "?")
        title = node.get("title", "?")
        date_range = node.get("dateRange", "?")
        return f"PeriodicReport({period}，《{title}》，{date_range})"
    return _describe_v2_node(node, depth)


def summarize_rich_v3_block(root: Mapping[str, Any]) -> str:
    """Deterministic <=600-char history summary for one validated v3 block."""

    summary = f"[富内容：{_describe_v3_node(root)}]"
    return _truncate(summary, RICH_V3_MAX_SUMMARY_LENGTH)


def project_rich_v3_history_content(content: str) -> str:
    """Replace v3 protocol lines with deterministic summaries; keep prose untouched."""

    rows = list(_iter_markdown_lines(content))
    protocol_lines = sum(
        1
        for _line_number, raw, inside_fence in rows
        if not inside_fence and is_rich_v3_line(_line_body(raw))
    )
    overflow_marker = (
        f"[富内容：另有 {protocol_lines} 个块因摘要预算省略]" if protocol_lines else ""
    )
    summary_budget = max(0, RICH_V3_MAX_HISTORY_SUMMARY_CHARS - len(overflow_marker))
    lines: list[str] = []
    used_chars = 0
    omitted_blocks = 0
    omission_at: int | None = None
    for _line_number, raw, inside_fence in rows:
        body = _line_body(raw)
        if inside_fence or not is_rich_v3_line(body):
            lines.append(raw)
            continue
        result = validate_rich_v3_line(body)
        candidate = (
            "[富内容：无效块]"
            if result.document is None
            else summarize_rich_v3_block(result.document.root)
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
        strip_incomplete_rich_prefixes=(RICH_V3_OUTPUT_PREFIX.rstrip(),),
    )


def build_redacted_v3_line() -> str:
    """Return the deterministic non-sensitive OQ-7 redacted placeholder v3 line."""

    return encode_rich_v3_document(
        {
            "type": "Text",
            "text": RICH_V3_REDACTED_PLACEHOLDER,
            "tone": "secondary",
        }
    )


def redact_rich_v3_content(
    content: str,
    *,
    predicate: Callable[[Mapping[str, Any]], bool] | None = None,
) -> tuple[str, int]:
    """In-place OQ-7 redaction of v3 protocol lines in a persisted assistant entry.

    Replaces matching (or all, when ``predicate`` is ``None``) ``:::otaku-ui-v3``
    lines outside code fences with :func:`build_redacted_v3_line`, ensuring cleared
    personal data cannot linger in snapshots or ``history_content`` summaries.
    Invalid v3 lines are always redacted fail-closed when ``predicate`` is ``None``
    or when their root cannot be inspected.
    """

    redacted_line = build_redacted_v3_line()
    redacted_count = 0
    output_lines: list[str] = []
    for _line_number, raw, inside_fence in _iter_markdown_lines(content):
        body = _line_body(raw)
        if inside_fence or not is_rich_v3_line(body):
            output_lines.append(raw)
            continue
        if predicate is None:
            output_lines.append(redacted_line)
            redacted_count += 1
            continue
        result = validate_rich_v3_line(body)
        if result.document is None or predicate(result.document.root):
            output_lines.append(redacted_line)
            redacted_count += 1
        else:
            output_lines.append(raw)
    return "\n".join(output_lines), redacted_count


# ---------------------------------------------------------------------------
# ui_selection re-validation on committed v3 assistant entries
# ---------------------------------------------------------------------------


def resolve_rich_v3_selection(
    content: str,
    *,
    block_index: int,
    control_id: str,
    values: Sequence[str],
) -> GenuiSelectionSnapshot:
    """Re-validate one ``ui_selection`` against a committed v3 assistant body."""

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
    blocks = parse_rich_v3_lines(content).blocks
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


# ---------------------------------------------------------------------------
# Static EXTENSION_PROTOCOL instruction for spec_version == 3
# ---------------------------------------------------------------------------

RICH_V3_NAVIGATE_EXAMPLE_ROOT: dict[str, Any] = {
    "type": "Navigate",
    "target": "timeline",
    "params": {"date": "2026-12-26"},
}
RICH_V3_SCHEDULE_EXAMPLE_ROOT: dict[str, Any] = {
    "type": "ScheduleTimeline",
    "title": "本周末观影安排",
    "provenance": "plan_preview",
    "showTimetableLink": True,
    "days": [
        {
            "date": "2026-12-26",
            "label": "周六",
            "items": [
                {
                    "timeSlot": "20:00-20:24",
                    "title": "葬送的芙莉莲",
                    "episode": "第 12 集",
                    "durationMinutes": 24,
                }
            ],
        }
    ],
}
RICH_V3_ANALYTICS_EXAMPLE_ROOT: dict[str, Any] = {
    "type": "AreaChart",
    "title": "季度观看趋势",
    "source": "本地观影记录",
    "dateRange": "2026 Q1-Q3",
    "unit": "集",
    "series": [
        {
            "key": "anime",
            "label": "动画",
            "points": [
                {"label": "Q1", "value": 24},
                {"label": "Q2", "value": None},
                {"label": "Q3", "value": 36},
            ],
        }
    ],
}

RICH_V3_NAVIGATE_EXAMPLE_LINE = encode_rich_v3_document(RICH_V3_NAVIGATE_EXAMPLE_ROOT)
RICH_V3_SCHEDULE_EXAMPLE_LINE = encode_rich_v3_document(RICH_V3_SCHEDULE_EXAMPLE_ROOT)
RICH_V3_ANALYTICS_EXAMPLE_LINE = encode_rich_v3_document(RICH_V3_ANALYTICS_EXAMPLE_ROOT)

_RICH_V3_INSTRUCTION_LINES: tuple[str, ...] = (
    (
        "只有在确实能提升可读性、导航效率或数据表达时才使用富内容 v3 卡片；"
        "简单解释与闲聊保持普通 Markdown，不要滥用卡片。"
    ),
    "",
    (
        "线协议：在回答正文中使用独占行（行首无缩进、禁止放在代码围栏内）输出紧凑单行 JSON，"
        '格式为 `:::otaku-ui-v3 {"specVersion":3,"root":<节点>}`，'
        "根对象 `}` 结束后立即换行，尾部禁止多余字符；单行 <=48 KiB、深度 <=6、节点 <=80。"
    ),
    "",
    RICH_DECISION_RULES,
    "介绍单部作品优先使用 MediaDetail；多部推荐优先使用 MediaCollection。"
    "用户明确要求展示卡片且有可靠数据时直接输出协议行，不要把 GenUI 当作工具调用。",
    "继承节点的字段规范（禁止未知类型和未知字段）：",
    *RICH_SHARED_NODE_RULES,
    encode_rich_v3_document(RICH_INSTRUCTION_EXAMPLE_ROOT),
    encode_rich_v3_document(RICH_INSTRUCTION_MEDIA_DETAIL_EXAMPLE_ROOT),
    "",
    (
        "- v3 兼容扩展：Chart 可选 orientation(horizontal|vertical)/dateRange/expandable，"
        "且 kind=line 点值允许 null 缺测断口；"
        "Stats{items 1-6[{label≤40,value(字符串≤32或有限数字),unit?≤12,delta?≤32}],"
        "title?≤80,source?≤80,dateRange?≤64}；"
        "ComparisonTable 可选 source/dateRange/expandable 及 rows[].highlight。"
        "注意 DataTable 与 ComparisonTable 区分：DataTable 仅允许 title?/columns/rows"
        "（禁止 source/dateRange/expandable/highlight）；"
        "需要 source/dateRange/expandable/highlight 时改用 ComparisonTable。"
        "短字段上限：KnowledgeCard.source≤24、tableCell≤160，超长时缩短来源或改普通 Markdown。"
    ),
    "",
    "v3 新增三类节点（严格白名单，禁止未知字段与原始 HTML/URL 注入）：",
    (
        "1) 受限导航 `Navigate`：顶层仅允许 `type`、`target`、`params`"
        "（禁止 `id`、任意 URL 或自定义文案）。"
        "target 仅限 `settings`（params.section 仅限 14 项非破坏性白名单："
        "models、general.appearance、general.external_links、general.genui、"
        "ai.models、ai.styles、ai.memory、ai.memory.learning、ai.web_retrieval、"
        "extensions.integrations、data.sources、data.sources.bangumi_public、"
        "data.sources.bangumi_account、data.sources.tmdb）、"
        "`collection`（params.category: all|anime|tv|movies|books|games）、"
        "`timeline`（params.date: 真实 YYYY-MM-DD）、"
        "`searchWorks`、`addWork`、`addSchedule`（三者无 params）。"
    ),
    (
        "2) 只读日程时间条 `ScheduleTimeline`："
        "{title?≤80,provenance(plan_preview|queried),queriedAt?,showTimetableLink?,"
        "days 1-14[{date(YYYY-MM-DD),label?,items 0-20["
        "{id?,date?,timeSlot?,title,episode?,durationMinutes?,status?,note?}]}]}"
        "（总条目 <=60，日期为真实 YYYY-MM-DD）。"
        "安全红线：禁止输出 `serverVerified` 或 `timetableLinkLabel` 字段；"
        '**绝不得自行声称 `provenance:"committed"` 或 `status:"confirmed"`**——'
        "计划建议必须用 `plan_preview`，仅在已调用日程查询工具后用 `queried`，"
        "未核实服务端回执的 `committed` 会被服务端强制降级。"
    ),
    (
        "3) 扩展分析图表（严格字段表，禁止猜测字段名）：\n"
        "- `AreaChart`{title?,source?,dateRange?,unit?,expandable?,"
        "series 1-6[{key(ASCII标识),label,points 1-60[{label,value(有限数字|null)}]}]}\n"
        "- `RadarChart`{title?,source?,dateRange?,unit?,expandable?,max?,"
        "dimensions 3-12[{key(ASCII标识),label}],"
        "series 1-4[{key(ASCII标识),label,values:{[dimKey]:>=0|null}}]}\n"
        "- `CalendarHeatmap`{title?,source?,dateRange?,unit?,expandable?,"
        "days 1-366[{date(YYYY-MM-DD),count(>=0|null)}]}（唯一日期，区分 count=0 与 null 未知）\n"
        "- `WatchProgressBar`{title?,source?,dateRange?,unit?,label≤80,completed(>=0),"
        "total?(>0|null)}（total 未知时必须为 null 或省略，禁止伪造百分比）\n"
        "- `RatingDistribution`{title?,source?,dateRange?,unit?,expandable?,"
        "bins 1-20[{range≤32,count(>=0),min?,max?}]}（min<=max）\n"
        "- `ScatterChart`{title?,source?,dateRange?,unit?,expandable?,"
        "xLabel,yLabel,xUnit?,yUnit?,"
        "series 1-6[{key(ASCII标识),label,points 1-100[{x,y,label?}]}]}（总点数 <=200）\n"
        "- `TagCloud`{title?,source?,dateRange?,unit?,"
        "tags 1-40[{label≤40,weight(>0)}]}（禁止回调字段）\n"
        "- `PeriodicReport`{period(month|year),title,dateRange,source,"
        "summary?≤600,metrics?≤8[{label,value,unit?,delta?}],missingRanges?≤12[文本],"
        "children?≤8[只读节点]}（严禁嵌套 PeriodicReport、Navigate 或交互控件）。\n"
        "数值铁律：只用有限数字（禁止 NaN/Infinity），缺测一律填 null 不补零，"
        "明确标注 source 与 dateRange。"
    ),
    "",
    "示例（仅演示合法格式，请按实际已核实数据填写）：",
    RICH_V3_NAVIGATE_EXAMPLE_LINE,
    RICH_V3_SCHEDULE_EXAMPLE_LINE,
    RICH_V3_ANALYTICS_EXAMPLE_LINE,
    "",
    "输出前自检：specVersion 必须为 3；root 为单个节点对象；每行仅一个完整 JSON，"
    "不加围栏或尾注。媒体项显式带 source_name，movie 不得含 episodes，"
    "超过 6 项改用纯文本列表。",
)

RICH_V3_OUTPUT_INSTRUCTION = "\n".join(_RICH_V3_INSTRUCTION_LINES)


def build_rich_v3_instruction() -> str:
    """Return the static, versioned v3 prompt instruction."""

    return RICH_V3_OUTPUT_INSTRUCTION


def rich_v3_instruction_component() -> InstructionComponent:
    """Trusted EXTENSION_PROTOCOL component injected only for spec_version == 3."""

    return InstructionComponent(
        component_id=RICH_V3_INSTRUCTION_COMPONENT_ID,
        kind=InstructionComponentKind.EXTENSION_PROTOCOL,
        version=RICH_V3_INSTRUCTION_COMPONENT_VERSION,
        content=build_rich_v3_instruction(),
    )


# ---------------------------------------------------------------------------
# Multi-version Run option helpers (v1 / v2 / v3)
# ---------------------------------------------------------------------------


def genui_v3_run_option_for(spec_version: int) -> dict[str, dict[str, int]]:
    """Build the persisted per-Run enablement fact for spec_version 1, 2, or 3."""

    if isinstance(spec_version, bool) or spec_version not in GENUI_V3_SUPPORTED_SPEC_VERSIONS:
        raise ValueError("genui spec_version must be 1, 2, or 3")
    return {GENUI_RUN_OPTION_KEY: {"spec_version": spec_version}}


def supported_genui_v3_spec_version(run_options: Mapping[str, Any]) -> int | None:
    """Read the advertised v1/v2/v3 spec version from frozen ``run_options``."""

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
    if version not in GENUI_V3_SUPPORTED_SPEC_VERSIONS:
        raise ValueError("genui spec_version must be 1, 2, or 3")
    return version


__all__ = [
    "GENUI_V3_SUPPORTED_SPEC_VERSIONS",
    "RICH_V3_ANALYTICS_NODE_TYPES",
    "RICH_V3_CHART_ORIENTATIONS",
    "RICH_V3_COLLECTION_CATEGORIES",
    "RICH_V3_CONTAINER_TYPES",
    "RICH_V3_INSTRUCTION_COMPONENT_ID",
    "RICH_V3_INSTRUCTION_COMPONENT_VERSION",
    "RICH_V3_MAX_DEPTH",
    "RICH_V3_MAX_HISTORY_SUMMARY_CHARS",
    "RICH_V3_MAX_LINE_BYTES",
    "RICH_V3_MAX_NODES",
    "RICH_V3_MAX_SUMMARY_LENGTH",
    "RICH_V3_NAVIGATE_EXAMPLE_LINE",
    "RICH_V3_NAVIGATE_EXAMPLE_ROOT",
    "RICH_V3_NAVIGATE_MODAL_TARGETS",
    "RICH_V3_NAVIGATE_TARGETS",
    "RICH_V3_NEW_NODE_TYPES",
    "RICH_V3_NODE_TYPES",
    "RICH_V3_OUTPUT_INSTRUCTION",
    "RICH_V3_OUTPUT_PREFIX",
    "RICH_V3_PERIODIC_REPORT_FORBIDDEN_TYPES",
    "RICH_V3_PERIODIC_REPORT_PERIODS",
    "RICH_V3_REDACTED_PLACEHOLDER",
    "RICH_V3_SCHEDULE_EXAMPLE_LINE",
    "RICH_V3_SCHEDULE_EXAMPLE_ROOT",
    "RICH_V3_SCHEDULE_ITEM_STATUSES",
    "RICH_V3_SCHEDULE_PROVENANCES",
    "RICH_V3_SETTINGS_SECTIONS",
    "RICH_V3_SPEC_VERSION",
    "RICH_V3_ANALYTICS_EXAMPLE_LINE",
    "RICH_V3_ANALYTICS_EXAMPLE_ROOT",
    "build_redacted_v3_line",
    "build_rich_v3_instruction",
    "encode_rich_v3_document",
    "genui_v3_run_option_for",
    "is_real_calendar_date",
    "is_rich_v3_line",
    "iter_rich_v3_blocks",
    "parse_rich_v3_lines",
    "project_rich_v3_history_content",
    "redact_rich_v3_content",
    "resolve_rich_v3_selection",
    "rich_v3_instruction_component",
    "summarize_rich_v3_block",
    "supported_genui_v3_spec_version",
    "validate_rich_v3_line",
    "validate_rich_v3_root",
]
