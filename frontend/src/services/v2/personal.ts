import { newIdempotencyKey, request } from "./http";

/**
 * Personal-P5 学习设置与分析任务的前端契约。
 *
 * 与后端实现对齐（`backend/src/otakuneko_backend/http_api.py` 中
 * personal_learning_settings_get/update、personal_analysis_tasks_list、
 * personal_analysis_task_get 与 `_personal_task_summary`/`_personal_task_detail`）：
 * PATCH 请求体为 `{ changes, expected_version, informed }`（可选 `background_budget`，
 * 本页未暴露）；版本冲突返回 409 `revision_mismatch`，Idempotency-Key 复用冲突返回
 * 409 `request_key_reused`；任务详情响应带 `{ task }` 包装。
 *
 * 页面 `frontend/src/features/Personal/PersonalSettingsPage.tsx` 通过本模块读写；
 * `personal.fixtures.ts` 仅作为 vitest 的测试数据。
 */

export type IsoDateTime = string;

export interface BackgroundBudget {
  max_evidence_items_per_run: number;
  max_runs_per_day: number;
}

export interface LearningSettings {
  online_enabled: boolean;
  incremental_enabled: boolean;
  dreaming_enabled: boolean;
  historical_lookback_enabled: boolean;
  external_sources_enabled: boolean;
  informed_at: IsoDateTime | null;
  background_budget: BackgroundBudget;
  version: number;
  updated_at: IsoDateTime;
}

export interface LearningSettingsResponse {
  subject_ref: string;
  settings: LearningSettings;
  background_runtime: {
    available: boolean;
    reason_code: string | null;
    model_authorized: boolean;
    /** 最近一次消费会话事件的 UTC ISO 时间；旧后端不返回此字段。 */
    last_consumed_at?: IsoDateTime | null;
    /** 尚未分析的证据数量；旧后端不返回此字段。 */
    pending_evidence_count?: number;
  };
  effective_budget: {
    max_evidence_items_per_run: number;
    max_runs_per_day: number;
    dispatched_runs_today: number;
    remaining_runs_today: number;
    utc_date: string;
  };
  /** 部署层允许的额度范围；用户可在 1..上限 内上调或下调。旧后端不返回此字段。 */
  background_budget_limits?: BackgroundBudget;
}

/** PATCH 可修改的 5 个学习开关；后端只接受布尔值且至少一个键。 */
export type LearningSettingKey =
  | "online_enabled"
  | "incremental_enabled"
  | "dreaming_enabled"
  | "historical_lookback_enabled"
  | "external_sources_enabled";

export type LearningSettingsChanges = Partial<
  Record<LearningSettingKey, boolean>
>;

export type AnalysisTaskStatus =
  | "queued"
  | "waiting_authorization"
  | "running"
  | "waiting_run"
  | "succeeded"
  | "failed"
  | "cancelled"
  | "skipped";

export type AnalysisTaskTriggerSource = "user" | "event" | "schedule";

export interface AnalysisTaskSummary {
  task_id: string;
  task_kind: string;
  status: AnalysisTaskStatus;
  trigger_source: AnalysisTaskTriggerSource;
  workflow_profile_ref: string;
  workflow_profile_version: number;
  evidence_count: number;
  receipt_count: number;
  memory_written: boolean;
  linked_query_id: string | null;
  linked_run_id: string | null;
  result_ref: string | null;
  created_at: IsoDateTime;
  updated_at: IsoDateTime;
  version: number;
}

export interface AnalysisTaskSourceScope {
  source_ref_id: string;
  source_version: string;
}

export interface AnalysisTaskEvidenceRef {
  evidence_id: string;
  version: number;
}

export interface AnalysisTaskLearningMemory {
  memory_id: string;
  type_id: string;
  type_version: number;
  status: string;
  payload: Record<string, unknown>;
  assertion_origin: string;
  created_at: IsoDateTime;
  updated_at: IsoDateTime;
}

export interface AnalysisTaskRunConclusion {
  run_id: string;
  status: string;
  terminal_error: string | null;
  final_answer: string | null;
}

