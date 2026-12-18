import { beforeEach, describe, expect, it } from "vitest";

import { ApiError } from "@/services/v2/http";
import {
  agentModelTargetErrorMessage,
  resolveAgentModelTarget,
  resolveAgentReasoningSelection,
} from "./modelTarget";
import { useApiStore, type ProviderConfig } from "@/store/useApiStore";
import { useChatModelStore } from "@/store/useChatModelStore";

const MODEL_ID = "gpt-4.1-mini";
const ENDPOINT = "https://api.example.test/v1/chat/completions";
const CREDENTIAL = "sk-test-credential-value";

const BASE_CONFIG = useApiStore.getState().config;

function openai(overrides: Partial<ProviderConfig> = {}): ProviderConfig {
  return {
    ...BASE_CONFIG.openai,
    enabled: true,
    apiKey: CREDENTIAL,
    endpoint: ENDPOINT,
    ...overrides,
  };
}

beforeEach(() => {
  useChatModelStore.setState({
    selection: { modelId: MODEL_ID, provider: "openai" },
    reasoning: "auto",
    reasoningSelections: ["auto"],
    reasoningStatus: "ready",
  });
  useApiStore.setState({
    config: { ...BASE_CONFIG, openai: openai() },
  });
});

describe("resolveAgentModelTarget", () => {
  it("returns the descriptor the Infer contract accepts", () => {
    useApiStore.setState({
      config: {
        ...BASE_CONFIG,
        openai: openai({ contextWindow: 128_000, maxOutputTokens: 4096 }),
      },
    });

    const result = resolveAgentModelTarget();

    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.target.credential).toBe(CREDENTIAL);
    expect(result.target.reasoning).toBe("auto");
    expect(result.target.model).toEqual({
      name: MODEL_ID,
      endpoint: ENDPOINT,
      max_context_tokens: 128_000,
      max_output_tokens: 4096,
    });
    // The key is never part of the model descriptor (body) contract.
    expect(Object.keys(result.target.model)).not.toContain("apiKey");
  });

  it("omits token windows the user did not configure or that are invalid", () => {
    useApiStore.setState({
      config: {
        ...BASE_CONFIG,
        openai: openai({ contextWindow: 512, maxOutputTokens: 2_000_001 }),
      },
    });

    const result = resolveAgentModelTarget();

    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.target.model.max_context_tokens).toBeUndefined();
    expect(result.target.model.max_output_tokens).toBeUndefined();
  });

  it("falls back to auto when the persisted effort is unsupported", () => {
    useChatModelStore.setState({
      reasoning: "max",
      reasoningSelections: ["off", "auto"],
      reasoningStatus: "ready",
    });

    expect(resolveAgentReasoningSelection()).toBe("auto");
  });

  it("keeps the selected effort while capability is unknown", () => {
    useChatModelStore.setState({
      reasoning: "high",
      reasoningSelections: [],
      reasoningStatus: "unknown",
    });

    expect(resolveAgentReasoningSelection()).toBe("high");
  });

  it("rejects a missing model selection with authentication_required", () => {
    useChatModelStore.setState({ selection: null });

    const result = resolveAgentModelTarget();

    expect(result.ok).toBe(false);
    if (result.ok) return;
    expect(result.error.status).toBe(401);
    expect(result.error.code).toBe("authentication_required");
  });

  it("rejects a missing API key with authentication_required", () => {
    useApiStore.setState({
      config: { ...BASE_CONFIG, openai: openai({ apiKey: "  " }) },
    });

    const result = resolveAgentModelTarget();

    expect(result.ok).toBe(false);
    if (result.ok) return;
    expect(result.error.status).toBe(401);
    expect(result.error.code).toBe("authentication_required");
  });

  it("rejects a missing endpoint with provider_authentication_failed", () => {
    useApiStore.setState({
      config: { ...BASE_CONFIG, openai: openai({ endpoint: "" }) },
    });

    const result = resolveAgentModelTarget();

    expect(result.ok).toBe(false);
    if (result.ok) return;
    expect(result.error.status).toBe(400);
    expect(result.error.code).toBe("provider_authentication_failed");
  });

  it("uses the ollama fallback credential when no key is configured", () => {
    useChatModelStore.setState({
      selection: { modelId: "qwen3", provider: "ollama" },
    });
    useApiStore.setState({
      config: {
        ...BASE_CONFIG,
        ollama: {
          ...BASE_CONFIG.ollama,
          enabled: true,
          apiKey: "",
          endpoint: "http://127.0.0.1:11434/v1/chat/completions",
        },
      },
    });

    const result = resolveAgentModelTarget();

    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.target.credential).toBe("ollama");
  });

  it("maps resolver failures to actionable UI copy", () => {
    expect(
      agentModelTargetErrorMessage(
        new ApiError(401, "authentication_required", "Agent model target"),
      ),
    ).toBe("请先在 API 设置中选择模型并填写 API Key。");
    expect(
      agentModelTargetErrorMessage(
        new ApiError(400, "provider_authentication_failed", "Agent model target"),
      ),
    ).toBe("请先在 API 设置中填写该服务商的 Endpoint。");
    expect(
      agentModelTargetErrorMessage(new ApiError(400, "unexpected", "Agent model target")),
    ).toBe("模型配置不可用，请到 API 设置中检查。");
  });
});
