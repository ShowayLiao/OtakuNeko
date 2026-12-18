"""Generate Python/TypeScript Rich Content v2 constants from one canonical schema.

Usage::

    python scripts/generate_rich_schema.py           # write both generated files
    python scripts/generate_rich_schema.py --check   # fail if files drift

The canonical source is ``docs/contracts/rich-content-v2.schema.json``.  Only
pure data (node/field tables, enums, limits, patterns) is generated; semantic
cross-field rules stay in the hand-written validators and the contract.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPO_ROOT / "docs" / "contracts" / "rich-content-v2.schema.json"
PY_PATH = REPO_ROOT / "backend" / "src" / "harness_core" / "contracts" / "rich_schema_generated.py"
TS_PATH = REPO_ROOT / "frontend" / "src" / "components" / "rich" / "schema.generated.ts"

# semantic limit key -> generated Python constant name
PY_LIMITS: dict[str, str] = {
    "lineBytes": "RICH_MAX_LINE_BYTES",
    "depth": "RICH_MAX_DEPTH",
    "nodes": "RICH_MAX_NODES",
    "children": "RICH_MAX_CHILDREN",
    "rowChildren": "RICH_MAX_ROW_CHILDREN",
    "text": "RICH_MAX_TEXT_LENGTH",
    "title": "RICH_MAX_TITLE_LENGTH",
    "label": "RICH_MAX_LABEL_LENGTH",
    "summaryText": "RICH_MAX_SUMMARY_TEXT_LENGTH",
    "description": "RICH_MAX_DESCRIPTION_LENGTH",
    "optionLabel": "RICH_MAX_OPTION_LABEL_LENGTH",
    "optionDescription": "RICH_MAX_OPTION_DESCRIPTION_LENGTH",
    "optionCount": "RICH_MAX_OPTION_COUNT",
    "sources": "RICH_MAX_SOURCES",
    "selectionValues": "RICH_MAX_SELECTION_VALUES",
    "defaultValues": "RICH_MAX_DEFAULT_VALUES",
    "mediaItems": "RICH_MAX_ITEMS",
    "summaryChars": "RICH_MAX_SUMMARY_LENGTH",
    "historySummaryChars": "RICH_MAX_HISTORY_SUMMARY_CHARS",
    "urlLength": "RICH_MAX_URL_LENGTH",
    "providerId": "RICH_MAX_PROVIDER_ID_LENGTH",
    "idLength": "RICH_MAX_ID_LENGTH",
    "mediaTitle": "RICH_MAX_MEDIA_TITLE_LENGTH",
    "mediaOriginalTitle": "RICH_MAX_MEDIA_ORIGINAL_TITLE_LENGTH",
    "mediaOverview": "RICH_MAX_OVERVIEW_LENGTH",
    "mediaStatus": "RICH_MAX_MEDIA_STATUS_LENGTH",
    "mediaSourceName": "RICH_MAX_MEDIA_SOURCE_NAME_LENGTH",
    "mediaRecommendation": "RICH_MAX_MEDIA_RECOMMENDATION_LENGTH",
    "mediaDirectors": "RICH_MAX_MEDIA_DIRECTORS",
    "mediaCast": "RICH_MAX_MEDIA_CAST",
    "creditLength": "RICH_MAX_CREDIT_LENGTH",
    "genres": "RICH_MAX_GENRES",
    "genreLength": "RICH_MAX_GENRE_LENGTH",
    "ratingSource": "RICH_MAX_RATING_SOURCE_LENGTH",
    "tableCell": "RICH_MAX_TABLE_CELL_LENGTH",
    "tableColumnLabel": "RICH_MAX_TABLE_COLUMN_LABEL_LENGTH",
    "comparisonMinColumns": "RICH_COMPARISON_MIN_COLUMNS",
    "comparisonMaxColumns": "RICH_COMPARISON_MAX_COLUMNS",
    "comparisonRows": "RICH_COMPARISON_MAX_ROWS",
    "tableColumns": "RICH_TABLE_MAX_COLUMNS",
    "tableRows": "RICH_TABLE_MAX_ROWS",
    "chartSeries": "RICH_MAX_CHART_SERIES",
    "chartLabel": "RICH_MAX_CHART_LABEL_LENGTH",
    "chartTitle": "RICH_MAX_CHART_TITLE_LENGTH",
    "chartUnit": "RICH_MAX_CHART_UNIT_LENGTH",
    "chartSource": "RICH_MAX_CHART_SOURCE_LENGTH",
    "statItems": "RICH_MAX_STAT_ITEMS",
    "statLabel": "RICH_MAX_STAT_LABEL_LENGTH",
    "statValue": "RICH_MAX_STAT_VALUE_LENGTH",
    "statUnit": "RICH_MAX_STAT_UNIT_LENGTH",
    "dateLength": "RICH_MAX_DATE_LENGTH",
    "sections": "RICH_MAX_SECTIONS",
    "sectionTitle": "RICH_MAX_SECTION_TITLE_LENGTH",
    "timelineItems": "RICH_MAX_TIMELINE_ITEMS",
    "timelineDate": "RICH_MAX_TIMELINE_DATE_LENGTH",
    "timelineTitle": "RICH_MAX_TIMELINE_TITLE_LENGTH",
    "timelineDescription": "RICH_MAX_TIMELINE_DESCRIPTION_LENGTH",
    "steps": "RICH_MAX_STEPS",
    "stepTitle": "RICH_MAX_STEP_TITLE_LENGTH",
    "stepDescription": "RICH_MAX_STEP_DESCRIPTION_LENGTH",
    "personFacts": "RICH_MAX_PERSON_FACTS",
    "personWorks": "RICH_MAX_PERSON_WORKS",
    "personName": "RICH_MAX_PERSON_NAME_LENGTH",
    "personRole": "RICH_MAX_PERSON_ROLE_LENGTH",
    "personSummary": "RICH_MAX_PERSON_SUMMARY_LENGTH",
    "factLabel": "RICH_MAX_FACT_LABEL_LENGTH",
    "factValue": "RICH_MAX_FACT_VALUE_LENGTH",
    "workTitle": "RICH_MAX_WORK_TITLE_LENGTH",
    "workMeta": "RICH_MAX_WORK_META_LENGTH",
    "knowledgePoints": "RICH_MAX_KNOWLEDGE_POINTS",
    "knowledgePointLength": "RICH_MAX_KNOWLEDGE_POINT_LENGTH",
    "knowledgeTitle": "RICH_MAX_KNOWLEDGE_TITLE_LENGTH",
    "knowledgeSummary": "RICH_MAX_KNOWLEDGE_SUMMARY_LENGTH",
    "knowledgeSource": "RICH_MAX_KNOWLEDGE_SOURCE_LENGTH",
    "carouselLabel": "RICH_MAX_CAROUSEL_LABEL_LENGTH",
    "controlLabel": "RICH_MAX_CONTROL_LABEL_LENGTH",
    "buttonLabel": "RICH_MAX_BUTTON_LABEL_LENGTH",
    "imageAlt": "RICH_MAX_IMAGE_ALT_LENGTH",
    "imageCaption": "RICH_MAX_IMAGE_CAPTION_LENGTH",
    "collectionTitle": "RICH_MAX_COLLECTION_TITLE_LENGTH",
    "episodes": "RICH_MAX_EPISODES",
    "minYear": "RICH_MIN_YEAR",
    "maxYear": "RICH_MAX_YEAR",
}

# semantic limit key -> TS field name inside RICH_FIELD_LIMITS
TS_FIELD_LIMITS: dict[str, str] = {
    "title": "headingText",
    "text": "text",
    "imageAlt": "imageAlt",
    "imageCaption": "imageCaption",
    "collectionTitle": "collectionTitle",
    "mediaTitle": "mediaTitle",
    "mediaOriginalTitle": "mediaOriginalTitle",
    "genres": "mediaGenres",
    "genreLength": "mediaGenre",
    "mediaOverview": "mediaOverview",
    "mediaRecommendation": "mediaRecommendation",
    "mediaSourceName": "mediaSourceName",
    "urlLength": "mediaSourceUrl",
    "mediaStatus": "mediaStatus",
    "sectionTitle": "detailSectionTitle",
    "tableColumnLabel": "comparisonColumnLabel",
    "tableCell": "tableCell",
    "label": "tableTitle",
    "chartLabel": "chartLabel",
    "chartTitle": "chartTitle",
    "chartUnit": "chartUnit",
    "chartSource": "chartSource",
    "timelineDate": "timelineDate",
    "timelineTitle": "timelineTitle",
    "timelineDescription": "timelineDescription",
    "stepTitle": "stepTitle",
    "stepDescription": "stepDescription",
    "personName": "personName",
    "personRole": "personRole",
    "personSummary": "personSummary",
    "factLabel": "factLabel",
    "factValue": "factValue",
    "workTitle": "workTitle",
    "workMeta": "workMeta",
    "knowledgeTitle": "knowledgeTitle",
    "knowledgeSummary": "knowledgeSummary",
    "knowledgePointLength": "knowledgePoint",
    "knowledgeSource": "knowledgeSource",
    "statLabel": "statLabel",
    "statValue": "statValue",
    "statUnit": "statUnit",
    "carouselLabel": "carouselLabel",
    "controlLabel": "controlLabel",
    "optionLabel": "optionLabel",
    "optionDescription": "optionDescription",
    "buttonLabel": "buttonLabel",
}


def load_schema() -> dict[str, object]:
    with SCHEMA_PATH.open(encoding="utf-8") as handle:
        schema = json.load(handle)
    _validate_schema(schema)
    return schema


def _validate_schema(schema: dict[str, object]) -> None:
    limits = schema.get("limits")
    if not isinstance(limits, dict):
        raise SystemExit("schema.limits must be an object")
    for key in PY_LIMITS:
        if key not in limits:
            raise SystemExit(f"schema.limits missing {key!r}")
        value = limits[key]
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise SystemExit(f"schema.limits[{key!r}] must be a positive integer")
    patterns = schema.get("patterns")
    if not isinstance(patterns, dict):
        raise SystemExit("schema.patterns must be an object")
    for name, pattern in patterns.items():
        if not isinstance(pattern, str):
            raise SystemExit(f"schema.patterns[{name!r}] must be a string")
        try:
            re.compile(pattern)
        except re.error as error:  # pragma: no cover - schema authoring error
            raise SystemExit(f"invalid pattern {name!r}: {error}") from error
    nodes = schema.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        raise SystemExit("schema.nodes must be a non-empty array")
    seen: set[str] = set()
    for node in nodes:
        if not isinstance(node, dict) or not isinstance(node.get("type"), str):
            raise SystemExit("every node needs a string type")
        node_type = node["type"]
        if node_type in seen:
            raise SystemExit(f"duplicate node type {node_type!r}")
        seen.add(node_type)
        fields = node.get("fields")
        if not isinstance(fields, list) or "type" not in fields:
            raise SystemExit(f"node {node_type!r} needs fields including 'type'")
        if len(fields) != len(set(fields)):
            raise SystemExit(f"node {node_type!r} has duplicate fields")
    for required in ("mediaItem", "subObjects", "url", "protocol", "enums"):
        if not isinstance(schema.get(required), (dict, list)):
            raise SystemExit(f"schema.{required} missing or invalid")


def _py_int_list(values: list[int]) -> str:
    return "{" + ", ".join(str(value) for value in values) + "}"


def _py_str_set(values: list[str]) -> str:
    inner = ", ".join(json.dumps(value, ensure_ascii=False) for value in values)
    return "{" + inner + "}"


def _py_frozenset(value: object, *, element_type: str) -> str:
    if not isinstance(value, list):
        raise SystemExit("expected a list")
    if all(isinstance(item, str) for item in value):
        return f"frozenset({_py_str_set(value)})"  # type: ignore[arg-type]
    if all(isinstance(item, int) for item in value):
        return f"frozenset({_py_int_list(value)})"  # type: ignore[arg-type]
    raise SystemExit(f"unsupported frozenset values for {element_type}")


def _py_enum_lines(name: str, element_type: str, value: object) -> list[str]:
    literal = _py_frozenset(value, element_type=element_type)
    line = f"{name}: frozenset[{element_type}] = {literal}"
    if len(line) <= 96:
        return [line]
    assert isinstance(value, list)
    items = [f"        {json.dumps(item, ensure_ascii=False)}," for item in value]
    return [
        f"{name}: frozenset[{element_type}] = frozenset(",
        "    {",
        *items,
        "    }",
        ")",
    ]


def _py_field_lines(key: str, fields: list[str]) -> list[str]:
    line = f"    {json.dumps(key)}: frozenset({_py_str_set(fields)}),"
    if len(line) <= 96:
        return [line]
    items = [f"            {json.dumps(field)}, " for field in fields]
    return [
        f"    {json.dumps(key)}: frozenset(",
        "        {",
        *[item.rstrip() for item in items],
        "        }",
        "    ),",
    ]


def render_python(schema: dict[str, object]) -> str:
    protocol = schema["protocol"]
    limits = schema["limits"]
    enums = schema["enums"]
    patterns = schema["patterns"]
    url = schema["url"]
    nodes = schema["nodes"]
    media = schema["mediaItem"]
    subobjects = schema["subObjects"]
    assert isinstance(protocol, dict)
    assert isinstance(limits, dict)
    assert isinstance(enums, dict)
    assert isinstance(patterns, dict)
    assert isinstance(url, dict)
    assert isinstance(nodes, list)
    assert isinstance(media, dict)
    assert isinstance(subobjects, dict)

    lines: list[str] = [
        '"""Generated by backend/scripts/generate_rich_schema.py. DO NOT EDIT.',
        "",
        "Source: docs/contracts/rich-content-v2.schema.json",
        '"""',
        "",
        "from __future__ import annotations",
        "",
        "import re",
        "from collections.abc import Mapping",
        "from types import MappingProxyType",
        "",
        "# fmt: off",
        f"RICH_SPEC_VERSION = {protocol['specVersion']}",
        f"RICH_OUTPUT_PREFIX = {json.dumps(protocol['prefix'], ensure_ascii=False)}",
        "RICH_INSTRUCTION_COMPONENT_ID = "
        f"{json.dumps(protocol['instructionComponentId'], ensure_ascii=False)}",
        "RICH_INSTRUCTION_COMPONENT_VERSION = "
        f"{json.dumps(protocol['instructionComponentVersion'], ensure_ascii=False)}",
        "GENUI_SUPPORTED_SPEC_VERSIONS: tuple[int, ...] = "
        f"({', '.join(str(v) for v in protocol['supportedSpecVersions'])})",
        "",
    ]
    for key, name in PY_LIMITS.items():
        lines.append(f"{name} = {limits[key]}")
    lines.append("")

    enum_names = {
        "gaps": ("RICH_GAPS", "int"),
        "gridColumns": ("RICH_GRID_COLUMNS", "int"),
        "headingLevels": ("RICH_HEADING_LEVELS", "int"),
        "textTones": ("RICH_TEXT_TONES", "str"),
        "imageAspects": ("RICH_IMAGE_ASPECTS", "str"),
        "mediaLayouts": ("RICH_MEDIA_LAYOUTS", "str"),
        "chartKinds": ("RICH_CHART_KINDS", "str"),
        "splitRatios": ("RICH_SPLIT_RATIOS", "str"),
        "providers": ("RICH_PROVIDERS", "str"),
        "mediaTypes": ("RICH_MEDIA_TYPES", "str"),
        "buttonActions": ("RICH_ACTIONS", "str"),
        "buttonVariants": ("RICH_BUTTON_VARIANTS", "str"),
        "errorCodes": ("RICH_ERROR_CODES", "str"),
    }
    for key, (name, element_type) in enum_names.items():
        value = enums[key]
        lines.extend(_py_enum_lines(name, element_type, value))
    lines.append("")

    hosts = url["hosts"]
    lines.extend(_py_enum_lines("RICH_URL_HOSTS", "str", hosts))
    lines.append("")

    groups: dict[str, list[str]] = {"container": [], "leaf": [], "interactive": [], "action": []}
    node_fields: dict[str, list[str]] = {}
    child_limits: dict[str, int] = {}
    for node in nodes:
        assert isinstance(node, dict)
        group = str(node["group"])
        node_type = str(node["type"])
        groups[group].append(node_type)
        node_fields[node_type] = list(node["fields"])  # type: ignore[arg-type]
        if "children" in node:
            children = node["children"]
            assert isinstance(children, dict)
            child_limits[node_type] = int(children["max"])

    lines.extend(_py_enum_lines("RICH_CONTAINER_TYPES", "str", groups["container"]))
    lines.extend(_py_enum_lines("RICH_CONTENT_TYPES", "str", groups["leaf"]))
    lines.extend(_py_enum_lines("RICH_CONTROL_TYPES", "str", groups["interactive"]))
    action_types = groups["action"]
    node_types_line = (
        "RICH_NODE_TYPES: frozenset[str] = ("
        "RICH_CONTAINER_TYPES | RICH_CONTENT_TYPES | RICH_CONTROL_TYPES | "
        f"{_py_frozenset(action_types, element_type='str')})"
    )
    if len(node_types_line) <= 96:
        lines.append(node_types_line)
    else:
        lines.extend(
            [
                "RICH_NODE_TYPES: frozenset[str] = (",
                "    RICH_CONTAINER_TYPES",
                "    | RICH_CONTENT_TYPES",
                "    | RICH_CONTROL_TYPES",
                f"    | {_py_frozenset(action_types, element_type='str')}",
                ")",
            ]
        )
    lines.append("")
    lines.append("RICH_NODE_FIELDS: dict[str, frozenset[str]] = {")
    for node_type, fields in node_fields.items():
        lines.extend(_py_field_lines(node_type, fields))
    lines.append("}")
    lines.append("")
    lines.append("RICH_CHILD_LIMITS: dict[str, int] = {")
    for node_type, maximum in child_limits.items():
        lines.append(f"    {json.dumps(node_type)}: {maximum},")
    lines.append("}")
    lines.append("")
    media_fields = media["fields"]
    assert isinstance(media_fields, list)
    lines.extend(_py_enum_lines("RICH_MEDIA_ITEM_FIELDS", "str", media_fields))
    source_names = media["sourceNames"]
    assert isinstance(source_names, dict)
    lines.append("RICH_MEDIA_SOURCE_NAMES: Mapping[str, str] = MappingProxyType({")
    for provider, label in source_names.items():
        lines.append(f"    {json.dumps(provider)}: {json.dumps(label, ensure_ascii=False)},")
    lines.append("})")
    lines.append("")
    lines.append("RICH_SUBOBJECT_FIELDS: dict[str, frozenset[str]] = {")
    for name, fields in subobjects.items():
        assert isinstance(fields, list)
        lines.extend(_py_field_lines(name, fields))
    lines.append("}")
    lines.append("")
    for ts_name, py_name in (
        ("id", "RICH_ID_PATTERN"),
        ("value", "RICH_VALUE_PATTERN"),
        ("date", "RICH_DATE_PATTERN"),
        ("providerId", "RICH_PROVIDER_ID_PATTERN"),
        ("controlCharacters", "RICH_CONTROL_CHARACTERS"),
        ("htmlTag", "RICH_HTML_TAG_PATTERN"),
    ):
        py_flags = ", re.IGNORECASE" if ts_name == "htmlTag" else ""
        lines.append(
            f"{py_name} = re.compile({json.dumps(patterns[ts_name], ensure_ascii=False)}{py_flags})"
            "  # noqa: E501"
        )
    lines.extend(["# fmt: on", ""])
    return "\n".join(lines)


