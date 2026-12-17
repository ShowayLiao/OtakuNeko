import type { ComponentType } from "react";
import {
  Anthropic,
  Azure,
  DeepSeek,
  Google,
  Groq,
  Minimax,
  Mistral,
  Moonshot,
  Ollama,
  OpenAI,
  Perplexity,
  Qwen,
  Stepfun,
  Yi,
  Zhipu,
} from "@lobehub/icons";
import type { ProviderConfig, ProviderKey } from "@/store/useApiStore";

export type ProviderField =
  | "apiKey"
  | "endpoint"
  | "proxyUrl"
  | "deploymentName"
  | "apiVersion";

export interface ProviderMeta {
  key: ProviderKey;
  name: string;
  description: string;
  /** 该服务商在配置页需要展示的地址/凭据字段。 */
  fields: ProviderField[];
  /** 本地服务（如 Ollama）不要求 API Key。 */
  requiresApiKey: boolean;
  icon: ComponentType<{ size?: number }>;
  endpointLabel?: string;
}

const brandIcon = (
  Avatar: ComponentType<{ shape?: "circle" | "square"; size: number }>,
) => {
  function BrandIcon({ size = 32 }: { size?: number }) {
    return <Avatar shape="square" size={size} />;
  }
  return BrandIcon;
};

/**
 * 服务商元数据。顺序沿用旧版模型管理页的服务商顺序，避免目录里的
 * 服务商无故换位；字段列表只决定地址/凭据区域展示哪些输入框。
 */
export const PROVIDERS: Record<ProviderKey, ProviderMeta> = {
  openai: {
    key: "openai",
    name: "OpenAI",
    description: "GPT 系列模型",
    fields: ["apiKey", "proxyUrl"],
    requiresApiKey: true,
    icon: brandIcon(OpenAI.Avatar),
  },
  azure: {
    key: "azure",
    name: "Azure OpenAI",
    description: "Azure 托管的 OpenAI 模型",
    fields: ["apiKey", "endpoint", "deploymentName", "apiVersion"],
    requiresApiKey: true,
    icon: brandIcon(Azure.Avatar),
  },
  google: {
    key: "google",
    name: "Google Gemini",
    description: "Google Gemini 系列模型",
    fields: ["apiKey", "endpoint"],
    requiresApiKey: true,
    icon: brandIcon(Google.Avatar),
  },
  anthropic: {
    key: "anthropic",
    name: "Anthropic Claude",
    description: "Anthropic Claude 系列模型",
    fields: ["apiKey", "endpoint"],
    requiresApiKey: true,
    icon: brandIcon(Anthropic.Avatar),
  },
  deepseek: {
    key: "deepseek",
    name: "DeepSeek",
    description: "深度求索大模型",
    fields: ["apiKey", "endpoint"],
    requiresApiKey: true,
    icon: brandIcon(DeepSeek.Avatar),
    endpointLabel: "Base URL",
  },
  moonshot: {
    key: "moonshot",
    name: "Moonshot",
    description: "月之暗面 Kimi 模型",
    fields: ["apiKey", "endpoint"],
    requiresApiKey: true,
    icon: brandIcon(Moonshot.Avatar),
  },
  qwen: {
    key: "qwen",
    name: "Qwen",
    description: "通义千问 (阿里云 DashScope)",
    fields: ["apiKey", "endpoint"],
    requiresApiKey: true,
    icon: brandIcon(Qwen.Avatar),
  },
  zhipu: {
    key: "zhipu",
    name: "Zhipu AI",
    description: "智谱 GLM 大模型",
    fields: ["apiKey", "endpoint"],
    requiresApiKey: true,
    icon: brandIcon(Zhipu.Avatar),
  },
  minimax: {
    key: "minimax",
    name: "MiniMax",
    description: "海螺大模型",
    fields: ["apiKey", "endpoint"],
    requiresApiKey: true,
    icon: brandIcon(Minimax.Avatar),
  },
  yi: {
    key: "yi",
    name: "Yi",
    description: "零一万物大模型",
    fields: ["apiKey", "endpoint"],
    requiresApiKey: true,
    icon: brandIcon(Yi.Avatar),
  },
  stepfun: {
    key: "stepfun",
    name: "StepFun",
    description: "阶跃星辰大模型",
    fields: ["apiKey", "endpoint"],
    requiresApiKey: true,
    icon: brandIcon(Stepfun.Avatar),
  },
  ollama: {
    key: "ollama",
    name: "Ollama",
    description: "本地运行的大模型",
    fields: ["endpoint"],
    requiresApiKey: false,
    icon: brandIcon(Ollama.Avatar),
  },
  groq: {
    key: "groq",
    name: "Groq",
    description: "极速推理模型",
    fields: ["apiKey", "endpoint"],
    requiresApiKey: true,
    icon: brandIcon(Groq.Avatar),
  },
  perplexity: {
    key: "perplexity",
    name: "Perplexity",
    description: "联网搜索模型",
    fields: ["apiKey", "endpoint"],
    requiresApiKey: true,
    icon: brandIcon(Perplexity.Avatar),
  },
  mistral: {
    key: "mistral",
    name: "Mistral",
    description: "法国开源模型",
    fields: ["apiKey", "endpoint"],
    requiresApiKey: true,
    icon: brandIcon(Mistral.Avatar),
  },
};

export const PROVIDER_KEYS = Object.keys(PROVIDERS) as ProviderKey[];

export const PROVIDER_LIST: ProviderMeta[] = PROVIDER_KEYS.map(
  (key) => PROVIDERS[key],
);

export function isProviderKey(value: string): value is ProviderKey {
  return Object.hasOwn(PROVIDERS, value);
}

/** 已添加：有效配置已存在。禁用不会让它从已添加列表消失。 */
export function isProviderAdded(
  key: ProviderKey,
  config: ProviderConfig,
): boolean {
  return PROVIDERS[key].requiresApiKey
    ? config.apiKey.trim().length > 0
    : config.enabled;
}

/** 已配置：填写了密钥；无需密钥的本地服务以端点配置为准。 */
export function isProviderConfigured(
  key: ProviderKey,
  config: ProviderConfig,
): boolean {
  return PROVIDERS[key].requiresApiKey
    ? config.apiKey.trim().length > 0
    : Boolean(config.endpoint?.trim());
}
