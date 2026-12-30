import {
  ApiError,
  UNAUTHORIZED_EVENT,
  request,
  type RequestOptions,
} from "@/services/v2/http";
import type { ReasoningSelection } from "@/store/useChatModelStore";
import { parseSSEStream } from "./sse";

export interface AgentSessionSummary {
  session_id: string;
  created_at: string | null;
  title?: string | null;
  fallback_title?: string | null;
  /** Server-owned Session activity projection (see AgentSessionActivity). */
  active_run_id?: string | null;
  read_position?: number;
  max_position?: number;
  unread_count?: number;
  unread_run_id?: string | null;
  last_run?: AgentRunProjection | null;
}

export interface TranscriptEntry {
  entry_id: string;
  run_id: string;
  role: "user" | "assistant";
  content: string;
  /** Stable identity of the logical turn; retries share it across attempts. */
  turn_id: string;
  /** 1-based attempt number inside the logical turn. */
  attempt_no: number;
  /** The Run this attempt replaces, when it is a chat retry. */
  retry_of_run_id?: string | null;
  client_request_id?: string | null;
  /** Monotonic Session transcript position; the unread watermark's unit. */
  position?: number | null;
  /** Source version of the message content at write time. */
  source_version?: string | null;
  /** Submitted structured references; only present when the message had any. */
  references?: AgentReferenceItem[];
  /** Server-owned display snapshot for history rendering (never submitted back). */
  display?: AgentReferenceDisplayItem[];
  /**
   * Server-projected, verified web sources for this answer. Already validated
   * against committed ToolResults; display-only and never re-resolved here.
   */
  citations?: AgentSourceCitation[];
  /** Citations the server projection could not resolve for this answer. */
  unresolved_citation_count?: number | null;
  /**
   * GENUI-V1: present only on assistant entries whose Run negotiated the
   * interactive-output format. Absent/other versions keep the plain Markdown
   * fast path — never parse card blocks without this marker.
   */
  genui?: { spec_version: number } | null;
  /**
   * Rich Content v3 out-of-band server receipt provenance projections for
   * `ScheduleTimeline` blocks. Never trust model JSON for `committed` status.
   */
  schedule_provenance?: AgentScheduleProvenanceItem[];
}

export interface AgentScheduleProvenanceItem {
  block_index: number;
  node_path: string;
  declared_provenance: string;
  effective_provenance: "plan_preview" | "queried" | "committed";
  server_verified: boolean;
  downgraded: boolean;
  verified_operation_ids: string[];
  queried_at?: string;
}

/**
 * Server-owned verified web citation (WEB-P4). The frontend renders these
 * verbatim; it must not derive URLs from answer text or the source_id.
 */
export interface AgentSourceCitation {
  schema_version: "web-source-reference-v1";
  source_id: string;
  url: string;
  title: string;
  /** The tool read the page body, not just the search summary. */
  read: boolean;
  /** The source is still addressable for this projection. */
  available: boolean;
}

/** Server-owned, read-only projection of one reference for transcript display. */
export interface AgentReferenceDisplayItem {
  reference_id: string;
  type: AgentReferenceItem["type"];
  available: boolean;
  title?: string | null;
  subtitle?: string | null;
  /** 作品封面快照（仅媒体引用可能携带）；正常生产由服务端 display 快照提供。 */
  cover_url?: string | null;
  unavailable_reason?: string | null;
}

/** Client-side mirror of the structured message input contract (v1). */
export type AgentMediaReferenceTarget =
  | { kind: "local"; media_id: string }
  | {
      kind: "external";
      provider: string;
      entity_type: string;
      external_id: string;
    };

export interface AgentQuoteReferenceTarget {
  /** Stable Transcript entry id of the quoted message. */
  message_id: string;
  /** Source version of the quoted message at selection time. */
  revision_id: string;
  selected_text: string;
  /** Half-open Unicode code point range over the quoted text. */
  range: { start: number; end: number };
}

export interface AgentAttachmentReferenceTarget {
  attachment_id: string;
}

/**
 * GENUI-V1: one interactive-card control selection round-tripped through the
 * composer. Identifies the source message/revision/block/control so the model
 * can re-resolve the card without the frontend re-sending its rendering.
 */
export interface AgentUiSelectionReferenceTarget {
  /** Stable Transcript entry id of the message that carried the card. */
  message_id: string;
  /** Source version of that message at selection time. */
  revision_id: string;
  /** Zero-based index of the card block within the answer text. */
  block_index: number;
  control_id: string;
  /** Selected option values (ChoiceGroup) or one YYYY-MM-DD date (DatePicker). */
  values: string[];
}

export type AgentReferenceItem =
  | {
      id: string;
      type: "media";
      target: AgentMediaReferenceTarget;
      annotation?: string;
    }
  | {
      id: string;
      type: "quote";
      target: AgentQuoteReferenceTarget;
      annotation?: string;
    }
  | {
      id: string;
      type: "image" | "file";
      target: AgentAttachmentReferenceTarget;
      annotation?: string;
    }
  | {
      id: string;
      type: "ui_selection";
      target: AgentUiSelectionReferenceTarget;
      annotation?: string;
    };

export interface AgentRunAccepted {
  schema_version: "1.0";
  session_id: string;
  run_id: string;
  status: string;
  permission_mode?: PermissionMode;
  state_version: number;
  last_durable_sequence: number;
  /** GENUI-V1: echoed by the backend when the Run accepted the format. */
  genui?: { spec_version: number } | null;
}

