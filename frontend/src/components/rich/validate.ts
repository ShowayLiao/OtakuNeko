/**
 * GENUI-R3 rich content protocol v2 — strict payload validator.
 *
 * Mirrors `docs/contracts/rich-content-v2.md` §3 (and the backend
 * `harness_core/contracts/rich_output.py` rules): unknown fields, unknown node
 * types, wrong versions, blocked URLs, dangling sources and limit overflows all
 * invalidate the whole block, which the parser then degrades to a single
 * readable fallback — never raw JSON.
 *
 * Pure functions, no rendering imports: unit-testable and safe to reuse in
 * layout / registry / parse.
 */

import {
  RICH_ALLOWED_PROPS,
  RICH_BUTTON_ACTIONS,
  RICH_BUTTON_VARIANTS,
  RICH_CHART_KINDS,
  RICH_CHILD_LIMITS,
  RICH_CONTAINER_TYPES,
  RICH_CONTROL_CHARS,
  RICH_COUNTS,
  RICH_DATE_PATTERN,
  RICH_ERROR_LABELS,
  RICH_FIELD_LIMITS,
  RICH_GAPS,
  RICH_GRID_COLUMNS,
  RICH_HEADING_LEVELS,
  RICH_HTML_TAG_PATTERN,
  RICH_ID_PATTERN,
  RICH_IMAGE_ASPECTS,
  RICH_LAYOUTS,
  RICH_LIMITS,
  RICH_LINE_PREFIX,
  RICH_MEDIA_ITEM_PROPS,
  RICH_MEDIA_PROVIDERS,
  RICH_MEDIA_SOURCE_NAMES,
  RICH_MEDIA_TYPES,
  RICH_NODE_TYPES,
  RICH_OPTION_VALUE_PATTERN,
  RICH_PROVIDER_ID_PATTERN,
  RICH_SPEC_VERSION,
  RICH_SPLIT_RATIOS,
  RICH_TEXT_TONES,
} from "./schema";
import type {
  ButtonNode,
  CarouselNode,
  ChartNode,
  ChartPoint,
  ChoiceGroupNode,
  ChoiceOption,
  ComparisonColumn,
  ComparisonRow,
  ComparisonTableNode,
  DataTableColumn,
  DataTableNode,
  DataTableRow,
  DatePickerNode,
  DividerNode,
  GridNode,
  HeadingNode,
  ImageNode,
  KnowledgeCardNode,
  MediaCollectionNode,
  MediaDetailNode,
  MediaDetailSection,
  MediaItem,
  MediaRating,
  PersonFact,
  PersonProfileNode,
  PersonWork,
  ProcessStep,
  ProcessStepsNode,
  RichErrorCode,
  RichLeafNode,
  RichNode,
  RowNode,
  SplitViewNode,
  StackNode,
  StatItem,
  StatsNode,
  TextNode,
  TimelineItem,
  TimelineNode,
  ValidationResult,
} from "./types";
import { isAllowedRichUrl as isAllowedSharedRichUrl } from "./components/mediaUtils";

type ControlNode = ChoiceGroupNode | DatePickerNode;

interface WalkError {
  code: RichErrorCode;
  reason: string;
}

interface Walker {
  nodes: number;
  controls: Map<string, ControlNode>;
  buttons: ButtonNode[];
  /** control id → the single Button allowed to reference it (contract §3.4). */
  referencedControls: Map<string, ButtonNode>;
  error: WalkError | null;
}

function createWalker(): Walker {
  return {
    nodes: 0,
    controls: new Map(),
    buttons: [],
    referencedControls: new Map(),
    error: null,
  };
}

