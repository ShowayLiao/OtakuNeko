/**
 * Standalone Agent application-layer calls: one-shot Infer purposes and the
 * background media-summary tool task.
 *
 * Infer is the "fixed purpose, single model call, no chat history" mode: every
 * entrypoint runs exactly one attempt, never retries automatically, and derives
 * the BYOK model target from the shared resolver. The provider key is sent only
 * as `X-Model-Credential` on the exact POST paths the same-origin proxy allows,
 * and never appears in a URL, a body, storage or an error string. The task
 * status read is a plain login-cookie GET; it carries no credential.
 */

import { ApiError, request, type RequestOptions } from "@/services/v2/http";
import { resolveAgentModelTarget } from "./modelTarget";
import { isManagedTrialModelTarget, type AgentModelTarget } from "./client";

export type AssistPurpose =
  | "media.review.generate"
  | "media.description.translate"
  | "media.preferences.analyze";

export interface MediaReviewOutput {
  review: string;
}

export interface MediaTranslationOutput {
  translation: string;
  truncated?: true;
}

export type MediaPreferenceMatchLevel = "high" | "medium" | "low";
export type MediaPreferenceEvidence = "sufficient" | "insufficient";

export interface MediaPreferenceOutput {
  summary: string;
  match_level: MediaPreferenceMatchLevel;
  matched_preferences: string[];
  potential_mismatches: string[];
  evidence_sufficiency: MediaPreferenceEvidence;
}

/** Input/output contract per purpose, used to type the generic entrypoint. */
export interface AssistPurposeContract {
  "media.review.generate": {
    input: { media_id: string; style?: string };
    output: MediaReviewOutput;
  };
  "media.description.translate": {
    input: { media_id: string };
    output: MediaTranslationOutput;
  };
  "media.preferences.analyze": {
    input: { media_id: string };
    output: MediaPreferenceOutput;
  };
}

export type AssistPurposeInput<P extends AssistPurpose> =
  AssistPurposeContract[P]["input"];

export type AssistPurposeOutput<P extends AssistPurpose> =
  AssistPurposeContract[P]["output"];

/** Committed result of one inference attempt (or a safe replay of one). */
export interface AgentInference<P extends AssistPurpose> {
  schema_version: "1.0";
  invocation_id: string;
  output: AssistPurposeOutput<P>;
  usage?: Record<string, unknown>;
}

export type MediaSummaryTaskState =
  | "queued"
  | "running"
  | "succeeded"
  | "failed"
  | "cancelled"
  | "timed_out"
  | "interrupted";

/** A durable Task Query accepted for background execution. */
export interface MediaSummaryTaskAccepted {
  schema_version: "1.0";
  task_id: string;
  status: MediaSummaryTaskState;
  run_id?: string;
  status_url: string;
}

/** Current projection of a media-summary task; `output` only exists on success. */
export interface MediaSummaryTaskStatus {
  schema_version: "1.0";
  task_id: string;
  status: MediaSummaryTaskState;
  run_id?: string;
  output?: { summary: string };
  safe_error_code?: string;
}

export interface MediaAssistRequestOptions {
  /**
   * Explicit user regenerate passes a new key; omitting it lets the transport
   * mint one for this single attempt. A lost response is never retried here.
   */
  idempotencyKey?: string;
  signal?: AbortSignal;
}

export interface GetMediaSummaryTaskOptions {
  signal?: AbortSignal;
}

const MEDIA_SUMMARY_TOOL_CAPABILITY_IDS = ["otakuneko.media_get_detail"] as const;

const TASK_STATES: ReadonlySet<string> = new Set<MediaSummaryTaskState>([
  "queued",
  "running",
  "succeeded",
  "failed",
  "cancelled",
  "timed_out",
  "interrupted",
]);

const MATCH_LEVELS: ReadonlySet<string> = new Set<MediaPreferenceMatchLevel>([
  "high",
  "medium",
  "low",
]);

const EVIDENCE_LEVELS: ReadonlySet<string> = new Set<MediaPreferenceEvidence>([
  "sufficient",
  "insufficient",
]);

