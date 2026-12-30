import { afterEach, describe, expect, it, vi } from "vitest";
import { agentClient, webRetrievalConfigErrorMessage } from "./client";
import { ApiError } from "@/services/v2/http";

afterEach(() => vi.unstubAllGlobals());
const modelCredential = "synthetic-model-credential";
const model = {
  name: "deepseek-chat",
  endpoint: "https://api.deepseek.com",
};

describe("Agent browser client", () => {
  it("loads server sessions, including legacy sessions without a known date", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          schema_version: "1.0",
          items: [
            { session_id: "session-new", created_at: "2026-11-18T10:00:00Z" },
            { session_id: "session-legacy", created_at: null },
          ],
          next_cursor: null,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    const controller = new AbortController();

    await expect(agentClient.listSessions(controller.signal)).resolves.toEqual([
      { session_id: "session-new", created_at: "2026-11-18T10:00:00Z" },
      { session_id: "session-legacy", created_at: null },
    ]);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v2/agent/sessions?limit=50",
      expect.objectContaining({
        method: "GET",
        credentials: "same-origin",
        headers: { Accept: "application/json" },
        signal: controller.signal,
      }),
    );
  });

  it("creates a Session with a stable idempotency key and no browser identity fields", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({ schema_version: "1.0", session_id: "session-1" }),
        {
          status: 201,
          headers: { "Content-Type": "application/json" },
        },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    await expect(
      agentClient.createSession("create-session-1"),
    ).resolves.toEqual({
      schema_version: "1.0",
      session_id: "session-1",
    });
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(init.credentials).toBe("same-origin");
    expect(init.headers).toMatchObject({
      "Content-Type": "application/json",
      "Idempotency-Key": "create-session-1",
    });
    expect(JSON.parse(String(init.body))).toEqual({});
    expect(init.headers).not.toHaveProperty("Authorization");
    expect(init.headers).not.toHaveProperty("X-Model-Credential");
  });

  it("uses one client request id for both the run body and idempotency header", async () => {
    vi.stubGlobal("location", { protocol: "https:" });
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          schema_version: "1.0",
          session_id: "session-1",
          run_id: "run-1",
          status: "running",
          state_version: 1,
          last_durable_sequence: 1,
        }),
        { status: 202, headers: { "Content-Type": "application/json" } },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    const controller = new AbortController();

    await agentClient.acceptRun("session-1", "hello", "client-request-1", {
      signal: controller.signal,
      modelCredential,
      model,
      permissionMode: "auto",
    });

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v2/agent/sessions/session-1/runs");
    expect(init).toMatchObject({
      method: "POST",
      credentials: "same-origin",
      redirect: "error",
    });
    expect(init.signal).toBe(controller.signal);
    expect(init.headers).toMatchObject({
      "Idempotency-Key": "client-request-1",
      "X-Model-Credential": modelCredential,
    });
    expect(JSON.parse(String(init.body))).toEqual({
      schema_version: "1.0",
      client_request_id: "client-request-1",
      input: { text: "hello" },
      model,
      permission_mode: "auto",
    });
    expect(init.headers).not.toHaveProperty("Authorization");
    expect(url).not.toContain(modelCredential);
    expect(JSON.stringify(init.body)).not.toContain(modelCredential);
    expect(localStorage.getItem("lobe-api-keys-storage")).toBeNull();
  });

  it("freezes the paid web retrieval intent into the top-level Run body", async () => {
    vi.stubGlobal("location", { protocol: "https:" });
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          schema_version: "1.0",
          session_id: "session-1",
          run_id: "run-web",
          status: "running",
          state_version: 1,
          last_durable_sequence: 1,
        }),
        { status: 202, headers: { "Content-Type": "application/json" } },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    await agentClient.acceptRun("session-1", "搜一下", "client-request-web", {
      modelCredential,
      model,
      webRetrieval: { enabled: true },
    });

    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({
      schema_version: "1.0",
      client_request_id: "client-request-web",
      input: { text: "搜一下" },
      model,
      permission_mode: "manual",
      web_retrieval: { enabled: true },
    });
  });

  it("reads the deployment projection without exposing retrieval secrets", async () => {
    const parameters = {
      max_calls_per_run: 5,
      max_fetch_urls_per_run: 4,
      default_search_results: 5,
      search_timeout_seconds: 10,
      fetch_timeout_seconds: 20,
      max_response_bytes: 524288,
    };
    const payload = {
      schema_version: "2.0",
      deployment: {
        available: true,
        unavailable_reason: null,
        feature_enabled: true,
        owner_managed: true,
        configured: true,
        key_configured: true,
        enabled: true,
        paused: false,
        revision: 2,
        updated_at: "2026-12-14T08:00:00Z",
        parameters,
        parameter_limits: {
          max_calls_per_run: { min: 1, max: 8 },
          max_fetch_urls_per_run: { min: 1, max: 4 },
          default_search_results: { min: 1, max: 10 },
          search_timeout_seconds: { min: 1, max: 30 },
          fetch_timeout_seconds: { min: 1, max: 30 },
          max_response_bytes: { min: 1024, max: 1048576 },
        },
        max_calls_per_run: 5,
        max_fetch_urls_per_run: 4,
        max_search_results: 10,
        last_outcome: { status: "succeeded" },
        billed_principal: "deployment-owner",
        estimated_unit_price: "¥0.02/次",
        credential_storage: "encrypted_local",
      },
    };
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(payload), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await expect(agentClient.getWebRetrievalConfig()).resolves.toEqual(payload);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v2/agent/web-retrieval/config",
      expect.objectContaining({
        method: "GET",
        credentials: "same-origin",
      }),
    );
    expect(JSON.stringify(payload)).not.toContain("sk-");
  });

  it("PATCHes the config as JSON with an idempotency key and expected revision", async () => {
    vi.stubGlobal("location", { protocol: "https:" });
    const saved = {
      schema_version: "2.0",
      deployment: {
        available: true,
        unavailable_reason: null,
        feature_enabled: true,
        owner_managed: true,
        configured: true,
        key_configured: true,
        enabled: true,
        paused: false,
        revision: 3,
        updated_at: null,
        parameters: {
          max_calls_per_run: 4,
          max_fetch_urls_per_run: 4,
          default_search_results: 5,
          search_timeout_seconds: 10,
          fetch_timeout_seconds: 20,
          max_response_bytes: 524288,
        },
        parameter_limits: {
          max_calls_per_run: { min: 1, max: 8 },
          max_fetch_urls_per_run: { min: 1, max: 4 },
          default_search_results: { min: 1, max: 10 },
          search_timeout_seconds: { min: 1, max: 30 },
          fetch_timeout_seconds: { min: 1, max: 30 },
          max_response_bytes: { min: 1024, max: 1048576 },
        },
        max_calls_per_run: 4,
        max_fetch_urls_per_run: 4,
        max_search_results: 10,
        last_outcome: null,
        billed_principal: "deployment-owner",
        estimated_unit_price: null,
        credential_storage: "encrypted_local",
      },
    };
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(saved), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await agentClient.updateWebRetrievalConfig(
      {
        expected_revision: 2,
        action: "save",
        parameters: { max_calls_per_run: 4 },
        api_key: "sk-synthetic-test",
      },
      { idempotencyKey: "web-config-1" },
    );

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v2/agent/web-retrieval/config");
    expect(init).toMatchObject({
      method: "PATCH",
      credentials: "same-origin",
      headers: expect.objectContaining({
        "Content-Type": "application/json",
        "Idempotency-Key": "web-config-1",
      }),
    });
    expect(JSON.parse(String(init.body))).toEqual({
      expected_revision: 2,
      action: "save",
      parameters: { max_calls_per_run: 4 },
      api_key: "sk-synthetic-test",
    });
  });

  it("maps a revision conflict to a readable ApiError", async () => {
    vi.stubGlobal("location", { protocol: "https:" });
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          error: {
            code: "revision_mismatch",
            current_revision: 4,
          },
        }),
        { status: 409, headers: { "Content-Type": "application/json" } },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    await expect(
      agentClient.updateWebRetrievalConfig({
        expected_revision: 3,
        action: "save",
        parameters: { max_calls_per_run: 4 },
      }),
    ).rejects.toMatchObject({
      status: 409,
      code: "revision_mismatch",
      currentRevision: 4,
    });
  });

  it("maps config failures to Chinese copy without leaking secrets", () => {
    expect(
      webRetrievalConfigErrorMessage(
        new ApiError(409, "revision_mismatch", "PATCH"),
      ),
    ).toContain("其他页面");
    expect(
      webRetrievalConfigErrorMessage(
        new ApiError(503, "credential_unavailable", "PATCH"),
      ),
    ).toContain("暂时无法保存密钥");
    expect(
      webRetrievalConfigErrorMessage(
        new ApiError(403, "permission_denied", "PATCH"),
      ),
    ).toContain("无权");
    expect(
      webRetrievalConfigErrorMessage(
        new ApiError(403, "web_retrieval_not_authorized", "PATCH"),
      ),
    ).toContain("授权名单");
    expect(webRetrievalConfigErrorMessage(new Error("offline"))).toContain(
      "结果未确认",
    );
    expect(
      webRetrievalConfigErrorMessage(
        new ApiError(400, "invalid_parameters", "PATCH"),
      ),
    ).toContain("参数或密钥格式");
  });

  it("sends ordered structured references with the message input", async () => {
    vi.stubGlobal("location", { protocol: "https:" });
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          schema_version: "1.0",
          session_id: "session-1",
          run_id: "run-structured",
          status: "running",
          state_version: 1,
          last_durable_sequence: 1,
        }),
        { status: 202, headers: { "Content-Type": "application/json" } },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    const references = [
      {
        id: "ref-1",
        type: "media" as const,
        target: { kind: "local" as const, media_id: "media-1" },
        annotation: "重点分析镜头语言。",
      },
      {
        id: "ref-2",
        type: "quote" as const,
        target: {
          message_id: "run-prior:assistant",
          revision_id: "sha256:source-prior",
          selected_text: "🌙",
          range: { start: 1, end: 2 },
        },
      },
    ];

    await agentClient.acceptRun("session-1", "", "client-request-2", {
      modelCredential,
      model,
      references,
    });

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v2/agent/sessions/session-1/runs");
    expect(JSON.parse(String(init.body))).toEqual({
      schema_version: "1.0",
      client_request_id: "client-request-2",
      input: { text: "", references },
      model,
      permission_mode: "manual",
    });
  });

  it("sends versioned cancel, approval, and resume commands with matching idempotency keys", async () => {
    vi.stubGlobal("location", { protocol: "https:" });
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            schema_version: "1.0",
            run_id: "run-1",
            status: "cancelled",
            state_version: 3,
            last_durable_sequence: 2,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ schema_version: "1.0", status: "approved" }),
          {
            status: 200,
            headers: { "Content-Type": "application/json" },
          },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            schema_version: "1.0",
            run_id: "run-1",
            status: "running",
            state_version: 5,
            last_durable_sequence: 4,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);
    const controller = new AbortController();

    await agentClient.cancelRun(
      "session-1",
      "run-1",
      "cancel-command-1",
      2,
      controller.signal,
    );
    await agentClient.approveRun(
      "session-1",
      "run-1",
      "approval-1",
      "approve-command-1",
      3,
      "approve",
      controller.signal,
    );
    await agentClient.resumeRun("session-1", "run-1", "resume-command-1", 4, {
      signal: controller.signal,
      modelCredential,
      model,
    });

    const expected = [
      [
        "/api/v2/agent/sessions/session-1/runs/run-1/cancel",
        "cancel-command-1",
        {
          schema_version: "1.0",
          command_id: "cancel-command-1",
          expected_state_version: 2,
        },
      ],
      [
        "/api/v2/agent/sessions/session-1/runs/run-1/approvals/approval-1",
        "approve-command-1",
        {
          schema_version: "1.0",
          command_id: "approve-command-1",
          expected_state_version: 3,
          decision: "approve",
        },
      ],
      [
        "/api/v2/agent/sessions/session-1/runs/run-1/resume",
        "resume-command-1",
        {
          schema_version: "1.0",
          command_id: "resume-command-1",
          expected_state_version: 4,
          model,
        },
      ],
    ] as const;
    for (const [index, [url, key, body]] of expected.entries()) {
      const [actualUrl, init] = fetchMock.mock.calls[index] as [
        string,
        RequestInit,
      ];
      expect(actualUrl).toBe(url);
      expect(init.method).toBe("POST");
      expect(init.credentials).toBe("same-origin");
      expect(init.signal).toBe(controller.signal);
      expect(init.headers).toMatchObject({ "Idempotency-Key": key });
      expect(JSON.parse(String(init.body))).toEqual(body);
      expect(init.headers).not.toHaveProperty("Authorization");
      expect(new Headers(init.headers).get("X-Model-Credential")).toBe(
        index === 2 ? modelCredential : null,
      );
    }
  });

  it("answers a pending user question with versioned idempotent commands", async () => {
    vi.stubGlobal("location", { protocol: "https:" });
    const runStatus = {
      schema_version: "1.0",
      run_id: "run-1",
      status: "running",
      state_version: 6,
      last_durable_sequence: 5,
    };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            ...runStatus,
            receipt: {
              schema_version: "1.0",
              command_id: "answer-choice-1",
              command_digest: "sha256:" + "0".repeat(64),
              run_id: "run-1",
              question_id: "question-1",
              status: "answered",
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            ...runStatus,
            run_id: "run-2",
            receipt: {
              schema_version: "1.0",
              command_id: "answer-text-1",
              command_digest: "sha256:" + "1".repeat(64),
              run_id: "run-2",
              question_id: "question-2",
              status: "answered",
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);
    const controller = new AbortController();
    const choiceQuestion = {
      question_id: "question-1",
      kind: "choice" as const,
      question: "选一个",
      options: [
        { option_id: "option-a", label: "A" },
        { option_id: "option-b", label: "B" },
      ],
      expires_at: "2026-11-21T00:30:00Z",
    };
    const textQuestion = {
      ...choiceQuestion,
      question_id: "question-2",
      kind: "text" as const,
      options: [],
    };

    const receipt = await agentClient.answerQuestion(
      "session-1",
      "run-1",
      choiceQuestion,
      "answer-choice-1",
      5,
      [{ question_id: "question-1", kind: "choice", option_id: "option-b" }],
      { signal: controller.signal, modelCredential, model },
    );
    await agentClient.answerQuestion(
      "session-1",
      "run-1",
      textQuestion,
      "answer-text-1",
      6,
      [{ question_id: "question-2", kind: "text", text: "千与千寻" }],
      { signal: controller.signal, modelCredential, model },
    );

    expect(receipt.run_id).toBe("run-1");
    expect(receipt.last_durable_sequence).toBe(5);
    expect(receipt.receipt.question_id).toBe("question-1");
    expect(receipt.receipt.status).toBe("answered");

    const [choiceCall, textCall] = fetchMock.mock.calls as [
      [string, RequestInit],
      [string, RequestInit],
    ];
    expect(choiceCall[0]).toBe(
      "/api/v2/agent/sessions/session-1/runs/run-1/questions/question-1/answer",
    );
    expect(choiceCall[1].method).toBe("POST");
    expect(choiceCall[1].headers).toMatchObject({
      "Idempotency-Key": "answer-choice-1",
    });
    expect(new Headers(choiceCall[1].headers).get("X-Model-Credential")).toBe(
      modelCredential,
    );
    expect(JSON.parse(String(choiceCall[1].body))).toEqual({
      schema_version: "1.0",
      command_id: "answer-choice-1",
      expected_state_version: 5,
      answers: [
        {
          question_id: "question-1",
          kind: "choice",
          option_id: "option-b",
        },
      ],
      model,
    });
    expect(textCall[0]).toBe(
      "/api/v2/agent/sessions/session-1/runs/run-1/questions/question-2/answer",
    );
    expect(JSON.parse(String(textCall[1].body))).toEqual({
      schema_version: "1.0",
      command_id: "answer-text-1",
      expected_state_version: 6,
      answers: [
        { question_id: "question-2", kind: "text", text: "千与千寻" },
      ],
      model,
    });
  });

  it("does not retry a Run when the POST outcome is unknown", async () => {
    vi.stubGlobal("location", { protocol: "https:" });
    const fetchMock = vi.fn().mockRejectedValue(new TypeError(modelCredential));
    vi.stubGlobal("fetch", fetchMock);

    await expect(
      agentClient.acceptRun("session-1", "hello", "client-request-unknown", {
        modelCredential,
        model,
      }),
    ).rejects.toThrow("Agent model command could not be confirmed");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("rejects insecure model requests before sending the key", async () => {
    vi.stubGlobal("location", { protocol: "http:" });
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    await expect(
      agentClient.acceptRun("session-1", "hello", "client-request-1", {
        modelCredential,
        model,
      }),
    ).rejects.toMatchObject({ code: "secure_transport_required" });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("rejects a missing key before explicitly resuming a Run", async () => {
    vi.stubGlobal("location", { protocol: "https:" });
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    await expect(
      agentClient.resumeRun("session-1", "run-1", "resume-1", 2, {
        modelCredential: "",
        model,
      }),
    ).rejects.toMatchObject({ code: "authentication_required" });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("does not put a credential echoed in a malformed server error into error text", async () => {
    vi.stubGlobal("location", { protocol: "https:" });
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValue(
          Response.json({ error: { code: modelCredential } }, { status: 500 }),
        ),
    );

    await expect(
      agentClient.acceptRun("session-1", "hello", "client-request-1", {
        modelCredential,
        model,
      }),
    ).rejects.toMatchObject({
      status: 500,
      code: "http_error",
      message: "Agent model command failed with 500 http_error",
    });
  });

  it("preserves the retry delay on a throttled managed trial send", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
      Response.json({ error: { code: "rate_limited" } }, {
        status: 429, headers: { "Retry-After": "17" },
      }),
    ));
    await expect(
      agentClient.acceptRun("session-1", "hello", "client-request-1", {
        modelCredential: null,
        model: { mode: "managed_trial" },
      }),
    ).rejects.toMatchObject({ status: 429, code: "rate_limited", retryAfterSeconds: 17 });
  });

  it("preserves safe model availability and network error codes", async () => {
    vi.stubGlobal("location", { protocol: "https:" });
    for (const [status, code] of [
      [400, "model_not_available"],
      [502, "provider_network_failed"],
    ] as const) {
      vi.stubGlobal(
        "fetch",
        vi
          .fn()
          .mockResolvedValue(Response.json({ error: { code } }, { status })),
      );

      await expect(
        agentClient.acceptRun("session-1", "hello", "client-request-1", {
          modelCredential,
          model,
        }),
      ).rejects.toMatchObject({
        status,
        code,
        message: `Agent model command failed with ${status} ${code}`,
      });
    }
  });

  it("passes public GenUI capability error codes through acceptRun for normal sends", async () => {
    vi.stubGlobal("location", { protocol: "https:" });
    for (const code of ["genui_unavailable", "reference_type_unavailable"] as const) {
      const fetchMock = vi
        .fn()
        .mockResolvedValue(Response.json({ error: { code } }, { status: 400 }));
      vi.stubGlobal("fetch", fetchMock);

      await expect(
        agentClient.acceptRun("session-1", "hello", "client-request-genui", {
          modelCredential,
          model,
          genuiSpecVersion: 2,
        }),
      ).rejects.toMatchObject({
        status: 400,
        code,
        message: `Agent model command failed with 400 ${code}`,
        details: null,
      });
      const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
      expect(JSON.parse(String(init.body))).toMatchObject({
        genui: { spec_version: 2 },
      });
    }
  });

  it("passes GenUI capability errors through the retry acceptRun path", async () => {
    vi.stubGlobal("location", { protocol: "https:" });
    const fetchMock = vi
      .fn()
      .mockResolvedValue(
        Response.json({ error: { code: "genui_unavailable" } }, { status: 400 }),
      );
    vi.stubGlobal("fetch", fetchMock);

    await expect(
      agentClient.acceptRun("session-1", "hello", "client-request-retry", {
        modelCredential,
        model,
        retryOfRunId: "run-failed-1",
        genuiSpecVersion: 2,
      }),
    ).rejects.toMatchObject({ status: 400, code: "genui_unavailable" });
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toMatchObject({
      retry_of_run_id: "run-failed-1",
      genui: { spec_version: 2 },
    });
  });

  it("keeps only the fixed reference_invalid reason and filters other details", async () => {
    vi.stubGlobal("location", { protocol: "https:" });
    const allowed = vi.fn().mockResolvedValue(
      Response.json(
        {
          error: {
            code: "reference_invalid",
            reason: "reference_type_unavailable",
            debug_detail: modelCredential,
          },
        },
        { status: 400 },
      ),
    );
    vi.stubGlobal("fetch", allowed);
    await expect(
      agentClient.acceptRun("session-1", "hello", "client-request-ref-1", {
        modelCredential,
        model,
      }),
    ).rejects.toMatchObject({
      status: 400,
      code: "reference_invalid",
      details: { reason: "reference_type_unavailable" },
    });

    const filtered = vi.fn().mockResolvedValue(
      Response.json(
        {
          error: {
            code: "reference_invalid",
            reason: "reference_ui_invalid",
            debug_detail: modelCredential,
          },
        },
        { status: 400 },
      ),
    );
    vi.stubGlobal("fetch", filtered);
    await expect(
      agentClient.acceptRun("session-1", "hello", "client-request-ref-2", {
        modelCredential,
        model,
      }),
    ).rejects.toMatchObject({ status: 400, code: "http_error", details: null });
  });

  it("resumes the application event stream from the delivered cursor after a proxy 502", async () => {
    const event = {
      schema_version: "1.0",
      sequence: 7,
      event_id: "event-7",
      event_type: "run.state",
      source: "runtime",
      subject_id: "run-1",
      occurred_at: "2026-11-26T00:00:00Z",
      payload: {
        run_id: "run-1",
        session_id: "session-1",
        status: "succeeded",
        state_version: 2,
      },
    };
    const encoder = new TextEncoder();
    const controller = new AbortController();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        Response.json(
          { error: { code: "upstream_unavailable" } },
          { status: 502 },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          new ReadableStream<Uint8Array>({
            start(stream) {
              stream.enqueue(
                encoder.encode(
                  `id: 7\nevent: agent.event\ndata: ${JSON.stringify(event)}\n\n`,
                ),
              );
              stream.close();
            },
          }),
          { status: 200, headers: { "Content-Type": "text/event-stream" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);
    const delivered: number[] = [];
    const cursors: number[] = [];

    await expect(
      agentClient.watchApplicationEvents({
        after: 5,
        signal: controller.signal,
        reconnectDelayMs: 0,
        onEvent: (received) => {
          delivered.push(received.sequence);
          // Stop the loop once the event that must survive the 502 was applied.
          controller.abort();
        },
        onCursor: (next) => cursors.push(next),
        onSnapshotRequired: () => undefined,
      }),
    ).rejects.toMatchObject({ name: "AbortError" });

    // Both attempts ask for the same cursor: the transient gateway failure did
    // not drop already delivered events or force a snapshot restart.
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect((fetchMock.mock.calls[0] as [string])[0]).toBe(
      "/api/v2/agent/events?after=5",
    );
    expect((fetchMock.mock.calls[1] as [string])[0]).toBe(
      "/api/v2/agent/events?after=5",
    );
    expect(delivered).toEqual([7]);
    expect(cursors).toEqual([7]);
  });

  it("retries transient gateway errors while watching a Run event stream", async () => {
    const encoder = new TextEncoder();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        Response.json(
          { error: { code: "upstream_unavailable" } },
          { status: 502 },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          new ReadableStream<Uint8Array>({
            start(stream) {
              stream.enqueue(
                encoder.encode(
                  `id: 2\nevent: run.event\ndata: ${JSON.stringify({
                    schema_version: "1.0",
                    event_id: "evt-2",
                    run_id: "run-1",
                    sequence: 2,
                    occurred_at: "2026-11-26T00:00:00Z",
                    event_type: "run.completed",
                    payload_type: "RunCompleted",
                    durability: "durable_fact",
                    payload: { status: "succeeded" },
                  })}\n\n`,
                ),
              );
              stream.close();
            },
          }),
          { status: 200, headers: { "Content-Type": "text/event-stream" } },
        ),
      )
      .mockResolvedValueOnce(
        Response.json({
          schema_version: "1.0",
          run_id: "run-1",
          status: "succeeded",
          state_version: 2,
          last_durable_sequence: 2,
        }),
      );
    vi.stubGlobal("fetch", fetchMock);
    const received: string[] = [];

    const finalStatus = await agentClient.watchRun("session-1", "run-1", {
      afterSequence: 1,
      reconnectDelayMs: 0,
      onEvent: (event) => received.push(event.event_type),
    });

    expect(finalStatus.status).toBe("succeeded");
    expect(received).toEqual(["run.completed"]);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });
});
