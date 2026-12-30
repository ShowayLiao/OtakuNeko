import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type {
  AgentEventEnvelope,
  AgentRunAccepted,
  AgentRunStatus,
  AgentSessionSummary,
  TranscriptEntry,
  WatchRunOptions,
  WebRetrievalConfig,
} from "@/services/agent/client";
import { agentClient } from "@/services/agent/client";
import {
  consumeNewChatIntent,
  queueNewChatIntent,
} from "@/features/MediaAssist/chatReference";
import { ApiError } from "@/services/v2/http";
import { invalidateGenuiSupport, resolveGenuiSupport } from "@/services/agent/genuiCapability";
import { useApiStore } from "@/store/useApiStore";
import { useChatModelStore } from "@/store/useChatModelStore";
import useRunExecutionStore from "@/stores/useRunExecutionStore";
import { useConnectionStore } from "@/stores/useConnectionStore";
import ChatPage from "./index";

vi.mock("@/services/agent/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/services/agent/client")>();
  return {
    ...actual,
    agentClient: {
      listSessions: vi.fn(),
      createSession: vi.fn(),
      deleteSession: vi.fn(),
      generateSessionTitle: vi.fn(),
      getTranscript: vi.fn(),
      getRunStatus: vi.fn(),
      getActiveRuns: vi.fn(),
      getWebRetrievalConfig: vi.fn(),
      watchRun: vi.fn(),
      acceptRun: vi.fn(),
      cancelRun: vi.fn(),
      approveRun: vi.fn(),
      approvalDetail: vi.fn(),
      resumeRun: vi.fn(),
      answerQuestion: vi.fn(),
    },
  };
});

vi.mock("@/components/providers/LobeProvider", () => ({
  useAppTheme: () => ({ isDarkMode: false }),
}));

vi.mock("@/features/ChatNavigation", () => ({
  useChatNavigation: () => ({
    isHistoryOpen: false,
    closeHistory: vi.fn(),
    registerNewChatAction: vi.fn(),
    registerOpenSession: vi.fn(),
    openSession: vi.fn(),
  }),
}));

// ChatPage revalidates GenUI capability on mount; keep the page tests offline
// from the relative-URL fetch path (other API calls go through agentClient mocks).
vi.mock("@/services/agent/genuiCapability", () => ({
  resolveGenuiSupport: vi.fn(async () => ({
    supported: false,
    specVersions: [],
    specVersion: null,
  })),
  invalidateGenuiSupport: vi.fn(),
  isGenuiCapabilityChangeError: (error: unknown) => {
    if (!error || typeof error !== "object") return false;
    const code = (error as { code?: unknown }).code;
    if (code === "genui_unavailable") return true;
    if (code !== "reference_invalid") return false;
    const details = (error as { details?: { reason?: unknown } }).details;
    return details?.reason === "reference_type_unavailable";
  },
  resetGenuiSupport: vi.fn(),
}));

const mocks = vi.hoisted(() => ({
  push: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mocks.push, replace: vi.fn(), back: vi.fn() }),
}));

vi.mock("antd", async (importOriginal) => ({
  ...(await importOriginal<typeof import("antd")>()),
  Drawer: ({ children }: { children: React.ReactNode }) => (
    <div>{children}</div>
  ),
}));

vi.mock("./ChatInput", () => ({
  ChatInput: ({
    onSend,
    onStop,
    loading,
    ready,
    cancelling,
    permissionMode,
    onPermissionModeChange,
    topSlot,
    placeholder,
    restoreDraft,
    webRetrieval,
    runUsageRunning,
  }: {
    onSend: (text: string, references?: unknown[]) => void;
    onStop: () => void;
    loading: boolean;
    ready: boolean;
    cancelling: boolean;
    permissionMode?: "manual" | "auto" | "full_access";
    onPermissionModeChange?: (mode: "manual" | "auto" | "full_access") => void;
    topSlot?: React.ReactNode;
    placeholder?: string;
    restoreDraft?: { token: number; text: string; references: unknown[] } | null;
    runUsageRunning?: boolean;
    webRetrieval?: {
      available: boolean;
      unavailableReason?: string | null;
      loading?: boolean;
      unconfigured?: boolean;
      onConfigure?: () => void;
      checked: boolean;
      onCheckedChange: (checked: boolean) => void;
      currentRun?: { allowed: boolean; calledCount: number } | null;
    };
  }) => (
    <>
      {topSlot}
      <span data-testid="composer-placeholder">{placeholder ?? ""}</span>
      <span data-testid="composer-usage-running">
        {String(Boolean(runUsageRunning))}
      </span>
      {webRetrieval && (
        <>
          <span data-testid="composer-web-retrieval">
            {JSON.stringify({
              available: webRetrieval.available,
              unconfigured: webRetrieval.unconfigured ?? false,
              checked: webRetrieval.checked,
              currentRun: webRetrieval.currentRun ?? null,
            })}
          </span>
          <button
            type="button"
            data-testid="composer-web-retrieval-toggle"
            onClick={() => webRetrieval.onCheckedChange(!webRetrieval.checked)}
          >
            Toggle web retrieval
          </button>
          {webRetrieval.unconfigured && (
            <button
              type="button"
              data-testid="composer-web-retrieval-configure"
              onClick={() => webRetrieval.onConfigure?.()}
            >
              Configure web retrieval
            </button>
          )}
        </>
      )}
      <span data-testid="composer-restore">
        {restoreDraft ? JSON.stringify(restoreDraft) : ""}
      </span>
      <select
        aria-label="权限模式"
        value={permissionMode ?? "manual"}
        onChange={(event) =>
          onPermissionModeChange?.(
            event.target.value as "manual" | "auto" | "full_access",
          )
        }
      >
        <option value="manual">手动审批</option>
        <option value="auto">自动审批</option>
        <option value="full_access">完全允许</option>
      </select>
      <button
        type="button"
        disabled={!ready || loading || cancelling}
        data-testid="composer-send"
        data-ready={String(ready)}
        onClick={() => onSend("new identity request")}
      >
        Send test message
      </button>
      <button
        type="button"
        disabled={!ready || loading || cancelling}
        data-testid="composer-send-reference"
        onClick={() =>
          onSend("", [
            {
              id: "quote-ref-1",
              type: "quote",
              target: {
                message_id: "entry-1",
                revision_id: "rev-1",
                selected_text: "千与千寻",
                range: { start: 0, end: 4 },
              },
              annotation: "这是我喜欢的电影",
            },
          ])
        }
      >
        Send reference message
      </button>
      {loading && (
        <button type="button" disabled={cancelling} onClick={onStop}>
          Stop test run
        </button>
      )}
    </>
  ),
}));

vi.mock("./AskUserPanel", () => ({
  AskUserPanel: ({
    question,
    submitting,
    error,
    onSubmit,
  }: {
    question: {
      question_id: string;
      kind: "choice" | "text";
      question: string;
      options: Array<{ option_id: string; label: string }>;
    };
    submitting?: boolean;
    error?: string | null;
    onSubmit: (
      answer:
        | { kind: "choice"; option_id: string }
        | { kind: "text"; text: string },
    ) => void;
  }) => (
    <div
      data-testid="ask-user-card"
      data-question-id={question.question_id}
      data-submitting={String(submitting)}
    >
      <p>{question.question}</p>
      {question.kind === "choice" ? (
        question.options.map((option) => (
          <button
            key={option.option_id}
            type="button"
            disabled={submitting}
            onClick={() =>
              onSubmit({ kind: "choice", option_id: option.option_id })
            }
          >
            {option.label}
          </button>
        ))
      ) : (
        <button
          type="button"
          disabled={submitting}
          onClick={() => onSubmit({ kind: "text", text: "文本回答" })}
        >
          提交文本回答
        </button>
      )}
      {error && <p role="alert">{error}</p>}
    </div>
  ),
}));

vi.mock("./MessageList", () => ({
  default: ({
    messages,
    activeRun,
    onRetry,
    retryPending,
  }: {
    messages: Array<{
      id: string;
      content: string;
      runId?: string;
      sourceVersion?: string | null;
      citations?: Array<{
        url: string;
        title: string;
        read: boolean;
        available: boolean;
      }>;
      activityTerminalStatus?: string | null;
      activities?: Array<{
        id: string;
        summary: string;
        status: string;
        durationMs?: number;
        errorCode?: string;
      }>;
    }>;
    activeRun?: {
      runId: string;
      phase?: string;
      terminalStatus?: string | null;
      safeErrorCode?: string | null;
    };
    onRetry?: () => void;
    retryPending?: boolean;
  }) => (
    <div>
      {activeRun && (
        <>
          <p data-testid="active-run-view">
            {[
              activeRun.runId,
              activeRun.terminalStatus ?? "",
              activeRun.safeErrorCode ?? "",
            ].join("|")}
          </p>
          <p data-testid="active-run-phase">{activeRun.phase ?? ""}</p>
        </>
      )}
      {onRetry && (
        <button type="button" onClick={onRetry} disabled={retryPending}>
          重新尝试
        </button>
      )}
      {messages.map((message) => (
        <div key={message.id}>
          <p>{message.content || message.id}</p>
          {message.sourceVersion &&
            (message.citations?.length ?? 0) > 0 && (
              <p data-testid="message-citations">
                {(message.citations ?? [])
                  .map((citation) => citation.url)
                  .join("|")}
              </p>
            )}
          {(message.activities ?? []).map((activity) => (
            <p key={activity.id} data-testid="activity-step">
              {[
                activity.summary,
                activity.status,
                ...(activity.durationMs != null
                  ? [String(activity.durationMs)]
                  : []),
                ...(activity.errorCode ? [activity.errorCode] : []),
              ].join("|")}
            </p>
          ))}
          <p data-testid={`message-outcome-${message.runId ?? message.id}`}>
            {message.activityTerminalStatus ?? "unknown"}
          </p>
        </div>
      ))}
    </div>
  ),
}));

vi.mock("./SessionPanel", () => ({
  default: ({
    sessions,
    activeSessionId,
    sessionSearch,
    runStatuses,
    onSearchChange,
    onSwitchSession,
    onDeleteSession,
  }: {
    sessions: Array<{ id: string; title: string }>;
    activeSessionId: string | null;
    sessionSearch: string;
    runStatuses?: Map<string, string>;
    onSearchChange: (value: string) => void;
    onSwitchSession: (sessionId: string) => void;
    onDeleteSession?: (sessionId: string) => void;
  }) => (
    <div>
      <span data-testid="active-session">{activeSessionId}</span>
      <input
        aria-label="会话搜索"
        value={sessionSearch}
        onChange={(event) => onSearchChange(event.currentTarget.value)}
      />
      {sessions.map((session) => (
        <span key={session.id}>
          <span data-testid="session-id">{session.id}</span>
          <span data-testid="session-title">{session.title}</span>
          <span data-testid={`session-run-status-${session.id}`}>
            {runStatuses?.get(session.id) ?? ""}
          </span>
          <button type="button" onClick={() => onSwitchSession(session.id)}>
            Open {session.id}
          </button>
          {onDeleteSession && (
            <button type="button" onClick={() => onDeleteSession(session.id)}>
              Delete {session.id}
            </button>
          )}
        </span>
      ))}
    </div>
  ),
}));

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

async function waitForEnabledButton(
  name: string | RegExp,
): Promise<HTMLButtonElement> {
  return waitFor(() => {
    const button = screen.getByRole("button", {
      name,
    }) as HTMLButtonElement;
    expect(button.disabled).toBe(false);
    expect(button.classList.contains("ant-btn-loading")).toBe(false);
    return button;
  });
}

let idSequence = 0;
const modelCredential = "synthetic-chat-model-key";
const selectedModel = {
  name: "deepseek-flash",
  endpoint: "https://api.deepseek.com",
} as const;

function seedModelSelection(
  overrides: { enabled?: boolean; apiKey?: string; endpoint?: string } = {},
) {
  const { setProviderConfig } = useApiStore.getState();
  setProviderConfig("deepseek", "enabled", overrides.enabled ?? true);
  setProviderConfig("deepseek", "apiKey", overrides.apiKey ?? modelCredential);
  setProviderConfig(
    "deepseek",
    "endpoint",
    overrides.endpoint ?? selectedModel.endpoint,
  );
  setProviderConfig("deepseek", "contextWindow", undefined);
  setProviderConfig("deepseek", "maxOutputTokens", undefined);
  useChatModelStore.getState().setSelection(selectedModel.name, "deepseek");
}

function webRetrievalConfig(
  overrides: {
    deployment?: Partial<WebRetrievalConfig["deployment"]>;
  } = {},
): WebRetrievalConfig {
  const parameters = {
    max_calls_per_run: 8,
    max_fetch_urls_per_run: 4,
    default_search_results: 10,
    search_timeout_seconds: 10,
    fetch_timeout_seconds: 15,
    max_response_bytes: 524288,
  };
  return {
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
      parameters,
      parameter_limits: {
        max_calls_per_run: { min: 1, max: 8 },
        max_fetch_urls_per_run: { min: 1, max: 4 },
        default_search_results: { min: 1, max: 10 },
        search_timeout_seconds: { min: 1, max: 30 },
        fetch_timeout_seconds: { min: 1, max: 30 },
        max_response_bytes: { min: 1024, max: 1048576 },
      },
      max_calls_per_run: 8,
      max_fetch_urls_per_run: 4,
      max_search_results: 10,
      last_outcome: null,
      billed_principal: "deployment-owner",
      estimated_unit_price: "¥0.02/次",
      credential_storage: "encrypted_local",
      ...overrides.deployment,
    },
  };
}

function status(
  runId: string,
  overrides: Partial<AgentRunStatus> = {},
): AgentRunStatus {
  return {
    schema_version: "1.0",
    run_id: runId,
    status: "succeeded",
    state_version: 2,
    last_durable_sequence: 1,
    ...overrides,
  };
}

function userTranscript(sessionId: string, runId: string): TranscriptEntry[] {
  return [
    {
      entry_id: `${sessionId}-user`,
      run_id: runId,
      turn_id: runId,
      attempt_no: 1,
      role: "user",
      content: `${sessionId} prompt`,
    },
  ];
}

function transcript(sessionId: string, runId: string): TranscriptEntry[] {
  return [
    {
      entry_id: `${sessionId}-assistant`,
      run_id: runId,
      turn_id: runId,
      attempt_no: 1,
      role: "assistant",
      content: `${sessionId} transcript`,
      source_version: "rev-assistant",
      citations: [
        {
          schema_version: "web-source-reference-v1",
          source_id: "web-src-verified",
          url: "https://example.com/verified-guide",
          title: "验证来源",
          read: true,
          available: true,
        },
      ],
    },
  ];
}

function toolEvent(
  eventType: string,
  runId: string,
  sequence: number,
  payload: Record<string, unknown>,
): AgentEventEnvelope {
  return {
    schema_version: "1.0",
    event_id: `${eventType}-${sequence}`,
    run_id: runId,
    sequence,
    event_type: eventType,
    payload_type: "ToolEvent",
    durability: "durable_fact",
    payload,
  };
}

