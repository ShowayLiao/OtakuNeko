/**
 * Shared BYOK model resolver for every AI application mode (Infer, Tasks and
 * Agent Run). It reads the user's current provider settings and chat model
 * selection and returns exactly the descriptor the HTTP contracts accept:
 * model name, endpoint, optional token windows and the reasoning effort.
 *
 * The credential is only returned to callers that put it into the
 * `X-Model-Credential` header of an allowed POST; it is never part of a body,
 * a URL or a log line. Nothing chat-specific (prompt, tools, permission mode)
 * belongs here.
 */

import { ApiError } from "@/services/v2/http";
import { useApiStore, type ProviderConfig } from "@/store/useApiStore";
import {
  useChatModelStore,
  type ReasoningSelection,
} from "@/store/useChatModelStore";
import type { AgentModelTarget } from "./client";

export interface ResolvedAgentModelTarget {
  model: AgentModelTarget;
  credential: string;
  reasoning: ReasoningSelection;
}

export type AgentModelTargetResult =
  | { ok: true; target: ResolvedAgentModelTarget }
  | { ok: false; error: ApiError };

const MODEL_TARGET_LABEL = "Agent model target";

function resolveMaxContextTokens(
  providerConfig: ProviderConfig | undefined,
): number | undefined {
  const value = providerConfig?.contextWindow;
  if (
    typeof value !== "number" ||
    !Number.isInteger(value) ||
    value < 1024 ||
    value > 2_000_000
  ) {
    return undefined;
  }
  return value;
}

function resolveMaxOutputTokens(
  providerConfig: ProviderConfig | undefined,
): number | undefined {
  const value = providerConfig?.maxOutputTokens;
  if (
    typeof value !== "number" ||
    !Number.isInteger(value) ||
    value < 1 ||
    value > 2_000_000
  ) {
    return undefined;
  }
  return value;
}

/**
 * Same fallback the chat uses: an unsupported persisted effort means "auto"
 * instead of silently forwarding a value the current model rejects.
 */
export function resolveAgentReasoningSelection(): ReasoningSelection {
  const state = useChatModelStore.getState();
  if (
    state.reasoningStatus === "ready" &&
    !state.reasoningSelections.includes(state.reasoning)
  ) {
    return "auto";
  }
  return state.reasoning;
}

/**
 * Resolves the selected model into a BYOK request target. Failures are typed
 * `ApiError`s so callers can render or forward the same codes:
 * - 401 `authentication_required`: no model selected or no API key;
 * - 400 `provider_authentication_failed`: the provider has no endpoint.
 */
export function resolveAgentModelTarget(): AgentModelTargetResult {
  const selection = useChatModelStore.getState().selection;
  if (!selection) {
    return {
      ok: false,
      error: new ApiError(401, "authentication_required", MODEL_TARGET_LABEL),
    };
  }
  const config = useApiStore.getState().config;
  const providerConfig = config[selection.provider as keyof typeof config];
  const apiKey = providerConfig?.apiKey.trim() ?? "";
  const endpoint = providerConfig?.endpoint?.trim() ?? "";
  // Ollama has no API key: the header still needs a printable placeholder.
  const credential = selection.provider === "ollama" ? apiKey || "ollama" : apiKey;
  if (!credential) {
    return {
      ok: false,
      error: new ApiError(401, "authentication_required", MODEL_TARGET_LABEL),
    };
  }
  if (!endpoint) {
    return {
      ok: false,
      error: new ApiError(
        400,
        "provider_authentication_failed",
        MODEL_TARGET_LABEL,
      ),
    };
  }
  return {
    ok: true,
    target: {
      model: {
        name: selection.modelId,
        endpoint,
        max_context_tokens: resolveMaxContextTokens(providerConfig),
        max_output_tokens: resolveMaxOutputTokens(providerConfig),
      },
      credential,
      reasoning: resolveAgentReasoningSelection(),
    },
  };
}

/** Short, provider-agnostic message for inline AI panels. */
export function agentModelTargetErrorMessage(error: ApiError): string {
  if (error.code === "authentication_required") {
    return "请先在 API 设置中选择模型并填写 API Key。";
  }
  if (error.code === "provider_authentication_failed") {
    return "请先在 API 设置中填写该服务商的 Endpoint。";
  }
  return "模型配置不可用，请到 API 设置中检查。";
}