export interface PendingQuestionOption {
  option_id: string;
  label: string;
}

export interface PendingQuestionItem {
  question_id: string;
  question: string;
  kind: "choice" | "multi_choice" | "text";
  options: PendingQuestionOption[];
  required: boolean;
  allow_custom: boolean;
}

export interface PendingQuestion {
  question_id: string;
  /** Structured multi-question request. */
  questions?: PendingQuestionItem[];
  /** Legacy single-question projection kept for older backends. */
  kind?: "choice" | "text";
  question?: string;
  options?: PendingQuestionOption[];
  expires_at: string;
}

export type PendingQuestionAnswer = {
  question_id: string;
  kind: "choice" | "multi_choice" | "text";
  option_id?: string;
  option_ids?: string[];
  text?: string;
};

export type PendingAnswerKind = PendingQuestionAnswer["kind"];

export interface ApprovalChangePreviewItem {
  field: string;
  label?: string | null;
  before?: unknown;
  after?: unknown;
}

export interface ApprovalChangePreview {
  items: ApprovalChangePreviewItem[];
}

export type AutoReviewOutcome =
  | "approved"
  | "escalated"
  | "unavailable"
  | "failed"
  | "timed_out"
  | "budget_exhausted";

export interface ApprovalReviewRecord {
  outcome: AutoReviewOutcome;
  reason?: string | null;
  reviewer_id?: string | null;
  reviewer_version?: string | null;
  reviewed_at?: string | null;
}

export interface AgentApprovalDetail {
  approval_id: string;
  run_id: string;
  invocation_id: string;
  capability_id: string;
  capability_version: string;
  action_id: string;
  status: string;
  requested_at: string;
  expires_at: string;
  display_arguments: Record<string, unknown>;
  capability_description?: string | null;
  change_preview?: ApprovalChangePreview | null;
  review?: ApprovalReviewRecord | null;
  available_authorization_scopes: string[];
  resolved_at?: string | null;
}

/** Reasons the deployment refuses paid web retrieval, as a stable code. */
export type WebRetrievalUnavailableReason =
  | "web_retrieval_disabled"
  | "web_retrieval_not_authorized"
  | "web_retrieval_unconfigured"
  | "web_retrieval_paused";

/** Server-validated, owner-visible bounded parameters of the deployment. */
export interface WebRetrievalParameters {
  max_calls_per_run: number;
  max_fetch_urls_per_run: number;
  default_search_results: number;
  search_timeout_seconds: number;
  fetch_timeout_seconds: number;
  max_response_bytes: number;
}

export type WebRetrievalParamKey = keyof WebRetrievalParameters;

/** Inclusive `min`/`max` bounds published by the deployment. */
export interface WebRetrievalParamLimit {
  min: number;
  max: number;
}

/** Latest real call outcome; only safe facts are persisted by the server. */
export type WebRetrievalLastOutcomeStatus =
  | "succeeded"
  | "failed"
  | "unknown"
  | "quota_exhausted";

export interface WebRetrievalLastOutcome {
  status: WebRetrievalLastOutcomeStatus;
  error_code?: string | null;
}

/** Owner write actions accepted by PATCH `/agent/web-retrieval/config`. */
export type WebRetrievalAction =
  | "save"
  | "pause"
  | "resume"
  | "replace_key"
  | "remove";

/** Server-owned projection of the paid web retrieval deployment. */
export interface WebRetrievalDeployment {
  available: boolean;
  unavailable_reason: WebRetrievalUnavailableReason | null;
  /** Host-level feature switch; false disables the whole surface. */
  feature_enabled: boolean;
  /** Only the local Owner may read/manage this deployment's credential. */
  owner_managed: boolean;
  configured: boolean;
  key_configured: boolean;
  enabled: boolean;
  paused: boolean;
  /** Optimistic-concurrency revision; null means never configured. */
  revision: number | null;
  updated_at: string | null;
  parameters: WebRetrievalParameters;
  parameter_limits: Record<WebRetrievalParamKey, WebRetrievalParamLimit>;
  /** Effective per-Run limits after deployment narrowing. */
  max_calls_per_run: number;
  max_fetch_urls_per_run: number;
  max_search_results: number;
  last_outcome: WebRetrievalLastOutcome | null;
  /** Principal billed by the deployment; display-only. */
  billed_principal: string;
  /** Human-readable estimate when the deployment publishes one. */
  estimated_unit_price: string | null;
  /** Where the encrypted credential is stored; display-only. */
  credential_storage: string;
}

export interface WebRetrievalConfig {
  schema_version: "2.0";
  deployment: WebRetrievalDeployment;
}

/**
 * PATCH body for `/agent/web-retrieval/config`. Only the local Owner can send
 * it; endpoints, principals, prices, permissions and per-call confirmation are
 * never client-settable.
 */
export interface WebRetrievalConfigPatch {
  expected_revision: number | null;
  action: WebRetrievalAction;
  /** Write-only: omitted keeps the stored key; never echoed back to the client. */
  api_key?: string;
  parameters?: Partial<WebRetrievalParameters>;
}

export type WebRetrievalConfigUpdate = WebRetrievalConfig;

/** UI-facing lifecycle derived from the server-owned deployment facts. */
export type WebRetrievalState =
  | "never_configured"
  | "enabled"
  | "paused"
  | "deployment_disabled"
  | "not_authorized";

