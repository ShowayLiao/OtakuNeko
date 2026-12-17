import { ApiError } from "@/services/v2/http";
import type { AgentModelTarget } from "@/services/agent/modelCheck";
import type {
  AnalysisTaskStatus,
  AnalysisTaskTriggerSource,
  LearningPersonalMemory,
  LearningSettingKey,
} from "@/services/v2/personal";
import { useApiStore, type ProviderKey } from "@/store/useApiStore";

export const TASK_PAGE_SIZE = 20;
export const BACKGROUND_MODEL_SELECTION_KEY = "otakuneko-background-model-selection";
export const BACKGROUND_REASONING_KEY = "otakuneko-background-reasoning";
export const TOOL_CALLING_PROVIDERS = new Set<ProviderKey>([
  "openai",
  "azure",
  "google",
  "anthropic",
  "deepseek",
  "moonshot",
  "qwen",
  "zhipu",
  "minimax",
  "yi",
  "stepfun",
  "groq",
  "mistral",
]);

export function readLocalSetting(key: string, fallback: string): string {
  if (typeof window === "undefined") return fallback;
  return window.localStorage.getItem(key) ?? fallback;
}

export function targetForBackgroundModel(
  provider: ProviderKey,
  modelId: string,
  config: ReturnType<typeof useApiStore.getState>["config"][ProviderKey],
): AgentModelTarget {
  return {
    name:
      provider === "azure" ? config.deploymentName?.trim() || modelId : modelId,
    endpoint: config.endpoint?.trim() ?? "",
    ...(config.contextWindow
      ? { max_context_tokens: config.contextWindow }
      : {}),
    ...(config.maxOutputTokens
      ? { max_output_tokens: config.maxOutputTokens }
      : {}),
  };
}

export const LEARNING_TOGGLES: ReadonlyArray<{
  key: LearningSettingKey;
  label: string;
  description: string;
}> = [
  {
    key: "online_enabled",
    label: "即时学习",
    description: "在对话中记录你的偏好与反馈。",
  },
  {
    key: "incremental_enabled",
    label: "后台学习",
    description: "根据新的活动逐步补充个人记忆。",
  },
  {
    key: "dreaming_enabled",
    label: "记忆整理",
    description: "在空闲时整理和归纳已有记忆。",
  },
  {
    key: "historical_lookback_enabled",
    label: "历史对话",
    description: "允许回顾历史对话以补充长期记忆。",
  },
  {
    key: "external_sources_enabled",
    label: "外部来源",
    description: "允许已授权的数据来源参与分析。",
  },
];

export const STATUS_META: Record<
  AnalysisTaskStatus,
  { label: string; color: string }
> = {
  queued: { label: "排队中", color: "default" },
  waiting_authorization: { label: "等待授权", color: "warning" },
  running: { label: "运行中", color: "processing" },
  waiting_run: { label: "等待运行", color: "processing" },
  succeeded: { label: "成功", color: "success" },
  failed: { label: "失败", color: "error" },
  cancelled: { label: "已取消", color: "default" },
  skipped: { label: "已跳过", color: "default" },
};

export const TRIGGER_LABELS: Record<AnalysisTaskTriggerSource, string> = {
  user: "用户",
  event: "事件",
  schedule: "定时",
};

export const TASK_KIND_LABELS: Record<string, string> = {
  incremental_analysis: "后台学习",
  dreaming_consolidation: "记忆整理",
  historical_lookback: "历史回看",
};

export const MEMORY_TYPE_LABELS: Record<string, string> = {
  personal_fact: "个人事实",
  preference: "偏好",
  habit: "习惯",
  interest_hypothesis: "兴趣假设",
  temporary_note: "临时笔记",
};

/**
 * background_budget 是任意 JSON 对象：只把语义明确的已知字段映射为中文，
 * 未识别字段保留原始键名，放入「高级信息」查看，不猜测其含义。
 */
export const BUDGET_FIELD_META: Record<string, { label: string; unit?: string }> = {
  max_tasks_per_day: { label: "每日任务上限", unit: "个" },
  max_evidence_per_task: { label: "单任务证据上限", unit: "条" },
  max_model_runs_per_day: { label: "每日模型运行上限", unit: "次" },
  token_budget: { label: "Token 预算", unit: "tokens" },
  max_evidence_items_per_run: { label: "单次运行证据上限", unit: "条" },
  max_runs_per_day: { label: "每日运行上限", unit: "次" },
};

export interface Feedback {
  kind: "success" | "warning" | "error";
  text: string;
}

export function formatTaskKind(taskKind: string): string {
  return TASK_KIND_LABELS[taskKind] ?? taskKind;
}

export function formatMemoryType(typeId: string): string {
  return MEMORY_TYPE_LABELS[typeId] ?? typeId;
}

export function learningMemoryText(memory: LearningPersonalMemory): string {
  const payload = memory.payload;
  if (memory.type_id === "interest_hypothesis") {
    const topic = String(payload.topic ?? "");
    const confidence = String(payload.confidence_level ?? "");
    return confidence ? `${topic}（置信度：${confidence}）` : topic;
  }
  if (memory.type_id === "personal_fact")
    return String(payload.statement ?? "");
  if (memory.type_id === "habit") return String(payload.habit ?? "");
  if (memory.type_id === "preference") {
    return [payload.topic, payload.preference]
      .filter((value) => typeof value === "string" && value)
      .join("：");
  }
  return JSON.stringify(payload);
}

export function formatTimestamp(value: string): string {
  const timestamp = new Date(value);
  return Number.isNaN(timestamp.getTime())
    ? value
    : timestamp.toLocaleString("zh-CN", {
        dateStyle: "medium",
        timeStyle: "short",
      });
}

export function defaultExpiryInput(): string {
  const future = new Date(Date.now() + 24 * 60 * 60 * 1000);
  return new Date(future.getTime() - future.getTimezoneOffset() * 60_000)
    .toISOString()
    .slice(0, 16);
}

export function expiryInputToUtc(value: string): string | null {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date.toISOString();
}

export function expiryToInput(value: string | null): string {
  if (!value) return defaultExpiryInput();
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return defaultExpiryInput();
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000)
    .toISOString()
    .slice(0, 16);
}

export function formatBudgetValue(value: unknown, unit?: string): string {
  if (value === null || value === undefined) {
    return "—";
  }
  if (typeof value === "boolean") {
    return value ? "是" : "否";
  }
  if (typeof value === "number") {
    const formatted = Number.isFinite(value)
      ? value.toLocaleString("zh-CN")
      : String(value);
    return unit ? `${formatted} ${unit}` : formatted;
  }
  if (typeof value === "string") {
    return unit ? `${value} ${unit}` : value;
  }
  return JSON.stringify(value);
}

export function describeError(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.code) {
      case "permission_denied":
        return "没有访问个人学习设置的权限。";
      case "not_found":
        return "未找到对应的个人数据。";
      case "invalid_arguments":
      case "invalid_payload":
        return "请求参数无效，请刷新后重试。";
      case "request_key_reused":
        return "本次修改的请求标识已被使用，请重试。";
      case "model_tool_call_unsupported":
        return "此模型未通过工具调用能力检查。请选择支持工具调用的模型后重试。";
      default:
        return `请求失败（${error.status} ${error.code}）。`;
    }
  }
  return error instanceof Error ? error.message : "请求失败，请稍后重试。";
}