/** Error codes the assist UI is allowed to surface to the user. */
const SAFE_ASSIST_ERROR_CODES = new Set([
  "agent_model_unavailable",
  "agent_unavailable",
  "authentication_required",
  "backend_unavailable",
  "conflict",
  "csrf_rejected",
  "idempotency_conflict",
  "idempotency_in_progress",
  "invalid_request",
  "media_not_found",
  "media_unavailable",
  "model_credential_rejected",
  "model_error",
  "model_not_available",
  "model_output_invalid",
  "model_output_truncated",
  "model_target_unauthorized",
  "model_timeout",
  "model_unavailable",
  "not_found",
  "provider_authentication_failed",
  "provider_network_failed",
  "provider_unavailable",
  "reasoning_invalid",
  "reasoning_unsupported",
  "secure_transport_required",
  "tool_scope_invalid",
  "trial_account_suspended",
  "trial_ledger_unavailable",
  "trial_not_bound",
  "trial_profile_unavailable",
  "trial_quota_exhausted",
  "trial_service_disabled",
  "trial_service_paused",
  "unauthenticated",
  "unexpected_tool_proposal",
]);

const ASSIST_PURPOSE_LABELS: Record<AssistPurpose, string> = {
  "media.review.generate": "Agent media review",
  "media.description.translate": "Agent media translation",
  "media.preferences.analyze": "Agent media preference analysis",
};

/**
 * A 409 `idempotency_in_progress` answer: the same key is still running, so the
 * caller should not start another attempt. The id is kept for diagnostics.
 */
export class AgentInferenceInProgressError extends Error {
  readonly status = 409;
  readonly code = "idempotency_in_progress";
  readonly invocationId: string | null;

