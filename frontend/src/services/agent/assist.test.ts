import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";

import { ApiError } from "@/services/v2/http";
import { useApiStore, type ProviderConfig } from "@/store/useApiStore";
import { useChatModelStore } from "@/store/useChatModelStore";
import {
  AgentInferenceInProgressError,
  mediaAssistClient,
} from "./assist";

const MODEL_ID = "gpt-4.1-mini";
const ENDPOINT = "https://api.example.test/v1/chat/completions";
const CREDENTIAL = "sk-test-credential-value";
const MEDIA_ID = "media-1";

const BASE_CONFIG = useApiStore.getState().config;

function providerConfig(overrides: Partial<ProviderConfig> = {}): ProviderConfig {
  return {
    ...BASE_CONFIG.openai,
    enabled: true,
    apiKey: CREDENTIAL,
    endpoint: ENDPOINT,
    ...overrides,
  };
}

let fetchMock: Mock;

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function errorResponse(status: number, error: unknown): Response {
  return new Response(JSON.stringify({ error }), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function lastInit(): RequestInit {
  const call = fetchMock.mock.calls[fetchMock.mock.calls.length - 1];
  return call?.[1] as RequestInit;
}

function lastUrl(): string {
  const call = fetchMock.mock.calls[fetchMock.mock.calls.length - 1];
  return String(call?.[0]);
}

function headersOf(init: RequestInit): Record<string, string> {
  return (init.headers ?? {}) as Record<string, string>;
}

function bodyOf(init: RequestInit): Record<string, unknown> {
  return JSON.parse(String(init.body)) as Record<string, unknown>;
}

function inferenceBody(output: Record<string, unknown>, invocationId = "inv-1") {
  return {
    schema_version: "1.0",
    invocation_id: invocationId,
    output,
    usage: { total_tokens: 42 },
  };
}

beforeEach(() => {
  vi.stubGlobal("location", { protocol: "https:" });
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
  useChatModelStore.setState({
    selection: { modelId: MODEL_ID, provider: "openai" },
    reasoning: "auto",
    reasoningSelections: ["auto"],
    reasoningStatus: "ready",
  });
  useApiStore.setState({ config: { ...BASE_CONFIG, openai: providerConfig() } });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("inferMediaReview", () => {
  it("posts the frozen Infer contract with BYOK headers", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse(inferenceBody({ review: "值得一看。" })),
    );

    const result = await mediaAssistClient.inferMediaReview(MEDIA_ID, "简要点评", {
      idempotencyKey: "review-1",
    });

    expect(lastUrl()).toBe("/api/v2/agent/infer");
    const init = lastInit();
    expect(init.method).toBe("POST");
    expect(init.credentials).toBe("same-origin");
    expect(init.redirect).toBe("error");
    const headers = headersOf(init);
    expect(headers["X-Model-Credential"]).toBe(CREDENTIAL);
    expect(headers["Idempotency-Key"]).toBe("review-1");
    expect(headers["Content-Type"]).toBe("application/json");
    const body = bodyOf(init);
    expect(body).toEqual({
      schema_version: "1.0",
      purpose: "media.review.generate",
      input: { media_id: MEDIA_ID, style: "简要点评" },
      model: { name: MODEL_ID, endpoint: ENDPOINT },
      reasoning: "auto",
    });
    expect(result.invocation_id).toBe("inv-1");
    expect(result.output.review).toBe("值得一看。");
    expect(result.usage).toEqual({ total_tokens: 42 });
    // The credential must never appear in the body or the URL.
    expect(String(init.body)).not.toContain(CREDENTIAL);
    expect(lastUrl()).not.toContain(CREDENTIAL);
  });

  it("mints one idempotency key and omits an empty style", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(inferenceBody({ review: "ok" })));

    await mediaAssistClient.inferMediaReview(MEDIA_ID, "   ");

    const init = lastInit();
    expect(headersOf(init)["Idempotency-Key"]).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/,
    );
    expect(bodyOf(init).input).toEqual({ media_id: MEDIA_ID });
  });

  it("treats a replayed 200 result as success", async () => {
    const replay = jsonResponse(inferenceBody({ review: "replay" }, "inv-replay"));
    fetchMock.mockResolvedValueOnce(replay);

    const result = await mediaAssistClient.inferMediaReview(MEDIA_ID, undefined, {
      idempotencyKey: "review-replay",
    });

    expect(result.invocation_id).toBe("inv-replay");
    expect(result.output.review).toBe("replay");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("does not retry automatically when the outcome is unknown", async () => {
    fetchMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));

    await expect(
      mediaAssistClient.inferMediaReview(MEDIA_ID, undefined, {
        idempotencyKey: "review-network",
      }),
    ).rejects.toThrow("Agent media review could not be confirmed");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("maps 409 idempotency_in_progress to a typed in-progress error", async () => {
    fetchMock.mockResolvedValueOnce(
      errorResponse(409, {
        code: "idempotency_in_progress",
        invocation_id: "inv-running",
      }),
    );

    const error = await mediaAssistClient
      .inferMediaReview(MEDIA_ID, undefined, { idempotencyKey: "review-busy" })
      .catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(AgentInferenceInProgressError);
    const inProgress = error as AgentInferenceInProgressError;
    expect(inProgress.code).toBe("idempotency_in_progress");
    expect(inProgress.status).toBe(409);
    expect(inProgress.invocationId).toBe("inv-running");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("rejects an insecure page before any network access", async () => {
    vi.stubGlobal("location", { protocol: "http:" });
    fetchMock.mockResolvedValue(jsonResponse(inferenceBody({ review: "ok" })));

    const error = await mediaAssistClient
      .inferMediaReview(MEDIA_ID)
      .catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).code).toBe("secure_transport_required");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("rejects missing credentials before any network access", async () => {
    useChatModelStore.setState({ selection: null });
    fetchMock.mockResolvedValue(jsonResponse(inferenceBody({ review: "ok" })));

    const error = await mediaAssistClient
      .inferMediaReview(MEDIA_ID)
      .catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).code).toBe("authentication_required");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("keeps safe errors typed and free of the credential", async () => {
    fetchMock.mockResolvedValueOnce(errorResponse(404, { code: "media_not_found" }));

    const error = await mediaAssistClient
      .inferMediaReview(MEDIA_ID)
      .catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(404);
    expect((error as ApiError).code).toBe("media_not_found");
    expect((error as Error).message).toContain("media_not_found");
    expect((error as Error).message).not.toContain(CREDENTIAL);
  });

  it("normalizes unknown upstream codes to http_error", async () => {
    fetchMock.mockResolvedValueOnce(errorResponse(418, { code: "surprise" }));

    const error = await mediaAssistClient
      .inferMediaReview(MEDIA_ID)
      .catch((caught: unknown) => caught);

    expect((error as ApiError).code).toBe("http_error");
  });

  it("rejects a malformed review payload", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(inferenceBody({ review: 42 })));

    await expect(mediaAssistClient.inferMediaReview(MEDIA_ID)).rejects.toThrow(
      "Agent media review response is invalid",
    );
  });

  it("never issues a GET request for inference", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(inferenceBody({ review: "ok" })));

    await mediaAssistClient.inferMediaReview(MEDIA_ID);

    expect(lastInit().method).toBe("POST");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});

describe("inferMediaTranslation", () => {
  it("translates the description and reports truncation", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse(
        inferenceBody({ translation: "译文内容", truncated: true }, "inv-tr"),
      ),
    );

    const result = await mediaAssistClient.inferMediaTranslation(MEDIA_ID, {
      idempotencyKey: "translate-1",
    });

    expect(bodyOf(lastInit())).toMatchObject({
      purpose: "media.description.translate",
      input: { media_id: MEDIA_ID },
    });
    expect(lastUrl()).toBe("/api/v2/agent/infer");
    expect(result.output).toEqual({ translation: "译文内容", truncated: true });
  });

  it("does not accept arbitrary truncated values", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse(inferenceBody({ translation: "x", truncated: false })),
    );

    await expect(
      mediaAssistClient.inferMediaTranslation(MEDIA_ID),
    ).rejects.toThrow("Agent media translation response is invalid");
  });
});

