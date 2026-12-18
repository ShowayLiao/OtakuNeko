import { AgentInferenceInProgressError } from "@/services/agent/assist";
import { agentModelTargetErrorMessage } from "@/services/agent/modelTarget";
import { ApiError } from "@/services/v2/http";

/**
 * User-facing copy for the inline AI panels. Only safe, client-known error
 * codes are translated; unknown failures collapse onto a generic retry hint so
 * no provider payload or credential can leak into the UI.
 */
const ASSIST_ERROR_MESSAGES: Readonly<Record<string, string>> = {
  authentication_required: "请先在 API 设置中选择模型并填写 API Key。",
  provider_authentication_failed: "模型服务凭据无效，请到 API 设置检查。",
  model_target_unauthorized: "当前模型不能用于这个功能，请换一个模型。",
  model_credential_rejected: "模型服务拒绝了这份凭据，请到 API 设置检查。",
  secure_transport_required: "出于安全考虑，模型凭据只能通过 HTTPS 页面发送。",
  media_not_found: "作品不存在或已从媒体库移除。",
  media_unavailable: "作品资料暂时不可用，请稍后重试。",
  model_output_invalid: "模型输出无效，请重试。",
  model_output_truncated: "模型输出被截断，请重试。",
  model_timeout: "模型响应超时，请重试。",
  model_error: "模型调用失败，请重试。",
  model_unavailable: "所选模型暂不可用，请到 API 设置检查。",
  model_not_available: "所选模型暂不可用，请到 API 设置检查。",
  agent_model_unavailable: "所选模型暂不可用，请到 API 设置检查。",
  agent_unavailable: "AI 服务暂不可用，请稍后重试。",
  idempotency_conflict: "请求内容已变化，请重新发起。",
  invalid_request: "请求参数无效，请重试。",
  tool_scope_invalid: "该功能不允许使用工具。",
  unexpected_tool_proposal: "模型尝试调用不允许的工具，请重试。",
  reasoning_unsupported: "当前模型不支持所选推理强度。",
  reasoning_invalid: "推理强度设置无效。",
  provider_network_failed: "无法连接模型服务，请检查网络。",
  provider_unavailable: "模型服务暂不可用，请稍后重试。",
  backend_unavailable: "服务暂不可用，请稍后重试。",
  not_found: "内容不存在。",
};

export function mediaAssistErrorMessage(error: unknown): string {
  if (error instanceof AgentInferenceInProgressError) {
    return "上一次生成仍在进行中，请稍候再查看。";
  }
  if (error instanceof ApiError) {
    return (
      ASSIST_ERROR_MESSAGES[error.code] ?? agentModelTargetErrorMessage(error)
    );
  }
  return "AI 请求失败，请重试。";
}
