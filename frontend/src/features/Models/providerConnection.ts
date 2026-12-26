import type { ByokAgentModelTarget } from "@/services/agent/modelCheck";
import { MODEL_LIST } from "@/store/models";
import type { ProviderConfig, ProviderKey } from "@/store/useApiStore";

export interface ChatModelSelection {
  provider: string;
  modelId: string;
}

export type ConnectionErrorTarget = "apiKey" | "endpoint" | "general";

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

/** 根据连接错误码定位需要用户检查的表单区域。 */
export function connectionCheckFieldTarget(
  error: unknown,
): ConnectionErrorTarget {
  switch (errorCode(error)) {
    case "provider_authentication_failed":
    case "authentication_required":
      return "apiKey";
    case "model_not_available":
    case "provider_network_failed":
      return "endpoint";
    default:
      return "general";
  }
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

/** 体验模型响应探测的安全错误文案（绝不透传上游密钥或原始响应体）。 */
export function trialProbeErrorMessage(error: unknown): string {
  switch (errorCode(error)) {
    case "trial_service_disabled":
      return "当前部署未开启官方体验通道。";
    case "trial_service_paused":
      return "官方体验服务已暂停，请稍后再试或切换为个人模型。";
    case "trial_not_bound":
      return "当前账号尚未绑定体验邀请码，请先兑换邀请码。";
    case "trial_quota_exhausted":
      return "当前体验额度已用完，无法完成响应测试。";
    case "trial_global_budget_exhausted":
      return "官方体验总预算暂满，请稍后再试或切换为个人模型。";
    case "trial_account_suspended":
      return "当前账号的体验通道已停用，请联系管理员核对。";
    case "trial_code_revoked":
      return "该邀请码已被作废，无法继续使用体验通道。";
    case "trial_profile_unavailable":
      return "该邀请码对应的体验模型档位暂不可用，请稍后再试。";
    case "trial_ledger_unavailable":
      return "体验额度账本暂时不可用，已暂停探测，请稍后重试。";
    case "provider_authentication_failed":
      return "体验通道上游鉴权异常，请稍后重试或联系管理员。";
    case "model_not_available":
      return "对应的体验模型当前不可用，请稍后点击「重新测试连接」。";
    case "provider_network_failed":
      return "体验模型连接超时或网络异常，请稍后点击「重新测试连接」。";
    case "provider_unavailable":
      return "体验模型服务暂时繁忙，请稍后点击「重新测试连接」。";
    case "secure_transport_required":
      return "当前页面不是安全连接（HTTPS），无法发起体验模型连接测试。";
    default:
      return "体验模型响应测试失败，请稍后点击「重新测试连接」。";
  }
}
