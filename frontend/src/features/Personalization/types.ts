/**
 * 「个性化与回复风格」的数据模型、内置风格与可选项定义。
 *
 * 该模块只保存非敏感的界面/偏好配置，不包含任何模型请求或聊天 payload。
 */

export type StyleTone = "natural" | "professional" | "direct" | "lively";

export type StyleDepth = "concise" | "normal" | "deep";

export const STYLE_SCHEMA_VERSION = 1;

export interface StyleProfile {
  id: string;
  name: string;
  description: string;
  tone: StyleTone;
  depth: StyleDepth;
  customInstructions: string;
  rawOnly: boolean;
  createdAt: string;
  updatedAt: string;
}

export interface StylePreferences {
  schemaVersion: typeof STYLE_SCHEMA_VERSION;
  /** 当前激活的风格 ID；可以是内置风格 ID 或自定义风格 ID。 */
  activeProfileId: string;
  customProfiles: StyleProfile[];
}

export interface StyleOption<T extends string> {
  value: T;
  label: string;
}

export const STYLE_TONE_OPTIONS: readonly StyleOption<StyleTone>[] = [
  { value: "natural", label: "自然友好" },
  { value: "professional", label: "专业理性" },
  { value: "direct", label: "直接高效" },
  { value: "lively", label: "轻松活泼" },
];

export const STYLE_DEPTH_OPTIONS: readonly StyleOption<StyleDepth>[] = [
  { value: "concise", label: "简洁" },
  { value: "normal", label: "标准" },
  { value: "deep", label: "深入" },
];

/** 各语气的固定基础规则，供 Snapshot 编译使用。 */
export const TONE_INSTRUCTIONS: Record<StyleTone, string> = {
  natural: "语气自然友好，像熟悉的朋友一样交流，避免生硬的书面语。",
  professional: "语气专业理性，表达严谨、条理清晰，避免口语化表达。",
  direct: "语气直接高效，先给出结论和关键要点，减少寒暄与铺垫。",
  lively: "语气轻松活泼，可以适度使用比喻和表情符号，保持友好。",
};

/** 各详细程度的固定修饰规则，供 Snapshot 编译使用。 */
export const DEPTH_INSTRUCTIONS: Record<StyleDepth, string> = {
  concise: "回答尽量简洁，只保留必要信息。",
  normal: "回答保持标准详细程度，兼顾结论与解释。",
  deep: "回答可以更深入，补充背景、推理过程与注意事项。",
};

export interface BuiltinStyleProfile {
  id: string;
  name: string;
  description: string;
  /** 内置风格的固定基础规则；系统默认为空字符串。 */
  baseInstruction: string;
}

/** 系统默认风格：不附加任何风格指令。 */
export const DEFAULT_STYLE_PROFILE_ID = "default";

export const BUILTIN_STYLE_PROFILES: readonly BuiltinStyleProfile[] = [
  {
    id: DEFAULT_STYLE_PROFILE_ID,
    name: "系统默认",
    description: "不附加风格偏好，使用 AI 的默认回复方式。",
    baseInstruction: "",
  },
  {
    id: "natural",
    name: "自然友好",
    description: "语气亲切自然，像朋友一样交流。",
    baseInstruction: TONE_INSTRUCTIONS.natural,
  },
  {
    id: "professional",
    name: "专业理性",
    description: "表达严谨、条理清晰，适合专业场景。",
    baseInstruction: TONE_INSTRUCTIONS.professional,
  },
  {
    id: "direct",
    name: "直接高效",
    description: "直接给出结论与关键要点，减少铺垫。",
    baseInstruction: TONE_INSTRUCTIONS.direct,
  },
];

export function getBuiltinStyleProfile(
  id: string,
): BuiltinStyleProfile | undefined {
  return BUILTIN_STYLE_PROFILES.find((profile) => profile.id === id);
}

export function isKnownStyleProfileId(
  id: string,
  customProfiles: readonly StyleProfile[],
): boolean {
  return (
    getBuiltinStyleProfile(id) !== undefined ||
    customProfiles.some((profile) => profile.id === id)
  );
}

export function isStyleTone(value: unknown): value is StyleTone {
  return STYLE_TONE_OPTIONS.some((option) => option.value === value);
}

export function isStyleDepth(value: unknown): value is StyleDepth {
  return STYLE_DEPTH_OPTIONS.some((option) => option.value === value);
}
