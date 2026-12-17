import type {
  EvidenceRef,
  HealthIssueCode,
  MessagePhase,
  OperationKind,
  OperationState,
  RelationKind,
  TimingBasis,
} from "../api/contract";

const OPERATION_KIND_LABELS: Record<OperationKind, string> = {
  run: "Run",
  context: "Context",
  compaction: "Compaction",
  model: "Model",
  tool: "Tool",
  hook: "Hook",
  approval_wait: "Approval",
  user_input_wait: "User input",
  child_wait: "Child",
  pause_wait: "Pause",
  reconciliation_wait: "Reconciliation",
};

const OPERATION_STATE_LABELS: Record<string, string> = {
  unknown: "未知",
  intent_recorded: "已记录意图",
  started: "进行中",
  waiting: "等待中",
  completed: "已完成",
  failed: "失败",
  cancelled: "已取消",
  timed_out: "超时",
  rejected: "已拒绝",
  resolved: "已解决",
  interrupted: "已中断",
  unknown_outcome: "结果未知",
  // Journal RunStatus values (RunSummary.execution_state); the same helper is
  // used for run detail rendering because the two vocabularies only overlap
  // on failure states.
  queued: "排队中",
  running: "运行中",
  succeeded: "成功",
  waiting_approval: "等待审批",
  waiting_input: "等待输入",
  waiting_reconciliation: "等待对账",
  waiting_child: "等待子 Run",
  waiting_pause: "已暂停",
  recovering: "恢复中",
};

const RELATION_KIND_LABELS: Record<RelationKind, string> = {
  caused: "因果",
  contains: "包含",
  context_input: "上下文输入",
  model_proposed: "模型提议",
  reviewed: "复核",
  requested_wait: "请求等待",
  resolved_wait: "等待解决",
  reconciles: "对账",
  resumes: "恢复",
  continues: "继续",
  child_of: "子 Run",
  exchange: "交换",
};

const MESSAGE_PHASE_LABELS: Record<MessagePhase, string> = {
  request_handoff: "请求交接",
  response_opened: "响应开启",
  response_terminal: "响应终止",
};

const TIMING_BASIS_LABELS: Record<TimingBasis, string> = {
  committed_lifecycle: "提交生命周期",
  step_lifecycle: "Step 生命周期",
  measured_boundary: "实测边界",
  unknown: "未知",
};

const HEALTH_CODE_LABELS: Record<HealthIssueCode, string> = {
  sequence_gap: "序列缺口",
  conflicting_duplicate: "冲突重复",
  missing_terminal: "缺终止",
  incomplete_operation: "操作未完成",
  unresolved_relation: "未解析关系",
  retained_history_partial: "历史保留不完整",
  unsupported_event: "未知事件类型",
  capture_failed: "捕获失败",
  capture_unavailable: "捕获不可用",
  clock_skew: "时钟偏移",
  observation_stale: "观测过期",
  unknown_effect: "效果未知",
};

export function operationKindLabel(kind: OperationKind): string {
  return OPERATION_KIND_LABELS[kind] ?? kind;
}

export function operationStateLabel(state: OperationState | string): string {
  return OPERATION_STATE_LABELS[state] ?? state;
}

export function relationKindLabel(kind: RelationKind): string {
  return RELATION_KIND_LABELS[kind] ?? kind;
}

export function messagePhaseLabel(phase: MessagePhase): string {
  return MESSAGE_PHASE_LABELS[phase] ?? phase;
}

export function timingBasisLabel(basis: TimingBasis): string {
  return TIMING_BASIS_LABELS[basis] ?? basis;
}

export function healthCodeLabel(code: string): string {
  return HEALTH_CODE_LABELS[code as HealthIssueCode] ?? code;
}

/** UTC evidence time, seconds precision. Never localizes silently. */
export function formatUtc(iso: string | null | undefined): string {
  if (!iso) return "—";
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return "—";
  return `${new Date(ms).toISOString().slice(0, 19).replace("T", " ")}Z`;
}

/** Time-of-day in UTC, millisecond precision for the waterfall table. */
export function formatUtcClock(iso: string | null | undefined): string {
  if (!iso) return "—";
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return "—";
  return new Date(ms).toISOString().slice(11, 23) + "Z";
}

export function utcDate(iso: string | null | undefined): Date | null {
  if (!iso) return null;
  const ms = Date.parse(iso);
  return Number.isFinite(ms) ? new Date(ms) : null;
}

/** Duration in ms rendered compactly; negative/invalid inputs are clamped. */
export function formatDurationMs(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  const ms = Math.max(0, value);
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const seconds = ms / 1000;
  if (seconds < 60) return `${seconds.toFixed(seconds < 10 ? 2 : 1)} s`;
  const minutes = Math.floor(seconds / 60);
  const rest = Math.round(seconds - minutes * 60);
  return `${minutes}m ${rest}s`;
}

/** Localized-free integer token count; unknown renders as an em dash. */
export function formatTokenCount(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return String(Math.trunc(value));
}

/**
 * Cache hit rate (`cache_read / input`, 0..1) as a percentage string.
 *
 * Unknown renders `—`. At most one decimal place is shown and a real value
 * below 100% never renders as `100%` (99.96% → 99.9%), so the UI cannot claim
 * a perfect hit rate it has no evidence for.
 */
export function formatCacheHitRate(rate: number | null | undefined): string {
  if (rate === null || rate === undefined || !Number.isFinite(rate) || rate < 0) return "—";
  const percent = rate * 100;
  if (percent === 0) return "0%";
  if (percent === 100) return "100%";
  if (percent > 100) return "—";
  const rounded = Math.min(Math.round(percent * 10) / 10, 99.9);
  const text = rounded.toFixed(1);
  return `${text.endsWith(".0") ? text.slice(0, -2) : text}%`;
}

export function formatRelative(iso: string | null | undefined, now: number): string {
  const date = utcDate(iso);
  if (!date) return "—";
  const delta = Math.max(0, now - date.getTime());
  if (delta < 1000) return "刚刚";
  if (delta < 60_000) return `${Math.round(delta / 1000)} 秒前`;
  if (delta < 3_600_000) return `${Math.round(delta / 60_000)} 分钟前`;
  return `${Math.round(delta / 3_600_000)} 小时前`;
}

export function evidenceLabel(ref: EvidenceRef): string {
  switch (ref.source) {
    case "journal_event":
      return `event ${ref.event_id} @seq ${ref.sequence}`;
    case "journal_step":
      return `step ${ref.step_id} @through ${ref.through_sequence}`;
    case "journal_state":
      return `state v${ref.state_version} @through ${ref.through_sequence}`;
    case "host_observation":
      return `observation ${ref.observation_id}`;
    default: {
      const exhaustive: never = ref;
      return String(exhaustive);
    }
  }
}

/** Clipboard-safe evidence text. Contains IDs only, never payload bodies. */
export function evidenceCopyText(refs: readonly EvidenceRef[]): string {
  return refs.map(evidenceLabel).join("\n");
}

export function shortId(id: string, max = 26): string {
  return id.length <= max ? id : `${id.slice(0, max - 1)}…`;
}

/** deterministic, locale-independent string ordering for stable tie-breaks */
export function compareStrings(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0;
}
