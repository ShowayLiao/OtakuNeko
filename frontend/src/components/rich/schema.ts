/**
 * GENUI-R3 rich content protocol v2 — wire vocabulary.
 *
 * All node/field tables, enums, limits and patterns are generated from
 * `docs/contracts/rich-content-v2.schema.json` into `./schema.generated.ts`.
 * This module only adds handshake helpers, the typed layout view and the
 * user-facing degradation labels. Untrusted input: every value here describes
 * model output, never instructions.
 */

import { RICH_PREFIX, RICH_SPEC_VERSION } from "./types";
import {
  RICH_MEDIA_LAYOUTS,
  RICH_NODE_TYPES,
  RICH_SUPPORTED_SPEC_VERSIONS,
} from "./schema.generated";
import type { LayoutKind, RichErrorCode } from "./types";

export {
  RICH_ALLOWED_PROPS,
  RICH_BUTTON_ACTIONS,
  RICH_BUTTON_VARIANTS,
  RICH_CHART_KINDS,
  RICH_CHILD_LIMITS,
  RICH_CONTAINER_TYPES,
  RICH_CONTROL_CHARS,
  RICH_CONTROL_TYPES,
  RICH_COUNTS,
  RICH_DATE_PATTERN,
  RICH_FIELD_LIMITS,
  RICH_GAPS,
  RICH_GRID_COLUMNS,
  RICH_HEADING_LEVELS,
  RICH_HTML_TAG_PATTERN,
  RICH_ID_PATTERN,
  RICH_IMAGE_ASPECTS,
  RICH_INTERACTIVE_TYPES,
  RICH_LEAF_TYPES,
  RICH_MEDIA_ITEM_PROPS,
  RICH_MEDIA_PROVIDERS,
  RICH_MEDIA_SOURCE_NAMES,
  RICH_MEDIA_TYPES,
  RICH_NODE_TYPES,
  RICH_OPTION_VALUE_PATTERN,
  RICH_PROVIDER_ID_PATTERN,
  RICH_SPLIT_RATIOS,
  RICH_SUPPORTED_SPEC_VERSIONS,
  RICH_TEXT_TONES,
} from "./schema.generated";
export { RICH_IMAGE_HOSTS, RICH_LIMITS, RICH_PREFIX, RICH_SPEC_VERSION } from "./types";
export type {
  ButtonVariant,
  ChartKind,
  GapToken,
  ImageAspect,
  LayoutKind,
  MediaType,
  RichErrorCode,
  SplitRatio,
} from "./types";

/** 协议 v2 块起始标记：ASCII 前缀 + 恰好一个空格。 */
export const RICH_LINE_PREFIX = RICH_PREFIX;

export type RichSpecVersion = (typeof RICH_SUPPORTED_SPEC_VERSIONS)[number];

/** 客户端握手：在服务端公布的版本中选择客户端支持的最高版本。 */
export function negotiateRichSpecVersion(
  serverVersions: readonly number[],
): RichSpecVersion | null {
  let best: RichSpecVersion | null = null;
  for (const version of serverVersions) {
    if (!RICH_SUPPORTED_SPEC_VERSIONS.includes(version as RichSpecVersion)) continue;
    if (best === null || version > best) best = version as RichSpecVersion;
  }
  return best;
}

/** v2 前缀行是否应进入 v2 解析器（spec_version === 2）。 */
export function isRichSpecVersion(specVersion: number | null | undefined): boolean {
  return specVersion === RICH_SPEC_VERSION;
}

export type RichNodeType = (typeof RICH_NODE_TYPES)[number];

/** Contract §3 media layouts, kept under the legacy renderer-facing name. */
export const RICH_LAYOUTS: readonly LayoutKind[] = RICH_MEDIA_LAYOUTS;

export interface RichErrorInfo {
  code: RichErrorCode;
  reason: string;
}

/** 供 UI 降级文案使用的错误类别（不暴露原始 JSON）。 */
export const RICH_ERROR_LABELS: Readonly<Record<RichErrorCode, string>> = {
  json_invalid: "内容格式错误",
  version_invalid: "协议版本不匹配",
  unknown_type: "不支持的内容类型",
  field_unknown: "存在未知字段",
  field_required: "缺少必填字段",
  field_invalid: "字段取值不合法",
  depth_exceeded: "嵌套层级过深",
  limit_exceeded: "内容超出限制",
  url_blocked: "图片地址未被允许",
  source_invalid: "交互来源无效",
};