def _ts_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _ts_array(values: list[object]) -> str:
    return "[" + ", ".join(_ts_str(v) if isinstance(v, str) else str(v) for v in values) + "]"


def _ts_record(values: dict[str, object], *, sort: bool = False) -> str:
    items = sorted(values.items()) if sort else list(values.items())
    inner = ", ".join(f"{_ts_str(str(key))}: {_ts_str(str(value))}" for key, value in items)
    return "{" + inner + "}"


def render_ts(schema: dict[str, object]) -> str:
    protocol = schema["protocol"]
    limits = schema["limits"]
    enums = schema["enums"]
    patterns = schema["patterns"]
    url = schema["url"]
    nodes = schema["nodes"]
    media = schema["mediaItem"]
    subobjects = schema["subObjects"]
    assert isinstance(protocol, dict)
    assert isinstance(limits, dict)
    assert isinstance(enums, dict)
    assert isinstance(patterns, dict)
    assert isinstance(url, dict)
    assert isinstance(nodes, list)
    assert isinstance(media, dict)
    assert isinstance(subobjects, dict)

    lines: list[str] = [
        "// Generated by backend/scripts/generate_rich_schema.py. DO NOT EDIT.",
        "// Source: docs/contracts/rich-content-v2.schema.json",
        "",
        f"export const RICH_PREFIX = {_ts_str(str(protocol['prefix']))} as const;",
        f"export const RICH_SPEC_VERSION = {protocol['specVersion']} as const;",
        "export const RICH_SUPPORTED_SPEC_VERSIONS = "
        f"{_ts_array(protocol['supportedSpecVersions'])} as const;",
        "",
        "export const RICH_LIMITS = {",
        f"  maxLineBytes: {limits['lineBytes']},",
        f"  maxDepth: {limits['depth']},",
        f"  maxNodes: {limits['nodes']},",
        f"  maxChildren: {limits['children']},",
        f"  maxTextLength: {limits['text']},",
        f"  maxTitleLength: {limits['title']},",
        f"  maxMediaItems: {limits['mediaItems']},",
        f"  maxOptions: {limits['optionCount']},",
        f"  maxSources: {limits['sources']},",
        f"  maxIdLength: {limits['idLength']},",
        f"  maxUrlLength: {limits['urlLength']},",
        f"  maxHistorySummaryChars: {limits['historySummaryChars']},",
        "} as const;",
        "",
        f"export const RICH_IMAGE_HOSTS = {_ts_array(list(url['hosts']))} as const;",
        "",
    ]

    for key, name in (
        ("gaps", "RICH_GAPS"),
        ("gridColumns", "RICH_GRID_COLUMNS"),
        ("headingLevels", "RICH_HEADING_LEVELS"),
        ("textTones", "RICH_TEXT_TONES"),
        ("imageAspects", "RICH_IMAGE_ASPECTS"),
        ("mediaLayouts", "RICH_MEDIA_LAYOUTS"),
        ("chartKinds", "RICH_CHART_KINDS"),
        ("splitRatios", "RICH_SPLIT_RATIOS"),
        ("providers", "RICH_MEDIA_PROVIDERS"),
        ("mediaTypes", "RICH_MEDIA_TYPES"),
        ("buttonActions", "RICH_BUTTON_ACTIONS"),
        ("buttonVariants", "RICH_BUTTON_VARIANTS"),
    ):
        lines.append(f"export const {name} = {_ts_array(enums[key])} as const;")
    lines.append("")

    source_names = media["sourceNames"]
    assert isinstance(source_names, dict)
    lines.append(
        "export const RICH_MEDIA_SOURCE_NAMES: Readonly<"
        'Record<"tmdb" | "bangumi" | "local", string>> = {'
    )
    for provider, label in source_names.items():
        lines.append(f"  {_ts_str(provider)}: {_ts_str(str(label))},")
    lines.append("};")
    lines.append("")

    lines.append("export const RICH_CHILD_LIMITS: Readonly<Record<string, number>> = {")
    for node in nodes:
        assert isinstance(node, dict)
        if "children" in node:
            children = node["children"]
            assert isinstance(children, dict)
            lines.append(f"  {_ts_str(str(node['type']))}: {children['max']},")
    lines.append("};")
    lines.append("")

    for ts_key, ts_name in (
        ("id", "RICH_ID_PATTERN"),
        ("value", "RICH_OPTION_VALUE_PATTERN"),
        ("date", "RICH_DATE_PATTERN"),
        ("providerId", "RICH_PROVIDER_ID_PATTERN"),
        ("controlCharacters", "RICH_CONTROL_CHARS"),
        ("htmlTag", "RICH_HTML_TAG_PATTERN"),
    ):
        ts_flags = ', "i"' if ts_key == "htmlTag" else ""
        lines.append(f"export const {ts_name} = new RegExp({_ts_str(patterns[ts_key])}{ts_flags});")
    lines.append("")

    lines.append("export const RICH_FIELD_LIMITS = {")
    for key, field in TS_FIELD_LIMITS.items():
        lines.append(f"  {field}: {limits[key]},")
        if field == "text":
            lines.append(f"  detailSectionText: {limits[key]},")
    lines.append("} as const;")
    lines.append("")

    lines.append("export const RICH_COUNTS = {")
    for field, key in (
        ("maxSections", "sections"),
        ("maxComparisonColumns", "comparisonMaxColumns"),
        ("minComparisonColumns", "comparisonMinColumns"),
        ("maxComparisonRows", "comparisonRows"),
        ("maxDataColumns", "tableColumns"),
        ("maxDataRows", "tableRows"),
        ("maxChartPoints", "chartSeries"),
        ("maxTimelineItems", "timelineItems"),
        ("maxSteps", "steps"),
        ("maxFacts", "personFacts"),
        ("maxWorks", "personWorks"),
        ("maxKnowledgePoints", "knowledgePoints"),
        ("maxStats", "statItems"),
        ("maxDefaults", "defaultValues"),
        ("maxDirectors", "mediaDirectors"),
        ("maxCast", "mediaCast"),
    ):
        lines.append(f"  {field}: {limits[key]},")
    lines.append("} as const;")
    lines.append("")

    lines.append("export const RICH_ALLOWED_PROPS: Readonly<Record<string, readonly string[]>> = {")
    for node in nodes:
        assert isinstance(node, dict)
        fields = node["fields"]
        assert isinstance(fields, list)
        lines.append(f"  {_ts_str(str(node['type']))}: {_ts_array(fields)},")
    lines.append("};")
    lines.append("")

    media_fields = media["fields"]
    assert isinstance(media_fields, list)
    lines.append(f"export const RICH_MEDIA_ITEM_PROPS = {_ts_array(media_fields)} as const;")
    lines.append("")

    groups: dict[str, list[str]] = {"container": [], "leaf": [], "interactive": [], "action": []}
    for node in nodes:
        assert isinstance(node, dict)
        groups[str(node["group"])].append(str(node["type"]))
    lines.append(f"export const RICH_CONTAINER_TYPES = {_ts_array(groups['container'])} as const;")
    lines.append(f"export const RICH_LEAF_TYPES = {_ts_array(groups['leaf'])} as const;")
    lines.append(
        f"export const RICH_INTERACTIVE_TYPES = {_ts_array(groups['interactive'])} as const;"
    )
    lines.append(f"export const RICH_CONTROL_TYPES = {_ts_array(groups['interactive'])} as const;")
    lines.append(
        "export const RICH_NODE_TYPES = ["
        "...RICH_CONTAINER_TYPES, ...RICH_LEAF_TYPES, ...RICH_INTERACTIVE_TYPES, "
        f"...{_ts_array(groups['action'])}] as const;"
    )
    lines.append("")

    error_codes = enums["errorCodes"]
    assert isinstance(error_codes, list)
    union = " | ".join(_ts_str(str(code)) for code in error_codes)
    lines.append(f"export type GeneratedRichErrorCode = {union};")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    check = "--check" in argv
    schema = load_schema()
    outputs = {
        PY_PATH: render_python(schema),
        TS_PATH: render_ts(schema),
    }
    stale: list[str] = []
    for path, content in outputs.items():
        if check:
            current = path.read_text(encoding="utf-8") if path.exists() else ""
            if current != content:
                stale.append(str(path.relative_to(REPO_ROOT)))
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8", newline="\n")
    if check and stale:
        print("generated rich schema is stale:", ", ".join(stale))
        print("run: python backend/scripts/generate_rich_schema.py")
        return 1
    if check:
        print("rich schema generated files are in sync")
    else:
        print("wrote", ", ".join(str(path.relative_to(REPO_ROOT)) for path in outputs))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