describe("analyzeMediaPreference", () => {
  const output = {
    summary: "整体契合。",
    match_level: "high",
    matched_preferences: ["喜欢悬疑"],
    potential_mismatches: ["节奏偏慢"],
    evidence_sufficiency: "sufficient",
  };

  it("parses the structured preference report", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(inferenceBody(output)));

    const result = await mediaAssistClient.analyzeMediaPreference(MEDIA_ID, {
      idempotencyKey: "pref-1",
    });

    expect(bodyOf(lastInit())).toMatchObject({
      purpose: "media.preferences.analyze",
      input: { media_id: MEDIA_ID },
    });
    expect(result.output).toEqual(output);
  });

  it("rejects an unknown match level", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse(inferenceBody({ ...output, match_level: "perfect" })),
    );

    await expect(
      mediaAssistClient.analyzeMediaPreference(MEDIA_ID),
    ).rejects.toThrow("Agent media preference response is invalid");
  });

  it("rejects an unknown evidence sufficiency", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse(inferenceBody({ ...output, evidence_sufficiency: "maybe" })),
    );

    await expect(
      mediaAssistClient.analyzeMediaPreference(MEDIA_ID),
    ).rejects.toThrow("Agent media preference response is invalid");
  });
});

describe("inferPurpose", () => {
  it("forwards the caller's idempotency key for explicit regenerate", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(inferenceBody({ review: "new" })));

    await mediaAssistClient.inferPurpose(
      "media.review.generate",
      { media_id: MEDIA_ID },
      { idempotencyKey: "regenerate-2" },
    );

    expect(headersOf(lastInit())["Idempotency-Key"]).toBe("regenerate-2");
  });
});