  constructor(invocationId: string | null) {
    super("Agent inference is still running");
    this.name = "AgentInferenceInProgressError";
    this.invocationId = invocationId;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Mirrors the credential guard used for Agent model commands: the key never
 * leaves the browser over a non-HTTPS page and must be printable ASCII.
 */
function requireModelCredential(value: string, label: string): string {
  const credential = value.trim();
  if (!credential) {
    throw new ApiError(401, "authentication_required", label);
  }
  if (globalThis.location?.protocol !== "https:") {
    throw new ApiError(403, "secure_transport_required", label);
  }
  if (!/^[!-~]+$/.test(credential)) {
    throw new ApiError(400, "provider_authentication_failed", label);
  }
  return credential;
}

function mapAssistError(
  error: unknown,
  label: string,
  signal: AbortSignal | undefined,
): never {
  if (signal?.aborted) {
    throw new DOMException("Aborted", "AbortError");
  }
  if (error instanceof ApiError) {
    if (error.code === "idempotency_in_progress") {
      const invocationId = error.details?.invocation_id;
      throw new AgentInferenceInProgressError(
        typeof invocationId === "string" && invocationId ? invocationId : null,
      );
    }
    const code = SAFE_ASSIST_ERROR_CODES.has(error.code) ? error.code : "http_error";
    throw new ApiError(error.status, code, label);
  }
  throw new Error(`${label} could not be confirmed`);
}

/** The contract's model descriptor; unknown client-side extras are not sent. */
function modelDescriptor(
  model: AgentModelTarget,
): { mode: "managed_trial" } | { name: string; endpoint: string } {
  if (isManagedTrialModelTarget(model)) {
    return { mode: "managed_trial" };
  }
  return { name: model.name, endpoint: model.endpoint };
}

/** POST helper: validates upstream errors, never retries an unsafe attempt. */
async function postAssist(
  path: string,
  label: string,
  model: AgentModelTarget,
  modelCredential: string | null,
  options: Pick<RequestOptions, "body" | "idempotencyKey" | "signal">,
): Promise<unknown> {
  const managedTrial = isManagedTrialModelTarget(model);
  const headers = managedTrial
    ? undefined
    : { "X-Model-Credential": requireModelCredential(modelCredential ?? "", label) };
  try {
    return await request<unknown>(path, {
      ...options,
      method: "POST",
      headers,
      redirect: "error",
    });
  } catch (error) {
    mapAssistError(error, label, options.signal);
  }
}

function assistIdempotencyKey(value: string | undefined): string | undefined {
  const trimmed = value?.trim();
  return trimmed ? trimmed : undefined;
}

function requiredString(value: unknown, label: string): string {
  if (typeof value !== "string" || !value) {
    throw new Error(label);
  }
  return value;
}

function parseReviewOutput(output: unknown): MediaReviewOutput {
  const invalid = "Agent media review response is invalid";
  if (!isRecord(output)) throw new Error(invalid);
  return { review: requiredString(output.review, invalid) };
}

function parseTranslationOutput(output: unknown): MediaTranslationOutput {
  const invalid = "Agent media translation response is invalid";
  if (!isRecord(output)) throw new Error(invalid);
  const result: MediaTranslationOutput = {
    translation: requiredString(output.translation, invalid),
  };
  if (output.truncated !== undefined) {
    if (output.truncated !== true) throw new Error(invalid);
    result.truncated = true;
  }
  return result;
}

function parseStringList(value: unknown, label: string): string[] {
  if (!Array.isArray(value) || value.some((item) => typeof item !== "string")) {
    throw new Error(label);
  }
  return value as string[];
}

function parsePreferenceOutput(output: unknown): MediaPreferenceOutput {
  const invalid = "Agent media preference response is invalid";
  if (!isRecord(output)) throw new Error(invalid);
  const matchLevel = output.match_level;
  if (typeof matchLevel !== "string" || !MATCH_LEVELS.has(matchLevel)) {
    throw new Error(invalid);
  }
  const evidence = output.evidence_sufficiency;
  if (typeof evidence !== "string" || !EVIDENCE_LEVELS.has(evidence)) {
    throw new Error(invalid);
  }
  return {
    summary: requiredString(output.summary, invalid),
    match_level: matchLevel as MediaPreferenceMatchLevel,
    matched_preferences: parseStringList(output.matched_preferences, invalid),
    potential_mismatches: parseStringList(output.potential_mismatches, invalid),
    evidence_sufficiency: evidence as MediaPreferenceEvidence,
  };
}

const PURPOSE_PARSERS: {
  [P in AssistPurpose]: (output: unknown) => AssistPurposeOutput<P>;
} = {
  "media.review.generate": parseReviewOutput,
  "media.description.translate": parseTranslationOutput,
  "media.preferences.analyze": parsePreferenceOutput,
};

function parseInferenceEnvelope<P extends AssistPurpose>(
  value: unknown,
  purpose: P,
): AgentInference<P> {
  const invalid = `${ASSIST_PURPOSE_LABELS[purpose]} response is invalid`;
  if (!isRecord(value) || value.schema_version !== "1.0") {
    throw new Error(invalid);
  }
  const invocationId = requiredString(value.invocation_id, invalid);
  const output = PURPOSE_PARSERS[purpose](value.output);
  const result: AgentInference<P> = {
    schema_version: "1.0",
    invocation_id: invocationId,
    output,
  };
  if (isRecord(value.usage)) result.usage = value.usage;
  return result;
}

async function inferWithPurpose<P extends AssistPurpose>(
  purpose: P,
  input: AssistPurposeInput<P>,
  options: MediaAssistRequestOptions,
): Promise<AgentInference<P>> {
  const label = ASSIST_PURPOSE_LABELS[purpose];
  const resolved = resolveAgentModelTarget();
  if (!resolved.ok) throw resolved.error;
  const body = await postAssist(
    "/agent/infer",
    label,
    resolved.target.model,
    resolved.target.credential,
    {
      idempotencyKey: assistIdempotencyKey(options.idempotencyKey),
      signal: options.signal,
      body: {
        schema_version: "1.0",
        purpose,
        input,
        model: modelDescriptor(resolved.target.model),
        ...(!isManagedTrialModelTarget(resolved.target.model) && resolved.target.reasoning
          ? { reasoning: resolved.target.reasoning }
          : {}),
      },
    },
  );
  return parseInferenceEnvelope(body, purpose);
}

function parseTaskState(value: unknown): MediaSummaryTaskState {
  if (typeof value !== "string" || !TASK_STATES.has(value)) {
    throw new Error("Agent media summary task response is invalid");
  }
  return value as MediaSummaryTaskState;
}

function parseOptionalString(
  record: Record<string, unknown>,
  key: string,
  label: string,
): string | undefined {
  const value = record[key];
  if (value === undefined) return undefined;
  if (typeof value !== "string" || !value) {
    throw new Error(label);
  }
  return value;
}

function parseTaskAccepted(value: unknown): MediaSummaryTaskAccepted {
  const invalid = "Agent media summary task response is invalid";
  if (!isRecord(value) || value.schema_version !== "1.0") {
    throw new Error(invalid);
  }
  const taskId = parseOptionalString(value, "task_id", invalid);
  const statusUrl = parseOptionalString(value, "status_url", invalid);
  if (!taskId || !statusUrl) throw new Error(invalid);
  const result: MediaSummaryTaskAccepted = {
    schema_version: "1.0",
    task_id: taskId,
    status: parseTaskState(value.status),
    status_url: statusUrl,
  };
  const runId = parseOptionalString(value, "run_id", invalid);
  if (runId) result.run_id = runId;
  return result;
}

function parseTaskStatus(value: unknown): MediaSummaryTaskStatus {
  const invalid = "Agent media summary task response is invalid";
  if (!isRecord(value) || value.schema_version !== "1.0") {
    throw new Error(invalid);
  }
  const taskId = parseOptionalString(value, "task_id", invalid);
  if (!taskId) throw new Error(invalid);
  const result: MediaSummaryTaskStatus = {
    schema_version: "1.0",
    task_id: taskId,
    status: parseTaskState(value.status),
  };
  const runId = parseOptionalString(value, "run_id", invalid);
  if (runId) result.run_id = runId;
  const output = value.output;
  if (output !== undefined) {
    if (!isRecord(output) || typeof output.summary !== "string") {
      throw new Error(invalid);
    }
    result.output = { summary: output.summary };
  }
  const safeErrorCode = parseOptionalString(value, "safe_error_code", invalid);
  if (safeErrorCode) result.safe_error_code = safeErrorCode;
  return result;
}

function taskPathSegment(taskId: string): string {
  if (!taskId || taskId === "." || taskId === ".." || /[/\\]/.test(taskId)) {
    throw new ApiError(400, "invalid_request", "Agent media summary task status");
  }
  return encodeURIComponent(taskId);
}

export const mediaAssistClient = {
  /**
   * Runs one infer attempt for one purpose. There is no transport retry: an
   * unknown outcome must be resolved by the caller with a new idempotency key
   * (explicit regenerate), and a replayed key returns the recorded result.
   */
  async inferPurpose<P extends AssistPurpose>(
    purpose: P,
    input: AssistPurposeInput<P>,
    options: MediaAssistRequestOptions = {},
  ): Promise<AgentInference<P>> {
    return inferWithPurpose(purpose, input, options);
  },

  /** 作品点评: one review inference attempt. */
  async inferMediaReview(
    mediaId: string,
    style?: string,
    options: MediaAssistRequestOptions = {},
  ): Promise<AgentInference<"media.review.generate">> {
    const styleHint = style?.trim();
    return inferWithPurpose(
      "media.review.generate",
      { media_id: mediaId, ...(styleHint ? { style: styleHint } : {}) },
      options,
    );
  },

  /** 简介翻译: translates the stored media description into Chinese. */
  async inferMediaTranslation(
    mediaId: string,
    options: MediaAssistRequestOptions = {},
  ): Promise<AgentInference<"media.description.translate">> {
    return inferWithPurpose(
      "media.description.translate",
      { media_id: mediaId },
      options,
    );
  },

  /** 偏好分析: structured preference match for the current media. */
  async analyzeMediaPreference(
    mediaId: string,
    options: MediaAssistRequestOptions = {},
  ): Promise<AgentInference<"media.preferences.analyze">> {
    return inferWithPurpose("media.preferences.analyze", { media_id: mediaId }, options);
  },

  /** Submits a durable background media-summary task; returns its initial status. */
  async submitMediaSummaryTask(
    mediaId: string,
    options: MediaAssistRequestOptions = {},
  ): Promise<MediaSummaryTaskAccepted> {
    const resolved = resolveAgentModelTarget();
    if (!resolved.ok) throw resolved.error;
    const body = await postAssist(
      "/agent/tasks",
      "Agent media summary task",
      resolved.target.model,
      resolved.target.credential,
      {
        idempotencyKey: assistIdempotencyKey(options.idempotencyKey),
        signal: options.signal,
        body: {
          schema_version: "1.0",
          purpose: "media.summary.gather",
          input: { media_id: mediaId },
          tool_capability_ids: [...MEDIA_SUMMARY_TOOL_CAPABILITY_IDS],
          model: modelDescriptor(resolved.target.model),
          ...(!isManagedTrialModelTarget(resolved.target.model) && resolved.target.reasoning
            ? { reasoning: resolved.target.reasoning }
            : {}),
        },
      },
    );
    return parseTaskAccepted(body);
  },

  /**
   * Reads the current task projection. This is the login-cookie GET: no model
   * credential is attached, and unknown or other-user tasks answer a uniform
   * `404 not_found`.
   */
  async getMediaSummaryTask(
    taskId: string,
    options: GetMediaSummaryTaskOptions = {},
  ): Promise<MediaSummaryTaskStatus> {
    const label = "Agent media summary task status";
    const path = `/agent/tasks/${taskPathSegment(taskId)}`;
    let body: unknown;
    try {
      body = await request<unknown>(path, { signal: options.signal });
    } catch (error) {
      mapAssistError(error, label, options.signal);
    }
    return parseTaskStatus(body);
  },
};