describe("ChatPage identity lifecycle", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    seedModelSelection();
    idSequence = 0;
    vi.stubGlobal("crypto", {
      randomUUID: vi.fn(() => `test-id-${++idSequence}`),
    });
    HTMLElement.prototype.scrollIntoView = vi.fn();
    HTMLElement.prototype.scrollTo = vi.fn();
    vi.mocked(agentClient.getWebRetrievalConfig).mockResolvedValue(
      webRetrievalConfig(),
    );
    vi.mocked(agentClient.createSession).mockResolvedValue({
      schema_version: "1.0",
      session_id: "created-session",
    });
    vi.mocked(agentClient.generateSessionTitle).mockResolvedValue({
      schema_version: "1.0",
      title: "generated title",
    });
    vi.mocked(agentClient.getTranscript).mockImplementation(async (sessionId) =>
      transcript(sessionId, `${sessionId}-run`),
    );
    vi.mocked(agentClient.getRunStatus).mockImplementation(
      async (_sessionId, runId) => status(runId),
    );
    vi.mocked(agentClient.acceptRun).mockResolvedValue({
      schema_version: "1.0",
      session_id: "new-session",
      run_id: "new-request-run",
      status: "succeeded",
      state_version: 2,
      last_durable_sequence: 1,
    });
    vi.mocked(agentClient.watchRun).mockResolvedValue(
      status("new-request-run"),
    );
    vi.mocked(agentClient.approvalDetail).mockImplementation(
      async (_sessionId, runId, approvalId) => ({
        schema_version: "1.0",
        approval: {
          approval_id: approvalId,
          run_id: runId,
          invocation_id: `${runId}-invocation`,
          capability_id: "synthetic",
          capability_version: "1.0.0",
          action_id: "write",
          status: "pending",
          requested_at: "2026-11-21T00:00:00Z",
          expires_at: "2026-11-21T00:15:00Z",
          display_arguments: {},
          available_authorization_scopes: ["once"],
        },
      }),
    );
  });

  it("keeps the composer unavailable through transcript and Run status hydration", async () => {
    const transcriptHydration = deferred<TranscriptEntry[]>();
    const statusHydration = deferred<AgentRunStatus>();
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "hydrating-session", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockReturnValueOnce(
      transcriptHydration.promise,
    );
    vi.mocked(agentClient.getRunStatus).mockReturnValueOnce(
      statusHydration.promise,
    );

    render(<ChatPage />);
    await waitFor(() =>
      expect(agentClient.getTranscript).toHaveBeenCalledOnce(),
    );
    const sendButton = screen.getByTestId("composer-send") as HTMLButtonElement;
    expect(sendButton.disabled).toBe(true);

    await act(async () => {
      transcriptHydration.resolve(userTranscript("hydrating-session", "run-h"));
      await transcriptHydration.promise;
    });
    await waitFor(() =>
      expect(agentClient.getRunStatus).toHaveBeenCalledOnce(),
    );
    expect(sendButton.disabled).toBe(true);

    await act(async () => {
      statusHydration.resolve(status("run-h", { status: "succeeded" }));
      await statusHydration.promise;
    });
    await waitFor(() => expect(sendButton.disabled).toBe(false));
  });

  it("keeps the composer disabled when the selected provider has no API key", async () => {
    seedModelSelection({ apiKey: "" });
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
    ]);
    render(<ChatPage />);

    const send = (await screen.findByTestId(
      "composer-send",
    )) as HTMLButtonElement;
    expect(send.disabled).toBe(true);
    expect(send.dataset.ready).toBe("false");
    expect(agentClient.acceptRun).not.toHaveBeenCalled();
  });

  it("keeps the composer disabled when the selected provider has no endpoint", async () => {
    seedModelSelection({ endpoint: "" });
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
    ]);
    render(<ChatPage />);

    const send = (await screen.findByTestId(
      "composer-send",
    )) as HTMLButtonElement;
    expect(send.disabled).toBe(true);
    expect(send.dataset.ready).toBe("false");
    expect(agentClient.acceptRun).not.toHaveBeenCalled();
  });

  it.each([
    { label: "API Key", overrides: { apiKey: "" } },
    { label: "Endpoint", overrides: { endpoint: "" } },
  ] as const)(
    "explains a missing provider $label before resuming an interrupted Run",
    async ({ label, overrides }) => {
      seedModelSelection(overrides);
      vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
        { session_id: "session-a", created_at: null },
      ]);
      vi.mocked(agentClient.getTranscript).mockResolvedValue(
        userTranscript("session-a", "run-a"),
      );
      vi.mocked(agentClient.getRunStatus).mockResolvedValue(
        status("run-a", { status: "interrupted" }),
      );
      vi.mocked(agentClient.watchRun).mockReturnValue(new Promise(() => {}));

      render(<ChatPage />);
      fireEvent.click(await waitForEnabledButton("继续执行"));

      expect(
        await screen.findByText(
          new RegExp(`请先在 API 设置中填写 deepseek 的 ${label}`),
        ),
      ).toBeTruthy();
      expect(agentClient.resumeRun).not.toHaveBeenCalled();
    },
  );

  it("shows a known Agent availability error without treating it as an unknown POST outcome", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
    ]);
    vi.mocked(agentClient.acceptRun).mockRejectedValueOnce(
      new ApiError(503, "agent_unavailable", "Agent model command"),
    );
    render(<ChatPage />);
    // ChatInput remounts once the resumed Session is hydrated, so wait for the
    // hydrated composer before holding on to the button node.
    await waitFor(() =>
      expect(
        (screen.getByTestId("composer-send") as HTMLButtonElement).disabled,
      ).toBe(false),
    );
    const send = screen.getByTestId("composer-send") as HTMLButtonElement;
    fireEvent.click(send);

    expect(await screen.findByText(/Agent 服务尚未启用/)).toBeTruthy();
    expect(screen.queryByText("new identity request")).toBeNull();
    expect(agentClient.getTranscript).toHaveBeenCalledTimes(1);
  });

  it.each([
    "provider_authentication_failed",
    "context_capacity_exceeded",
    "context_recovery_exhausted",
  ])("restores %s on refresh without a duplicate error banner", async (code) => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
    ]);
    vi.mocked(agentClient.getRunStatus).mockResolvedValueOnce(
      status("session-a-run", {
        status: "failed",
        safe_error_code: code,
      }),
    );
    render(<ChatPage />);

    // The reason belongs to the assistant message; the page no longer adds a
    // duplicate full-width banner with the same failure text.
    expect((await screen.findByTestId("active-run-view")).textContent).toBe(
      `session-a-run|failed|${code}`,
    );
    expect(screen.getByText("session-a transcript")).toBeTruthy();
    expect(screen.queryByText(/API Key 无效或已被服务商拒绝/)).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByText(/打开模型设置/)).toBeNull();
    expect(screen.queryByText(modelCredential)).toBeNull();
  });

  it("passes the failed Run's mapped reason code to the assistant message", async () => {
    vi.mocked(agentClient.listSessions)
      .mockResolvedValueOnce([{ session_id: "session-a", created_at: null }])
      .mockResolvedValueOnce([{ session_id: "session-b", created_at: null }]);
    vi.mocked(agentClient.getRunStatus)
      .mockResolvedValueOnce(
        status("session-a-run", {
          status: "failed",
          safe_error_code: "model_not_available",
        }),
      )
      .mockResolvedValueOnce(
        status("session-b-run", {
          status: "failed",
          safe_error_code: "provider_network_failed",
        }),
      );
    const { unmount } = render(<ChatPage />);

    expect((await screen.findByTestId("active-run-view")).textContent).toBe(
      "session-a-run|failed|model_not_available",
    );
    unmount();
    render(<ChatPage />);
    expect((await screen.findByTestId("active-run-view")).textContent).toBe(
      "session-b-run|failed|provider_network_failed",
    );
  });

  it("retries the failed turn in place instead of appending a second user message", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript)
      .mockResolvedValueOnce(userTranscript("session-a", "run-a"))
      .mockResolvedValue(userTranscript("session-a", "run-a"));
    vi.mocked(agentClient.getRunStatus).mockResolvedValue(
      status("run-a", { status: "failed", safe_error_code: "run_failed" }),
    );
    vi.mocked(agentClient.watchRun).mockReturnValue(new Promise(() => {}));

    render(<ChatPage />);
    expect((await screen.findByTestId("active-run-view")).textContent).toBe(
      "run-a|failed|run_failed",
    );
    fireEvent.click(screen.getByRole("button", { name: "重新尝试" }));

    await waitFor(() => expect(agentClient.acceptRun).toHaveBeenCalledOnce());
    expect(vi.mocked(agentClient.acceptRun).mock.calls[0]?.[0]).toBe(
      "session-a",
    );
    // The retry re-sends the original user text, not a guessed recovery.
    expect(vi.mocked(agentClient.acceptRun).mock.calls[0]?.[1]).toBe(
      "session-a prompt",
    );
    // It targets the failed Run so the backend binds the new attempt to the turn.
    expect(vi.mocked(agentClient.acceptRun).mock.calls[0]?.[3]).toMatchObject({
      retryOfRunId: "run-a",
    });
    await waitFor(() =>
      expect(agentClient.watchRun).toHaveBeenCalledWith(
        "session-a",
        "new-request-run",
        expect.objectContaining({ afterSequence: 1 }),
      ),
    );
    // The turn keeps exactly one user message and one answer slot.
    await waitFor(() => {
      expect(screen.getAllByText("session-a prompt")).toHaveLength(1);
      expect(
        screen.getByText("assistant-new-request-run", { exact: true }),
      ).toBeTruthy();
    });
  });

  it("parks a live run on the recovering phase when the event stream loses its transport", async () => {
    const connectionCheck = vi
      .spyOn(useConnectionStore.getState(), "check")
      .mockResolvedValue();
    vi.mocked(agentClient.listSessions).mockResolvedValue([
      { session_id: "session-a", created_at: null },
    ]);
    vi.mocked(agentClient.acceptRun).mockResolvedValue({
      schema_version: "1.0",
      session_id: "session-a",
      run_id: "new-request-run",
      status: "running",
      state_version: 2,
      last_durable_sequence: 1,
    });
    vi.mocked(agentClient.watchRun).mockImplementation(async (_sessionId, runId) => {
      if (runId === "new-request-run") {
        throw new TypeError("Failed to fetch");
      }
      return status(runId);
    });

    render(<ChatPage />);
    const send = await waitForEnabledButton("Send test message");
    fireEvent.click(send);

    await waitFor(() =>
      expect(screen.getByTestId("active-run-phase").textContent).toBe(
        "recovering",
      ),
    );
    expect(screen.getByTestId("active-run-view").textContent).toBe(
      "new-request-run||",
    );
    expect(connectionCheck).toHaveBeenCalled();
    connectionCheck.mockRestore();
  });

  it("reloads the authoritative run after the connection store reconnects", async () => {
    const connectionCheck = vi
      .spyOn(useConnectionStore.getState(), "check")
      .mockResolvedValue();
    vi.mocked(agentClient.listSessions).mockResolvedValue([
      { session_id: "session-a", created_at: null },
    ]);
    vi.mocked(agentClient.acceptRun).mockResolvedValue({
      schema_version: "1.0",
      session_id: "session-a",
      run_id: "new-request-run",
      status: "running",
      state_version: 2,
      last_durable_sequence: 1,
    });
    vi.mocked(agentClient.watchRun).mockImplementation(async (_sessionId, runId) => {
      if (runId === "new-request-run") {
        throw new TypeError("Failed to fetch");
      }
      return status(runId);
    });

    render(<ChatPage />);
    fireEvent.click(await waitForEnabledButton("Send test message"));
    await waitFor(() =>
      expect(screen.getByTestId("active-run-phase").textContent).toBe(
        "recovering",
      ),
    );
    const transcriptCalls = vi.mocked(agentClient.getTranscript).mock.calls.length;

    act(() => {
      useConnectionStore.setState((current) => ({
        snapshot: { ...current.snapshot, state: "disconnected" },
      }));
    });
    act(() => {
      useConnectionStore.setState((current) => ({
        snapshot: { ...current.snapshot, state: "connected", instanceId: "test" },
      }));
    });

    await waitFor(() =>
      expect(vi.mocked(agentClient.getTranscript).mock.calls.length).toBeGreaterThan(
        transcriptCalls,
      ),
    );
    await waitFor(() =>
      expect(screen.getByTestId("active-run-phase").textContent).toBe(
        "completed",
      ),
    );
    expect(connectionCheck).toHaveBeenCalled();
    connectionCheck.mockRestore();
  });

  it("sends structured references with annotations in the Run input", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
    ]);
    vi.mocked(agentClient.watchRun).mockReturnValue(new Promise(() => {}));

    render(<ChatPage />);
    await waitFor(() =>
      expect(
        (screen.getByTestId("composer-send-reference") as HTMLButtonElement)
          .disabled,
      ).toBe(false),
    );
    fireEvent.click(screen.getByTestId("composer-send-reference"));

    await waitFor(() => expect(agentClient.acceptRun).toHaveBeenCalledOnce());
    const options = vi.mocked(agentClient.acceptRun).mock.calls[0]?.[3] as {
      references?: unknown[];
    };
    expect(vi.mocked(agentClient.acceptRun).mock.calls[0]?.[1]).toBe("");
    expect(options.references).toEqual([
      {
        id: "quote-ref-1",
        type: "quote",
        target: {
          message_id: "entry-1",
          revision_id: "rev-1",
          selected_text: "千与千寻",
          range: { start: 0, end: 4 },
        },
        annotation: "这是我喜欢的电影",
      },
    ]);
  });

  it("shows the server retry delay on a throttled send", async () => {
    vi.mocked(agentClient.acceptRun).mockRejectedValueOnce(
      new ApiError(429, "rate_limited", "Agent model command", null, null, 17),
    );
    render(<ChatPage />);
    fireEvent.click(await waitForEnabledButton("Send test message"));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("17 秒");
    expect(screen.getByTestId("chat-error-code").textContent).toContain("rate_limited");
    expect(screen.getByTestId("chat-error-code").textContent).toContain("HTTP 429");
    fireEvent.click(screen.getByRole("button", { name: "关闭错误提示" }));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("restores the composer snapshot only after a definite send failure", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
    ]);
    vi.mocked(agentClient.acceptRun).mockRejectedValueOnce(
      new ApiError(503, "agent_unavailable", "POST /api/v2/agent/runs"),
    );

    render(<ChatPage />);
    await waitFor(() =>
      expect(
        (screen.getByTestId("composer-send-reference") as HTMLButtonElement)
          .disabled,
      ).toBe(false),
    );
    expect(screen.getByTestId("composer-restore").textContent).toBe("");
    fireEvent.click(screen.getByTestId("composer-send-reference"));

    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toContain("Agent"),
    );
    const restored = JSON.parse(
      screen.getByTestId("composer-restore").textContent ?? "{}",
    ) as { text: string; references: Array<{ id: string }> };
    expect(restored.references.map((item) => item.id)).toEqual([
      "quote-ref-1",
    ]);
  });

  it("does not force another GenUI capability POST when the same model config is republished", async () => {
    vi.mocked(resolveGenuiSupport).mockResolvedValue({
      supported: false,
      specVersions: [],
      specVersion: null,
    });
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
    ]);
    render(<ChatPage />);
    await waitFor(() =>
      expect(
        (screen.getByTestId("composer-send-reference") as HTMLButtonElement).disabled,
      ).toBe(false),
    );
    await waitFor(() =>
      expect(vi.mocked(resolveGenuiSupport).mock.calls.length).toBeGreaterThan(0),
    );
    const baseline = vi.mocked(resolveGenuiSupport).mock.calls.length;
    const firstTarget = vi.mocked(resolveGenuiSupport).mock.calls[0][0];

    // A feature/trial refresh or API-config object republish with identical
    // endpoint/name is not a model switch.
    act(() => {
      seedModelSelection();
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(resolveGenuiSupport).toHaveBeenCalledTimes(baseline);
    expect(vi.mocked(resolveGenuiSupport).mock.calls[0][0]).toEqual(firstTarget);
  });

  it("invalidates cached GenUI capability and keeps the draft on genui_unavailable", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
    ]);
    vi.mocked(agentClient.acceptRun).mockRejectedValueOnce(
      new ApiError(400, "genui_unavailable", "POST /api/v2/agent/runs"),
    );

    render(<ChatPage />);
    await waitFor(() =>
      expect(
        (screen.getByTestId("composer-send-reference") as HTMLButtonElement)
          .disabled,
      ).toBe(false),
    );
    fireEvent.click(screen.getByTestId("composer-send-reference"));

    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toContain(
        "GenUI 能力当前不可用",
      ),
    );
    expect(invalidateGenuiSupport).toHaveBeenCalledTimes(1);
    const restored = JSON.parse(
      screen.getByTestId("composer-restore").textContent ?? "{}",
    ) as { references: Array<{ id: string }> };
    expect(restored.references.map((item) => item.id)).toEqual(["quote-ref-1"]);
  });

  it("re-sends the transcript references when retrying a failed turn", async () => {
    const reference = {
      id: "quote-ref-1",
      type: "quote" as const,
      target: {
        message_id: "session-a-user",
        revision_id: "rev-1",
        selected_text: "session-a prompt",
        range: { start: 0, end: 17 },
      },
      annotation: "保留这份评论",
    };
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockResolvedValue([
      {
        entry_id: "session-a-user",
        run_id: "run-a",
        turn_id: "run-a",
        attempt_no: 1,
        role: "user",
        content: "session-a prompt",
        source_version: "rev-1",
        references: [reference],
        display: [
          {
            reference_id: "quote-ref-1",
            type: "quote",
            available: true,
            title: "引用「session-a prompt」",
          },
        ],
      },
    ]);
    vi.mocked(agentClient.getRunStatus).mockResolvedValue(
      status("run-a", { status: "failed", safe_error_code: "run_failed" }),
    );
    vi.mocked(agentClient.watchRun).mockReturnValue(new Promise(() => {}));

    render(<ChatPage />);
    expect((await screen.findByTestId("active-run-view")).textContent).toBe(
      "run-a|failed|run_failed",
    );
    fireEvent.click(screen.getByRole("button", { name: "重新尝试" }));

    await waitFor(() => expect(agentClient.acceptRun).toHaveBeenCalledOnce());
    const options = vi.mocked(agentClient.acceptRun).mock.calls[0]?.[3] as {
      references?: unknown[];
      retryOfRunId?: string;
    };
    expect(options.retryOfRunId).toBe("run-a");
    expect(options.references).toEqual([reference]);
  });

  it("rebinds to the newest Run when a retry is rejected as a conflict", async () => {
    vi.mocked(agentClient.listSessions)
      .mockResolvedValueOnce([{ session_id: "session-a", created_at: null }])
      .mockResolvedValueOnce([
        {
          session_id: "session-a",
          created_at: null,
          last_run: {
            run_id: "run-b",
            status: "waiting_approval",
            state_version: 3,
            last_durable_sequence: 4,
            updated_at: null,
          },
        },
      ]);
    vi.mocked(agentClient.getTranscript)
      .mockResolvedValueOnce(userTranscript("session-a", "run-a"))
      .mockResolvedValue(userTranscript("session-a", "run-a"));
    vi.mocked(agentClient.getRunStatus)
      .mockResolvedValueOnce(
        status("run-a", { status: "failed", safe_error_code: "run_failed" }),
      )
      .mockResolvedValueOnce(
        status("run-b", {
          status: "waiting_approval",
          state_version: 3,
          last_durable_sequence: 4,
        }),
      );
    vi.mocked(agentClient.acceptRun).mockRejectedValueOnce(
      new ApiError(409, "retry_conflict", "POST /api/v2/agent/runs"),
    );
    vi.mocked(agentClient.watchRun).mockReturnValue(new Promise(() => {}));

    render(<ChatPage />);
    expect((await screen.findByTestId("active-run-view")).textContent).toBe(
      "run-a|failed|run_failed",
    );
    fireEvent.click(screen.getByRole("button", { name: "重新尝试" }));

    await waitFor(() => expect(agentClient.acceptRun).toHaveBeenCalledOnce());
    // The conflicting retry must bind to the Run that already owns the turn so
    // its stream and approvals stay reachable.
    await waitFor(() =>
      expect(screen.getByTestId("active-run-view").textContent).toBe("run-b||"),
    );
    expect(agentClient.listSessions).toHaveBeenCalledTimes(2);
    expect(agentClient.watchRun).toHaveBeenCalledWith(
      "session-a",
      "run-b",
      expect.objectContaining({ afterSequence: 4 }),
    );
    expect(screen.getAllByText("session-a prompt")).toHaveLength(1);
  });

  it("shows only the latest attempt of a retried turn after a reload", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
    ]);
    const entries: TranscriptEntry[] = [
      {
        entry_id: "turn-a:user:attempt-1",
        run_id: "run-a",
        turn_id: "turn-a",
        attempt_no: 1,
        role: "user",
        content: "session-a prompt",
      },
      {
        entry_id: "turn-a:user:attempt-2",
        run_id: "run-b",
        turn_id: "turn-a",
        attempt_no: 2,
        retry_of_run_id: "run-a",
        role: "user",
        content: "session-a prompt",
      },
      {
        entry_id: "turn-a:assistant:attempt-2",
        run_id: "run-b",
        turn_id: "turn-a",
        attempt_no: 2,
        role: "assistant",
        content: "second attempt answer",
      },
    ];
    vi.mocked(agentClient.getTranscript).mockResolvedValue(entries);
    vi.mocked(agentClient.getRunStatus).mockResolvedValue(status("run-b"));
    vi.mocked(agentClient.watchRun).mockReturnValue(new Promise(() => {}));

    render(<ChatPage />);
    await waitFor(() =>
      expect(screen.getAllByText("session-a prompt")).toHaveLength(1),
    );
    expect(screen.getAllByText("second attempt answer")).toHaveLength(1);
  });

  it("forwards the configured provider token limits with the model target", async () => {
    useApiStore
      .getState()
      .setProviderConfig("deepseek", "contextWindow", 1_000_000);
    useApiStore
      .getState()
      .setProviderConfig("deepseek", "maxOutputTokens", 384_000);
    vi.mocked(agentClient.listSessions).mockResolvedValue([]);
    render(<ChatPage />);
    const sendButton = screen.getByTestId("composer-send") as HTMLButtonElement;
    await waitFor(() => expect(sendButton.disabled).toBe(false));

    fireEvent.click(sendButton);

    await waitFor(() => expect(agentClient.acceptRun).toHaveBeenCalledOnce());
    expect(vi.mocked(agentClient.acceptRun).mock.calls[0]?.[3]).toMatchObject({
      model: {
        name: "deepseek-flash",
        endpoint: "https://api.deepseek.com",
        max_context_tokens: 1_000_000,
        max_output_tokens: 384_000,
      },
    });
  });

  it("holds the send busy token until unknown-outcome recovery finishes", async () => {
    const recoveryTranscript = deferred<TranscriptEntry[]>();
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "unknown-session", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript)
      .mockResolvedValueOnce([])
      .mockReturnValueOnce(recoveryTranscript.promise);
    vi.mocked(agentClient.acceptRun).mockRejectedValueOnce(
      new TypeError("connection closed after POST"),
    );

    render(<ChatPage />);
    await waitFor(() =>
      expect(agentClient.getTranscript).toHaveBeenCalledOnce(),
    );
    const sendButton = screen.getByTestId("composer-send") as HTMLButtonElement;
    await waitFor(() => expect(sendButton.disabled).toBe(false));
    fireEvent.click(sendButton);
    await waitFor(() =>
      expect(agentClient.getTranscript).toHaveBeenCalledTimes(2),
    );

    expect(sendButton.disabled).toBe(true);
    fireEvent.click(sendButton);
    expect(agentClient.acceptRun).toHaveBeenCalledOnce();

    await act(async () => {
      recoveryTranscript.resolve([]);
      await recoveryTranscript.promise;
    });
    await waitFor(() => expect(sendButton.disabled).toBe(false));
    expect(agentClient.acceptRun).toHaveBeenCalledOnce();
  });

  it("allows switching sessions after unknown-outcome recovery finds a running Run", async () => {
    let recoveryWatchOptions: WatchRunOptions | undefined;
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
      { session_id: "session-b", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript)
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce(
        userTranscript("session-a", "run-a").map((entry) => ({
          ...entry,
          client_request_id: "test-id-1",
        })),
      )
      .mockResolvedValueOnce([]);
    vi.mocked(agentClient.getRunStatus).mockResolvedValueOnce(
      status("run-a", { status: "running" }),
    );
    vi.mocked(agentClient.acceptRun).mockRejectedValueOnce(
      new TypeError("connection closed after POST"),
    );
    vi.mocked(agentClient.watchRun).mockImplementation(
      (_sessionId, _runId, options) => {
        recoveryWatchOptions = options;
        return new Promise((_resolve, reject) => {
          options.signal?.addEventListener(
            "abort",
            () => reject(new DOMException("Aborted", "AbortError")),
            { once: true },
          );
        });
      },
    );

    render(<ChatPage />);
    await waitFor(() =>
      expect(
        screen.getByTestId("composer-send").getAttribute("data-ready"),
      ).toBe("true"),
    );
    fireEvent.click(screen.getByTestId("composer-send"));
    await waitFor(() =>
      expect(agentClient.watchRun).toHaveBeenCalledWith(
        "session-a",
        "run-a",
        expect.objectContaining({ signal: expect.any(AbortSignal) }),
      ),
    );
    expect(vi.mocked(agentClient.acceptRun).mock.calls[0]?.[2]).toBe(
      "test-id-1",
    );
    expect(agentClient.getRunStatus).toHaveBeenCalledWith(
      "session-a",
      "run-a",
      expect.any(AbortSignal),
    );

    fireEvent.click(
      screen.getAllByRole("button", { name: "Open session-b" })[0]!,
    );
    await waitFor(() =>
      expect(
        screen
          .getAllByTestId("active-session")
          .every((node) => node.textContent === "session-b"),
      ).toBe(true),
    );

    expect(recoveryWatchOptions?.signal?.aborted).toBe(true);
    expect(screen.queryByText(/Run 状态未知/)).toBeNull();
  });

  it("does not recover an older Run when unknown POST recovery has no matching request id", async () => {
    const historicalTranscript: TranscriptEntry[] = [
      {
        entry_id: "old-user-entry",
        run_id: "old-run",
        turn_id: "old-run",
        attempt_no: 1,
        role: "user",
        content: "older request",
        client_request_id: "previous-client-request",
      },
    ];
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript)
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce(historicalTranscript);
    vi.mocked(agentClient.acceptRun).mockRejectedValueOnce(
      new TypeError("connection closed after POST"),
    );
    vi.mocked(agentClient.getRunStatus).mockResolvedValueOnce(
      status("old-run", { status: "running" }),
    );
    vi.mocked(agentClient.watchRun).mockImplementation(
      (_sessionId, _runId, options) =>
        new Promise((_resolve, reject) => {
          options.signal?.addEventListener(
            "abort",
            () => reject(new DOMException("Aborted", "AbortError")),
            { once: true },
          );
        }),
    );

    render(<ChatPage />);
    await waitFor(() =>
      expect(
        screen.getByTestId("composer-send").getAttribute("data-ready"),
      ).toBe("true"),
    );
    fireEvent.click(screen.getByTestId("composer-send"));
    await waitFor(() =>
      expect(agentClient.getTranscript).toHaveBeenCalledTimes(2),
    );
    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toMatch(
        /Run 状态未知.*本次消息已保留.*不会重复提交/,
      ),
    );

    expect(screen.getByText("new identity request")).toBeTruthy();
    expect(screen.queryByText("older request")).toBeNull();
    expect(agentClient.getRunStatus).not.toHaveBeenCalled();
    expect(agentClient.watchRun).not.toHaveBeenCalled();
  });

  it("does not recover when multiple transcript entries match the request id", async () => {
    const matchingEntry: TranscriptEntry = {
      entry_id: "matching-user-entry",
      run_id: "candidate-run",
      turn_id: "candidate-run",
      attempt_no: 1,
      role: "user",
      content: "candidate transcript content",
      client_request_id: "test-id-1",
    };
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript)
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([
        matchingEntry,
        { ...matchingEntry, entry_id: "duplicate-user-entry" },
      ]);
    vi.mocked(agentClient.acceptRun).mockRejectedValueOnce(
      new TypeError("connection closed after POST"),
    );

    render(<ChatPage />);
    await waitFor(() =>
      expect(
        screen.getByTestId("composer-send").getAttribute("data-ready"),
      ).toBe("true"),
    );
    fireEvent.click(screen.getByTestId("composer-send"));
    await waitFor(() =>
      expect(agentClient.getTranscript).toHaveBeenCalledTimes(2),
    );
    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toMatch(
        /Run 状态未知.*本次消息已保留.*不会重复提交/,
      ),
    );

    expect(screen.getByText("new identity request")).toBeTruthy();
    expect(screen.queryByText("candidate transcript content")).toBeNull();
    expect(agentClient.getRunStatus).not.toHaveBeenCalled();
    expect(agentClient.watchRun).not.toHaveBeenCalled();
  });

  it("preserves the local draft when the matched Run status lookup fails", async () => {
    const matchingEntry: TranscriptEntry = {
      entry_id: "matching-user-entry",
      run_id: "candidate-run",
      turn_id: "candidate-run",
      attempt_no: 1,
      role: "user",
      content: "candidate transcript content",
      client_request_id: "test-id-1",
    };
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript)
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([matchingEntry]);
    vi.mocked(agentClient.acceptRun).mockRejectedValueOnce(
      new TypeError("connection closed after POST"),
    );
    vi.mocked(agentClient.getRunStatus).mockRejectedValueOnce(
      new TypeError("status lookup unavailable"),
    );

    render(<ChatPage />);
    await waitFor(() =>
      expect(
        screen.getByTestId("composer-send").getAttribute("data-ready"),
      ).toBe("true"),
    );
    fireEvent.click(screen.getByTestId("composer-send"));
    await waitFor(() =>
      expect(agentClient.getTranscript).toHaveBeenCalledTimes(2),
    );
    await waitFor(() =>
      expect(agentClient.getRunStatus).toHaveBeenCalledOnce(),
    );
    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toMatch(
        /Run 状态未知.*本次消息已保留.*不会重复提交/,
      ),
    );

    expect(screen.getByText("new identity request")).toBeTruthy();
    expect(screen.queryByText("candidate transcript content")).toBeNull();
    expect(agentClient.getRunStatus).toHaveBeenCalledWith(
      "session-a",
      "candidate-run",
      expect.any(AbortSignal),
    );
    expect(agentClient.watchRun).not.toHaveBeenCalled();
  });

  it("allows switching sessions while an active Run watcher continues in the background", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
      { session_id: "session-b", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockImplementation((sessionId) =>
      Promise.resolve(userTranscript(sessionId, "run-" + sessionId.slice(-1))),
    );
    vi.mocked(agentClient.getRunStatus).mockImplementation((sessionId) =>
      Promise.resolve(
        status(sessionId === "session-a" ? "run-a" : "run-b", {
          status: sessionId === "session-a" ? "succeeded" : "running",
        }),
      ),
    );
    vi.mocked(agentClient.watchRun).mockImplementation(
      (sessionId, _runId, options) =>
        sessionId === "session-b"
          ? new Promise((_resolve, reject) => {
              options.signal?.addEventListener(
                "abort",
                () => reject(new DOMException("Aborted", "AbortError")),
                { once: true },
              );
            })
          : Promise.resolve(status("run-a")),
    );

    render(<ChatPage />);
    await waitFor(() =>
      expect(
        screen
          .getAllByTestId("active-session")
          .every((node) => node.textContent === "session-a"),
      ).toBe(true),
    );
    await waitFor(() =>
      expect(
        screen.getByTestId("composer-send").getAttribute("data-ready"),
      ).toBe("true"),
    );

    fireEvent.click(
      screen.getAllByRole("button", { name: "Open session-b" })[0]!,
    );
    await waitFor(() =>
      expect(
        screen
          .getAllByTestId("active-session")
          .every((node) => node.textContent === "session-b"),
      ).toBe(true),
    );
    await waitFor(() =>
      expect(agentClient.watchRun).toHaveBeenCalledWith(
        "session-b",
        "run-b",
        expect.objectContaining({ signal: expect.any(AbortSignal) }),
      ),
    );

    fireEvent.click(
      screen.getAllByRole("button", { name: "Open session-a" })[0]!,
    );
    await waitFor(() =>
      expect(
        screen
          .getAllByTestId("active-session")
          .every((node) => node.textContent === "session-a"),
      ).toBe(true),
    );
  });

  it("does not replay a succeeded Run whose timeline is already cached on session return", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
      { session_id: "session-b", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockImplementation(async (sessionId) => [
      {
        entry_id: `${sessionId}-assistant`,
        run_id: `run-${sessionId.slice(-1)}`,
        turn_id: `run-${sessionId.slice(-1)}`,
        attempt_no: 1,
        role: "assistant",
        content: `answer ${sessionId}`,
      },
    ]);
    vi.mocked(agentClient.getRunStatus).mockImplementation(async (sessionId) =>
      status(`run-${sessionId.slice(-1)}`, { status: "succeeded" }),
    );
    const replay = vi.fn(async (sessionId: string, runId: string, options: WatchRunOptions) => {
      options.onEvent?.(toolEvent("model.started", runId, 1, { model_call_id: `model-${runId}` }));
      options.onEvent?.(
        toolEvent("model.completed", runId, 2, {
          model_call_id: `model-${runId}`,
          decision: "final",
          latency_ms: 24,
        }),
      );
      return status(runId, { status: "succeeded", last_durable_sequence: 2 });
    });
    vi.mocked(agentClient.watchRun).mockImplementation(replay);

    render(<ChatPage />);
    await waitFor(() =>
      expect(screen.getAllByTestId("active-session").every((node) => node.textContent === "session-a")).toBe(true),
    );
    await waitFor(() => expect(agentClient.watchRun).toHaveBeenCalledWith("session-a", "run-a", expect.any(Object)));
    await waitFor(() => expect(screen.getByTestId("activity-step")).toBeTruthy());

    fireEvent.click(screen.getAllByRole("button", { name: "Open session-b" })[0]!);
    await waitFor(() =>
      expect(screen.getAllByTestId("active-session").every((node) => node.textContent === "session-b")).toBe(true),
    );
    await waitFor(() => expect(agentClient.watchRun).toHaveBeenCalledWith("session-b", "run-b", expect.any(Object)));
    await waitFor(() => expect(screen.getByText("answer session-b")).toBeTruthy());
    const replaysBeforeReturn = replay.mock.calls.filter(([sessionId]) => sessionId === "session-a").length;
    expect(replaysBeforeReturn).toBe(1);

    fireEvent.click(screen.getAllByRole("button", { name: "Open session-a" })[0]!);
    await waitFor(() =>
      expect(screen.getAllByTestId("active-session").every((node) => node.textContent === "session-a")).toBe(true),
    );
    await waitFor(() => expect(screen.getByText("answer session-a")).toBeTruthy());
    await waitFor(() =>
      expect(screen.getByTestId("activity-step").textContent).toContain("整理最终回复"),
    );
    expect(replay.mock.calls.filter(([sessionId]) => sessionId === "session-a")).toHaveLength(1);
    expect(replay.mock.calls.filter(([sessionId]) => sessionId === "session-b")).toHaveLength(1);
  });

  it("sends Full Access for one Run and resets the next Run selection", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
    ]);
    render(<ChatPage />);
    await waitFor(() =>
      expect(
        (screen.getByTestId("composer-send") as HTMLButtonElement).disabled,
      ).toBe(false),
    );
    const selector = await screen.findByRole("combobox", {
      name: "权限模式",
    });
    fireEvent.change(selector, { target: { value: "full_access" } });
    fireEvent.click(screen.getByRole("button", { name: "Send test message" }));

    await waitFor(() =>
      expect(agentClient.acceptRun).toHaveBeenCalledWith(
        "session-a",
        "new identity request",
        expect.any(String),
        expect.objectContaining({ permissionMode: "full_access" }),
      ),
    );
    await waitFor(() =>
      expect((selector as HTMLSelectElement).value).toBe("manual"),
    );
  });

  it("ignores a late old-principal session list after identity changes", async () => {
    const oldSessions = deferred<AgentSessionSummary[]>();
    vi.mocked(agentClient.listSessions)
      .mockReturnValueOnce(oldSessions.promise)
      .mockResolvedValueOnce([{ session_id: "new-session", created_at: null }]);

    render(<ChatPage />);
    await waitFor(() =>
      expect(agentClient.listSessions).toHaveBeenCalledOnce(),
    );

    await act(async () => {
      window.dispatchEvent(new Event("agent:identity-changed"));
    });
    expect(
      vi.mocked(agentClient.listSessions).mock.calls[0]?.[0]?.aborted,
    ).toBe(true);
    expect(await screen.findByText("new-session transcript")).toBeTruthy();
    expect(
      screen
        .getAllByTestId("active-session")
        .every((node) => node.textContent === "new-session"),
    ).toBe(true);

    await act(async () => {
      oldSessions.resolve([{ session_id: "old-session", created_at: null }]);
      await oldSessions.promise;
    });

    await waitFor(() => {
      expect(
        screen
          .getAllByTestId("active-session")
          .every((node) => node.textContent === "new-session"),
      ).toBe(true);
      expect(screen.queryByText("old-session")).toBeNull();
      expect(screen.getByText("new-session transcript")).toBeTruthy();
    });
    expect(agentClient.getTranscript).not.toHaveBeenCalledWith("old-session");

    fireEvent.click(screen.getByRole("button", { name: "Send test message" }));
    await waitFor(() =>
      expect(agentClient.acceptRun).toHaveBeenCalledWith(
        "new-session",
        "new identity request",
        expect.any(String),
        {
          modelCredential,
          model: selectedModel,
          reasoning: "auto",
          permissionMode: "manual",
          signal: expect.any(AbortSignal),
        },
      ),
    );
  });

  it("ignores a late old-principal transcript after identity changes", async () => {
    const oldTranscript = deferred<TranscriptEntry[]>();
    vi.mocked(agentClient.listSessions)
      .mockResolvedValueOnce([{ session_id: "old-session", created_at: null }])
      .mockResolvedValueOnce([{ session_id: "new-session", created_at: null }]);
    vi.mocked(agentClient.getTranscript).mockImplementation((sessionId) =>
      sessionId === "old-session"
        ? oldTranscript.promise
        : Promise.resolve(transcript(sessionId, `${sessionId}-run`)),
    );

    render(<ChatPage />);
    await waitFor(() =>
      expect(agentClient.getTranscript).toHaveBeenCalledWith(
        "old-session",
        expect.any(AbortSignal),
      ),
    );
    const oldSignal = vi.mocked(agentClient.getTranscript).mock.calls[0]?.[1];

    await act(async () => {
      window.dispatchEvent(new Event("agent:identity-changed"));
    });
    expect(await screen.findByText("new-session transcript")).toBeTruthy();
    expect(oldSignal?.aborted).toBe(true);

    await act(async () => {
      oldTranscript.resolve(transcript("old-session", "old-run"));
      await oldTranscript.promise;
    });

    expect(agentClient.getRunStatus).not.toHaveBeenCalledWith(
      "old-session",
      "old-run",
      expect.anything(),
    );
    expect(screen.getByText("new-session transcript")).toBeTruthy();
    expect(screen.queryByText("old-session transcript")).toBeNull();
  });

  it("ignores a late old-principal run status after identity changes", async () => {
    const oldStatus = deferred<AgentRunStatus>();
    vi.mocked(agentClient.listSessions)
      .mockResolvedValueOnce([{ session_id: "old-session", created_at: null }])
      .mockResolvedValueOnce([{ session_id: "new-session", created_at: null }]);
    vi.mocked(agentClient.getRunStatus).mockImplementation(
      (sessionId, runId) =>
        sessionId === "old-session"
          ? oldStatus.promise
          : Promise.resolve(status(runId)),
    );

    render(<ChatPage />);
    await waitFor(() =>
      expect(agentClient.getRunStatus).toHaveBeenCalledWith(
        "old-session",
        "old-session-run",
        expect.any(AbortSignal),
      ),
    );
    const oldSignal = vi.mocked(agentClient.getRunStatus).mock.calls[0]?.[2];

    await act(async () => {
      window.dispatchEvent(new Event("agent:identity-changed"));
    });
    expect(await screen.findByText("new-session transcript")).toBeTruthy();

    await act(async () => {
      oldStatus.resolve({
        ...status("old-session-run"),
        status: "failed",
        safe_error_code: "old_principal_error",
      });
      await oldStatus.promise;
    });

    expect(oldSignal?.aborted).toBe(true);
    expect(screen.queryByText("assistant-old-session-run")).toBeNull();
    expect(screen.getByText("new-session transcript")).toBeTruthy();
  });

  it("does not watch or recover an old Run when acceptRun resolves after identity changes", async () => {
    const oldAccepted = deferred<AgentRunAccepted>();
    vi.mocked(agentClient.listSessions)
      .mockResolvedValueOnce([{ session_id: "old-session", created_at: null }])
      .mockResolvedValueOnce([{ session_id: "new-session", created_at: null }]);
    vi.mocked(agentClient.getTranscript).mockResolvedValue([]);
    vi.mocked(agentClient.acceptRun).mockReturnValueOnce(oldAccepted.promise);

    render(<ChatPage />);
    await waitFor(() =>
      expect(
        screen
          .getAllByTestId("active-session")
          .some((node) => node.textContent === "old-session"),
      ).toBe(true),
    );
    fireEvent.click(screen.getByRole("button", { name: "Send test message" }));
    await waitFor(() => expect(agentClient.acceptRun).toHaveBeenCalledOnce());
    const oldSignal = vi.mocked(agentClient.acceptRun).mock.calls[0]?.[3]
      .signal;

    await act(async () => {
      window.dispatchEvent(new Event("agent:identity-changed"));
    });
    await waitFor(() =>
      expect(
        screen
          .getAllByTestId("active-session")
          .every((node) => node.textContent === "new-session"),
      ).toBe(true),
    );
    await act(async () => {
      oldAccepted.resolve({
        schema_version: "1.0",
        session_id: "old-session",
        run_id: "old-run",
        status: "running",
        state_version: 1,
        last_durable_sequence: 1,
      });
      await oldAccepted.promise;
    });

    expect(
      vi
        .mocked(agentClient.watchRun)
        .mock.calls.some(
          ([sessionId, runId]) =>
            sessionId === "old-session" && runId === "old-run",
        ),
    ).toBe(false);
    expect(oldSignal?.aborted).toBe(true);
    expect(
      vi
        .mocked(agentClient.getTranscript)
        .mock.calls.filter(([sessionId]) => sessionId === "old-session"),
    ).toHaveLength(1);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("silently discards an acceptRun rejection after identity changes", async () => {
    const oldAccepted = deferred<AgentRunAccepted>();
    vi.mocked(agentClient.listSessions)
      .mockResolvedValueOnce([{ session_id: "old-session", created_at: null }])
      .mockResolvedValueOnce([{ session_id: "new-session", created_at: null }]);
    vi.mocked(agentClient.getTranscript).mockResolvedValue([]);
    vi.mocked(agentClient.acceptRun).mockReturnValueOnce(oldAccepted.promise);

    render(<ChatPage />);
    await waitFor(() =>
      expect(
        screen
          .getAllByTestId("active-session")
          .some((node) => node.textContent === "old-session"),
      ).toBe(true),
    );
    fireEvent.click(screen.getByRole("button", { name: "Send test message" }));
    await waitFor(() => expect(agentClient.acceptRun).toHaveBeenCalledOnce());

    await act(async () => {
      window.dispatchEvent(new Event("agent:identity-changed"));
    });
    await waitFor(() =>
      expect(
        screen
          .getAllByTestId("active-session")
          .every((node) => node.textContent === "new-session"),
      ).toBe(true),
    );

    await act(async () => {
      oldAccepted.reject(new TypeError("old identity request failed"));
      await oldAccepted.promise.catch(() => undefined);
    });

    expect(
      vi
        .mocked(agentClient.getTranscript)
        .mock.calls.filter(([sessionId]) => sessionId === "old-session"),
    ).toHaveLength(1);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it.each([
    {
      action: "cancel",
      initial: status("old-run", { status: "running" }),
      button: /Stop test run/,
      write: () => agentClient.cancelRun,
    },
    {
      action: "approval",
      initial: status("old-run", {
        status: "waiting_approval",
        pending_approval_ref: "approval-old",
      }),
      button: /允许本次操作/,
      write: () => agentClient.approveRun,
    },
    {
      action: "resume",
      initial: status("old-run", { status: "interrupted" }),
      button: /继续执行/,
      write: () => agentClient.resumeRun,
    },
  ])(
    "does not send an old $action command after identity changes",
    async ({ initial, button, write }) => {
      const oldActionStatus = deferred<AgentRunStatus>();
      vi.mocked(agentClient.listSessions)
        .mockResolvedValueOnce([
          { session_id: "old-session", created_at: null },
        ])
        .mockResolvedValueOnce([
          { session_id: "new-session", created_at: null },
        ]);
      vi.mocked(agentClient.getTranscript).mockImplementation((sessionId) =>
        Promise.resolve(
          sessionId === "old-session"
            ? userTranscript("old-session", "old-run")
            : [],
        ),
      );
      let oldStatusCalls = 0;
      vi.mocked(agentClient.getRunStatus).mockImplementation(
        (sessionId, runId) => {
          if (sessionId !== "old-session")
            return Promise.resolve(status(runId));
          oldStatusCalls += 1;
          return oldStatusCalls === 1
            ? Promise.resolve(initial)
            : oldActionStatus.promise;
        },
      );
      vi.mocked(agentClient.watchRun).mockReturnValue(new Promise(() => {}));

      render(<ChatPage />);
      await waitFor(() =>
        expect(agentClient.getRunStatus).toHaveBeenCalledWith(
          "old-session",
          "old-run",
          expect.any(AbortSignal),
        ),
      );
      fireEvent.click(await waitForEnabledButton(button));
      await waitFor(() =>
        expect(agentClient.getRunStatus).toHaveBeenCalledTimes(2),
      );
      const oldSignal = vi.mocked(agentClient.getRunStatus).mock.calls[1]?.[2];

      await act(async () => {
        window.dispatchEvent(new Event("agent:identity-changed"));
      });
      await waitFor(() =>
        expect(
          screen
            .getAllByTestId("active-session")
            .every((node) => node.textContent === "new-session"),
        ).toBe(true),
      );

      await act(async () => {
        oldActionStatus.resolve(initial);
        await oldActionStatus.promise;
      });

      expect(vi.mocked(write()).mock.calls).toHaveLength(0);
      expect(oldSignal?.aborted).toBe(true);
      expect(agentClient.getRunStatus).toHaveBeenCalledTimes(2);
      expect(screen.queryByRole("alert")).toBeNull();
    },
  );

  it("aborts watcher approval status queries when identity changes", async () => {
    const approvalLookup = deferred<AgentRunStatus>();
    let watchOptions: WatchRunOptions | undefined;
    vi.mocked(agentClient.listSessions)
      .mockResolvedValueOnce([{ session_id: "old-session", created_at: null }])
      .mockResolvedValueOnce([{ session_id: "new-session", created_at: null }]);
    vi.mocked(agentClient.getTranscript).mockImplementation((sessionId) =>
      Promise.resolve(
        sessionId === "old-session"
          ? userTranscript("old-session", "old-run")
          : [],
      ),
    );
    let statusReads = 0;
    vi.mocked(agentClient.getRunStatus).mockImplementation(
      (sessionId, runId) => {
        if (sessionId !== "old-session") return Promise.resolve(status(runId));
        statusReads += 1;
        return statusReads === 1
          ? Promise.resolve(
              status("old-run", {
                status: "waiting_approval",
                pending_approval_ref: "approval-old",
              }),
            )
          : approvalLookup.promise;
      },
    );
    vi.mocked(agentClient.watchRun).mockImplementation(
      (_session, _run, options) => {
        watchOptions = options;
        return new Promise(() => {});
      },
    );

    render(<ChatPage />);
    await waitFor(() => expect(watchOptions).toBeDefined());
    const event: AgentEventEnvelope = {
      schema_version: "1.0",
      event_id: "approval-event",
      run_id: "old-run",
      sequence: 2,
      event_type: "approval.requested",
      payload_type: "ApprovalRequested",
      durability: "durable_fact",
      payload: {},
    };
    await act(async () => watchOptions?.onEvent(event));
    await waitFor(() =>
      expect(agentClient.getRunStatus).toHaveBeenCalledTimes(2),
    );
    const querySignal = vi.mocked(agentClient.getRunStatus).mock.calls[1]?.[2];

    await act(async () => {
      window.dispatchEvent(new Event("agent:identity-changed"));
    });
    await waitFor(() =>
      expect(
        screen
          .getAllByTestId("active-session")
          .every((node) => node.textContent === "new-session"),
      ).toBe(true),
    );

    expect(querySignal?.aborted).toBe(true);
    await act(async () => {
      approvalLookup.resolve(status("old-run"));
      await approvalLookup.promise;
    });
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("ignores a late approval status response after the watcher reaches terminal state", async () => {
    const approvalLookup = deferred<AgentRunStatus>();
    const terminalWatch = deferred<AgentRunStatus>();
    let watchOptions: WatchRunOptions | undefined;
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "old-session", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockResolvedValue(
      userTranscript("old-session", "old-run"),
    );
    let statusReads = 0;
    vi.mocked(agentClient.getRunStatus).mockImplementation(
      (_sessionId, runId) => {
        statusReads += 1;
        return statusReads === 1
          ? Promise.resolve(
              status(runId, {
                status: "waiting_approval",
                pending_approval_ref: "approval-old",
              }),
            )
          : approvalLookup.promise;
      },
    );
    vi.mocked(agentClient.watchRun).mockImplementation(
      (_sessionId, _runId, options) => {
        watchOptions = options;
        return terminalWatch.promise;
      },
    );

    render(<ChatPage />);
    await waitFor(() => expect(watchOptions).toBeDefined());
    const event: AgentEventEnvelope = {
      schema_version: "1.0",
      event_id: "terminal-approval-event",
      run_id: "old-run",
      sequence: 2,
      event_type: "approval.requested",
      payload_type: "ApprovalRequested",
      durability: "durable_fact",
      payload: {},
    };
    await act(async () => watchOptions?.onEvent(event));
    await waitFor(() =>
      expect(agentClient.getRunStatus).toHaveBeenCalledTimes(2),
    );
    const querySignal = vi.mocked(agentClient.getRunStatus).mock.calls[1]?.[2];

    await act(async () => {
      terminalWatch.resolve(
        status("old-run", {
          status: "succeeded",
          last_durable_sequence: 3,
        }),
      );
      await terminalWatch.promise;
    });
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Send test message" }),
      ).toBeTruthy(),
    );
    expect(screen.queryByRole("region", { name: "待审批操作" })).toBeNull();

    await act(async () => {
      approvalLookup.resolve(
        status("old-run", {
          status: "waiting_approval",
          pending_approval_ref: "approval-old",
        }),
      );
      await approvalLookup.promise;
    });

    expect(querySignal?.aborted).toBe(true);
    expect(screen.queryByRole("region", { name: "待审批操作" })).toBeNull();
  });

  it("does not retarget an approval click to a newer pending approval", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "approval-session", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockResolvedValue(
      userTranscript("approval-session", "approval-run"),
    );
    vi.mocked(agentClient.getRunStatus)
      .mockResolvedValueOnce(
        status("approval-run", {
          status: "waiting_approval",
          state_version: 2,
          pending_approval_ref: "approval-a",
        }),
      )
      .mockResolvedValueOnce(
        status("approval-run", {
          status: "waiting_approval",
          state_version: 4,
          pending_approval_ref: "approval-b",
        }),
      );
    vi.mocked(agentClient.watchRun).mockReturnValue(new Promise(() => {}));

    render(<ChatPage />);
    await screen.findByRole("region", { name: "待审批操作" });
    fireEvent.click(await waitForEnabledButton("允许本次操作"));

    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toContain("审批状态已变化"),
    );
    expect(agentClient.approveRun).not.toHaveBeenCalled();
  });

  it("resumes a rejected approval so the Run records its terminal outcome", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "approval-session", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockResolvedValue(
      userTranscript("approval-session", "approval-run"),
    );
    vi.mocked(agentClient.getRunStatus).mockResolvedValue(
      status("approval-run", {
        status: "waiting_approval",
        pending_approval_ref: "approval-a",
      }),
    );
    vi.mocked(agentClient.approveRun).mockResolvedValue({
      schema_version: "1.0",
      status: "rejected",
    });
    vi.mocked(agentClient.resumeRun).mockResolvedValue(
      status("approval-run", {
        status: "failed",
        safe_error_code: "run_failed",
      }),
    );
    vi.mocked(agentClient.watchRun).mockReturnValue(new Promise(() => {}));

    render(<ChatPage />);
    await screen.findByRole("region", { name: "待审批操作" });
    fireEvent.click(await waitForEnabledButton("拒绝"));

    await waitFor(() => expect(agentClient.resumeRun).toHaveBeenCalledOnce());
    expect(agentClient.resumeRun).toHaveBeenCalledWith(
      "approval-session",
      "approval-run",
      expect.any(String),
      2,
      {
        modelCredential,
        model: selectedModel,
        signal: expect.any(AbortSignal),
      },
    );
  });

  it("releases the approval action lock while watching the next approval", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "approval-session", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockResolvedValue(
      userTranscript("approval-session", "approval-run"),
    );
    vi.mocked(agentClient.getRunStatus)
      .mockResolvedValueOnce(
        status("approval-run", {
          status: "waiting_approval",
          state_version: 2,
          pending_approval_ref: "approval-a",
        }),
      )
      .mockResolvedValueOnce(
        status("approval-run", {
          status: "waiting_approval",
          state_version: 2,
          pending_approval_ref: "approval-a",
        }),
      )
      .mockResolvedValueOnce(
        status("approval-run", {
          status: "waiting_approval",
          state_version: 2,
          pending_approval_ref: "approval-a",
        }),
      )
      .mockResolvedValue(
        status("approval-run", {
          status: "waiting_approval",
          state_version: 4,
          pending_approval_ref: "approval-b",
        }),
      );
    vi.mocked(agentClient.approveRun).mockResolvedValue({
      schema_version: "1.0",
      status: "approved",
    });
    vi.mocked(agentClient.resumeRun)
      .mockResolvedValueOnce(
        status("approval-run", {
          status: "waiting_approval",
          state_version: 4,
          pending_approval_ref: "approval-b",
        }),
      )
      .mockResolvedValue(status("approval-run", { status: "succeeded" }));
    vi.mocked(agentClient.watchRun).mockReturnValue(new Promise(() => {}));

    render(<ChatPage />);
    await screen.findByRole("region", { name: "待审批操作" });
    fireEvent.click(await waitForEnabledButton("允许本次操作"));
    await waitFor(() => expect(agentClient.watchRun).toHaveBeenCalledOnce());

    const secondApproval = await waitForEnabledButton("允许本次操作");
    expect((secondApproval as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(secondApproval);

    await waitFor(() =>
      expect(agentClient.approveRun).toHaveBeenCalledTimes(2),
    );
    expect(agentClient.approveRun).toHaveBeenLastCalledWith(
      "approval-session",
      "approval-run",
      "approval-b",
      expect.any(String),
      4,
      "approve",
      expect.any(AbortSignal),
    );
  });

  it("dismisses the approval summary and placeholder once the resumed Run reports activity", async () => {
    const pendingResume = deferred<AgentRunStatus>();
    let watchOptions: WatchRunOptions | undefined;
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "approval-session", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockResolvedValue(
      userTranscript("approval-session", "approval-run"),
    );
    vi.mocked(agentClient.getRunStatus).mockResolvedValue(
      status("approval-run", {
        status: "waiting_approval",
        state_version: 2,
        pending_approval_ref: "approval-a",
      }),
    );
    vi.mocked(agentClient.approveRun).mockResolvedValue({
      schema_version: "1.0",
      status: "approved",
    });
    vi.mocked(agentClient.resumeRun).mockReturnValue(pendingResume.promise);
    vi.mocked(agentClient.watchRun).mockImplementation(
      (_sessionId, _runId, options) => {
        watchOptions = options;
        return new Promise(() => {});
      },
    );

    render(<ChatPage />);
    await screen.findByRole("region", { name: "待审批操作" });
    fireEvent.click(await waitForEnabledButton("允许本次操作"));

    await waitFor(() =>
      expect(screen.getByTestId("composer-placeholder").textContent).toBe(
        "已批准，正在执行...",
      ),
    );
    expect(screen.getByTestId("interaction-summary")).toBeTruthy();
    // The decided approval must not remain actionable while the resume command
    // it authorized is still running.
    expect(screen.queryByRole("region", { name: "待审批操作" })).toBeNull();

    const activity: AgentEventEnvelope = {
      schema_version: "1.0",
      event_id: "resumed-tool-event",
      run_id: "approval-run",
      sequence: 5,
      event_type: "tool.intent",
      payload_type: "ToolIntent",
      durability: "durable_fact",
      payload: { invocation_id: "inv-1", capability_id: "memory.update" },
    };
    await act(async () => watchOptions?.onEvent(activity));

    await waitFor(
      // The summary is held for a short minimum readable time before the
      // resumed activity may dismiss it.
      () => expect(screen.queryByTestId("interaction-summary")).toBeNull(),
      { timeout: 3000 },
    );
    expect(screen.queryByRole("region", { name: "待审批操作" })).toBeNull();
    expect(screen.getByTestId("composer-placeholder").textContent).toBe(
      "正在处理...",
    );
  });

  it("dismisses the answered question summary once the answer resumes the Run", async () => {
    const question = {
      question_id: "question-choice",
      kind: "choice" as const,
      question: "要使用哪个模型回答？",
      options: [
        { option_id: "option-fast", label: "快速模型" },
        { option_id: "option-precise", label: "精确模型" },
      ],
      expires_at: "2026-11-21T00:30:00Z",
    };
    const waiting = status("waiting-run", {
      status: "waiting_input",
      state_version: 3,
      last_durable_sequence: 2,
      pending_question: question,
    });
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "waiting-session", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockResolvedValueOnce(
      userTranscript("waiting-session", "waiting-run"),
    );
    vi.mocked(agentClient.getRunStatus)
      .mockResolvedValueOnce(waiting)
      .mockResolvedValueOnce(waiting);
    vi.mocked(agentClient.watchRun).mockReturnValue(new Promise(() => {}));
    vi.mocked(agentClient.answerQuestion).mockResolvedValue({
      ...status("waiting-run", {
        status: "running",
        state_version: 4,
        last_durable_sequence: 3,
      }),
      receipt: {
        schema_version: "1.0",
        command_id: "answer-command",
        command_digest: "sha256:" + "0".repeat(64),
        run_id: "waiting-run",
        question_id: "question-choice",
        status: "answered",
      },
    });

    render(<ChatPage />);
    await screen.findByTestId("ask-user-card");
    fireEvent.click(screen.getByRole("button", { name: "精确模型" }));

    await waitFor(() =>
      expect(agentClient.answerQuestion).toHaveBeenCalledOnce(),
    );
    expect(await screen.findByTestId("interaction-summary")).toBeTruthy();
    expect(screen.queryByTestId("ask-user-card")).toBeNull();

    // The answered-question receipt is feedback, not a permanent composer
    // panel: once the answer resumed the Run it must retract after the
    // minimum readable time, exactly like a decided approval.
    await waitFor(
      () => expect(screen.queryByTestId("interaction-summary")).toBeNull(),
      { timeout: 3000 },
    );
  });

  it("does not apply an old Run command response after another Run becomes active in the same session", async () => {
    const approvalCommand = deferred<{
      schema_version: "1.0";
      status: string;
    }>();
    let watchOptions: WatchRunOptions | undefined;
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "shared-session", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockResolvedValue(
      userTranscript("shared-session", "run-a"),
    );
    vi.mocked(agentClient.getRunStatus).mockResolvedValue(
      status("run-a", {
        status: "waiting_approval",
        pending_approval_ref: "approval-a",
      }),
    );
    vi.mocked(agentClient.watchRun).mockImplementation(
      (_sessionId, _runId, options) => {
        watchOptions = options;
        return new Promise((_resolve, reject) => {
          options.signal?.addEventListener(
            "abort",
            () => reject(new DOMException("Aborted", "AbortError")),
            { once: true },
          );
        });
      },
    );
    vi.mocked(agentClient.approveRun).mockReturnValueOnce(
      approvalCommand.promise,
    );

    render(<ChatPage />);
    await waitFor(() =>
      expect(screen.getByRole("region", { name: "待审批操作" })).toBeTruthy(),
    );
    await waitFor(() => expect(watchOptions).toBeDefined());
    fireEvent.click(await waitForEnabledButton("允许本次操作"));
    await waitFor(() => expect(agentClient.approveRun).toHaveBeenCalledOnce());
    expect(agentClient.getRunStatus).toHaveBeenCalledTimes(2);

    await act(async () => {
      watchOptions?.onStatus?.(
        status("run-b", {
          status: "running",
          state_version: 1,
          last_durable_sequence: 0,
        }),
      );
    });
    await waitFor(() =>
      expect(screen.queryByRole("region", { name: "待审批操作" })).toBeNull(),
    );

    await act(async () => {
      approvalCommand.resolve({ schema_version: "1.0", status: "denied" });
      await approvalCommand.promise;
    });

    expect(agentClient.getRunStatus).toHaveBeenCalledTimes(2);
    expect(agentClient.resumeRun).not.toHaveBeenCalled();
    expect(screen.queryByRole("region", { name: "待审批操作" })).toBeNull();
  });

  it("releases only the cancelled Run's busy state when switching sessions", async () => {
    const cancelAStatus = deferred<AgentRunStatus>();
    const cancelBCommand = deferred<AgentRunStatus>();
    const acceptedB = deferred<AgentRunAccepted>();
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
      { session_id: "session-b", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockImplementation((sessionId) =>
      Promise.resolve(
        sessionId === "session-a" ? userTranscript(sessionId, "run-a") : [],
      ),
    );
    let statusReadsA = 0;
    vi.mocked(agentClient.getRunStatus).mockImplementation(
      (sessionId, runId) => {
        if (sessionId === "session-a") {
          statusReadsA += 1;
          return statusReadsA === 1
            ? Promise.resolve(status(runId, { status: "running" }))
            : cancelAStatus.promise;
        }
        return Promise.resolve(status("run-b", { status: "running" }));
      },
    );
    vi.mocked(agentClient.watchRun).mockImplementation(
      (_sessionId, _runId, options) =>
        new Promise((_resolve, reject) => {
          options.signal?.addEventListener(
            "abort",
            () => reject(new DOMException("Aborted", "AbortError")),
            { once: true },
          );
        }),
    );
    vi.mocked(agentClient.cancelRun).mockImplementation((sessionId, runId) =>
      sessionId === "session-b"
        ? cancelBCommand.promise
        : Promise.resolve(status(runId, { status: "cancelled" })),
    );
    vi.mocked(agentClient.acceptRun).mockReturnValueOnce(acceptedB.promise);

    render(<ChatPage />);
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Stop test run" }),
      ).toBeTruthy(),
    );
    fireEvent.click(screen.getByRole("button", { name: "Stop test run" }));
    await waitFor(() =>
      expect(agentClient.getRunStatus).toHaveBeenCalledTimes(2),
    );

    fireEvent.click(
      screen.getAllByRole("button", { name: "Open session-b" })[0]!,
    );
    await waitFor(() =>
      expect(
        screen
          .getAllByTestId("active-session")
          .every((node) => node.textContent === "session-b"),
      ).toBe(true),
    );
    const sendButton = screen.getByRole("button", {
      name: "Send test message",
    });
    expect((sendButton as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(sendButton);
    await waitFor(() =>
      expect(agentClient.acceptRun).toHaveBeenCalledWith(
        "session-b",
        "new identity request",
        expect.any(String),
        {
          modelCredential,
          model: selectedModel,
          reasoning: "auto",
          permissionMode: "manual",
          signal: expect.any(AbortSignal),
        },
      ),
    );
    expect((sendButton as HTMLButtonElement).disabled).toBe(true);

    await act(async () => {
      acceptedB.resolve({
        schema_version: "1.0",
        session_id: "session-b",
        run_id: "run-b",
        status: "running",
        state_version: 1,
        last_durable_sequence: 0,
      });
      await acceptedB.promise;
    });
    const stopButton = await screen.findByRole("button", {
      name: "Stop test run",
    });
    expect((stopButton as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(stopButton);
    await waitFor(() =>
      expect(agentClient.cancelRun).toHaveBeenCalledWith(
        "session-b",
        "run-b",
        expect.any(String),
        expect.any(Number),
        expect.any(AbortSignal),
      ),
    );
    expect((stopButton as HTMLButtonElement).disabled).toBe(true);

    await act(async () => {
      cancelAStatus.resolve(status("run-a", { status: "running" }));
      await cancelAStatus.promise;
    });
    expect(agentClient.cancelRun).toHaveBeenCalledTimes(1);
    expect((stopButton as HTMLButtonElement).disabled).toBe(true);

    await act(async () => {
      cancelBCommand.resolve(status("run-b", { status: "cancelled" }));
      await cancelBCommand.promise;
    });
  });

  it("keeps an empty session list after startup and creates a session on the first send", async () => {
    vi.mocked(agentClient.listSessions)
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([
        { session_id: "created-on-send", created_at: null },
      ]);
    vi.mocked(agentClient.createSession).mockResolvedValueOnce({
      schema_version: "1.0",
      session_id: "created-on-send",
    });
    vi.mocked(agentClient.generateSessionTitle).mockResolvedValue({
      schema_version: "1.0",
      title: "首轮标题",
    });

    render(<ChatPage />);
    await waitFor(() =>
      expect(agentClient.listSessions).toHaveBeenCalledOnce(),
    );
    expect(agentClient.createSession).not.toHaveBeenCalled();
    expect(screen.getAllByTestId("active-session")[0]?.textContent).toBe("");

    const send = screen.getByTestId("composer-send") as HTMLButtonElement;
    await waitFor(() => expect(send.disabled).toBe(false));
    fireEvent.click(send);

    await waitFor(() =>
      expect(agentClient.createSession).toHaveBeenCalledOnce(),
    );
    expect(
      vi.mocked(agentClient.createSession).mock.calls[0]?.[0],
    ).toBeTruthy();
    await waitFor(() => expect(agentClient.acceptRun).toHaveBeenCalledOnce());
    expect(vi.mocked(agentClient.acceptRun).mock.calls[0]?.[0]).toBe(
      "created-on-send",
    );
    await waitFor(() =>
      expect(agentClient.generateSessionTitle).not.toHaveBeenCalled(),
    );
  });

  it("starts a new conversation instead of resuming the last one when a media reference asks for it", async () => {
    vi.mocked(agentClient.listSessions)
      .mockResolvedValueOnce([
        { session_id: "previous-session", created_at: null },
      ])
      .mockResolvedValueOnce([
        { session_id: "media-session", created_at: null },
      ]);
    vi.mocked(agentClient.createSession).mockResolvedValueOnce({
      schema_version: "1.0",
      session_id: "media-session",
    });

    queueNewChatIntent();
    render(<ChatPage />);

    await waitFor(() =>
      expect(agentClient.createSession).toHaveBeenCalledOnce(),
    );
    await waitFor(() =>
      expect(screen.getAllByTestId("active-session")[0]?.textContent).toBe(
        "media-session",
      ),
    );
    expect(agentClient.getTranscript).not.toHaveBeenCalledWith(
      "previous-session",
      expect.anything(),
    );
    // The intent is consumed once: a later identity hydration must not create
    // another empty conversation.
    expect(consumeNewChatIntent()).toBe(false);
  });

  it("shows the deterministic fallback title until the server stores a title", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      {
        session_id: "session-fallback",
        created_at: null,
        title: null,
        fallback_title: "推荐近两年内最好看的治愈系动画",
      },
      { session_id: "session-empty", created_at: null, title: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockResolvedValue([]);

    render(<ChatPage />);

    await waitFor(() =>
      expect([
        ...new Set(
          screen
            .getAllByTestId("session-title")
            .map((node) => node.textContent),
        ),
      ]).toEqual(["推荐近两年内最好看的治愈系动画", "新对话"]),
    );
  });

  it("prefers the stored title over the fallback title", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      {
        session_id: "session-titled",
        created_at: null,
        title: "求黑深残动画推荐",
        fallback_title: "推荐一些黑深残动画",
      },
    ]);
    vi.mocked(agentClient.getTranscript).mockResolvedValue([]);

    render(<ChatPage />);

    await waitFor(() =>
      expect(screen.getAllByTestId("session-title")[0]?.textContent).toBe(
        "求黑深残动画推荐",
      ),
    );
  });

  it("keeps the session list empty after deleting the last session", async () => {
    vi.mocked(agentClient.listSessions)
      .mockResolvedValueOnce([{ session_id: "only-session", created_at: null }])
      .mockResolvedValueOnce([]);
    vi.mocked(agentClient.getTranscript).mockResolvedValue([]);
    vi.mocked(agentClient.deleteSession).mockResolvedValue();
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);

    render(<ChatPage />);
    await waitFor(() =>
      expect(agentClient.getTranscript).toHaveBeenCalledOnce(),
    );
    fireEvent.click(
      screen.getAllByRole("button", { name: "Delete only-session" })[0]!,
    );

    await waitFor(() =>
      expect(agentClient.deleteSession).toHaveBeenCalledWith(
        "only-session",
        expect.any(AbortSignal),
      ),
    );
    await waitFor(() =>
      expect(screen.getAllByTestId("active-session")[0]?.textContent).toBe(""),
    );
    expect(agentClient.createSession).not.toHaveBeenCalled();
    expect(screen.queryAllByTestId("session-id")).toHaveLength(0);
    confirm.mockRestore();
  });

  it("clears the session search query after identity changes", async () => {
    vi.mocked(agentClient.listSessions)
      .mockResolvedValueOnce([{ session_id: "old-session", created_at: null }])
      .mockResolvedValueOnce([{ session_id: "new-session", created_at: null }]);
    vi.mocked(agentClient.getTranscript).mockResolvedValue([]);

    render(<ChatPage />);
    await waitFor(() =>
      expect(screen.getAllByTestId("active-session")[0]?.textContent).toBe(
        "old-session",
      ),
    );
    fireEvent.change(screen.getAllByRole("textbox", { name: "会话搜索" })[0]!, {
      target: { value: "private old query" },
    });
    expect(
      (
        screen.getAllByRole("textbox", {
          name: "会话搜索",
        })[1] as HTMLInputElement
      ).value,
    ).toBe("private old query");

    await act(async () => {
      window.dispatchEvent(new Event("agent:identity-changed"));
    });

    await waitFor(() =>
      expect(
        screen
          .getAllByRole("textbox", { name: "会话搜索" })
          .every((input) => (input as HTMLInputElement).value === ""),
      ).toBe(true),
    );
    expect(screen.getAllByTestId("active-session")[0]?.textContent).toBe(
      "new-session",
    );
  });

  async function startToolRun() {
    const watch = deferred<AgentRunStatus>();
    const holder: { options?: WatchRunOptions } = {};
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "tool-session", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript)
      .mockResolvedValueOnce(userTranscript("tool-session", "tool-run"))
      .mockResolvedValueOnce([
        {
          entry_id: "tool-assistant",
          run_id: "new-request-run",
          turn_id: "new-request-run",
          attempt_no: 1,
          role: "assistant",
          content: "tool transcript answer",
          source_version: "rev-tool-assistant",
          citations: [
            {
              schema_version: "web-source-reference-v1",
              source_id: "web-src-tool",
              url: "https://example.com/verified-guide",
              title: "验证来源",
              read: true,
              available: true,
            },
          ],
        },
      ]);
    vi.mocked(agentClient.getRunStatus).mockResolvedValueOnce(
      status("tool-run"),
    );
    vi.mocked(agentClient.watchRun).mockImplementation(
      (_sessionId, _runId, options) => {
        holder.options = options;
        return watch.promise;
      },
    );
    render(<ChatPage />);
    await waitFor(() =>
      expect(
        screen.getByTestId("composer-send").getAttribute("data-ready"),
      ).toBe("true"),
    );
    fireEvent.click(screen.getByTestId("composer-send"));
    await waitFor(() => expect(holder.options).toBeDefined());
    return { watch, holder };
  }

  it("renders a tool step and keeps it after the Run transcript reload", async () => {
    const { watch, holder } = await startToolRun();
    const intent = toolEvent("tool.intent", "new-request-run", 2, {
      invocation_id: "invocation-1",
      capability_id: "session.conversation.search",
      action_id: "search",
    });
    await act(async () => holder.options?.onEvent(intent));
    expect(screen.getByTestId("activity-step").textContent).toBe(
      "搜索会话历史|running",
    );

    await act(async () => holder.options?.onEvent(intent));
    expect(screen.getAllByTestId("activity-step")).toHaveLength(1);

    await act(async () =>
      holder.options?.onEvent(
        toolEvent("tool.completed", "new-request-run", 3, {
          invocation_id: "invocation-1",
          status: "succeeded",
          latency_ms: 12,
          output_digest: "digest-1",
          capability_id: "session.conversation.search",
          action_id: "search",
        }),
      ),
    );
    expect(screen.getByTestId("activity-step").textContent).toBe(
      "搜索会话历史|success|12",
    );

    await act(async () => {
      watch.resolve(status("new-request-run", { last_durable_sequence: 3 }));
      await watch.promise;
    });
    await waitFor(() =>
      expect(screen.getByText("tool transcript answer")).toBeTruthy(),
    );
    const steps = screen.getAllByTestId("activity-step");
    expect(steps).toHaveLength(1);
    expect(steps[0]?.textContent).toBe("搜索会话历史|success|12");
  });

  it("keeps the collapsed activity history after a readable-result transcript reload", async () => {
    const { watch, holder } = await startToolRun();
    await act(async () =>
      holder.options?.onEvent(
        toolEvent("tool.intent", "new-request-run", 2, {
          invocation_id: "invocation-readable",
          capability_id: "bangumi.api",
          action_id: "invoke",
        }),
      ),
    );
    await act(async () =>
      holder.options?.onEvent(
        toolEvent("tool.completed", "new-request-run", 3, {
          invocation_id: "invocation-readable",
          status: "succeeded",
          latency_ms: 42,
          output_digest: "digest-readable",
          capability_id: "bangumi.api",
          action_id: "invoke",
        }),
      ),
    );

    await act(async () => {
      watch.resolve(status("new-request-run", { last_durable_sequence: 3 }));
      await watch.promise;
    });
    await waitFor(() =>
      expect(screen.getByText("tool transcript answer")).toBeTruthy(),
    );
    expect(screen.getByTestId("activity-step").textContent).toBe(
      "Bangumi 资料查询|success|42",
    );

    // run.result_readable triggers a transcript-only reload after completion.
    // The server returns the same persisted Run entry without activity rows.
    vi.mocked(agentClient.getTranscript).mockResolvedValueOnce([
      {
        entry_id: "tool-assistant",
        run_id: "new-request-run",
        turn_id: "new-request-run",
        attempt_no: 1,
        role: "assistant",
        content: "tool transcript answer",
        source_version: "rev-tool-assistant",
      },
    ]);
    await act(async () => {
      window.dispatchEvent(
        new CustomEvent("otakuneko:chat:result-readable", {
          detail: { sessionId: "tool-session" },
        }),
      );
      await Promise.resolve();
    });
    await waitFor(() =>
      expect(agentClient.getTranscript).toHaveBeenCalledTimes(3),
    );
    const steps = screen.getAllByTestId("activity-step");
    expect(steps).toHaveLength(1);
    expect(steps[0]?.textContent).toBe("Bangumi 资料查询|success|42");
  });

  it("shows verified sources after the terminal transcript reload, exactly once", async () => {
    const { watch } = await startToolRun();
    expect(screen.queryAllByTestId("message-citations")).toHaveLength(0);

    await act(async () => {
      watch.resolve(status("new-request-run", { last_durable_sequence: 3 }));
      await watch.promise;
    });
    await waitFor(() =>
      expect(screen.getAllByTestId("message-citations")).toHaveLength(1),
    );
    expect(screen.getByTestId("message-citations").textContent).toBe(
      "https://example.com/verified-guide",
    );

    // A repeated readable reload replaces the transcript instead of appending.
    await act(async () => {
      window.dispatchEvent(
        new CustomEvent("otakuneko:chat:result-readable", {
          detail: { sessionId: "tool-session" },
        }),
      );
      await Promise.resolve();
    });
    await waitFor(() =>
      expect(agentClient.getTranscript).toHaveBeenCalledTimes(3),
    );
    expect(screen.getAllByTestId("message-citations")).toHaveLength(1);
  });

  it("maps Bangumi tool capabilities to viewer-facing display names", async () => {
    const { watch, holder } = await startToolRun();
    await act(async () =>
      holder.options?.onEvent(
        toolEvent("tool.intent", "new-request-run", 2, {
          invocation_id: "invocation-bangumi",
          capability_id: "bangumi.api",
          action_id: "invoke",
        }),
      ),
    );
    await act(async () =>
      holder.options?.onEvent(
        toolEvent("tool.intent", "new-request-run", 3, {
          invocation_id: "invocation-reviews",
          capability_id: "bangumi.reviews",
          action_id: "invoke",
        }),
      ),
    );
    expect(
      screen.getAllByTestId("activity-step").map((step) => step.textContent),
    ).toEqual(["Bangumi 资料查询|running", "Bangumi 观众评价|running"]);

    await act(async () => {
      watch.resolve(status("new-request-run"));
      await watch.promise;
    });
    await waitFor(() =>
      expect(screen.getByText("tool transcript answer")).toBeTruthy(),
    );
  });

  it("marks a failed tool step with its error code", async () => {
    const { watch, holder } = await startToolRun();
    await act(async () =>
      holder.options?.onEvent(
        toolEvent("tool.intent", "new-request-run", 2, {
          invocation_id: "invocation-2",
          capability_id: "session.conversation.search",
          action_id: "search",
        }),
      ),
    );
    await act(async () =>
      holder.options?.onEvent(
        toolEvent("tool.failed", "new-request-run", 3, {
          invocation_id: "invocation-2",
          status: "failed",
          latency_ms: 5,
          output_digest: null,
          capability_id: "session.conversation.search",
          action_id: "search",
          error_category: "policy",
          error_code: "permission_denied",
        }),
      ),
    );
    expect(screen.getByTestId("activity-step").textContent).toBe(
      "搜索会话历史|error|5|permission_denied",
    );

    await act(async () => {
      watch.resolve(status("new-request-run"));
      await watch.promise;
    });
    await waitFor(() =>
      expect(screen.getByText("tool transcript answer")).toBeTruthy(),
    );
    expect(screen.getByTestId("activity-step").textContent).toBe(
      "搜索会话历史|error|5|permission_denied",
    );
  });

  it("records a budget rejection as unexecuted instead of a tool failure", async () => {
    const { watch, holder } = await startToolRun();
    await act(async () =>
      holder.options?.onEvent(
        toolEvent("tool.failed", "new-request-run", 2, {
          invocation_id: "invocation-budget",
          status: "rejected",
          latency_ms: null,
          output_digest: null,
          capability_id: "bangumi.reviews",
          action_id: "fetch",
          error_category: "budget",
          error_code: "budget_exhausted",
        }),
      ),
    );
    expect(screen.getByTestId("activity-step").textContent).toBe(
      "Bangumi 观众评价|rejected|budget_exhausted",
    );

    await act(async () => {
      watch.resolve(status("new-request-run"));
      await watch.promise;
    });
    await waitFor(() =>
      expect(screen.getByText("tool transcript answer")).toBeTruthy(),
    );
    expect(screen.getByTestId("activity-step").textContent).toBe(
      "Bangumi 观众评价|rejected|budget_exhausted",
    );
  });

  it.each([
    "budget_exhausted",
    "context_capacity_exceeded",
    "context_recovery_exhausted",
  ])("uses the live run.failed code %s when the status endpoint masks it", async (code) => {
    const { watch, holder } = await startToolRun();
    await act(async () =>
      holder.options?.onEvent({
        ...toolEvent("run.failed", "new-request-run", 3, {
          status: "failed",
          error_code: code,
        }),
        payload_type: "RunEvent",
      }),
    );
    await act(async () => {
      watch.resolve(
        status("new-request-run", {
          status: "failed",
          safe_error_code: "run_failed",
        }),
      );
      await watch.promise;
    });

    await waitFor(() =>
      expect(screen.getByTestId("active-run-view").textContent).toBe(
        `new-request-run|failed|${code}`,
      ),
    );
  });

  it("marks a tool step as interrupted for an unknown outcome and ignores malformed events", async () => {
    const { watch, holder } = await startToolRun();
    await act(async () =>
      holder.options?.onEvent(
        toolEvent("tool.intent", "new-request-run", 2, {
          invocation_id: "invocation-3",
          capability_id: "session.conversation.search",
          action_id: "search",
        }),
      ),
    );
    await act(async () =>
      holder.options?.onEvent(
        toolEvent("tool.unknown_outcome", "new-request-run", 3, {
          invocation_id: "invocation-3",
          status: "unknown_outcome",
          latency_ms: null,
          output_digest: null,
          capability_id: "session.conversation.search",
          action_id: "search",
        }),
      ),
    );
    expect(screen.getByTestId("activity-step").textContent).toBe(
      "搜索会话历史|interrupted",
    );

    await act(async () =>
      holder.options?.onEvent(
        toolEvent("tool.intent", "new-request-run", 4, {
          capability_id: "session.conversation.search",
        }),
      ),
    );
    await act(async () =>
      holder.options?.onEvent(
        toolEvent("tool.unknown", "new-request-run", 5, {}),
      ),
    );
    expect(screen.getAllByTestId("activity-step")).toHaveLength(1);

    await act(async () => {
      watch.resolve(status("new-request-run"));
      await watch.promise;
    });
    await waitFor(() =>
      expect(screen.getByText("tool transcript answer")).toBeTruthy(),
    );
    expect(screen.getByTestId("activity-step").textContent).toBe(
      "搜索会话历史|interrupted",
    );
  });

  it("restores activity steps by replaying durable Run events", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "history-session", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockResolvedValue([
      {
        entry_id: "history-assistant",
        run_id: "history-run",
        turn_id: "history-run",
        attempt_no: 1,
        role: "assistant",
        content: "history answer",
      },
    ]);
    vi.mocked(agentClient.getRunStatus).mockResolvedValueOnce(
      status("history-run"),
    );
    vi.mocked(agentClient.watchRun).mockImplementation(
      async (_sessionId, _runId, options) => {
        options.onEvent?.(
          toolEvent("model.started", "history-run", 1, {
            model_call_id: "model-history",
          }),
        );
        options.onEvent?.(
          toolEvent("model.completed", "history-run", 2, {
            model_call_id: "model-history",
            decision: "invoke",
            finish_reason: "tool_calls",
            latency_ms: 40,
          }),
        );
        options.onEvent?.(
          toolEvent("tool.intent", "history-run", 3, {
            invocation_id: "history-invocation",
            capability_id: "session.conversation.search",
            action_id: "search",
          }),
        );
        options.onEvent?.(
          toolEvent("tool.completed", "history-run", 4, {
            invocation_id: "history-invocation",
            status: "succeeded",
            latency_ms: 12,
            output_digest: "digest-history",
            capability_id: "session.conversation.search",
            action_id: "search",
          }),
        );
        return status("history-run", { last_durable_sequence: 4 });
      },
    );

    render(<ChatPage />);
    await screen.findByText("history answer");
    await waitFor(() =>
      expect(agentClient.watchRun).toHaveBeenCalledWith(
        "history-session",
        "history-run",
        expect.objectContaining({ afterSequence: 0 }),
      ),
    );
    await waitFor(() =>
      expect(
        screen.getAllByTestId("activity-step").map((step) => step.textContent),
      ).toEqual(["决定调用工具|success|40", "搜索会话历史|success|12"]),
    );
    // The replayed turn must stay on its transcript message, not spawn a second
    // assistant bubble.
    expect(screen.getAllByText("history answer")).toHaveLength(1);
  });

  it("replays a live Run timeline without duplicating the streamed answer", async () => {
    const watch = deferred<AgentRunStatus>();
    const holder: { options?: WatchRunOptions } = {};
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "live-session", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockResolvedValue([
      {
        entry_id: "live-assistant",
        run_id: "live-run",
        turn_id: "live-run",
        attempt_no: 1,
        role: "assistant",
        content: "partial answer",
      },
    ]);
    vi.mocked(agentClient.getRunStatus).mockResolvedValueOnce(
      status("live-run", { status: "running", last_durable_sequence: 1 }),
    );
    vi.mocked(agentClient.watchRun).mockImplementation(
      (_sessionId, _runId, options) => {
        holder.options = options;
        return watch.promise;
      },
    );

    render(<ChatPage />);
    await waitFor(() => expect(holder.options).toBeDefined());
    expect(agentClient.watchRun).toHaveBeenCalledWith(
      "live-session",
      "live-run",
      expect.objectContaining({ afterSequence: 0 }),
    );
    await act(async () =>
      holder.options?.onEvent(
        toolEvent("tool.intent", "live-run", 1, {
          invocation_id: "live-invocation",
          capability_id: "session.conversation.search",
          action_id: "search",
        }),
      ),
    );
    const delta = (text: string): AgentEventEnvelope => ({
      schema_version: "1.0",
      event_id: `delta-${text}`,
      run_id: "live-run",
      sequence: null,
      event_type: "message.delta",
      payload_type: "MessageDelta",
      durability: "ephemeral_delta",
      payload: { text },
    });
    for (const text of ["partial ", "answer", " plus"]) {
      await act(async () => holder.options?.onEvent(delta(text)));
    }
    // The server replays the whole delta buffer; only the part that the
    // transcript did not have yet may be appended.
    expect(screen.getAllByText("partial answer plus")).toHaveLength(1);
    expect(screen.getByTestId("activity-step").textContent).toBe(
      "搜索会话历史|running",
    );
    await act(async () => {
      watch.resolve(
        status("live-run", { status: "running", last_durable_sequence: 1 }),
      );
      await watch.promise;
    });
  });

  it("shows the pending question from Run status and answers a choice", async () => {
    const question = {
      question_id: "question-choice",
      kind: "choice" as const,
      question: "要使用哪个模型回答？",
      options: [
        { option_id: "option-fast", label: "快速模型" },
        { option_id: "option-precise", label: "精确模型" },
      ],
      expires_at: "2026-11-21T00:30:00Z",
    };
    const waiting = status("waiting-run", {
      status: "waiting_input",
      state_version: 3,
      last_durable_sequence: 2,
      pending_question: question,
    });
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "waiting-session", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockResolvedValueOnce(
      userTranscript("waiting-session", "waiting-run"),
    );
    vi.mocked(agentClient.getRunStatus)
      .mockResolvedValueOnce(waiting)
      .mockResolvedValueOnce(waiting);
    vi.mocked(agentClient.watchRun).mockReturnValue(new Promise(() => {}));
    vi.mocked(agentClient.answerQuestion).mockResolvedValue({
      ...status("waiting-run", {
        status: "running",
        state_version: 4,
        last_durable_sequence: 3,
      }),
      receipt: {
        schema_version: "1.0",
        command_id: "answer-command",
        command_digest: "sha256:" + "0".repeat(64),
        run_id: "waiting-run",
        question_id: "question-choice",
        status: "answered",
      },
    });

    render(<ChatPage />);
    await screen.findByTestId("ask-user-card");
    expect(screen.getByText("要使用哪个模型回答？")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "精确模型" }));

    await waitFor(() =>
      expect(agentClient.answerQuestion).toHaveBeenCalledOnce(),
    );
    const call = vi.mocked(agentClient.answerQuestion).mock.calls[0];
    expect(call?.[0]).toBe("waiting-session");
    expect(call?.[1]).toBe("waiting-run");
    expect(call?.[2]).toMatchObject({ question_id: "question-choice" });
    expect(call?.[3]).toBeTruthy();
    expect(call?.[4]).toBe(3);
    expect(call?.[5]).toEqual({ kind: "choice", option_id: "option-precise" });
    expect(call?.[6]).toMatchObject({
      modelCredential,
      model: selectedModel,
    });
    await waitFor(() =>
      expect(screen.queryByTestId("ask-user-card")).toBeNull(),
    );
  });

  it("keeps the pending question with an error when answering fails", async () => {
    const question = {
      question_id: "question-text",
      kind: "text" as const,
      question: "请输入作品名称",
      options: [],
      expires_at: "2026-11-21T00:30:00Z",
    };
    const waiting = status("waiting-text-run", {
      status: "waiting_input",
      state_version: 7,
      last_durable_sequence: 2,
      pending_question: question,
    });
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "waiting-text-session", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockResolvedValueOnce(
      userTranscript("waiting-text-session", "waiting-text-run"),
    );
    vi.mocked(agentClient.getRunStatus)
      .mockResolvedValueOnce(waiting)
      .mockResolvedValueOnce(waiting);
    vi.mocked(agentClient.watchRun).mockReturnValue(new Promise(() => {}));
    vi.mocked(agentClient.answerQuestion).mockRejectedValueOnce(
      new Error("network down"),
    );

    render(<ChatPage />);
    await screen.findByTestId("ask-user-card");

    fireEvent.click(screen.getByRole("button", { name: "提交文本回答" }));

    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toBe(
        "回答提交失败，请重试。",
      ),
    );
    expect(screen.getByTestId("ask-user-card")).toBeTruthy();
  });

  it("freezes the paid web retrieval choice into the Run request", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockResolvedValueOnce([]);

    render(<ChatPage />);
    await waitFor(() => {
      const initial = JSON.parse(
        screen.getByTestId("composer-web-retrieval").textContent ?? "{}",
      ) as { available: boolean; checked: boolean; currentRun: unknown };
      expect(initial).toMatchObject({ available: true, checked: false });
      expect(initial.currentRun).toBeNull();
    });
    await waitFor(() =>
      expect(
        screen.getByTestId("composer-send").getAttribute("data-ready"),
      ).toBe("true"),
    );

    fireEvent.click(screen.getByTestId("composer-web-retrieval-toggle"));
    await waitFor(() => {
      const toggled = JSON.parse(
        screen.getByTestId("composer-web-retrieval").textContent ?? "{}",
      ) as { checked: boolean };
      expect(toggled.checked).toBe(true);
    });

    fireEvent.click(screen.getByTestId("composer-send"));
    await waitFor(() =>
      expect(agentClient.acceptRun).toHaveBeenCalledWith(
        "session-a",
        "new identity request",
        expect.any(String),
        expect.objectContaining({
          webRetrieval: { enabled: true },
        }),
      ),
    );
    // The one-off choice is consumed: the next Run starts unchecked.
    await waitFor(() => {
      const after = JSON.parse(
        screen.getByTestId("composer-web-retrieval").textContent ?? "{}",
      ) as { checked: boolean };
      expect(after.checked).toBe(false);
    });
  });

  it("keeps a new choice made while the send config refresh is in flight", async () => {
    const refreshed = deferred<WebRetrievalConfig>();
    const accepted = deferred<AgentRunAccepted>();
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockResolvedValueOnce([]);
    vi.mocked(agentClient.getWebRetrievalConfig)
      .mockResolvedValueOnce(webRetrievalConfig())
      .mockReturnValueOnce(refreshed.promise);
    vi.mocked(agentClient.acceptRun).mockReturnValueOnce(accepted.promise);

    render(<ChatPage />);
    await waitFor(() =>
      expect(
        screen.getByTestId("composer-send").getAttribute("data-ready"),
      ).toBe("true"),
    );

    fireEvent.click(screen.getByTestId("composer-web-retrieval-toggle"));
    await waitFor(() => {
      const toggled = JSON.parse(
        screen.getByTestId("composer-web-retrieval").textContent ?? "{}",
      ) as { checked: boolean };
      expect(toggled.checked).toBe(true);
    });

    fireEvent.click(screen.getByTestId("composer-send"));
    await waitFor(() =>
      expect(agentClient.getWebRetrievalConfig).toHaveBeenCalledTimes(2),
    );

    // The user flips the one-off choice off and on again while the refresh is
    // still pending; the late response must not overwrite it.
    fireEvent.click(screen.getByTestId("composer-web-retrieval-toggle"));
    fireEvent.click(screen.getByTestId("composer-web-retrieval-toggle"));

    refreshed.resolve(webRetrievalConfig());
    await waitFor(() =>
      expect(agentClient.acceptRun).toHaveBeenCalledWith(
        "session-a",
        "new identity request",
        expect.any(String),
        expect.objectContaining({ webRetrieval: { enabled: true } }),
      ),
    );
    // Still pending acceptance: the user's latest choice stays visible.
    expect(
      (
        JSON.parse(
          screen.getByTestId("composer-web-retrieval").textContent ?? "{}",
        ) as { checked: boolean }
      ).checked,
    ).toBe(true);

    accepted.resolve({
      schema_version: "1.0",
      session_id: "new-session",
      run_id: "new-request-run",
      status: "succeeded",
      state_version: 2,
      last_durable_sequence: 1,
    });
    await waitFor(() => {
      const after = JSON.parse(
        screen.getByTestId("composer-web-retrieval").textContent ?? "{}",
      ) as { checked: boolean };
      expect(after.checked).toBe(false);
    });
  });

  it("refuses to send when the refreshed config says retrieval is unavailable", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockResolvedValueOnce([]);
    vi.mocked(agentClient.getWebRetrievalConfig)
      .mockResolvedValueOnce(webRetrievalConfig())
      .mockResolvedValue(
        webRetrievalConfig({
          deployment: {
            available: false,
            feature_enabled: false,
            unavailable_reason: "web_retrieval_disabled",
          },
        }),
      );

    render(<ChatPage />);
    await waitFor(() =>
      expect(
        screen.getByTestId("composer-send").getAttribute("data-ready"),
      ).toBe("true"),
    );
    fireEvent.click(screen.getByTestId("composer-web-retrieval-toggle"));
    await waitFor(() => {
      const toggled = JSON.parse(
        screen.getByTestId("composer-web-retrieval").textContent ?? "{}",
      ) as { checked: boolean };
      expect(toggled.checked).toBe(true);
    });
    fireEvent.click(screen.getByTestId("composer-send"));

    await waitFor(() =>
      expect(
        screen.getByRole("alert").textContent,
      ).toContain("网页检索当前不可用"),
    );
    expect(agentClient.acceptRun).not.toHaveBeenCalled();
  });

  it("restores the draft when the pre-send retrieval check finds it unavailable", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
    ]);
    vi.mocked(agentClient.getWebRetrievalConfig)
      .mockResolvedValueOnce(webRetrievalConfig())
      .mockResolvedValueOnce(
        webRetrievalConfig({
          deployment: {
            available: false,
            feature_enabled: false,
            unavailable_reason: "web_retrieval_disabled",
          },
        }),
      );

    render(<ChatPage />);
    await waitFor(() =>
      expect(
        screen.getByTestId("composer-send").getAttribute("data-ready"),
      ).toBe("true"),
    );
    fireEvent.click(screen.getByTestId("composer-web-retrieval-toggle"));
    await waitFor(() => {
      const toggled = JSON.parse(
        screen.getByTestId("composer-web-retrieval").textContent ?? "{}",
      ) as { checked: boolean };
      expect(toggled.checked).toBe(true);
    });
    fireEvent.click(screen.getByTestId("composer-send"));

    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toContain(
        "网页检索当前不可用",
      ),
    );
    expect(agentClient.acceptRun).not.toHaveBeenCalled();
    const restored = JSON.parse(
      screen.getByTestId("composer-restore").textContent ?? "{}",
    ) as { text: string };
    expect(restored.text).toBe("new identity request");
    await waitFor(() =>
      expect(
        screen.getByTestId("composer-send").getAttribute("data-ready"),
      ).toBe("true"),
    );
  });

  it("holds the send lock before refreshing config so a session switch cannot retarget the message", async () => {
    const refreshed = deferred<WebRetrievalConfig>();
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "alpha-session", created_at: null },
      { session_id: "beta-session", created_at: null },
    ]);
    vi.mocked(agentClient.getWebRetrievalConfig)
      .mockResolvedValueOnce(webRetrievalConfig())
      .mockReturnValueOnce(refreshed.promise);

    render(<ChatPage />);
    await waitFor(() =>
      expect(
        screen.getByTestId("composer-send").getAttribute("data-ready"),
      ).toBe("true"),
    );
    fireEvent.click(screen.getByTestId("composer-web-retrieval-toggle"));
    await waitFor(() => {
      const toggled = JSON.parse(
        screen.getByTestId("composer-web-retrieval").textContent ?? "{}",
      ) as { checked: boolean };
      expect(toggled.checked).toBe(true);
    });
    fireEvent.click(screen.getByTestId("composer-send"));
    await waitFor(() =>
      expect(agentClient.getWebRetrievalConfig).toHaveBeenCalledTimes(2),
    );

    fireEvent.click(
      screen.getAllByRole("button", { name: "Open beta-session" })[0]!,
    );
    expect(
      screen
        .getAllByTestId("active-session")
        .every((node) => node.textContent === "alpha-session"),
    ).toBe(true);

    refreshed.resolve(webRetrievalConfig());
    await waitFor(() => expect(agentClient.acceptRun).toHaveBeenCalledOnce());
    expect(vi.mocked(agentClient.acceptRun).mock.calls[0]?.[0]).toBe(
      "alpha-session",
    );
  });

  it("consumes the one-off retrieval choice after recovering an accepted POST", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "session-a", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript)
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce(
        userTranscript("session-a", "run-a").map((entry) => ({
          ...entry,
          client_request_id: "test-id-1",
        })),
      );
    vi.mocked(agentClient.getRunStatus).mockResolvedValueOnce(
      status("run-a", { status: "running" }),
    );
    vi.mocked(agentClient.acceptRun).mockRejectedValueOnce(
      new TypeError("connection closed after POST"),
    );
    vi.mocked(agentClient.watchRun).mockReturnValue(new Promise(() => {}));

    render(<ChatPage />);
    await waitFor(() => {
      const initial = JSON.parse(
        screen.getByTestId("composer-web-retrieval").textContent ?? "{}",
      ) as { available: boolean; checked: boolean };
      expect(initial).toMatchObject({ available: true, checked: false });
      expect(
        screen.getByTestId("composer-send").getAttribute("data-ready"),
      ).toBe("true");
    });
    // Let the initial session hydration effects settle before toggling; the
    // activeSessionId effect clears the one-off choice during session restore.
    await act(async () => {
      await Promise.resolve();
    });
    fireEvent.click(screen.getByTestId("composer-web-retrieval-toggle"));
    await waitFor(() => {
      const toggled = JSON.parse(
        screen.getByTestId("composer-web-retrieval").textContent ?? "{}",
      ) as { checked: boolean };
      expect(toggled.checked).toBe(true);
    });
    fireEvent.click(screen.getByTestId("composer-send"));

    await waitFor(() =>
      expect(agentClient.getTranscript).toHaveBeenCalledTimes(2),
    );
    await waitFor(() => {
      const recovered = JSON.parse(
        screen.getByTestId("composer-web-retrieval").textContent ?? "{}",
      ) as {
        checked: boolean;
        currentRun: { allowed: boolean; calledCount: number } | null;
      };
      expect(recovered.checked).toBe(false);
      expect(recovered.currentRun).toEqual({ allowed: true, calledCount: 0 });
    });
  });

  it("sends a chat user without a configured key to the settings page", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([]);
    vi.mocked(agentClient.getWebRetrievalConfig).mockResolvedValue(
      webRetrievalConfig({
        deployment: {
          available: false,
          unavailable_reason: "web_retrieval_unconfigured",
          configured: false,
          key_configured: false,
          enabled: false,
          paused: false,
          revision: null,
          updated_at: null,
        },
      }),
    );

    render(<ChatPage />);
    const configure = await screen.findByTestId(
      "composer-web-retrieval-configure",
    );
    fireEvent.click(configure);

    expect(mocks.push).toHaveBeenCalledWith(
      "/console/settings/web-retrieval",
    );
  });
});