describe("media summary task", () => {
  it("submits the tool-scoped background task", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse(
        {
          schema_version: "1.0",
          task_id: "task-1",
          status: "queued",
          run_id: "run-1",
          status_url: "/api/v2/agent/tasks/task-1",
        },
        202,
      ),
    );

    const accepted = await mediaAssistClient.submitMediaSummaryTask(MEDIA_ID, {
      idempotencyKey: "summary-1",
    });

    expect(lastUrl()).toBe("/api/v2/agent/tasks");
    const init = lastInit();
    expect(headersOf(init)["X-Model-Credential"]).toBe(CREDENTIAL);
    expect(headersOf(init)["Idempotency-Key"]).toBe("summary-1");
    expect(bodyOf(init)).toEqual({
      schema_version: "1.0",
      purpose: "media.summary.gather",
      input: { media_id: MEDIA_ID },
      tool_capability_ids: ["otakuneko.media_get_detail"],
      model: { name: MODEL_ID, endpoint: ENDPOINT },
      reasoning: "auto",
    });
    expect(accepted).toEqual({
      schema_version: "1.0",
      task_id: "task-1",
      status: "queued",
      run_id: "run-1",
      status_url: "/api/v2/agent/tasks/task-1",
    });
  });

  it("reads task status with the login cookie only", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        schema_version: "1.0",
        task_id: "task-1",
        status: "succeeded",
        output: { summary: "概要" },
      }),
    );

    const status = await mediaAssistClient.getMediaSummaryTask("task-1");

    expect(lastUrl()).toBe("/api/v2/agent/tasks/task-1");
    const init = lastInit();
    expect(init.method).toBe("GET");
    const headers = headersOf(init);
    expect(headers["X-Model-Credential"]).toBeUndefined();
    expect(headers["Idempotency-Key"]).toBeUndefined();
    expect(status.status).toBe("succeeded");
    expect(status.output).toEqual({ summary: "概要" });
  });

  it("keeps the safe error code of a failed task", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        schema_version: "1.0",
        task_id: "task-1",
        status: "failed",
        safe_error_code: "model_unavailable",
      }),
    );

    const status = await mediaAssistClient.getMediaSummaryTask("task-1");

    expect(status.status).toBe("failed");
    expect(status.safe_error_code).toBe("model_unavailable");
  });

  it("maps an unknown task to the uniform not_found error", async () => {
    fetchMock.mockResolvedValueOnce(errorResponse(404, { code: "not_found" }));

    const error = await mediaAssistClient
      .getMediaSummaryTask("task-404")
      .catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(404);
    expect((error as ApiError).code).toBe("not_found");
  });

  it("rejects unsafe task ids before any network access", async () => {
    const error = await mediaAssistClient
      .getMediaSummaryTask("../admin")
      .catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).code).toBe("invalid_request");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("rejects a malformed task projection", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ schema_version: "1.0", task_id: "task-1", status: "exploded" }),
    );

    await expect(
      mediaAssistClient.getMediaSummaryTask("task-1"),
    ).rejects.toThrow("Agent media summary task response is invalid");
  });
});

describe("ollama credentials", () => {
  it("uses the ollama fallback as the header credential", async () => {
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
    fetchMock.mockResolvedValueOnce(jsonResponse(inferenceBody({ review: "ok" })));

    await mediaAssistClient.inferMediaReview(MEDIA_ID);

    expect(headersOf(lastInit())["X-Model-Credential"]).toBe("ollama");
  });
});