export interface AnalysisTaskDetail extends AnalysisTaskSummary {
  source_scope: AnalysisTaskSourceScope[];
  exact_evidence_refs: AnalysisTaskEvidenceRef[];
  receipt_refs: string[];
  budget_snapshot: Record<string, unknown>;
  learning_memory: AnalysisTaskLearningMemory | null;
  /** Absent when the task has no linked Run or the Run journal is unavailable. */
  run_conclusion?: AnalysisTaskRunConclusion | null;
}

export interface AnalysisTaskPage {
  items: AnalysisTaskSummary[];
  /** Total matching tasks for the subject; absent on older backends. */
  total?: number;
  next_cursor: string | null;
}

export interface AnalysisTaskGetResponse {
  task: AnalysisTaskDetail;
}

export type ManagedPersonalMemoryType = "preference" | "temporary_note";
export type ManagedPersonalMemoryStatus = "active" | "expired";

export interface ManagedPersonalMemory {
  memory_id: string;
  type_id: ManagedPersonalMemoryType;
  type_version: number;
  payload: Record<string, string>;
  valid_until: IsoDateTime | null;
  status: ManagedPersonalMemoryStatus;
  version: number;
  assertion_origin: "user_statement" | "model_inference" | "unclassified";
  updated_at: IsoDateTime;
}

export interface ManagedPersonalMemoryPage {
  subject_ref: string;
  items: ManagedPersonalMemory[];
  next_cursor: string | null;
}

/** Read-only background-learning writes; payload shape depends on type_id. */
export interface LearningPersonalMemory {
  memory_id: string;
  type_id: "personal_fact" | "preference" | "habit" | "interest_hypothesis";
  type_version: number;
  payload: Record<string, unknown>;
  valid_until: IsoDateTime | null;
  status: ManagedPersonalMemoryStatus;
  version: number;
  assertion_origin: "model_inference";
  updated_at: IsoDateTime;
}

export interface LearningPersonalMemoryPage {
  subject_ref: string;
  items: LearningPersonalMemory[];
  next_cursor: string | null;
}

export interface ManagedPersonalMemoryResponse {
  subject_ref: string;
  memory: ManagedPersonalMemory;
  receipt: {
    receipt_id: string;
    memory_id: string;
    memory_version: number;
    evidence_refs: string[];
  };
}

export interface ManagedPersonalMemoryWrite {
  type_id: ManagedPersonalMemoryType;
  payload: Record<string, string>;
  valid_until?: IsoDateTime;
}

export interface AnalysisTaskListParams {
  limit?: number;
  cursor?: string | null;
  status?: AnalysisTaskStatus;
}

/** GET /api/v2/personal/learning-settings */
export function getLearningSettings(): Promise<LearningSettingsResponse> {
  return request<LearningSettingsResponse>("/personal/learning-settings");
}

/**
 * PATCH /api/v2/personal/learning-settings
 *
 * 请求体与后端 Personal-P5 契约一致：
 * `{ changes, expected_version, informed, background_budget? }`，响应为更新后的
 * `LearningSettingsResponse`。`changes` 为空时至少传 `backgroundBudget`（只调额度）。
 * 版本冲突抛 409 `revision_mismatch`（`ApiError.currentRevision` 为当前版本）。
 */
export function updateLearningSettings(
  changes: LearningSettingsChanges,
  expectedVersion: number,
  informed: boolean,
  idempotencyKey?: string,
  backgroundBudget?: BackgroundBudget,
): Promise<LearningSettingsResponse> {
  return request<LearningSettingsResponse>("/personal/learning-settings", {
    method: "PATCH",
    body: {
      changes,
      expected_version: expectedVersion,
      informed,
      ...(backgroundBudget === undefined
        ? {}
        : { background_budget: backgroundBudget }),
    },
    idempotencyKey,
  });
}

/** GET /api/v2/personal/analysis-tasks */
export function listAnalysisTasks(
  params: AnalysisTaskListParams = {},
): Promise<AnalysisTaskPage> {
  return request<AnalysisTaskPage>("/personal/analysis-tasks", {
    query: {
      limit: params.limit,
      cursor: params.cursor,
      status: params.status,
    },
  });
}