describe("ChatPage multi-session concurrency", () => {
  function seedTwoSessions() {
    window.sessionStorage.removeItem("otakuneko:chat:active-session");
    vi.mocked(agentClient.listSessions).mockResolvedValue([
      { session_id: "alpha-session", created_at: null },
      { session_id: "beta-session", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockImplementation(async (sessionId) =>
      userTranscript(sessionId, `${sessionId}-run`),
    );
    vi.mocked(agentClient.getRunStatus).mockImplementation(
      async (sessionId, runId) =>
        sessionId === "alpha-session"
          ? status(runId, { status: "running", last_durable_sequence: 1 })
          : status(runId),
    );
    vi.mocked(agentClient.watchRun).mockReturnValue(new Promise(() => {}));
  }

  beforeEach(() => {
    vi.resetAllMocks();
    seedModelSelection();
    idSequence = 0;
    vi.stubGlobal("crypto", {
      randomUUID: vi.fn(() => `test-id-${++idSequence}`),
    });
    HTMLElement.prototype.scrollIntoView = vi.fn();
    HTMLElement.prototype.scrollTo = vi.fn();
    useRunExecutionStore.getState().clearIdentityScope();
    vi.mocked(agentClient.getActiveRuns).mockResolvedValue([]);
    vi.mocked(agentClient.getWebRetrievalConfig).mockResolvedValue(
      webRetrievalConfig(),
    );
    vi.mocked(agentClient.acceptRun).mockResolvedValue({
      schema_version: "1.0",
      session_id: "new-session",
      run_id: "new-request-run",
      status: "succeeded",
      state_version: 2,
      last_durable_sequence: 1,
    });
  });

  function sessionStatusText(sessionId: string): string[] {
    return screen
      .getAllByTestId(`session-run-status-${sessionId}`)
      .map((node) => node.textContent ?? "");
  }

  it("keeps a background Run visible and leaves the idle Session usable", async () => {
    seedTwoSessions();

    render(<ChatPage />);
    await waitFor(() =>
      expect(sessionStatusText("alpha-session")).toContain("running"),
    );

    fireEvent.click(
      screen.getAllByRole("button", { name: "Open beta-session" })[0],
    );

    await waitFor(() =>
      expect(screen.getAllByTestId("active-session")[0].textContent).toBe(
        "beta-session",
      ),
    );
    // Switching Sessions must not cancel the background Run.
    expect(agentClient.cancelRun).not.toHaveBeenCalled();
    expect(sessionStatusText("alpha-session")).toContain("running");
    // The idle Session keeps an enabled composer while another Session runs.
    await waitFor(() => {
      expect(
        screen
          .getAllByTestId("composer-send")
          .some((node) => !node.hasAttribute("disabled")),
      ).toBe(true);
    });

    fireEvent.click(
      screen.getAllByRole("button", { name: "Open alpha-session" })[0],
    );
    await waitFor(() =>
      expect(screen.getAllByTestId("active-session")[0].textContent).toBe(
        "alpha-session",
      ),
    );
    await waitFor(() =>
      expect(screen.getByText("alpha-session prompt")).toBeTruthy(),
    );
  });

  it("cancels only the Run of the Session it was invoked from", async () => {
    seedTwoSessions();
    vi.mocked(agentClient.cancelRun).mockResolvedValue(
      status("alpha-session-run", { status: "cancelled" }),
    );

    render(<ChatPage />);
    const stop = await screen.findByRole("button", { name: "Stop test run" });

    fireEvent.click(stop);

    await waitFor(() =>
      expect(agentClient.cancelRun).toHaveBeenCalledWith(
        "alpha-session",
        "alpha-session-run",
        expect.any(String),
        expect.any(Number),
        expect.anything(),
      ),
    );

    fireEvent.click(
      screen.getAllByRole("button", { name: "Open beta-session" })[0],
    );
    await waitFor(() =>
      expect(screen.getAllByTestId("active-session")[0].textContent).toBe(
        "beta-session",
      ),
    );
    expect(screen.queryByRole("button", { name: "Stop test run" })).toBeNull();
  });

  it("applies a cached Run outcome before the transcript reload completes", async () => {
    const activities = [
      {
        id: "inv-cached",
        kind: "tool" as const,
        status: "running" as const,
        label: "工具",
        summary: "搜索番剧",
        family: "search" as const,
      },
    ];
    vi.mocked(agentClient.listSessions).mockImplementation(async () => {
      const store = useRunExecutionStore.getState();
      store.ensureSession("alpha-session");
      store.setSessionMessages("alpha-session", [
        {
          id: "assistant-alpha-session-run",
          role: "assistant",
          content: "",
          createdAt: null,
          runId: "alpha-session-run",
          activities,
        },
      ]);
      store.saveRunSnapshot({
        runId: "alpha-session-run",
        sessionId: "alpha-session",
        status: "cancelled",
        stateVersion: 9,
        activities,
        durableSequence: 3,
      });
      return [{ session_id: "alpha-session", created_at: null }];
    });
    vi.mocked(agentClient.getTranscript).mockReturnValue(
      deferred<TranscriptEntry[]>().promise,
    );

    render(<ChatPage />);

    // The cached projection is painted before the transcript arrives; a Run
    // whose outcome the client already observed must not read as unknown.
    await waitFor(() =>
      expect(
        screen.getByTestId("message-outcome-alpha-session-run").textContent,
      ).toBe("cancelled"),
    );
  });

  it("keeps the streaming state while a cached Run is still executing", async () => {
    vi.mocked(agentClient.listSessions).mockImplementation(async () => {
      const store = useRunExecutionStore.getState();
      store.ensureSession("alpha-session");
      store.saveRunSnapshot({
        runId: "alpha-session-run",
        sessionId: "alpha-session",
        status: "running",
        stateVersion: 5,
        durableSequence: 2,
      });
      return [{ session_id: "alpha-session", created_at: null }];
    });
    vi.mocked(agentClient.getTranscript).mockReturnValue(
      deferred<TranscriptEntry[]>().promise,
    );

    render(<ChatPage />);

    // A cached Run that is still executing keeps the streaming composer while
    // the transcript reload is in flight instead of falling back to idle.
    expect(
      await screen.findByRole("button", { name: "Stop test run" }),
    ).toBeTruthy();
  });

  it("syncs waiting_approval from the shared execution store so ApprovalPanel still renders", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "sync-session", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockResolvedValue(
      userTranscript("sync-session", "sync-run"),
    );
    vi.mocked(agentClient.getRunStatus)
      .mockResolvedValueOnce(
        status("sync-run", {
          status: "running",
          state_version: 2,
          pending_approval_ref: null,
        }),
      )
      .mockResolvedValue(
        status("sync-run", {
          status: "waiting_approval",
          state_version: 4,
          pending_approval_ref: "approval-synced",
        }),
      );
    vi.mocked(agentClient.approvalDetail).mockResolvedValue({
      schema_version: "1.0",
      approval: {
        approval_id: "approval-synced",
        run_id: "sync-run",
        invocation_id: "inv-synced",
        capability_id: "otakuneko.library_update",
        capability_version: "1.0.0",
        action_id: "write",
        status: "pending",
        requested_at: "2026-10-28T00:00:00Z",
        expires_at: "2026-10-28T00:15:00Z",
        display_arguments: { media_id: "m-1" },
        available_authorization_scopes: ["single_invocation"],
      },
    });
    vi.mocked(agentClient.watchRun).mockReturnValue(new Promise(() => {}));

    render(<ChatPage />);
    await waitFor(() => expect(agentClient.watchRun).toHaveBeenCalledOnce());
    expect(screen.queryByRole("region", { name: "待审批操作" })).toBeNull();

    act(() => {
      useRunExecutionStore.getState().saveRunSnapshot({
        runId: "sync-run",
        sessionId: "sync-session",
        status: "waiting_approval",
        stateVersion: 4,
        durableSequence: 5,
      });
    });

    expect(
      await screen.findByRole("region", { name: "待审批操作" }),
    ).toBeTruthy();
  });

  it("clears runUsageRunning when watchRun exits with an error on a running Run", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "err-session", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockResolvedValue(
      userTranscript("err-session", "err-run"),
    );
    vi.mocked(agentClient.getRunStatus).mockResolvedValue(
      status("err-run", { status: "running", state_version: 2 }),
    );
    vi.mocked(agentClient.watchRun).mockRejectedValueOnce(
      new ApiError(400, "invalid_request", "GET Agent events"),
    );

    render(<ChatPage />);

    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toContain("请求参数无效"),
    );
    expect(screen.getByTestId("composer-usage-running").textContent).toBe(
      "false",
    );
  });

  it("offers a resume button when an approval is already approved but the Run is stranded in waiting_approval", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValueOnce([
      { session_id: "stranded-session", created_at: null },
    ]);
    vi.mocked(agentClient.getTranscript).mockResolvedValue(
      userTranscript("stranded-session", "stranded-run"),
    );
    vi.mocked(agentClient.getRunStatus).mockResolvedValue(
      status("stranded-run", {
        status: "waiting_approval",
        state_version: 3,
        pending_approval_ref: "approval-stranded",
      }),
    );
    vi.mocked(agentClient.approvalDetail).mockResolvedValue({
      schema_version: "1.0",
      approval: {
        approval_id: "approval-stranded",
        run_id: "stranded-run",
        invocation_id: "inv-stranded",
        capability_id: "otakuneko.library_update",
        capability_version: "1.0.0",
        action_id: "write",
        status: "approved",
        requested_at: "2026-10-28T00:00:00Z",
        expires_at: "2026-10-28T00:15:00Z",
        display_arguments: { media_id: "m-1" },
        available_authorization_scopes: ["single_invocation"],
      },
    });
    vi.mocked(agentClient.resumeRun).mockResolvedValueOnce(
      status("stranded-run", { status: "succeeded", state_version: 5 }),
    );
    vi.mocked(agentClient.watchRun).mockReturnValue(new Promise(() => {}));

    render(<ChatPage />);

    const resumeButton = await screen.findByRole("button", {
      name: "继续执行",
    });
    fireEvent.click(resumeButton);

    await waitFor(() =>
      expect(agentClient.resumeRun).toHaveBeenCalledWith(
        "stranded-session",
        "stranded-run",
        expect.any(String),
        3,
        expect.objectContaining({
          modelCredential,
          model: selectedModel,
        }),
      ),
    );
  });
});
