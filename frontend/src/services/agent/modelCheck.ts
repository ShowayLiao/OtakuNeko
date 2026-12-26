"use client";

import { ApiError, request } from "@/services/v2/http";
import type { ReasoningSelection } from "@/store/useChatModelStore";

export interface ByokAgentModelTarget {
  name: string;
  endpoint: string;
  max_context_tokens?: number;
  max_output_tokens?: number;
}

export interface ManagedTrialModelTarget {
  mode: "managed_trial";
}

export type AgentModelTarget = ByokAgentModelTarget | ManagedTrialModelTarget;

export function isManagedTrialModelTarget(
  model: AgentModelTarget,
): model is ManagedTrialModelTarget {
  return "mode" in model && model.mode === "managed_trial";
}

interface ModelCheckResponse {
  schema_version: "1.0";
  status: "ok";
}

export interface AgentReasoningCapabilities {
  supported: boolean;
  selections: ReasoningSelection[];
  default: ReasoningSelection;
}

export interface BackgroundModelAuthorizationStatus {
  schema_version: "1.0";
  authorized: boolean;
}

const REASONING_SELECTIONS: readonly ReasoningSelection[] = [
  "off",
  "auto",
  "low",
  "high",
  "max",
];

/** Error codes the settings dialog is allowed to surface to the user. */
const SAFE_MODEL_CHECK_ERROR_CODES = new Set([
  "provider_authentication_failed",
  "model_not_available",
  "provider_network_failed",
  "provider_unavailable",
  "secure_transport_required",
  "authentication_required",
  "trial_service_disabled",
  "trial_service_paused",
  "trial_not_bound",
  "trial_quota_exhausted",
  "trial_global_budget_exhausted",
  "trial_account_suspended",
  "trial_code_revoked",
  "trial_profile_unavailable",
  "trial_ledger_unavailable",
]);

/**
 * Verifies that the selected provider key can call the selected model.
 *
 * Mirrors the credential guard used for Agent model commands: the key never
 * leaves the browser over a non-HTTPS page, must be printable ASCII, and is
 * only sent in the `X-Model-Credential` header. Unknown upstream error codes
 * collapse to `http_error` so provider payloads cannot leak through.
 */
export async function checkModelConnection(
  model: AgentModelTarget,
  modelCredential: string | null,
  signal?: AbortSignal,
): Promise<ModelCheckResponse> {
  const managedTrial = isManagedTrialModelTarget(model);
  let headers: Record<string, string> | undefined;
  if (!managedTrial) {
    const credential = (modelCredential ?? "").trim();
    if (!credential) {
      throw new ApiError(401, "authentication_required", "Agent model check");
    }
    if (globalThis.location?.protocol !== "https:") {
      throw new ApiError(403, "secure_transport_required", "Agent model check");
    }
    if (!/^[!-~]+$/.test(credential)) {
      throw new ApiError(
        400,
        "provider_authentication_failed",
        "Agent model check",
      );
    }
    headers = { "X-Model-Credential": credential };
  }

  try {
    return await request<ModelCheckResponse>("/agent/models/check", {
      method: "POST",
      headers,
      body: { schema_version: "1.0", model },
      redirect: "error",
      signal,
    });
  } catch (error) {
    if (signal?.aborted) {
      throw new DOMException("Aborted", "AbortError");
    }
    if (error instanceof ApiError) {
      const code = SAFE_MODEL_CHECK_ERROR_CODES.has(error.code)
        ? error.code
        : "http_error";
      throw new ApiError(error.status, code, "Agent model check");
    }
    throw new Error("Agent model check could not be confirmed");
  }
}

function parseReasoningSelection(value: unknown): ReasoningSelection | null {
  return typeof value === "string" &&
    (REASONING_SELECTIONS as readonly string[]).includes(value)
    ? (value as ReasoningSelection)
    : null;
}

/**
 * Reads the reasoning effort levels the selected model can honour.
 *
 * The endpoint only reports capability metadata, so no provider credential is
 * sent. Unknown or unparsable answers fall back to "auto only", which hides the
 * composer control instead of offering levels the model cannot run.
 */
export async function getModelReasoningCapabilities(
  model: AgentModelTarget,
  signal?: AbortSignal,
): Promise<AgentReasoningCapabilities> {
  const body: unknown = await request<unknown>("/agent/models/capabilities", {
    method: "POST",
    body: { schema_version: "1.0", model },
    redirect: "error",
    signal,
  });
  if (typeof body !== "object" || body === null) {
    throw new Error("Agent model capabilities response is invalid");
  }
  const reasoning = (body as { reasoning?: unknown }).reasoning;
  if (typeof reasoning !== "object" || reasoning === null) {
    throw new Error("Agent model capabilities response is invalid");
  }
  const record = reasoning as Record<string, unknown>;
  const selections = Array.isArray(record.selections)
    ? record.selections
        .map(parseReasoningSelection)
        .filter((value): value is ReasoningSelection => value !== null)
    : [];
  const fallback = parseReasoningSelection(record.default) ?? "auto";
  return {
    supported: record.supported === true && selections.length > 1,
    selections: record.supported === true ? selections : ["auto"],
    default: fallback,
  };
}

/** The browser sends the configured key only when the user explicitly authorizes background use. */
export async function authorizeBackgroundModel(
  model: AgentModelTarget,
  modelCredential: string,
  reasoning: ReasoningSelection,
): Promise<BackgroundModelAuthorizationStatus> {
  const credential = modelCredential.trim();
  if (!credential) {
    throw new ApiError(
      401,
      "authentication_required",
      "Background model authorization",
    );
  }
  if (globalThis.location?.protocol !== "https:") {
    throw new ApiError(
      403,
      "secure_transport_required",
      "Background model authorization",
    );
  }
  if (!/^[!-~]+$/.test(credential)) {
    throw new ApiError(
      400,
      "provider_authentication_failed",
      "Background model authorization",
    );
  }
  return request<BackgroundModelAuthorizationStatus>(
    "/agent/background-model/authorization",
    {
      method: "POST",
      headers: { "X-Model-Credential": credential },
      body: { schema_version: "1.0", model, reasoning },
      redirect: "error",
    },
  );
}

export function getBackgroundModelAuthorization(): Promise<BackgroundModelAuthorizationStatus> {
  return request<BackgroundModelAuthorizationStatus>(
    "/agent/background-model/authorization",
    { redirect: "error" },
  );
}

export function revokeBackgroundModelAuthorization(): Promise<BackgroundModelAuthorizationStatus> {
  return request<BackgroundModelAuthorizationStatus>(
    "/agent/background-model/authorization",
    { method: "DELETE", redirect: "error" },
  );
}