function fail(walker: Walker, code: RichErrorCode, reason: string): null {
  if (!walker.error) walker.error = { code, reason };
  return null;
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function utf8Length(text: string): number {
  if (typeof TextEncoder !== "undefined") {
    return new TextEncoder().encode(text).length;
  }
  return text.split("").reduce((total, char) => {
    const code = char.codePointAt(0) ?? 0;
    return total + (code < 0x80 ? 1 : code < 0x800 ? 2 : 3);
  }, 0);
}

/** `YYYY-MM-DD` 且必须是真实存在的日历日期（含闰年）。 */
export function isValidRichDate(value: string): boolean {
  if (!RICH_DATE_PATTERN.test(value)) return false;
  const [year, month, day] = value.split("-").map(Number);
  const date = new Date(Date.UTC(year, month - 1, day));
  return (
    date.getUTCFullYear() === year &&
    date.getUTCMonth() === month - 1 &&
    date.getUTCDate() === day
  );
}

/**
 * 富内容 URL allowlist（contract §6.1 / schema URL policy）：与渲染守卫共用
 * mediaUtils.isAllowedRichUrl（仅 https、无 userinfo、非 IP、精确白名单或
 * 子域、仅默认 443 端口、≤2048 字符、无控制字符/空白）。
 */
export function isAllowedRichUrl(value: string): boolean {
  return isAllowedSharedRichUrl(value);
}

export function richErrorLabel(code: RichErrorCode): string {
  return RICH_ERROR_LABELS[code];
}

// ---------------------------------------------------------------------------
// Primitive field readers
// ---------------------------------------------------------------------------

function unknownProperty(
  walker: Walker,
  object: Record<string, unknown>,
  allowed: readonly string[],
  where: string,
): boolean {
  for (const key of Object.keys(object)) {
    if (!allowed.includes(key)) {
      fail(walker, "field_unknown", `${where} 存在未知字段 "${key}"`);
      return true;
    }
  }
  return false;
}

function checkText(
  walker: Walker,
  raw: unknown,
  max: number,
  where: string,
  required: boolean,
): string | null | undefined {
  if (raw === undefined) {
    if (required) return fail(walker, "field_required", `${where} 为必填项`);
    return undefined;
  }
  if (typeof raw !== "string") {
    return fail(walker, "field_invalid", `${where} 必须是字符串`);
  }
  const value = raw.trim();
  if (!value) {
    // 与后端 rich_output.py 的 _require_text 镜像：字段存在但为空 → field_invalid。
    return fail(walker, "field_invalid", `${where} 不能为空`);
  }
  if (RICH_CONTROL_CHARS.test(value)) {
    return fail(walker, "field_invalid", `${where} 不得包含控制字符`);
  }
  // 与后端 _reject_unsafe_text 镜像：协议文本禁止 HTML 标签，即使 React
  // 会转义；否则前端会渲染后端已判定无效的块。
  if (RICH_HTML_TAG_PATTERN.test(value)) {
    return fail(walker, "field_invalid", `${where} 不得包含 HTML 标签`);
  }
  // Python len counts Unicode code points, including astral characters once.
  if (value.length > max && Array.from(value).length > max) {
    // 与后端镜像：文本长度超限属于 field_invalid（limit_exceeded 专用于节点/条目数量）。
    return fail(walker, "field_invalid", `${where} 超过 ${max} 字符上限`);
  }
  return value;
}

function takeText(
  walker: Walker,
  object: Record<string, unknown>,
  key: string,
  max: number,
  where: string,
  required = false,
): string | undefined | null {
  return checkText(walker, object[key], max, `${where}.${key}`, required);
}

/** Table cells mirror backend `_require_cell`: trimmed empty cells are allowed. */
function checkCell(walker: Walker, raw: unknown, where: string): string | null {
  if (typeof raw !== "string") {
    return fail(walker, "field_invalid", `${where} 必须是字符串`);
  }
  const value = raw.trim();
  if (RICH_CONTROL_CHARS.test(value) || RICH_HTML_TAG_PATTERN.test(value)) {
    return fail(walker, "field_invalid", `${where} 不得包含控制字符或 HTML 标签`);
  }
  if (Array.from(value).length > RICH_FIELD_LIMITS.tableCell) {
    return fail(walker, "field_invalid", `${where} 超过 ${RICH_FIELD_LIMITS.tableCell} 字符上限`);
  }
  return value;
}

function takeId(
  walker: Walker,
  raw: unknown,
  where: string,
  required: boolean,
): string | null | undefined {
  if (raw === undefined) {
    if (required) return fail(walker, "field_required", `${where} 为必填项`);
    return undefined;
  }
  if (typeof raw !== "string" || !RICH_ID_PATTERN.test(raw)) {
    return fail(walker, "field_invalid", `${where} 必须匹配 ID_PATTERN`);
  }
  return raw;
}

function takeOptionValue(
  walker: Walker,
  raw: unknown,
  where: string,
  required: boolean,
): string | null | undefined {
  if (raw === undefined) {
    if (required) return fail(walker, "field_required", `${where} 为必填项`);
    return undefined;
  }
  if (typeof raw !== "string" || !RICH_OPTION_VALUE_PATTERN.test(raw)) {
    return fail(walker, "field_invalid", `${where} 必须是字母或数字开头的可见标识`);
  }
  return raw;
}

function takeNodeId(
  walker: Walker,
  object: Record<string, unknown>,
  where: string,
): string | undefined | null {
  return takeId(walker, object.id, `${where}.id`, false);
}

function takeEnum<T extends string | number>(
  walker: Walker,
  raw: unknown,
  values: readonly T[],
  where: string,
  required: boolean,
): T | null | undefined {
  if (raw === undefined) {
    if (required) return fail(walker, "field_required", `${where} 为必填项`);
    return undefined;
  }
  if (!values.includes(raw as T)) {
    return fail(walker, "field_invalid", `${where} 的取值不在允许枚举内`);
  }
  return raw as T;
}

function takeNumber(
  walker: Walker,
  raw: unknown,
  where: string,
  options: { required: boolean; min?: number; max?: number; integer?: boolean },
): number | null | undefined {
  if (raw === undefined) {
    if (options.required) return fail(walker, "field_required", `${where} 为必填项`);
    return undefined;
  }
  if (typeof raw !== "number" || !Number.isFinite(raw)) {
    return fail(walker, "field_invalid", `${where} 必须是数字`);
  }
  if (options.integer && !Number.isInteger(raw)) {
    return fail(walker, "field_invalid", `${where} 必须是整数`);
  }
  if (options.min !== undefined && raw < options.min) {
    return fail(walker, "field_invalid", `${where} 小于 ${options.min}`);
  }
  if (options.max !== undefined && raw > options.max) {
    return fail(walker, "field_invalid", `${where} 大于 ${options.max}`);
  }
  return raw;
}

function takeBoolean(
  walker: Walker,
  raw: unknown,
  where: string,
  required: boolean,
): boolean | null | undefined {
  if (raw === undefined) {
    if (required) return fail(walker, "field_required", `${where} 为必填项`);
    return undefined;
  }
  if (typeof raw !== "boolean") {
    return fail(walker, "field_invalid", `${where} 必须是布尔值`);
  }
  return raw;
}

function takeUrl(
  walker: Walker,
  raw: unknown,
  where: string,
  required: boolean,
): string | null | undefined {
  if (raw === undefined) {
    if (required) return fail(walker, "field_required", `${where} 为必填项`);
    return undefined;
  }
  if (typeof raw !== "string" || !isAllowedRichUrl(raw)) {
    return fail(walker, "url_blocked", `${where} 不是允许的 https 地址`);
  }
  return raw.trim();
}

function takeArray(
  walker: Walker,
  raw: unknown,
  where: string,
  options: { required: boolean; min: number; max: number },
): unknown[] | null | undefined {
  if (raw === undefined) {
    if (options.required) return fail(walker, "field_required", `${where} 为必填项`);
    return undefined;
  }
  if (!Array.isArray(raw)) {
    return fail(walker, "field_invalid", `${where} 必须是数组`);
  }
  if (raw.length < options.min) {
    return fail(walker, "field_invalid", `${where} 元素过少`);
  }
  if (raw.length > options.max) {
    return fail(walker, "limit_exceeded", `${where} 元素超过 ${options.max} 个`);
  }
  return raw;
}

function takeStringArray(
  walker: Walker,
  raw: unknown,
  where: string,
  options: { required: boolean; min: number; max: number; itemMax: number },
): string[] | null | undefined {
  const array = takeArray(walker, raw, where, options);
  if (!array) return array as null | undefined;
  const values: string[] = [];
  for (const item of array) {
    const value = checkText(walker, item, options.itemMax, `${where}[]`, true);
    if (value == null) return null;
    values.push(value);
  }
  return values;
}

// ---------------------------------------------------------------------------
// Media item (contract §3.3)
// ---------------------------------------------------------------------------

function walkMediaRating(walker: Walker, raw: unknown, where: string): MediaRating | null {
  if (!isPlainObject(raw)) return fail(walker, "field_invalid", `${where} 必须是对象`);
  if (unknownProperty(walker, raw, ["value", "scale", "source"], where)) return null;
  const value = takeNumber(walker, raw.value, `${where}.value`, {
    required: true,
    min: 0,
    max: 10,
  });
  if (value === null) return null;
  const scale = takeEnum(walker, raw.scale, [10] as const, `${where}.scale`, true);
  if (scale === null) return null;
  const source = takeText(
    walker,
    raw,
    "source",
    RICH_FIELD_LIMITS.mediaSourceName,
    where,
    true,
  );
  if (source == null) return null;
  return { value: value as number, scale: 10, source };
}

function walkMediaItem(walker: Walker, raw: unknown, where: string): MediaItem | null {
  if (!isPlainObject(raw)) return fail(walker, "field_invalid", `${where} 必须是对象`);
  if (unknownProperty(walker, raw, RICH_MEDIA_ITEM_PROPS, where)) return null;

  const provider = takeEnum(
    walker,
    raw.provider,
    RICH_MEDIA_PROVIDERS,
    `${where}.provider`,
    true,
  );
  if (provider === null) return null;
  const providerId = (() => {
    const value = raw.provider_id;
    if (value === undefined) {
      return fail(walker, "field_required", `${where}.provider_id 为必填项`);
    }
    if (typeof value !== "string" || !RICH_PROVIDER_ID_PATTERN.test(value.trim())) {
      return fail(walker, "field_invalid", `${where}.provider_id 必须是可见 ASCII 标识`);
    }
    return value.trim();
  })();
  if (providerId === null) return null;
  const mediaType = takeEnum(
    walker,
    raw.media_type,
    RICH_MEDIA_TYPES,
    `${where}.media_type`,
    true,
  );
  if (mediaType === null) return null;
  const title = takeText(
    walker,
    raw,
    "title",
    RICH_FIELD_LIMITS.mediaTitle,
    where,
    true,
  );
  if (title == null) return null;
  const sourceName =
    raw.source_name === undefined
      ? RICH_MEDIA_SOURCE_NAMES[provider as MediaItem["provider"]]
      : takeText(
          walker,
          raw,
          "source_name",
          RICH_FIELD_LIMITS.mediaSourceName,
          where,
          true,
        );
  if (sourceName == null) return null;

  const originalTitle = takeText(
    walker,
    raw,
    "original_title",
    RICH_FIELD_LIMITS.mediaOriginalTitle,
    where,
  );
  if (originalTitle === null) return null;
  const posterUrl = takeUrl(walker, raw.poster_url, `${where}.poster_url`, false);
  if (posterUrl === null) return null;
  const backdropUrl = takeUrl(walker, raw.backdrop_url, `${where}.backdrop_url`, false);
  if (backdropUrl === null) return null;
  const year = takeNumber(walker, raw.year, `${where}.year`, {
    required: false,
    integer: true,
    min: 1870,
    max: 2100,
  });
  if (year === null) return null;
  const genres = takeStringArray(walker, raw.genres, `${where}.genres`, {
    required: false,
    min: 0,
    max: RICH_FIELD_LIMITS.mediaGenres,
    itemMax: RICH_FIELD_LIMITS.mediaGenre,
  });
  if (genres === null) return null;
  const rating =
    raw.rating === undefined ? undefined : walkMediaRating(walker, raw.rating, `${where}.rating`);
  if (rating === null) return null;
  const overview = takeText(
    walker,
    raw,
    "overview",
    RICH_FIELD_LIMITS.mediaOverview,
    where,
  );
  if (overview === null) return null;
  const directors = takeStringArray(walker, raw.directors, `${where}.directors`, {
    required: false,
    min: 0,
    max: RICH_COUNTS.maxDirectors,
    itemMax: RICH_FIELD_LIMITS.mediaTitle,
  });
  if (directors === null) return null;
  const cast = takeStringArray(walker, raw.cast, `${where}.cast`, {
    required: false,
    min: 0,
    max: RICH_COUNTS.maxCast,
    itemMax: RICH_FIELD_LIMITS.mediaTitle,
  });
  if (cast === null) return null;
  const episodes = takeNumber(walker, raw.episodes, `${where}.episodes`, {
    required: false,
    integer: true,
    min: 1,
    max: 5000,
  });
  if (episodes === null) return null;
  // Provider listings often expose eps=1 for films. Keep validating the value
  // shape, then omit the inapplicable optional field for movie cards.
  const status = takeText(
    walker,
    raw,
    "status",
    RICH_FIELD_LIMITS.mediaStatus,
    where,
  );
  if (status === null) return null;
  const recommendation = takeText(
    walker,
    raw,
    "recommendation",
    RICH_FIELD_LIMITS.mediaRecommendation,
    where,
  );
  if (recommendation === null) return null;
  const sourceUrl = takeUrl(walker, raw.source_url, `${where}.source_url`, false);
  if (sourceUrl === null) return null;

  return {
    provider: provider as MediaItem["provider"],
    provider_id: providerId,
    media_type: mediaType as MediaItem["media_type"],
    title: title as string,
    source_name: sourceName as string,
    ...(originalTitle === undefined ? {} : { original_title: originalTitle }),
    ...(posterUrl === undefined ? {} : { poster_url: posterUrl }),
    ...(backdropUrl === undefined ? {} : { backdrop_url: backdropUrl }),
    ...(year === undefined ? {} : { year }),
    ...(genres === undefined ? {} : { genres }),
    ...(rating === undefined ? {} : { rating }),
    ...(overview === undefined ? {} : { overview }),
    ...(directors === undefined ? {} : { directors }),
    ...(cast === undefined ? {} : { cast }),
    ...(episodes === undefined || (mediaType !== "tv" && mediaType !== "anime")
      ? {}
      : { episodes }),
    ...(status === undefined ? {} : { status }),
    ...(recommendation === undefined ? {} : { recommendation }),
    ...(sourceUrl === undefined ? {} : { source_url: sourceUrl }),
  };
}

// ---------------------------------------------------------------------------
// Leaf builders (contract §3.2)
// ---------------------------------------------------------------------------

function walkLeaf(
  walker: Walker,
  type: string,
  raw: Record<string, unknown>,
): RichLeafNode | null {
  const id = takeNodeId(walker, raw, type);
  if (id === null) return null;
  const base = id === undefined ? {} : { id };

  switch (type) {
    case "Divider":
      return { type: "Divider", ...base } as DividerNode;

    case "Heading": {
      const text = takeText(
        walker,
        raw,
        "text",
        RICH_FIELD_LIMITS.headingText,
        type,
        true,
      );
      if (text == null) return null;
      const level = takeEnum(
        walker,
        raw.level,
        RICH_HEADING_LEVELS,
        `${type}.level`,
        false,
      );
      if (level === null) return null;
      return {
        type: "Heading",
        text: text as string,
        ...(level === undefined ? {} : { level }),
        ...base,
      } as HeadingNode;
    }

    case "Text": {
      const text = takeText(walker, raw, "text", RICH_FIELD_LIMITS.text, type, true);
      if (text == null) return null;
      const tone = takeEnum(walker, raw.tone, RICH_TEXT_TONES, `${type}.tone`, false);
      if (tone === null) return null;
      return {
        type: "Text",
        text: text as string,
        ...(tone === undefined ? {} : { tone }),
        ...base,
      } as TextNode;
    }

    case "Image": {
      const url = takeUrl(walker, raw.url, `${type}.url`, true);
      if (url == null) return null;
      const alt = takeText(walker, raw, "alt", RICH_FIELD_LIMITS.imageAlt, type, true);
      if (alt == null) return null;
      const caption = takeText(
        walker,
        raw,
        "caption",
        RICH_FIELD_LIMITS.imageCaption,
        type,
      );
      if (caption === null) return null;
      const aspect = takeEnum(
        walker,
        raw.aspect,
        RICH_IMAGE_ASPECTS,
        `${type}.aspect`,
        false,
      );
      if (aspect === null) return null;
      return {
        type: "Image",
        url: url as string,
        alt: alt as string,
        ...(caption === undefined ? {} : { caption }),
        ...(aspect === undefined ? {} : { aspect }),
        ...base,
      } as ImageNode;
    }

    case "MediaCollection": {
      const itemsRaw = takeArray(walker, raw.items, `${type}.items`, {
        required: true,
        min: 1,
        max: RICH_LIMITS.maxMediaItems,
      });
      if (!itemsRaw) return null;
      const items: MediaItem[] = [];
      for (let index = 0; index < itemsRaw.length; index += 1) {
        const item = walkMediaItem(walker, itemsRaw[index], `${type}.items[${index}]`);
        if (!item) return null;
        items.push(item);
      }
      const title = takeText(
        walker,
        raw,
        "title",
        RICH_FIELD_LIMITS.collectionTitle,
        type,
      );
      if (title === null) return null;
      const layout = takeEnum(
        walker,
        raw.layout,
        RICH_LAYOUTS,
        `${type}.layout`,
        false,
      );
      if (layout === null) return null;
      return {
        type: "MediaCollection",
        items,
        ...(title === undefined ? {} : { title }),
        ...(layout === undefined ? {} : { layout }),
        ...base,
      } as MediaCollectionNode;
    }

    case "MediaDetail": {
      if (raw.item === undefined) {
        return fail(walker, "field_required", `${type}.item 为必填项`);
      }
      const item = walkMediaItem(walker, raw.item, `${type}.item`);
      if (!item) return null;
      const sectionsRaw = takeArray(walker, raw.sections, `${type}.sections`, {
        required: false,
        min: 0,
        max: RICH_COUNTS.maxSections,
      });
      if (sectionsRaw === null) return null;
      let sections: MediaDetailSection[] | undefined;
      if (sectionsRaw !== undefined) {
        sections = [];
        for (let index = 0; index < sectionsRaw.length; index += 1) {
          const sectionWhere = `${type}.sections[${index}]`;
          if (!isPlainObject(sectionsRaw[index])) {
            return fail(walker, "field_invalid", `${sectionWhere} 必须是对象`);
          }
          const section = sectionsRaw[index] as Record<string, unknown>;
          if (unknownProperty(walker, section, ["title", "text"], sectionWhere)) {
            return null;
          }
          const sectionTitle = takeText(
            walker,
            section,
            "title",
            RICH_FIELD_LIMITS.detailSectionTitle,
            sectionWhere,
            true,
          );
          if (sectionTitle == null) return null;
          const sectionText = takeText(
            walker,
            section,
            "text",
            RICH_FIELD_LIMITS.detailSectionText,
            sectionWhere,
            true,
          );
          if (sectionText == null) return null;
          sections.push({ title: sectionTitle as string, text: sectionText as string });
        }
      }
      return {
        type: "MediaDetail",
        item,
        ...(sections === undefined ? {} : { sections }),
        ...base,
      } as MediaDetailNode;
    }

    case "ComparisonTable": {
      const title = takeText(
        walker,
        raw,
        "title",
        RICH_FIELD_LIMITS.tableTitle,
        type,
      );
      if (title === null) return null;
      const columnsRaw = takeArray(walker, raw.columns, `${type}.columns`, {
        required: true,
        min: RICH_COUNTS.minComparisonColumns,
        max: RICH_COUNTS.maxComparisonColumns,
      });
      if (!columnsRaw) return null;
      const columns: ComparisonColumn[] = [];
      const usedColumnKeys = new Set<string>();
      for (let index = 0; index < columnsRaw.length; index += 1) {
        const column = walkTableColumn(
          walker,
          columnsRaw[index],
          `${type}.columns[${index}]`,
          index,
          usedColumnKeys,
        );
        if (!column) return null;
        columns.push(column);
      }
      const rowsRaw = takeArray(walker, raw.rows, `${type}.rows`, {
        required: true,
        min: 1,
        max: RICH_COUNTS.maxComparisonRows,
      });
      if (!rowsRaw) return null;
      const rows: ComparisonRow[] = [];
      for (let index = 0; index < rowsRaw.length; index += 1) {
        const row = walkComparisonRow(
          walker,
          rowsRaw[index],
          columns.length,
          `${type}.rows[${index}]`,
        );
        if (!row) return null;
        rows.push(row);
      }
      return {
        type: "ComparisonTable",
        columns,
        rows,
        ...(title === undefined ? {} : { title }),
        ...base,
      } as ComparisonTableNode;
    }

    case "DataTable": {
      const title = takeText(
        walker,
        raw,
        "title",
        RICH_FIELD_LIMITS.tableTitle,
        type,
      );
      if (title === null) return null;
      const columnsRaw = takeArray(walker, raw.columns, `${type}.columns`, {
        required: true,
        min: 1,
        max: RICH_COUNTS.maxDataColumns,
      });
      if (!columnsRaw) return null;
      const columns: DataTableColumn[] = [];
      const usedColumnKeys = new Set<string>();
      for (let index = 0; index < columnsRaw.length; index += 1) {
        const column = walkTableColumn(
          walker,
          columnsRaw[index],
          `${type}.columns[${index}]`,
          index,
          usedColumnKeys,
        );
        if (!column) return null;
        columns.push(column);
      }
      const rowsRaw = takeArray(walker, raw.rows, `${type}.rows`, {
        required: true,
        min: 1,
        max: RICH_COUNTS.maxDataRows,
      });
      if (!rowsRaw) return null;
      const rows: DataTableRow[] = [];
      for (let index = 0; index < rowsRaw.length; index += 1) {
        const row = walkDataRow(walker, rowsRaw[index], columns.length, `${type}.rows[${index}]`);
        if (!row) return null;
        rows.push(row);
      }
      return {
        type: "DataTable",
        columns,
        rows,
        ...(title === undefined ? {} : { title }),
        ...base,
      } as DataTableNode;
    }

    case "Chart": {
      const kind = takeEnum(walker, raw.kind, RICH_CHART_KINDS, `${type}.kind`, true);
      if (kind === null) return null;
      const seriesRaw = takeArray(walker, raw.series, `${type}.series`, {
        required: true,
        min: 1,
        max: RICH_COUNTS.maxChartPoints,
      });
      if (!seriesRaw) return null;
      const series: ChartPoint[] = [];
      for (let index = 0; index < seriesRaw.length; index += 1) {
        const pointWhere = `${type}.series[${index}]`;
        if (!isPlainObject(seriesRaw[index])) {
          return fail(walker, "field_invalid", `${pointWhere} 必须是对象`);
        }
        const point = seriesRaw[index] as Record<string, unknown>;
        if (unknownProperty(walker, point, ["label", "value"], pointWhere)) return null;
        const label = takeText(
          walker,
          point,
          "label",
          RICH_FIELD_LIMITS.chartLabel,
          pointWhere,
          true,
        );
        if (label == null) return null;
        const value = takeNumber(walker, point.value, `${pointWhere}.value`, {
          required: true,
        });
        if (value == null) return null;
        series.push({ label, value });
      }
      const title = takeText(walker, raw, "title", RICH_FIELD_LIMITS.chartTitle, type);
      if (title === null) return null;
      const unit = takeText(walker, raw, "unit", RICH_FIELD_LIMITS.chartUnit, type);
      if (unit === null) return null;
      const source = takeText(walker, raw, "source", RICH_FIELD_LIMITS.chartSource, type);
      if (source === null) return null;
      return {
        type: "Chart",
        kind,
        series,
        ...(title === undefined ? {} : { title }),
        ...(unit === undefined ? {} : { unit }),
        ...(source === undefined ? {} : { source }),
        ...base,
      } as ChartNode;
    }

    case "Timeline": {
      const title = takeText(walker, raw, "title", RICH_FIELD_LIMITS.timelineTitle, type);
      if (title === null) return null;
      const itemsRaw = takeArray(walker, raw.items, `${type}.items`, {
        required: true,
        min: 1,
        max: RICH_COUNTS.maxTimelineItems,
      });
      if (!itemsRaw) return null;
      const items: TimelineItem[] = [];
      for (let index = 0; index < itemsRaw.length; index += 1) {
        const itemWhere = `${type}.items[${index}]`;
        if (typeof itemsRaw[index] === "string") {
          const itemTitle = checkText(
            walker,
            itemsRaw[index],
            RICH_FIELD_LIMITS.timelineTitle,
            itemWhere,
            true,
          );
          if (itemTitle == null) return null;
          items.push({ title: itemTitle as string });
          continue;
        }
        if (!isPlainObject(itemsRaw[index])) {
          return fail(walker, "field_invalid", `${itemWhere} 必须是字符串或对象`);
        }
        const item = itemsRaw[index] as Record<string, unknown>;
        if (unknownProperty(walker, item, ["date", "title", "description"], itemWhere)) {
          return null;
        }
        const itemTitle = takeText(
          walker,
          item,
          "title",
          RICH_FIELD_LIMITS.timelineTitle,
          itemWhere,
          true,
        );
        if (itemTitle == null) return null;
        const date = takeText(
          walker,
          item,
          "date",
          RICH_FIELD_LIMITS.timelineDate,
          itemWhere,
        );
        if (date === null) return null;
        const description = takeText(
          walker,
          item,
          "description",
          RICH_FIELD_LIMITS.timelineDescription,
          itemWhere,
        );
        if (description === null) return null;
        items.push({
          title: itemTitle as string,
          ...(date === undefined ? {} : { date }),
          ...(description === undefined ? {} : { description }),
        });
      }
      return {
        type: "Timeline",
        items,
        ...(title === undefined ? {} : { title }),
        ...base,
      } as TimelineNode;
    }

    case "ProcessSteps": {
      const title = takeText(walker, raw, "title", RICH_FIELD_LIMITS.stepTitle, type);
      if (title === null) return null;
      const stepsRaw = takeArray(walker, raw.steps, `${type}.steps`, {
        required: true,
        min: 1,
        max: RICH_COUNTS.maxSteps,
      });
      if (!stepsRaw) return null;
      const steps: ProcessStep[] = [];
      for (let index = 0; index < stepsRaw.length; index += 1) {
        const stepWhere = `${type}.steps[${index}]`;
        if (typeof stepsRaw[index] === "string") {
          const stepTitle = checkText(
            walker,
            stepsRaw[index],
            RICH_FIELD_LIMITS.stepTitle,
            stepWhere,
            true,
          );
          if (stepTitle == null) return null;
          steps.push({ title: stepTitle as string });
          continue;
        }
        if (!isPlainObject(stepsRaw[index])) {
          return fail(walker, "field_invalid", `${stepWhere} 必须是字符串或对象`);
        }
        const step = stepsRaw[index] as Record<string, unknown>;
        if (unknownProperty(walker, step, ["title", "description"], stepWhere)) {
          return null;
        }
        const stepTitle = takeText(
          walker,
          step,
          "title",
          RICH_FIELD_LIMITS.stepTitle,
          stepWhere,
          true,
        );
        if (stepTitle == null) return null;
        const description = takeText(
          walker,
          step,
          "description",
          RICH_FIELD_LIMITS.stepDescription,
          stepWhere,
        );
        if (description === null) return null;
        steps.push({
          title: stepTitle as string,
          ...(description === undefined ? {} : { description }),
        });
      }
      return {
        type: "ProcessSteps",
        steps,
        ...(title === undefined ? {} : { title }),
        ...base,
      } as ProcessStepsNode;
    }

    case "PersonProfile": {
      const name = takeText(
        walker,
        raw,
        "name",
        RICH_FIELD_LIMITS.personName,
        type,
        true,
      );
      if (name == null) return null;
      const role = takeText(walker, raw, "role", RICH_FIELD_LIMITS.personRole, type);
      if (role === null) return null;
      const avatarUrl = takeUrl(walker, raw.avatar_url, `${type}.avatar_url`, false);
      if (avatarUrl === null) return null;
      const summary = takeText(
        walker,
        raw,
        "summary",
        RICH_FIELD_LIMITS.personSummary,
        type,
      );
      if (summary === null) return null;
      const factsRaw = takeArray(walker, raw.facts, `${type}.facts`, {
        required: false,
        min: 0,
        max: RICH_COUNTS.maxFacts,
      });
      if (factsRaw === null) return null;
      let facts: PersonFact[] | undefined;
      if (factsRaw !== undefined) {
        facts = [];
        for (let index = 0; index < factsRaw.length; index += 1) {
          const factWhere = `${type}.facts[${index}]`;
          if (!isPlainObject(factsRaw[index])) {
            if (typeof factsRaw[index] === "string") {
              const value = checkText(
                walker,
                factsRaw[index],
                RICH_FIELD_LIMITS.factValue,
                factWhere,
                true,
              );
              if (value == null) return null;
              facts.push({ value: value as string });
              continue;
            }
            return fail(walker, "field_invalid", `${factWhere} 必须是字符串或对象`);
          }
          const fact = factsRaw[index] as Record<string, unknown>;
          if (unknownProperty(walker, fact, ["label", "value"], factWhere)) return null;
          const label = takeText(
            walker,
            fact,
            "label",
            RICH_FIELD_LIMITS.factLabel,
            factWhere,
          );
          if (label === null) return null;
          const value = takeText(
            walker,
            fact,
            "value",
            RICH_FIELD_LIMITS.factValue,
            factWhere,
            true,
          );
          if (value == null) return null;
          facts.push({
            ...(label === undefined ? {} : { label }),
            value: value as string,
          });
        }
      }
      const worksRaw = takeArray(walker, raw.works, `${type}.works`, {
        required: false,
        min: 0,
        max: RICH_COUNTS.maxWorks,
      });
      if (worksRaw === null) return null;
      let works: PersonWork[] | undefined;
      if (worksRaw !== undefined) {
        works = [];
        for (let index = 0; index < worksRaw.length; index += 1) {
          const workWhere = `${type}.works[${index}]`;
          if (!isPlainObject(worksRaw[index])) {
            if (typeof worksRaw[index] === "string") {
              const workTitle = checkText(
                walker,
                worksRaw[index],
                RICH_FIELD_LIMITS.workTitle,
                workWhere,
                true,
              );
              if (workTitle == null) return null;
              works.push({ title: workTitle as string });
              continue;
            }
            return fail(walker, "field_invalid", `${workWhere} 必须是字符串或对象`);
          }
          const work = worksRaw[index] as Record<string, unknown>;
          if (unknownProperty(walker, work, ["title", "meta"], workWhere)) return null;
          const workTitle = takeText(
            walker,
            work,
            "title",
            RICH_FIELD_LIMITS.workTitle,
            workWhere,
            true,
          );
          if (workTitle == null) return null;
          const meta = takeText(walker, work, "meta", RICH_FIELD_LIMITS.workMeta, workWhere);
          if (meta === null) return null;
          works.push({
            title: workTitle as string,
            ...(meta === undefined ? {} : { meta }),
          });
        }
      }
      return {
        type: "PersonProfile",
        name: name as string,
        ...(role === undefined ? {} : { role }),
        ...(avatarUrl === undefined ? {} : { avatar_url: avatarUrl }),
        ...(summary === undefined ? {} : { summary }),
        ...(facts === undefined ? {} : { facts }),
        ...(works === undefined ? {} : { works }),
        ...base,
      } as PersonProfileNode;
    }

    case "KnowledgeCard": {
      const title = takeText(
        walker,
        raw,
        "title",
        RICH_FIELD_LIMITS.knowledgeTitle,
        type,
        true,
      );
      if (title == null) return null;
      const summary = takeText(
        walker,
        raw,
        "summary",
        RICH_FIELD_LIMITS.knowledgeSummary,
        type,
      );
      if (summary === null) return null;
      const points = takeStringArray(walker, raw.points, `${type}.points`, {
        required: false,
        min: 0,
        max: RICH_COUNTS.maxKnowledgePoints,
        itemMax: RICH_FIELD_LIMITS.knowledgePoint,
      });
      if (points === null) return null;
      const source = takeText(
        walker,
        raw,
        "source",
        RICH_FIELD_LIMITS.knowledgeSource,
        type,
      );
      if (source === null) return null;
      return {
        type: "KnowledgeCard",
        title: title as string,
        ...(summary === undefined ? {} : { summary }),
        ...(points === undefined ? {} : { points }),
        ...(source === undefined ? {} : { source }),
        ...base,
      } as KnowledgeCardNode;
    }

    case "Stats": {
      const itemsRaw = takeArray(walker, raw.items, `${type}.items`, {
        required: true,
        min: 1,
        max: RICH_COUNTS.maxStats,
      });
      if (!itemsRaw) return null;
      const items: StatItem[] = [];
      for (let index = 0; index < itemsRaw.length; index += 1) {
        const itemWhere = `${type}.items[${index}]`;
        if (!isPlainObject(itemsRaw[index])) {
          return fail(walker, "field_invalid", `${itemWhere} 必须是对象`);
        }
        const item = itemsRaw[index] as Record<string, unknown>;
        if (unknownProperty(walker, item, ["label", "value", "unit"], itemWhere)) {
          return null;
        }
        const label = takeText(
          walker,
          item,
          "label",
          RICH_FIELD_LIMITS.statLabel,
          itemWhere,
          true,
        );
        if (label == null) return null;
        const value = takeText(
          walker,
          item,
          "value",
          RICH_FIELD_LIMITS.statValue,
          itemWhere,
          true,
        );
        if (value == null) return null;
        const unit = takeText(walker, item, "unit", RICH_FIELD_LIMITS.statUnit, itemWhere);
        if (unit === null) return null;
        items.push({
          label: label as string,
          value: value as string,
          ...(unit === undefined ? {} : { unit }),
        });
      }
      return { type: "Stats", items, ...base } as StatsNode;
    }

    default:
      return fail(walker, "unknown_type", `未知节点类型 "${type}"`);
  }
}

function walkTableColumn(
  walker: Walker,
  raw: unknown,
  where: string,
  index: number,
  usedKeys: Set<string>,
): ComparisonColumn | null {
  if (typeof raw === "string") {
    let key = `col${index + 1}`;
    let suffix = 2;
    while (usedKeys.has(key)) {
      key = `col${index + 1}_${suffix}`;
      suffix += 1;
    }
    const label = checkText(
      walker,
      raw,
      RICH_FIELD_LIMITS.comparisonColumnLabel,
      where,
      true,
    );
    if (label == null) return null;
    usedKeys.add(key);
    return { key, label: label as string };
  }
  if (!isPlainObject(raw)) return fail(walker, "field_invalid", `${where} 必须是字符串或对象`);
  if (unknownProperty(walker, raw, ["key", "label"], where)) return null;
  const key = takeId(walker, raw.key, `${where}.key`, true);
  if (!key) return null;
  if (usedKeys.has(key)) return fail(walker, "field_invalid", `${where}.key 重复`);
  const label = takeText(
    walker,
    raw,
    "label",
    RICH_FIELD_LIMITS.comparisonColumnLabel,
    where,
    true,
  );
  if (label == null) return null;
  usedKeys.add(key);
  return { key, label: label as string };
}

function walkRowCells(
  walker: Walker,
  raw: unknown,
  columnCount: number,
  where: string,
): string[] | null {
  const cells = takeArray(walker, raw, where, {
    required: true,
    min: columnCount,
    max: columnCount,
  });
  if (!cells) return null;
  const values: string[] = [];
  for (const cell of cells) {
    const value = checkCell(walker, cell, `${where}[]`);
    if (value == null) return null;
    values.push(value);
  }
  return values;
}

function walkComparisonRow(
  walker: Walker,
  raw: unknown,
  columnCount: number,
  where: string,
): ComparisonRow | null {
  if (Array.isArray(raw)) {
    const cells = walkRowCells(walker, raw, columnCount, where);
    if (!cells) return null;
    return { cells };
  }
  if (!isPlainObject(raw)) return fail(walker, "field_invalid", `${where} 必须是对象或数组`);
  if (unknownProperty(walker, raw, ["cells", "highlight"], where)) return null;
  const cells = walkRowCells(walker, raw.cells, columnCount, `${where}.cells`);
  if (!cells) return null;
  const highlight = takeBoolean(walker, raw.highlight, `${where}.highlight`, false);
  if (highlight === null) return null;
  return {
    cells,
    ...(highlight === undefined ? {} : { highlight }),
  };
}

function walkDataRow(
  walker: Walker,
  raw: unknown,
  columnCount: number,
  where: string,
): DataTableRow | null {
  if (Array.isArray(raw)) {
    const cells = walkRowCells(walker, raw, columnCount, where);
    if (!cells) return null;
    return { cells };
  }
  if (!isPlainObject(raw)) return fail(walker, "field_invalid", `${where} 必须是对象或数组`);
  if (unknownProperty(walker, raw, ["cells"], where)) return null;
  const cells = walkRowCells(walker, raw.cells, columnCount, `${where}.cells`);
  if (!cells) return null;
  return { cells };
}

// ---------------------------------------------------------------------------
// Interactive nodes (contract §3.4)
// ---------------------------------------------------------------------------

function walkChoiceGroup(
  walker: Walker,
  raw: Record<string, unknown>,
): ChoiceGroupNode | null {
  const where = "ChoiceGroup";
  const id = takeId(walker, raw.id, `${where}.id`, true);
  if (!id) return null;
  if (walker.controls.has(id as string)) {
    return fail(walker, "field_invalid", `${where}.id 在块内重复`);
  }
  const label = takeText(walker, raw, "label", RICH_FIELD_LIMITS.controlLabel, where);
  if (label === null) return null;
  const multiple = takeBoolean(walker, raw.multiple, `${where}.multiple`, true);
  if (multiple === null) return null;
  const optionsRaw = takeArray(walker, raw.options, `${where}.options`, {
    required: true,
    min: 1,
    max: RICH_LIMITS.maxOptions,
  });
  if (!optionsRaw) return null;
  const options: ChoiceOption[] = [];
  const optionValues = new Set<string>();
  for (let index = 0; index < optionsRaw.length; index += 1) {
    const optionWhere = `${where}.options[${index}]`;
    if (!isPlainObject(optionsRaw[index])) {
      return fail(walker, "field_invalid", `${optionWhere} 必须是对象`);
    }
    const option = optionsRaw[index] as Record<string, unknown>;
    if (unknownProperty(walker, option, ["value", "label", "description"], optionWhere)) {
      return null;
    }
    const value = takeOptionValue(walker, option.value, `${optionWhere}.value`, true);
    if (!value) return null;
    if (optionValues.has(value as string)) {
      return fail(walker, "field_invalid", `${optionWhere}.value 重复`);
    }
    optionValues.add(value as string);
    const optionLabel = takeText(
      walker,
      option,
      "label",
      RICH_FIELD_LIMITS.optionLabel,
      optionWhere,
      true,
    );
    if (optionLabel == null) return null;
    const description = takeText(
      walker,
      option,
      "description",
      RICH_FIELD_LIMITS.optionDescription,
      optionWhere,
    );
    if (description === null) return null;
    options.push({
      value: value as string,
      label: optionLabel as string,
      ...(description === undefined ? {} : { description }),
    });
  }

  let defaultValue: string | string[] | undefined;
  if (raw.defaultValue !== undefined) {
    const rawDefault = raw.defaultValue;
    const defaults: string[] = [];
    if (typeof rawDefault === "string") {
      if (!optionValues.has(rawDefault)) {
        return fail(walker, "field_invalid", `${where}.defaultValue 不在 options 中`);
      }
      defaults.push(rawDefault);
    } else if (Array.isArray(rawDefault)) {
      if (rawDefault.length > RICH_COUNTS.maxDefaults) {
        return fail(walker, "field_invalid", `${where}.defaultValue 数量非法`);
      }
      for (const item of rawDefault) {
        const value = takeOptionValue(walker, item, `${where}.defaultValue[]`, true);
        if (!value) return null;
        if (!optionValues.has(value as string) || defaults.includes(value as string)) {
          return fail(walker, "field_invalid", `${where}.defaultValue 不在 options 中或重复`);
        }
        defaults.push(value as string);
      }
    } else {
      return fail(walker, "field_invalid", `${where}.defaultValue 必须是字符串或数组`);
    }
    if (!multiple && defaults.length > 1) {
      return fail(walker, "field_invalid", `${where}.defaultValue 单选不得多于 1 项`);
    }
    if (defaults.length > 0) {
      defaultValue = Array.isArray(rawDefault) ? defaults : (defaults[0] as string);
    }
  }

  const node: ChoiceGroupNode = {
    type: "ChoiceGroup",
    id: id as string,
    multiple: multiple as boolean,
    options,
    ...(label === undefined ? {} : { label }),
    ...(defaultValue === undefined ? {} : { defaultValue }),
  };
  walker.controls.set(node.id, node);
  return node;
}

function walkDatePicker(
  walker: Walker,
  raw: Record<string, unknown>,
): DatePickerNode | null {
  const where = "DatePicker";
  const id = takeId(walker, raw.id, `${where}.id`, true);
  if (!id) return null;
  if (walker.controls.has(id as string)) {
    return fail(walker, "field_invalid", `${where}.id 在块内重复`);
  }
  const label = takeText(walker, raw, "label", RICH_FIELD_LIMITS.controlLabel, where);
  if (label === null) return null;
  let defaultValue: string | undefined;
  let min: string | undefined;
  let max: string | undefined;
  for (const key of ["defaultValue", "min", "max"] as const) {
    const value = raw[key];
    if (value === undefined) continue;
    if (typeof value !== "string" || !isValidRichDate(value)) {
      return fail(walker, "field_invalid", `${where}.${key} 不是真实日期`);
    }
    if (key === "defaultValue") defaultValue = value;
    else if (key === "min") min = value;
    else max = value;
  }
  if (min && max && min > max) {
    return fail(walker, "field_invalid", `${where}.min 晚于 max`);
  }
  if (defaultValue && ((min && defaultValue < min) || (max && defaultValue > max))) {
    return fail(walker, "field_invalid", `${where}.defaultValue 不在 min/max 内`);
  }
  const node: DatePickerNode = {
    type: "DatePicker",
    id: id as string,
    ...(label === undefined ? {} : { label }),
    ...(defaultValue === undefined ? {} : { defaultValue }),
    ...(min === undefined ? {} : { min }),
    ...(max === undefined ? {} : { max }),
  };
  walker.controls.set(node.id, node);
  return node;
}

function walkButton(walker: Walker, raw: Record<string, unknown>): ButtonNode | null {
  const where = "Button";
  const label = takeText(walker, raw, "label", RICH_FIELD_LIMITS.buttonLabel, where, true);
  if (label == null) return null;
  const action = takeEnum(
    walker,
    raw.action,
    RICH_BUTTON_ACTIONS,
    `${where}.action`,
    true,
  );
  if (action === null) return null;
  const sourcesRaw = takeArray(walker, raw.sources, `${where}.sources`, {
    required: true,
    min: 1,
    max: RICH_LIMITS.maxSources,
  });
  if (!sourcesRaw) return null;
  const sources: string[] = [];
  for (const item of sourcesRaw) {
    const id = takeOptionValue(walker, item, `${where}.sources[]`, true);
    if (!id) return null;
    if (sources.includes(id as string)) {
      return fail(walker, "field_invalid", `${where}.sources 存在重复 id`);
    }
    sources.push(id as string);
  }
  const variant = takeEnum(
    walker,
    raw.variant,
    RICH_BUTTON_VARIANTS,
    `${where}.variant`,
    false,
  );
  if (variant === null) return null;
  const node: ButtonNode = {
    type: "Button",
    label: label as string,
    action: action as ButtonNode["action"],
    sources,
    ...(variant === undefined ? {} : { variant }),
  };
  walker.buttons.push(node);
  return node;
}

// ---------------------------------------------------------------------------
// Node walker
// ---------------------------------------------------------------------------

function walkNode(walker: Walker, raw: unknown, depth: number): RichNode | null {
  if (!isPlainObject(raw)) return fail(walker, "field_invalid", "节点必须是对象");
  const type = raw.type;
  if (typeof type !== "string" || !(RICH_NODE_TYPES as readonly string[]).includes(type)) {
    return fail(walker, "unknown_type", `未知节点类型 "${String(type)}"`);
  }
  const allowed = RICH_ALLOWED_PROPS[type] ?? ["type"];
  if (unknownProperty(walker, raw, allowed, type)) return null;
  if (depth > RICH_LIMITS.maxDepth) {
    return fail(walker, "depth_exceeded", `嵌套超过 ${RICH_LIMITS.maxDepth} 层`);
  }
  walker.nodes += 1;
  if (walker.nodes > RICH_LIMITS.maxNodes) {
    return fail(walker, "limit_exceeded", `单块节点数超过 ${RICH_LIMITS.maxNodes}`);
  }

  if ((RICH_CONTAINER_TYPES as readonly string[]).includes(type)) {
    return walkContainer(walker, type, raw, depth);
  }
  if ((RICH_CONTROL_TYPES_LOCAL as readonly string[]).includes(type)) {
    return type === "ChoiceGroup"
      ? walkChoiceGroup(walker, raw)
      : walkDatePicker(walker, raw);
  }
  if (type === "Button") return walkButton(walker, raw);
  return walkLeaf(walker, type, raw);
}

/** Local copy to keep the switch narrow without importing the union again. */
const RICH_CONTROL_TYPES_LOCAL = ["ChoiceGroup", "DatePicker"] as const;

function walkContainer(
  walker: Walker,
  type: string,
  raw: Record<string, unknown>,
  depth: number,
): RichNode | null {
  const id = takeNodeId(walker, raw, type);
  if (id === null) return null;
  const gap = takeEnum(walker, raw.gap, RICH_GAPS, `${type}.gap`, false);
  if (gap === null) return null;

  const childrenRaw = raw.children;
  if (childrenRaw === undefined) {
    return fail(walker, "field_required", `${type}.children 为必填项`);
  }
  if (!Array.isArray(childrenRaw)) {
    return fail(walker, "field_invalid", `${type}.children 必须是数组`);
  }
  if (childrenRaw.length === 0) {
    return fail(walker, "field_invalid", `${type}.children 不能为空`);
  }
  if (type === "SplitView") {
    if (childrenRaw.length !== 2) {
      return fail(walker, "field_invalid", "SplitView.children 必须恰好 2 个");
    }
  } else if (childrenRaw.length > (RICH_CHILD_LIMITS[type] ?? RICH_LIMITS.maxChildren)) {
    return fail(
      walker,
      "limit_exceeded",
      `${type}.children 超过 ${RICH_CHILD_LIMITS[type] ?? RICH_LIMITS.maxChildren} 个上限`,
    );
  }

  const children: RichNode[] = [];
  for (const child of childrenRaw) {
    const parsed = walkNode(walker, child, depth + 1);
    if (!parsed) return null;
    children.push(parsed);
  }

  const base = {
    ...(id === undefined ? {} : { id }),
    ...(gap === undefined ? {} : { gap }),
  };
  switch (type) {
    case "Stack":
      return { type: "Stack", ...base, children } as StackNode;
    case "Row":
      return { type: "Row", ...base, children } as RowNode;
    case "Grid": {
      const columns = takeEnum(
        walker,
        raw.columns,
        RICH_GRID_COLUMNS,
        "Grid.columns",
        false,
      );
      if (columns === null) return null;
      return {
        type: "Grid",
        ...base,
        ...(columns === undefined ? {} : { columns }),
        children,
      } as GridNode;
    }
    case "Carousel": {
      const label = takeText(
        walker,
        raw,
        "label",
        RICH_FIELD_LIMITS.carouselLabel,
        "Carousel",
      );
      if (label === null) return null;
      return {
        type: "Carousel",
        ...base,
        ...(label === undefined ? {} : { label }),
        children,
      } as CarouselNode;
    }
    case "SplitView": {
      const ratio = takeEnum(
        walker,
        raw.ratio,
        RICH_SPLIT_RATIOS,
        "SplitView.ratio",
        false,
      );
      if (ratio === null) return null;
      return {
        type: "SplitView",
        ...base,
        ...(ratio === undefined ? {} : { ratio }),
        children: children as [RichNode, RichNode],
      } as SplitViewNode;
    }
    default:
      return fail(walker, "unknown_type", `未知容器类型 "${type}"`);
  }
}

// ---------------------------------------------------------------------------
// Public entry points
// ---------------------------------------------------------------------------

/** 校验去掉前缀后的 JSON 载荷。 */
export function validateRichPayload(payload: unknown): ValidationResult {
  if (!isPlainObject(payload)) {
    return { ok: false, error: "field_invalid", reason: "载荷必须是 JSON 对象" };
  }
  for (const key of Object.keys(payload)) {
    if (key !== "specVersion" && key !== "root") {
      return {
        ok: false,
        error: "field_unknown",
        reason: `顶部存在未知字段 "${key}"`,
      };
    }
  }
  if (payload.specVersion !== RICH_SPEC_VERSION) {
    return {
      ok: false,
      error: "version_invalid",
      reason: "specVersion 必须为 2",
    };
  }
  if (payload.root === undefined) {
    return { ok: false, error: "field_required", reason: "root 为必填项" };
  }

  const walker = createWalker();
  const root = walkNode(walker, payload.root, 1);
  if (walker.error || !root) {
    const error = walker.error ?? {
      code: "field_invalid" as RichErrorCode,
      reason: "节点校验失败",
    };
    return { ok: false, error: error.code, reason: error.reason };
  }

  // Button.sources 先按规范控件 id 解析；兼容模型常见的“写选项 value”简写：
  // 若某个 value 在本块唯一属于一个 ChoiceGroup，则归一化为该控件 id。
  // 同一控件最终只保留一次引用；未知或跨控件歧义的来源仍拒绝。
  const referenced = new Map<string, ButtonNode>();
  for (const button of walker.buttons) {
    const normalized: string[] = [];
    for (const rawSource of button.sources) {
      let source = rawSource;
      if (!walker.controls.has(source)) {
        const owners: string[] = [];
        for (const [controlId, control] of walker.controls) {
          if (
            control.type === "ChoiceGroup" &&
            control.options.some((option) => option.value === rawSource)
          ) {
            owners.push(controlId);
          }
        }
        if (owners.length === 0) {
          return {
            ok: false,
            error: "source_invalid",
            reason: `Button.sources 引用了不存在的控件 "${rawSource}"`,
          };
        }
        if (owners.length > 1) {
          return {
            ok: false,
            error: "source_invalid",
            reason: `Button.sources 的 "${rawSource}" 匹配多个控件，无法唯一归一化`,
          };
        }
        source = owners[0];
      }
      if (!normalized.includes(source)) normalized.push(source);
    }
    button.sources = normalized;
    for (const source of normalized) {
      if (referenced.has(source)) {
        return {
          ok: false,
          error: "source_invalid",
          reason: `控件 "${source}" 被多个 Button 引用`,
        };
      }
      referenced.set(source, button);
    }
  }

  return { ok: true, root: { specVersion: RICH_SPEC_VERSION, root } };
}

/** 返回从首个非空白字符开始的首个完整 JSON 对象的结束下标（不含尾部字符）。 */
function firstCompleteObjectEnd(text: string): number | null {
  let depth = 0;
  let inString = false;
  let escaped = false;
  for (let index = 0; index < text.length; index += 1) {
    const char = text[index];
    if (inString) {
      if (escaped) {
        escaped = false;
      } else if (char === "\\") {
        escaped = true;
      } else if (char === '"') {
        inString = false;
      }
      continue;
    }
    if (char === '"') {
      inString = true;
    } else if (char === "{") {
      depth += 1;
    } else if (char === "}") {
      depth -= 1;
      if (depth === 0) return index + 1;
      if (depth < 0) return null;
    }
  }
  return null;
}

/** 校验一整行（含 `:::otaku-ui-v2 ` 前缀）。 */
export function validateRichLine(line: string): ValidationResult {
  if (utf8Length(line) > RICH_LIMITS.maxLineBytes) {
    return {
      ok: false,
      error: "limit_exceeded",
      reason: `协议行超过 ${RICH_LIMITS.maxLineBytes / 1024} KiB`,
    };
  }
  if (!line.startsWith(RICH_LINE_PREFIX)) {
    return { ok: false, error: "field_invalid", reason: "缺少 v2 行前缀" };
  }
  const rawPayload = line.slice(RICH_LINE_PREFIX.length);
  let payload: unknown;
  try {
    const trimmed = rawPayload.trimStart();
    if (trimmed.startsWith("{")) {
      // 与后端 raw_decode 镜像：首个完整 JSON 对象之后的多余字符丢弃；
      // 未闭合、字符串截断或对象内部非法仍为 json_invalid，绝不补齐。
      const end = firstCompleteObjectEnd(trimmed);
      if (end === null) {
        return { ok: false, error: "json_invalid", reason: "协议行不是合法 JSON" };
      }
      payload = JSON.parse(trimmed.slice(0, end));
    } else {
      payload = JSON.parse(rawPayload);
    }
  } catch {
    return { ok: false, error: "json_invalid", reason: "协议行不是合法 JSON" };
  }
  return validateRichPayload(payload);
}
