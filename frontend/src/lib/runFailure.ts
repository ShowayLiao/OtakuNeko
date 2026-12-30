/**
 * Chinese explanations for a failed Run.
 *
 * The backend reports why a Run failed through `safe_error_code` (and, for
 * budget stops, an optional `budget_dimension`). The UI must never fall back to
 * a bare "failed" state without telling the user what happened. The same
 * explanations are used for request-level errors that carry a known code.
 */

export type BudgetDimension = "steps" | "model_calls" | "tool_calls";

export const BUDGET_EXHAUSTED_CODE = "budget_exhausted";

/** Shown for a tool proposal rejected because the Run budget was exhausted. */
export const REJECTED_UNEXECUTED_REASON = "运行预算已用尽，未执行";

const BUDGET_EXHAUSTED_MESSAGES: Record<BudgetDimension, string> = {
  steps:
    "运行预算已用完（模型调用与工具共享步骤预算），已完成的操作已保留，但未能生成最终答复。",
  model_calls: "模型调用次数已用完，未能生成最终答复。",
  tool_calls: "工具调用次数已用完，未能生成最终答复。",
};

export const RUN_FAILED_MESSAGE = "运行失败，未能生成最终答复。";
const MODEL_UNAVAILABLE_MESSAGE =
  "模型或接口不可用。使用体验模型请联系管理员，使用个人模型请检查模型名称和接口地址。";

/** Explanations for error codes the backend deems safe to show to the user. */
const KNOWN_FAILURE_MESSAGES: Record<string, string> = {
  authentication_required: "请先在 API 设置中填写所选服务商的 API Key。",
  provider_authentication_failed: "API Key 无效或已被服务商拒绝，请检查 API 设置。",
  model_not_available: MODEL_UNAVAILABLE_MESSAGE,
  provider_http_404: MODEL_UNAVAILABLE_MESSAGE,
  provider_network_failed: "无法连接模型服务，请检查网络或 Endpoint。",
  secure_transport_required: "请通过 HTTPS 打开应用后再使用聊天模型。",
  agent_unavailable: "Agent 服务尚未启用，请检查服务端配置。",
  agent_model_unavailable: "聊天模型尚未配置，请检查服务端模型配置。",
  genui_unavailable: "GenUI 能力当前不可用，已切换为纯文本显示；草稿已保留。",
  reference_type_unavailable: "该引用类型当前不可用；草稿已保留，请移除后重试。",
  provider_unavailable: "模型服务暂时不可用，请稍后重试。",
  provider_stream_limit_exceeded:
    "模型流式输出触及本地缓冲上限，未能生成最终答复。",
  provider_response_incomplete:
    "模型输出中途中断（可能是上游服务繁忙或连接断开），请点击重试。",
  provider_timeout: "模型响应超时，请稍后点击重试。",
  provider_transport_error: "与模型服务的连接中断，请检查网络后重试。",
  provider_rate_limited: "模型服务触发限流，请稍后再试。",
  provider_protocol_error: "模型服务返回格式异常，请稍后重试或切换模型。",
  provider_stream_protocol_error: "模型流式返回格式异常，请稍后重试。",
  context_length_exceeded:
    "当前对话上下文超出模型长度限制，请新建会话或精简内容后重试。",
  context_capacity_exceeded:
    "本次输入超出可用上下文容量，请缩短消息或减少引用后重试。",
  context_recovery_exhausted:
    "尝试压缩后仍超出模型上下文限制，请新建会话或改用上下文窗口更大的模型。",
  trial_quota_exhausted: "当前体验额度已用完，请在设置中切换个人模型继续对话。",
  trial_global_budget_exhausted:
    "官方体验通道总预算已达上限，请稍后再试或切换个人模型。",
  trial_ledger_unavailable: "体验额度服务暂时不可用，请稍后重试。",
  trial_service_paused: "官方体验通道已暂停，请稍后再试或切换个人模型。",
  trial_account_suspended: "当前账号的体验通道已停用，请联系管理员或切换个人模型。",
  reasoning_unsupported: "所选思考强度不受当前模型支持，请重新选择。",
  reasoning_invalid: "所选思考强度不受当前模型支持，请重新选择。",
  rate_limited: "请求过于频繁或并发已达上限，请稍后重试。",
  run_capacity_exceeded: "当前并发任务已达上限，请稍后重试。",
  service_draining: "服务正在维护重启，请稍后重试。",
  permission_denied: "当前操作没有权限，请检查登录状态。",
  retry_conflict: "该回复的状态已变化，请刷新后再试。",
  invalid_request: "请求参数无效或会话协议不匹配，请刷新页面后重试。",
  internal_error: "Agent 服务处理异常，请稍后刷新查看会话状态。",
  approval_rejected: "该操作已被拒绝，未执行。",
  approval_revoked: "审批已撤销，操作未执行。",
  approval_expired: "审批已超时失效，请重新发起请求。",
  run_failed: RUN_FAILED_MESSAGE,
};

export function isBudgetDimension(value: unknown): value is BudgetDimension {
  return (
    value === "steps" || value === "model_calls" || value === "tool_calls"
  );
}

export function budgetExhaustedMessage(budgetDimension?: unknown): string {
  if (isBudgetDimension(budgetDimension)) {
    return BUDGET_EXHAUSTED_MESSAGES[budgetDimension];
  }
  return "运行预算已用完，未能生成最终答复。";
}

/**
 * Explanation for a known error code, or `null` when the code is unknown.
 * Shared by Run failure notices and request-level (application) errors so the
 * same backend code always reads the same way.
 */
export function knownFailureMessage(
  safeErrorCode?: unknown,
  budgetDimension?: unknown,
): string | null {
  if (safeErrorCode === BUDGET_EXHAUSTED_CODE) {
    return budgetExhaustedMessage(budgetDimension);
  }
  if (typeof safeErrorCode !== "string") return null;
  return KNOWN_FAILURE_MESSAGES[safeErrorCode] ?? null;
}

/**
 * Reason for a failed Run. `budget_exhausted` gets a dedicated explanation;
 * every other code (including the masked `run_failed`) still gets a generic,
 * non-silent message.
 */
export function runFailureMessage(
  safeErrorCode?: unknown,
  budgetDimension?: unknown,
): string {
  return (
    knownFailureMessage(safeErrorCode, budgetDimension) ?? RUN_FAILED_MESSAGE
  );
}