/** Server defaults published by `WebRetrievalParameters` on the backend. */
export const WEB_RETRIEVAL_SERVER_DEFAULT_PARAMETERS: WebRetrievalParameters = {
  max_calls_per_run: 5,
  max_fetch_urls_per_run: 4,
  default_search_results: 5,
  search_timeout_seconds: 10,
  fetch_timeout_seconds: 20,
  max_response_bytes: 524288,
};

/**
 * Derive the settings-page state from authoritative deployment facts.
 *
 * Trust failures (feature disabled / not the managing principal) take priority:
 * in those states the credential inputs must stay disabled and no write may be
 * attempted, regardless of persisted configuration.
 */
export function webRetrievalState(
  deployment: WebRetrievalDeployment,
): WebRetrievalState {
  if (!deployment.feature_enabled || deployment.unavailable_reason === "web_retrieval_disabled") {
    return "deployment_disabled";
  }
  if (!deployment.owner_managed || deployment.unavailable_reason === "web_retrieval_not_authorized") {
    return "not_authorized";
  }
  if (deployment.configured) {
    return deployment.paused || !deployment.enabled ? "paused" : "enabled";
  }
  return "never_configured";
}

/** Chinese copy for each stable refusal code returned by the deployment. */
export const WEB_RETRIEVAL_UNAVAILABLE_REASON_LABELS: Record<
  WebRetrievalUnavailableReason,
  string
> = {
  web_retrieval_disabled: "部署未开启网页检索",
  web_retrieval_not_authorized: "当前账号不在授权名单",
  web_retrieval_unconfigured: "尚未配置网页检索",
  web_retrieval_paused: "网页检索已暂停",
};

/** Chinese copy for each lifecycle state shown by the settings page. */
export const WEB_RETRIEVAL_STATE_LABELS: Record<WebRetrievalState, string> = {
  never_configured: "未配置",
  enabled: "已启用",
  paused: "已暂停",
  deployment_disabled: "部署已禁用",
  not_authorized: "权限受限",
};

/** Chinese copy for the latest verified call outcome. */
export const WEB_RETRIEVAL_LAST_OUTCOME_LABELS: Record<
  WebRetrievalLastOutcomeStatus,
  string
> = {
  succeeded: "最近调用成功",
  failed: "最近调用失败",
  unknown: "最近调用结果未知",
  quota_exhausted: "最近一次调用额度已用完",
};

const WEB_RETRIEVAL_CONFIG_ERROR_COPY: Record<string, string> = {
  revision_mismatch: "配置已被其他页面更新，请刷新后重试。",
  permission_denied: "当前账号无权修改网页检索设置。",
  web_retrieval_not_authorized: "当前账号不在网页检索授权名单。",
  web_retrieval_disabled: "部署已禁用网页检索，暂时无法配置。",
  web_retrieval_unconfigured: "尚未配置网页检索，请先保存密钥。",
  invalid_arguments: "检索参数或密钥格式不正确，请检查后重试。",
  credential_unavailable: "暂时无法保存密钥（本机凭据存储不可用），请稍后重试。",
  secure_transport_required: "保存密钥需要通过本机安全连接。",
  web_retrieval_paused: "网页检索已暂停。",
};

/**
 * Map a failed config GET/PATCH into readable Chinese copy. Unknown transport
 * failures are explicitly "unconfirmed" so the caller keeps the user's draft
 * instead of pretending the save succeeded.
 */
export function webRetrievalConfigErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const mapped = WEB_RETRIEVAL_CONFIG_ERROR_COPY[error.code];
    if (mapped) return mapped;
    if (error.status === 403) return "当前账号无权修改网页检索设置。";
    if (error.status === 409) {
      return WEB_RETRIEVAL_CONFIG_ERROR_COPY.revision_mismatch;
    }
    if (error.status === 503) {
      return WEB_RETRIEVAL_CONFIG_ERROR_COPY.web_retrieval_disabled;
    }
    if (error.status === 400) {
      return WEB_RETRIEVAL_CONFIG_ERROR_COPY.invalid_arguments;
    }
    if (error.status >= 500) {
      return "服务暂时不可用，修改结果未确认，请稍后重试。";
    }
    return "保存失败，请检查输入后重试。";
  }
  return "网络异常，修改结果未确认。当前输入已保留，请重试。";
}

export interface AgentQuestionReceipt {
  schema_version: "1.0";
  command_id: string;
  command_digest: string;
  run_id: string;
  question_id: string;
  status: string;
}

export type AgentQuestionAnswerResponse = AgentRunStatus & {
  receipt: AgentQuestionReceipt;
};

export interface AgentRunStatus {
  schema_version: "1.0";
  run_id: string;
  status: string;
  permission_mode?: PermissionMode;
  state_version: number;
  last_durable_sequence: number;
  pending_approval_ref?: string | null;
  pending_invocation_ref?: string | null;
  pending_question?: PendingQuestion | null;
  final_answer?: string;
  safe_error_code?: string;
  /** Present when a failed Run stopped because a budget was exhausted. */
  budget_dimension?: "steps" | "model_calls" | "tool_calls";
}

export type PermissionMode = "manual" | "auto" | "full_access";

/** A Run that is still admitted/executing, returned by the active-run query. */
export interface AgentActiveRun extends AgentRunStatus {
  session_id: string;
  admission_phase?: string | null;
}

