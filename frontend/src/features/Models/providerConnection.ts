import type { ByokAgentModelTarget } from "@/services/agent/modelCheck";
import { MODEL_LIST } from "@/store/models";
import type { ProviderConfig, ProviderKey } from "@/store/useApiStore";

export interface ChatModelSelection {
  provider: string;
  modelId: string;
}

/**
 * 连接检查使用的模型：沿用旧版行为——聊天框已选中同一服务商时用所选模型，
 * 否则用该服务商模型列表里的第一个（默认首个模型）。
 */
export function resolveCheckModel(
  provider: ProviderKey,
  config: ProviderConfig,
  chatSelection: ChatModelSelection | null,
): ByokAgentModelTarget {
  const preferred =
    chatSelection?.provider === provider ? chatSelection.modelId : undefined;
  const fallback =
    MODEL_LIST.filter((model) => model.provider === provider)[0]?.id ?? "";
  return {
    name: preferred || fallback,
    endpoint: config.endpoint?.trim() ?? "",
  };
}

export function canCheckProviderConnection(
  provider: ProviderKey,
  config: ProviderConfig,
  checking: boolean,
): boolean {
  return (
    config.enabled &&
    !checking &&
    (provider === "ollama" || Boolean(config.apiKey.trim()))
  );
}

function errorCode(error: unknown): string | undefined {
  if (typeof error !== "object" || error === null) return undefined;
  const code = (error as { code?: unknown }).code;
  return typeof code === "string" ? code : undefined;
}

/** 只在 UI 展示可安全映射的错误文案，不透传服务商原始错误。 */
export function connectionCheckMessage(error: unknown, modelName: string): string {
  switch (errorCode(error)) {
    case "provider_authentication_failed":
      return "API Key 无效或已被服务商拒绝，请检查 Key。";
    case "model_not_available":
      return `模型 ${modelName} 不可用，请更换模型或检查 Endpoint。`;
    case "provider_network_failed":
      return "网络连接失败，请检查网络、Endpoint 或代理。";
    case "provider_unavailable":
      return "服务商暂时不可用，请稍后重试。";
    case "secure_transport_required":
      return "当前页面不是安全连接（HTTPS），无法发送 API Key。请使用 HTTPS 访问后重试。";
    case "authentication_required":
      return "请先填写 API Key。";
    default:
      return "连接检查失败，请检查配置后重试。";
  }
}