/** GET /api/v2/personal/analysis-tasks/{taskId}（响应带 `{ task }` 包装） */
export async function getAnalysisTask(
  taskId: string,
): Promise<AnalysisTaskDetail> {
  const response = await request<AnalysisTaskGetResponse>(
    `/personal/analysis-tasks/${encodeURIComponent(taskId)}`,
  );
  return response.task;
}

/** GET /api/v2/personal/learning-memories（只读，后台学习写入的记忆） */
export function listLearningMemories(): Promise<LearningPersonalMemoryPage> {
  return request<LearningPersonalMemoryPage>("/personal/learning-memories");
}

/** GET /api/v2/personal/memories?type_id=preference|temporary_note */
export function listPersonalMemories(
  typeId: ManagedPersonalMemoryType,
): Promise<ManagedPersonalMemoryPage> {
  return request<ManagedPersonalMemoryPage>("/personal/memories", {
    query: { type_id: typeId },
  });
}

/** POST /api/v2/personal/memories; each user edit is a cited user statement. */
export function createPersonalMemory(
  memory: ManagedPersonalMemoryWrite,
): Promise<ManagedPersonalMemoryResponse> {
  return request<ManagedPersonalMemoryResponse>("/personal/memories", {
    method: "POST",
    body: memory,
    idempotencyKey: newIdempotencyKey(),
  });
}

/** PATCH with version CAS; used to correct preferences or reschedule notes. */
export function updatePersonalMemory(
  memoryId: string,
  expectedVersion: number,
  changes: { payload?: Record<string, string>; valid_until?: IsoDateTime },
): Promise<ManagedPersonalMemoryResponse> {
  return request<ManagedPersonalMemoryResponse>(
    `/personal/memories/${encodeURIComponent(memoryId)}`,
    {
      method: "PATCH",
      body: { expected_version: expectedVersion, ...changes },
      idempotencyKey: newIdempotencyKey(),
    },
  );
}

/** DELETE uses Personal Forget and the version currently displayed by the panel. */
export function forgetPersonalMemory(
  memoryId: string,
  expectedVersion: number,
): Promise<{ revoked_memory_ids: string[] }> {
  return request<{ revoked_memory_ids: string[] }>(
    `/personal/memories/${encodeURIComponent(memoryId)}`,
    {
      method: "DELETE",
      body: { expected_version: expectedVersion },
      idempotencyKey: newIdempotencyKey(),
    },
  );
}

/**
 * POST /api/v2/personal/forget-constraints with a memory-scoped Forget.
 *
 * Managed memories above are forgotten through their own endpoint; records the
 * background learner wrote are only reachable through this generic Forget.
 */
export function forgetLearningMemory(
  memoryId: string,
  expectedVersion: number,
): Promise<{ revoked_memory_ids: string[] }> {
  return request<{ revoked_memory_ids: string[] }>(
    "/personal/forget-constraints",
    {
      method: "POST",
      body: {
        schema_version: "1.0",
        target_kind: "memory",
        target_id: memoryId,
        expected_version: expectedVersion,
      },
      idempotencyKey: newIdempotencyKey(),
    },
  );
}

export interface PersonalSchedule {
  schedule_id: string;
  title: string;
  schedule_kind: "once" | "recurring" | string;
  starts_at: IsoDateTime;
  local_start: string;
  duration_minutes: number;
  time_zone: string;
  repeat_rule: string | null;
  deadline_at: IsoDateTime | null;
  local_deadline: string | null;
  status: string;
  goal_id: string | null;
  version: number;
  created_at: IsoDateTime;
  updated_at: IsoDateTime;
}

export interface PersonalSchedulePage {
  subject_ref: string;
  items: PersonalSchedule[];
  next_cursor: string | null;
}

/** GET /api/v2/personal/schedules */
export function listPersonalSchedules(
  params: { limit?: number; status?: string } = {},
): Promise<PersonalSchedulePage> {
  return request<PersonalSchedulePage>("/personal/schedules", {
    query: {
      limit: params.limit,
      status: params.status,
    },
  });
}