/** Server projection of the newest Run of a Session. */
export interface AgentRunProjection {
  run_id: string;
  status: string;
  state_version: number;
  last_durable_sequence: number;
  updated_at: string | null;
  safe_error_code?: string | null;
}

/** Server-owned Session activity + durable unread watermark. */
export interface AgentSessionActivity {
  session_id: string;
  created_at: string | null;
  title?: string | null;
  fallback_title?: string | null;
  active_run_id?: string | null;
  read_position: number;
  max_position: number;
  unread_count: number;
  unread_run_id?: string | null;
  last_run?: AgentRunProjection | null;
}

/**
 * Application-level event. It carries Run lifecycle facts only: never model
 * output, reasoning, tool payloads or credentials.
 */
export interface AgentApplicationEvent {
  schema_version: "1.0";
  sequence: number;
  event_id: string;
  event_type: "run.state" | "run.result_readable" | string;
  source: string;
  subject_id: string;
  occurred_at: string;
  session_id?: string | null;
  payload: Record<string, unknown>;
}

export interface AgentEventsSnapshot {
  schema_version: "1.0";
  cursor: number;
  earliest_cursor: number;
  sessions: AgentSessionActivity[];
  active_runs: AgentActiveRun[];
}

export interface AgentEventEnvelope {
  schema_version: "1.0";
  event_id: string;
  run_id: string;
  sequence: number | null;
  event_type: string;
  payload_type: string;
  durability: "durable_fact" | "ephemeral_delta";
  payload: Record<string, unknown>;
}

export interface RunOpenSettingsAction {
  invocation_id: string;
  sequence: number;
  kind: "open";
  card_id: string;
  target_id: string;
  focus_section?: string | null;
  route: string;
  label: string;
  allowed_draft_fields: string[];
}

export interface RunEditSettingsAction {
  invocation_id: string;
  sequence: number;
  kind: "edit";
  grant_id: string;
  card_id: string;
  draft_id: string;
  target_id: string;
  draft_version: number;
  patch: Record<string, unknown>;
}

export interface RunSettingsActionsResponse {
  run_id: string;
  session_id: string | null;
  actions: Array<RunOpenSettingsAction | RunEditSettingsAction>;
}

interface Page<T> {
  schema_version: "1.0";
  items?: T[];
  entries?: T[];
  next_cursor: string | null;
}

import {
  isManagedTrialModelTarget,
  type AgentModelTarget,
  type ByokAgentModelTarget,
  type ManagedTrialModelTarget,
} from "./modelCheck";

export { isManagedTrialModelTarget };
export type { AgentModelTarget, ByokAgentModelTarget, ManagedTrialModelTarget };

interface ModelCommandOptions {
  modelCredential: string | null;
  model: AgentModelTarget;
  reasoning?: ReasoningSelection;
  signal?: AbortSignal;
}

const SAFE_MODEL_COMMAND_ERROR_CODES = new Set([
  "agent_unavailable",
  "agent_model_unavailable",
  "authentication_required",
  "backend_unavailable",
  "conflict",
  "csrf_rejected",
  "genui_unavailable",
  "idempotency_conflict",
  "internal_error",
  "invalid_request",
  "model_not_available",
  "not_found",
  "permission_denied",
  "provider_authentication_failed",
  "provider_network_failed",
  "provider_unavailable",
  "rate_limited",
  "reasoning_invalid",
  "reasoning_unsupported",
  "reference_invalid",
  "reference_type_unavailable",
  "retry_conflict",
  "run_capacity_exceeded",
  "secure_transport_required",
  "service_draining",
  "title_credential_unavailable",
  "title_generation_failed",
  "title_generation_in_progress",
  "title_not_ready",
  "trial_account_suspended",
  "trial_ledger_unavailable",
  "trial_not_bound",
  "trial_profile_unavailable",
  "trial_quota_exhausted",
  "trial_service_disabled",
  "trial_service_paused",
  "unauthenticated",
]);

const SAFE_MODEL_COMMAND_REFERENCE_INVALID_REASONS = new Set([
  "reference_type_unavailable",
]);

function modelPathSegment(value: string): string {
  if (!value || value === "." || value === ".." || /[/\\]/.test(value)) {
    throw new ApiError(400, "invalid_request", "Agent model command");
  }
  return pathSegment(value);
}

async function postModelCommand<T>(
  path: string,
  model: AgentModelTarget,
  modelCredential: string | null,
  options: Pick<RequestOptions, "body" | "idempotencyKey" | "signal">,
): Promise<T> {
  const managedTrial = isManagedTrialModelTarget(model);
  let headers: Record<string, string> | undefined;
  if (!managedTrial) {
    const credential = (modelCredential ?? "").trim();
    if (!credential) {
      throw new ApiError(401, "authentication_required", "Agent model command");
    }
    if (globalThis.location?.protocol !== "https:") {
      throw new ApiError(403, "secure_transport_required", "Agent model command");
    }
    if (!/^[!-~]+$/.test(credential)) {
      throw new ApiError(
        400,
        "provider_authentication_failed",
        "Agent model command",
      );
    }
    headers = { "X-Model-Credential": credential };
  }

  try {
    return await request<T>(path, {
      ...options,
      method: "POST",
      headers,
      redirect: "error",
    });
  } catch (error) {
    if (options.signal?.aborted) {
      throw new DOMException("Aborted", "AbortError");
    }
    if (error instanceof ApiError) {
      if (error.code === "reference_invalid") {
        // Only the fixed GenUI capability reason is public; every other
        // reference-invalid detail stays behind the generic http_error.
        const reason = error.details?.reason;
        if (
          typeof reason === "string" &&
          SAFE_MODEL_COMMAND_REFERENCE_INVALID_REASONS.has(reason)
        ) {
          throw new ApiError(
            error.status,
            "reference_invalid",
            "Agent model command",
            error.currentRevision,
            { reason },
          );
        }
        throw new ApiError(error.status, "http_error", "Agent model command");
      }
      const code = SAFE_MODEL_COMMAND_ERROR_CODES.has(error.code)
        ? error.code
        : "http_error";
      throw new ApiError(
        error.status,
        code,
        "Agent model command",
        null,
        null,
        error.status === 429 ? error.retryAfterSeconds : null,
      );
    }
    throw new Error("Agent model command could not be confirmed");
  }
}

function pathSegment(value: string): string {
  return encodeURIComponent(value);
}

async function collectPages<T>(
  path: string,
  collection: "items" | "entries",
  limit: number,
  signal?: AbortSignal,
): Promise<T[]> {
  const values: T[] = [];
  const cursors = new Set<string>();
  let cursor: string | undefined;
  while (true) {
    const page = await request<Page<T>>(path, {
      query: { limit, cursor },
      signal,
    });
    const entries = page[collection];
    if (!Array.isArray(entries)) throw new Error("Invalid Agent API page");
    values.push(...entries);
    if (page.next_cursor === null) return values;
    if (!page.next_cursor || cursors.has(page.next_cursor))
      throw new Error("Agent API returned a repeated cursor");
    cursors.add(page.next_cursor);
    cursor = page.next_cursor;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function parseEnvelope(value: unknown): AgentEventEnvelope | null {
  if (
    !isRecord(value) ||
    value.schema_version !== "1.0" ||
    typeof value.event_id !== "string" ||
    typeof value.run_id !== "string" ||
    !(
      value.sequence === null ||
      (Number.isInteger(value.sequence) && Number(value.sequence) > 0)
    ) ||
    typeof value.event_type !== "string" ||
    typeof value.payload_type !== "string" ||
    (value.durability !== "durable_fact" &&
      value.durability !== "ephemeral_delta") ||
    !isRecord(value.payload)
  ) {
    return null;
  }
  return value as unknown as AgentEventEnvelope;
}

function isTerminal(status: string): boolean {
  return ["succeeded", "failed", "cancelled", "timed_out"].includes(status);
}

/**
 * Statuses produced by an intermediary (proxy restart, gateway timeout, rate
 * limit) rather than by the event cursor semantics: retrying the same cursor is
 * safe and preserves already delivered events.
 */
function isTransientStreamStatus(status: number): boolean {
  return status === 408 || status === 425 || status === 429 || status >= 500;
}

async function eventStreamError(
  response: Response,
  label: string,
): Promise<ApiError> {
  let code = "http_error";
  try {
    const body: unknown = await response.json();
    if (
      isRecord(body) &&
      isRecord(body.error) &&
      typeof body.error.code === "string"
    ) {
      code = body.error.code;
    }
  } catch {
    // Keep a generic code for non-JSON gateway failures.
  }
  if (response.status === 401 && typeof window !== "undefined") {
    // Direct SSE fetches bypass `request()`; publish the same session-expiry
    // signal so the app can confirm the 401 and isolate the old identity.
    window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
  }
  return new ApiError(response.status, code, label);
}

function delay(milliseconds: number, signal?: AbortSignal): Promise<void> {
  if (signal?.aborted)
    return Promise.reject(new DOMException("Aborted", "AbortError"));
  if (milliseconds <= 0) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const onAbort = () => {
      clearTimeout(timeout);
      reject(new DOMException("Aborted", "AbortError"));
    };
    const timeout = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, milliseconds);
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

export interface WatchRunOptions {
  afterSequence?: number;
  signal?: AbortSignal;
  reconnectDelayMs?: number;
  onEvent: (event: AgentEventEnvelope) => void;
  onStatus?: (status: AgentRunStatus) => void;
}

function parseApplicationEvent(value: unknown): AgentApplicationEvent | null {
  if (
    !isRecord(value) ||
    value.schema_version !== "1.0" ||
    !(Number.isInteger(value.sequence) && Number(value.sequence) > 0) ||
    typeof value.event_id !== "string" ||
    typeof value.event_type !== "string" ||
    typeof value.source !== "string" ||
    typeof value.subject_id !== "string" ||
    typeof value.occurred_at !== "string" ||
    !isRecord(value.payload)
  ) {
    return null;
  }
  return value as unknown as AgentApplicationEvent;
}

export interface WatchApplicationEventsOptions {
  /** Resume after this global sequence; 0 replays from the retained history. */
  after: number;
  signal?: AbortSignal;
  reconnectDelayMs?: number;
  onEvent: (event: AgentApplicationEvent) => void;
  /**
   * Reports the highest delivered global sequence. Callers persist it across
   * stream restarts so a transient reconnect resumes instead of replaying from
   * the last snapshot head.
   */
  onCursor?: (cursor: number) => void;
  /** The cursor is older than the retained history: refetch a snapshot. */
  onSnapshotRequired: () => void;
}

export const agentClient = {
  listSessions(signal?: AbortSignal): Promise<AgentSessionSummary[]> {
    return collectPages<AgentSessionSummary>(
      "/agent/sessions",
      "items",
      50,
      signal,
    );
  },

  createSession(
    idempotencyKey: string,
    signal?: AbortSignal,
  ): Promise<{ schema_version: "1.0"; session_id: string }> {
    return request("/agent/sessions", {
      method: "POST",
      idempotencyKey,
      body: {},
      signal,
    });
  },

  deleteSession(sessionId: string, signal?: AbortSignal): Promise<void> {
    return request(`/agent/sessions/${pathSegment(sessionId)}`, {
      method: "DELETE",
      signal,
    });
  },

  async generateSessionTitle(
    sessionId: string,
    { modelCredential, model, signal }: ModelCommandOptions,
  ): Promise<{ schema_version: "1.0"; title: string }> {
    return postModelCommand(
      `/agent/sessions/${modelPathSegment(sessionId)}/title`,
      model,
      modelCredential,
      {
        body: { schema_version: "1.0", model },
        signal,
      },
    );
  },

  getTranscript(
    sessionId: string,
    signal?: AbortSignal,
  ): Promise<TranscriptEntry[]> {
    return collectPages<TranscriptEntry>(
      `/agent/sessions/${pathSegment(sessionId)}/transcript`,
      "entries",
      100,
      signal,
    );
  },

  async acceptRun(
    sessionId: string,
    text: string,
    clientRequestId: string,
    {
      modelCredential,
      model,
      reasoning,
      retryOfRunId,
      permissionMode = "manual",
      references,
      webRetrieval,
      genuiSpecVersion,
      signal,
    }: ModelCommandOptions & {
      /** Retry the logical turn that the targeted failed Run belongs to. */
      retryOfRunId?: string;
      permissionMode?: PermissionMode;
      /** Ordered references sent with the message; omitted for plain text. */
      references?: readonly AgentReferenceItem[];
      /**
       * Frozen paid web retrieval intent for this Run. Approval follows the Run permission mode.
       */
      webRetrieval?: { enabled: true };
      /**
       * GENUI-V1: interactive-output spec version. Only sent after client
       * capability discovery confirmed support; omitted otherwise.
       */
      genuiSpecVersion?: number;
    },
  ): Promise<AgentRunAccepted> {
    const structuredInput =
      references && references.length > 0 ? { text, references } : { text };
    return postModelCommand(
      `/agent/sessions/${modelPathSegment(sessionId)}/runs`,
      model,
      modelCredential,
      {
        idempotencyKey: clientRequestId,
        body: {
          schema_version: "1.0",
          client_request_id: clientRequestId,
          input: structuredInput,
          model,
          permission_mode: permissionMode,
          ...(!isManagedTrialModelTarget(model) && reasoning ? { reasoning } : {}),
          ...(retryOfRunId ? { retry_of_run_id: retryOfRunId } : {}),
          ...(webRetrieval ? { web_retrieval: { enabled: true } } : {}),
          ...(genuiSpecVersion
            ? { genui: { spec_version: genuiSpecVersion } }
            : {}),
        },
        signal,
      },
    );
  },

  getRunStatus(
    sessionId: string,
    runId: string,
    signal?: AbortSignal,
  ): Promise<AgentRunStatus> {
    return request(
      `/agent/sessions/${pathSegment(sessionId)}/runs/${pathSegment(runId)}`,
      { signal },
    );
  },

  getRunSettingsActions(
    runId: string,
    signal?: AbortSignal,
  ): Promise<RunSettingsActionsResponse> {
    return request<RunSettingsActionsResponse>(
      `/agent/runs/${pathSegment(runId)}/settings-actions`,
      { signal },
    );
  },

  // Runs owned by the current principal that have not reached a terminal state.
  // Used for the Session sidebar; it must never require scanning history.
  async getActiveRuns({
    limit = 100,
    signal,
  }: { limit?: number; signal?: AbortSignal } = {}): Promise<AgentActiveRun[]> {
    const body = await request<{ runs: AgentActiveRun[] }>(
      `/agent/runs/active?limit=${limit}`,
      { signal },
    );
    return body.runs;
  },

  /**
   * Authoritative status of specific Runs. Used by the reconciler when a Run
   * disappears from the active list: absence alone never implies success.
   */
  async getRunStatuses(
    runIds: string[],
    signal?: AbortSignal,
  ): Promise<AgentActiveRun[]> {
    if (runIds.length === 0) return [];
    const body = await request<{
      schema_version: "1.0";
      runs: AgentActiveRun[];
    }>("/agent/runs/statuses", {
      method: "POST",
      body: { schema_version: "1.0", run_ids: runIds },
      signal,
    });
    return body.runs;
  },

  /**
   * Paid web retrieval deployment projection plus the current identity's
   * preferences. The response never contains the retrieval credential itself.
   */
  getWebRetrievalConfig(signal?: AbortSignal): Promise<WebRetrievalConfig> {
    return request<WebRetrievalConfig>("/agent/web-retrieval/config", {
      signal,
    });
  },

  /**
   * Owner-only PATCH of the retrieval config. `api_key` is write-only and is
   * never echoed back; callers reuse the same idempotency key when retrying an
   * unconfirmed write. The expected revision enforces optimistic concurrency.
   */
  updateWebRetrievalConfig(
    patch: WebRetrievalConfigPatch,
    { idempotencyKey, signal }: {
      idempotencyKey?: string;
      signal?: AbortSignal;
    } = {},
  ): Promise<WebRetrievalConfigUpdate> {
    return request<WebRetrievalConfigUpdate>("/agent/web-retrieval/config", {
      method: "PATCH",
      body: patch,
      idempotencyKey,
      signal,
    });
  },

  /** Snapshot of Session activity, unread watermarks and active Runs. */
  getEventsSnapshot(signal?: AbortSignal): Promise<AgentEventsSnapshot> {
    return request<AgentEventsSnapshot>("/agent/events/snapshot", { signal });
  },

  /** Durable unread watermark update; the server clamps it monotonically. */
  markSessionRead(
    sessionId: string,
    position: number,
    signal?: AbortSignal,
  ): Promise<{
    schema_version: "1.0";
    session_id: string;
    read_position: number;
    max_position: number;
    unread_count: number;
    unread_run_id?: string | null;
  }> {
    return request(`/agent/sessions/${pathSegment(sessionId)}/read`, {
      method: "POST",
      body: { schema_version: "1.0", position },
      signal,
    });
  },

  cancelRun(
    sessionId: string,
    runId: string,
    commandId: string,
    expectedStateVersion: number,
    signal?: AbortSignal,
  ): Promise<AgentRunStatus> {
    return request(
      `/agent/sessions/${pathSegment(sessionId)}/runs/${pathSegment(runId)}/cancel`,
      {
        method: "POST",
        idempotencyKey: commandId,
        body: {
          schema_version: "1.0",
          command_id: commandId,
          expected_state_version: expectedStateVersion,
        },
        signal,
      },
    );
  },

  approvalDetail(
    sessionId: string,
    runId: string,
    approvalId: string,
    signal?: AbortSignal,
  ): Promise<{ schema_version: "1.0"; approval: AgentApprovalDetail }> {
    return request(
      `/agent/sessions/${pathSegment(sessionId)}/runs/${pathSegment(runId)}/approvals/${pathSegment(approvalId)}`,
      { method: "GET", signal },
    );
  },

  approveRun(
    sessionId: string,
    runId: string,
    approvalId: string,
    commandId: string,
    expectedStateVersion: number,
    decision: "approve" | "reject" | "revoke",
    signal?: AbortSignal,
  ): Promise<{
    schema_version: "1.0";
    status: string;
    approval?: AgentApprovalDetail;
  }> {
    return request(
      `/agent/sessions/${pathSegment(sessionId)}/runs/${pathSegment(runId)}/approvals/${pathSegment(approvalId)}`,
      {
        method: "POST",
        idempotencyKey: commandId,
        body: {
          schema_version: "1.0",
          command_id: commandId,
          expected_state_version: expectedStateVersion,
          decision,
        },
        signal,
      },
    );
  },

  async resumeRun(
    sessionId: string,
    runId: string,
    commandId: string,
    expectedStateVersion: number,
    { modelCredential, model, signal }: ModelCommandOptions,
  ): Promise<AgentRunStatus> {
    return postModelCommand(
      `/agent/sessions/${modelPathSegment(sessionId)}/runs/${modelPathSegment(runId)}/resume`,
      model,
      modelCredential,
      {
        idempotencyKey: commandId,
        body: {
          schema_version: "1.0",
          command_id: commandId,
          expected_state_version: expectedStateVersion,
          model,
        },
        signal,
      },
    );
  },

  async answerQuestion(
    sessionId: string,
    runId: string,
    question: PendingQuestion,
    commandId: string,
    expectedStateVersion: number,
    answers: PendingQuestionAnswer[],
    { modelCredential, model, signal }: ModelCommandOptions,
  ): Promise<AgentQuestionAnswerResponse> {
    return postModelCommand(
      `/agent/sessions/${modelPathSegment(sessionId)}/runs/${modelPathSegment(runId)}/questions/${modelPathSegment(question.question_id)}/answer`,
      model,
      modelCredential,
      {
        idempotencyKey: commandId,
        body: {
          schema_version: "1.0",
          command_id: commandId,
          expected_state_version: expectedStateVersion,
          answers,
          model,
        },
        signal,
      },
    );
  },

  /**
   * Single application-level event stream for this browser tab. It carries
   * global Run lifecycle facts only; detailed content still comes from the
   * per-Run SSE stream of the currently visible Run.
   */
  async watchApplicationEvents(
    options: WatchApplicationEventsOptions,
  ): Promise<void> {
    const signal = options.signal;
    const reconnectDelayMs = options.reconnectDelayMs ?? 500;
    let cursor = options.after;
    while (!signal?.aborted) {
      let response: Response | null = null;
      try {
        response = await fetch(`/api/v2/agent/events?after=${cursor}`, {
          method: "GET",
          credentials: "same-origin",
          cache: "no-store",
          headers: { Accept: "text/event-stream" },
          signal,
        });
      } catch (error) {
        if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
        if (!(error instanceof TypeError)) throw error;
        await delay(reconnectDelayMs, signal);
        continue;
      }
      if (!response.ok) {
        const error = await eventStreamError(response, "GET Agent events");
        // An invalid/expired cursor must recover from a fresh snapshot rather
        // than retrying the same cursor forever.
        if (error.status === 400) {
          options.onSnapshotRequired();
          return;
        }
        // Transient failures (gateway 5xx, rate limits, timeouts) must not drop
        // the delivered cursor: retry the same cursor so no completion event is
        // skipped while a proxy restarts.
        if (isTransientStreamStatus(error.status)) {
          await delay(reconnectDelayMs, signal);
          continue;
        }
        throw error;
      }
      if (!response.body) throw new Error("Agent events response has no body");

      let resync = false;
      let snapshotRequired = false;
      try {
        for await (const frame of parseSSEStream(response.body)) {
          if (frame.event === "snapshot_required") {
            snapshotRequired = true;
            break;
          }
          if (frame.event !== "agent.event") continue;
          let decoded: unknown;
          try {
            decoded = JSON.parse(frame.data);
          } catch {
            continue;
          }
          const event = parseApplicationEvent(decoded);
          if (!event) continue;
          if (frame.id !== String(event.sequence)) continue;
          if (event.sequence <= cursor) continue;
          // Gaps are normal: the journal sequence is global while this stream is
          // filtered to the authenticated owner, so other owners' events are
          // simply absent. Only a non-increasing sequence is a real problem, and
          // that is handled by ignoring it.
          cursor = event.sequence;
          options.onEvent(event);
          options.onCursor?.(cursor);
        }
      } catch (error) {
        if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
        if (!(error instanceof TypeError)) throw error;
        resync = true;
      }

      if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
      if (snapshotRequired) {
        options.onSnapshotRequired();
        return;
      }
      await delay(reconnectDelayMs, signal);
      if (resync) continue;
    }
    throw new DOMException("Aborted", "AbortError");
  },

  async watchRun(
    sessionId: string,
    runId: string,
    options: WatchRunOptions,
  ): Promise<AgentRunStatus> {
    const signal = options.signal;
    const reconnectDelayMs = options.reconnectDelayMs ?? 250;
    const maxTransientRetries = 4;
    let lastSequence = options.afterSequence ?? 0;
    let transientFailures = 0;
    const seenEphemeralIds = new Set<string>();

    const retryTransientOrThrow = async (error: unknown): Promise<boolean> => {
      if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
      if (
        error instanceof ApiError &&
        isTransientStreamStatus(error.status) &&
        transientFailures < maxTransientRetries
      ) {
        transientFailures += 1;
        const backoffMs = Math.min(
          reconnectDelayMs * 2 ** (transientFailures - 1),
          4_000,
        );
        const retryAfterMs =
          error.retryAfterSeconds && error.retryAfterSeconds > 0
            ? Math.min(error.retryAfterSeconds * 1000, 5_000)
            : 0;
        await delay(Math.max(backoffMs, retryAfterMs), signal);
        return true;
      }
      throw error;
    };

    while (!signal?.aborted) {
      let sequenceGap = false;
      let streamDisconnected = false;
      const eventsUrl = `/api/v2/agent/sessions/${pathSegment(sessionId)}/runs/${pathSegment(runId)}/events?after=${lastSequence}`;
      let response: Response | null = null;
      try {
        response = await fetch(eventsUrl, {
          method: "GET",
          credentials: "same-origin",
          cache: "no-store",
          headers: { Accept: "text/event-stream" },
          signal,
        });
      } catch (error) {
        if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
        if (!(error instanceof TypeError)) throw error;
        streamDisconnected = true;
      }
      if (streamDisconnected) {
        if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
        let status: AgentRunStatus;
        try {
          status = await this.getRunStatus(sessionId, runId, signal);
        } catch (error) {
          if (await retryTransientOrThrow(error)) continue;
          throw error;
        }
        transientFailures = 0;
        if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
        options.onStatus?.(status);
        if (isTerminal(status.status)) return status;
        await delay(reconnectDelayMs, signal);
        continue;
      }
      if (!response)
        throw new Error("Agent events request returned no response");
      if (!response.ok) {
        const error = await eventStreamError(response, "GET Agent events");
        if (await retryTransientOrThrow(error)) continue;
        throw error;
      }
      if (!response.body) throw new Error("Agent events response has no body");
      transientFailures = 0;

      try {
        for await (const frame of parseSSEStream(response.body)) {
          if (frame.event !== "run.event") continue;
          let decoded: unknown;
          try {
            decoded = JSON.parse(frame.data);
          } catch {
            continue;
          }
          const event = parseEnvelope(decoded);
          if (!event || event.run_id !== runId) continue;

          if (event.sequence === null) {
            if (frame.id !== null || seenEphemeralIds.has(event.event_id))
              continue;
            seenEphemeralIds.add(event.event_id);
            if (seenEphemeralIds.size > 4096) {
              const oldest = seenEphemeralIds.values().next().value;
              if (oldest) seenEphemeralIds.delete(oldest);
            }
            options.onEvent(event);
            continue;
          }
          if (
            frame.id !== String(event.sequence) ||
            event.sequence <= lastSequence
          )
            continue;
          if (event.sequence > lastSequence + 1) {
            sequenceGap = true;
            break;
          }
          lastSequence = event.sequence;
          options.onEvent(event);
        }
      } catch (error) {
        if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
        if (!(error instanceof TypeError)) throw error;
      }

      if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
      if (sequenceGap) continue;

      let status: AgentRunStatus;
      try {
        status = await this.getRunStatus(sessionId, runId, signal);
      } catch (error) {
        if (await retryTransientOrThrow(error)) continue;
        throw error;
      }
      transientFailures = 0;
      if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
      options.onStatus?.(status);
      if (isTerminal(status.status)) return status;
      await delay(reconnectDelayMs, signal);
    }
    throw new DOMException("Aborted", "AbortError");
  },
};
