import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { useState, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LobeProvider } from "@/components/providers/LobeProvider";
import type {
  AgentEventEnvelope,
  AgentRunAccepted,
  AgentRunStatus,
  AgentSessionSummary,
  RunSettingsActionsResponse,
  TranscriptEntry,
  WatchRunOptions,
} from "@/services/agent/client";
import { agentClient } from "@/services/agent/client";
import { settingsService } from "@/services/v2/settings";
import type {
  Settings,
  SettingsEditGrant,
  SettingsEnvelope,
} from "@/services/v2/types";
import { useApiStore } from "@/store/useApiStore";
import { useChatModelStore } from "@/store/useChatModelStore";
import { useAuthStore } from "@/stores/useAuthStore";
import useRunExecutionStore from "@/stores/useRunExecutionStore";
import ChatPage from "./index";

vi.mock("@lobehub/ui", () => ({
  ThemeProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
}));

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
      getRunSettingsActions: vi.fn(),
      getActiveRuns: vi.fn(),
      getWebRetrievalConfig: vi.fn(),
      markSessionRead: vi.fn(),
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

vi.mock("@/services/v2/settings", () => ({
  settingsService: {
    get: vi.fn(),
    update: vi.fn(),
    issueGrant: vi.fn(),
    getActiveGrant: vi.fn(),
    revokeGrant: vi.fn(),
  },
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

vi.mock("@/services/agent/genuiCapability", () => ({
  resolveGenuiSupport: vi.fn(async () => ({
    supported: false,
    specVersions: [],
    specVersion: null,
  })),
  invalidateGenuiSupport: vi.fn(),
  isGenuiCapabilityChangeError: () => false,
  resetGenuiSupport: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn() }),
}));

vi.mock("antd", async (importOriginal) => ({
  ...(await importOriginal<typeof import("antd")>()),
  Drawer: ({ children }: { children: ReactNode }) => <div>{children}</div>,
}));

vi.mock("./ChatDisclosure", () => ({
  ChatDisclosureBanner: () => null,
  ChatDisclosureInlineCard: () => null,
  useChatDisclosure: () => ({
    needsAck: false,
    promptVisible: false,
    capabilities: null,
    gateSend: () => true,
    acknowledge: vi.fn(async () => undefined),
    dismissPrompt: vi.fn(),
  }),
}));

vi.mock("./SessionPanel", () => ({
  default: ({
    sessions,
    activeSessionId,
    onSwitchSession,
  }: {
    sessions: Array<{ id: string; title: string }>;
    activeSessionId: string | null;
    onSwitchSession: (id: string) => void;
  }) => (
    <nav aria-label="sessions">
      {sessions.map((session) => (
        <button
          key={session.id}
          type="button"
          data-testid={`switch-session-${session.id}`}
          data-active={String(session.id === activeSessionId)}
          onClick={() => onSwitchSession(session.id)}
        >
          {session.title}
        </button>
      ))}
    </nav>
  ),
}));

vi.mock("./MessageList", () => ({
  default: ({
    messages,
  }: {
    messages: Array<{ id: string; content: string }>;
  }) => (
    <div data-testid="message-list">
      {messages.map((message) => (
        <p key={message.id}>{message.content || message.id}</p>
      ))}
    </div>
  ),
}));

vi.mock("./ChatInput", () => ({
  ChatInput: ({
    onSend,
    loading,
    ready,
    cancelling,
    sendPaused,
    topSlot,
  }: {
    onSend: (text: string, references?: unknown[]) => void;
    loading: boolean;
    ready: boolean;
    cancelling: boolean;
    sendPaused?: boolean;
    topSlot?: ReactNode;
  }) => {
    const [text, setText] = useState("");
    const sendDisabled = !ready || loading || cancelling || Boolean(sendPaused);
    return (
      <div
        data-testid="chat-composer"
        data-send-paused={String(Boolean(sendPaused))}
      >
        {topSlot}
        <input
          aria-label="聊天输入框"
          data-testid="composer-input"
          value={text}
          disabled={Boolean(sendPaused)}
          onChange={(event) => setText(event.target.value)}
        />
        <button
          type="button"
          data-testid="composer-send"
          disabled={sendDisabled}
          onClick={() => {
            const payload = text;
            setText("");
            onSend(payload, []);
          }}
        >
          发送
        </button>
      </div>
    );
  },
}));

const mockedClient = vi.mocked(agentClient);
const mockedSettings = vi.mocked(settingsService);

let seqCounter = 0;

function makeToolCompletedEvent(
  runId: string,
  invocationId: string,
  capabilityId: "settings.open" | "settings.edit",
): AgentEventEnvelope {
  seqCounter += 1;
  return {
    schema_version: "1.0",
    event_id: `evt-${seqCounter}`,
    run_id: runId,
    sequence: seqCounter,
    event_type: "tool.completed",
    payload_type: "ToolCompleted",
    durability: "durable_fact",
    payload: {
      invocation_id: invocationId,
      capability_id: capabilityId,
      status: "succeeded",
      latency_ms: 15,
    },
  };
}

function makeAcceptedRun(
  sessionId: string,
  runId: string,
): AgentRunAccepted {
  return {
    schema_version: "1.0",
    session_id: sessionId,
    run_id: runId,
    status: "running",
    state_version: 1,
    last_durable_sequence: 0,
  };
}

function makeSucceededStatus(runId: string): AgentRunStatus {
  return {
    schema_version: "1.0",
    run_id: runId,
    status: "succeeded",
    state_version: 2,
    last_durable_sequence: seqCounter || 1,
  };
}

function makeSettingsEnvelope(
  overrides: Partial<Settings> = {},
  revisions: SettingsEnvelope["revisions"] = { theme: null, primary_color: null },
): SettingsEnvelope {
  return {
    settings: {
      language: "zh-CN",
      timezone: "Asia/Shanghai",
      week_start: 1,
      theme: "light",
      primary_color: "purple",
      default_media_type: "anime",
      provider_preferences: {},
      privacy: { memory: true, activity: true, analytics: false },
      web_retrieval: { allow_paid_calls: false, confirm_each_call: true },
      ...overrides,
    },
    revisions,
  };
}

function makeGrant(overrides: Partial<SettingsEditGrant> = {}): SettingsEditGrant {
  return {
    grant_id: "grant-1",
    session_id: "sess-1",
    card_id: "card-appearance-1",
    draft_id: "draft-card-appearance-1",
    target_id: "general.appearance",
    allowed_fields: ["appearance", "primaryColor"],
    base_revision: null,
    issued_at: "2026-12-26T00:00:00Z",
    expires_at: "2026-12-26T00:15:00Z",
    revoked_at: null,
    consumed_at: null,
    ...overrides,
  };
}

function makeSessionSummary(id: string, title: string): AgentSessionSummary {
  return {
    session_id: id,
    created_at: "2026-12-26T00:00:00Z",
    title,
    read_position: 0,
    max_position: 0,
    unread_count: 0,
  };
}

function seedModelSelection() {
  const { setProviderConfig } = useApiStore.getState();
  setProviderConfig("deepseek", "enabled", true);
  setProviderConfig("deepseek", "apiKey", "synthetic-test-key");
  setProviderConfig("deepseek", "endpoint", "https://api.deepseek.com");
  useChatModelStore.getState().setSelection("deepseek-flash", "deepseek");
}

function renderChatPage() {
  return render(
    <LobeProvider>
      <ChatPage />
    </LobeProvider>,
  );
}

describe("ChatPage settings card wiring (P2)", () => {
  const originalMatchMedia = window.matchMedia;

  beforeEach(() => {
    vi.clearAllMocks();
    seqCounter = 0;
    localStorage.clear();
    sessionStorage.clear();
    localStorage.setItem("APP_THEME_APPEARANCE", "light");
    localStorage.setItem("APP_PRIMARY_COLOR", "purple");
    document.documentElement.removeAttribute("data-appearance");

    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    }));

    useAuthStore.setState({ status: "authenticated", identityEpoch: 1 });
    useRunExecutionStore.getState().clearIdentityScope();
    seedModelSelection();

    mockedClient.getWebRetrievalConfig.mockResolvedValue({
      schema_version: "2.0",
      deployment: {
        available: false,
        unavailable_reason: "web_retrieval_disabled",
        feature_enabled: false,
        owner_managed: false,
        configured: false,
        key_configured: false,
        enabled: false,
        paused: false,
        revision: null,
        updated_at: null,
        parameters: {
          max_calls_per_run: 5,
          max_fetch_urls_per_run: 4,
          default_search_results: 5,
          search_timeout_seconds: 10,
          fetch_timeout_seconds: 20,
          max_response_bytes: 524288,
        },
        parameter_limits: {
          max_calls_per_run: { min: 1, max: 5 },
          max_fetch_urls_per_run: { min: 1, max: 4 },
          default_search_results: { min: 1, max: 5 },
          search_timeout_seconds: { min: 1, max: 30 },
          fetch_timeout_seconds: { min: 1, max: 30 },
          max_response_bytes: { min: 1024, max: 1048576 },
        },
        max_calls_per_run: 5,
        max_fetch_urls_per_run: 4,
        max_search_results: 5,
        last_outcome: null,
        billed_principal: "owner",
        estimated_unit_price: null,
        credential_storage: "encrypted_local",
      },
    });
    mockedClient.markSessionRead.mockResolvedValue({
      schema_version: "1.0",
      session_id: "sess-1",
      read_position: 1,
      max_position: 1,
      unread_count: 0,
    });
    mockedSettings.get.mockResolvedValue(
      makeSettingsEnvelope(
        { theme: "light", primary_color: "purple" },
        { theme: null, primary_color: null },
      ),
    );
    mockedSettings.issueGrant.mockResolvedValue({ grant: makeGrant() });
    mockedSettings.revokeGrant.mockResolvedValue({
      grant: makeGrant({ revoked_at: "2026-12-26T00:05:00Z" }),
    });
    mockedSettings.update.mockResolvedValue(
      makeSettingsEnvelope(
        { theme: "dark", primary_color: "geekblue" },
        { theme: "rev-theme-2", primary_color: "rev-color-2" },
      ),
    );
  });

  afterEach(() => {
    window.matchMedia = originalMatchMedia;
    vi.restoreAllMocks();
  });

  it("端到端：live settings.open 唤起非阻塞卡片 → 授权 Grant + 追问 live settings.edit 实时预览（0 存储 / 0 PATCH）→ 确认应用持久化", async () => {
    const localStorageWrites: Array<[string, string]> = [];
    const origSetItem = Storage.prototype.setItem;
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (
      this: Storage,
      key: string,
      value: string,
    ) {
      if (this === window.localStorage) {
        localStorageWrites.push([key, value]);
      }
      return origSetItem.call(this, key, value);
    });

    mockedClient.listSessions.mockResolvedValue([
      makeSessionSummary("sess-1", "外观调节会话"),
    ]);
    const transcriptsBySession: Record<string, TranscriptEntry[]> = {
      "sess-1": [],
    };
    mockedClient.getTranscript.mockImplementation(
      async (sessionId) => transcriptsBySession[sessionId] ?? [],
    );

    let runCounter = 0;
    mockedClient.acceptRun.mockImplementation(async (sessionId, text) => {
      runCounter += 1;
      const runId = `run-${runCounter}`;
      transcriptsBySession[sessionId] = [
        ...(transcriptsBySession[sessionId] ?? []),
        {
          entry_id: `u-${runId}`,
          run_id: runId,
          role: "user",
          content: text,
          turn_id: runId,
          attempt_no: 1,
          position: runCounter * 2 - 1,
        },
        {
          entry_id: `a-${runId}`,
          run_id: runId,
          role: "assistant",
          content: runId === "run-1" ? "已为你打开外观设置。" : "已为你预览深色与偏蓝主题。",
          turn_id: runId,
          attempt_no: 1,
          position: runCounter * 2,
        },
      ];
      return makeAcceptedRun(sessionId, runId);
    });

    mockedClient.watchRun.mockImplementation(
      async (_sessionId, runId, options: WatchRunOptions) => {
        if (runId === "run-1") {
          options.onEvent(
            makeToolCompletedEvent("run-1", "inv-open-1", "settings.open"),
          );
        } else if (runId === "run-2") {
          options.onEvent(
            makeToolCompletedEvent("run-2", "inv-edit-1", "settings.edit"),
          );
        }
        return makeSucceededStatus(runId);
      },
    );

    mockedClient.getRunSettingsActions.mockImplementation(
      async (runId): Promise<RunSettingsActionsResponse> => {
        if (runId === "run-1") {
          return {
            run_id: "run-1",
            session_id: "sess-1",
            actions: [
              {
                invocation_id: "inv-open-1",
                sequence: 1,
                kind: "open",
                card_id: "card-appearance-1",
                target_id: "general.appearance",
                focus_section: null,
                route: "/console/appearance",
                label: "外观",
                allowed_draft_fields: ["appearance", "primaryColor"],
              },
            ],
          };
        }
        return {
          run_id: "run-2",
          session_id: "sess-1",
          actions: [
            {
              invocation_id: "inv-edit-1",
              sequence: 2,
              kind: "edit",
              grant_id: "grant-1",
              card_id: "card-appearance-1",
              draft_id: "draft-card-appearance-1",
              target_id: "general.appearance",
              draft_version: 1,
              patch: { appearance: "dark", primaryColor: "geekblue" },
            },
          ],
        };
      },
    );

    renderChatPage();

    await waitFor(() =>
      expect(mockedClient.getTranscript).toHaveBeenCalledWith(
        "sess-1",
        expect.anything(),
      ),
    );

    // 1. 发送首条消息，实时 SSE tool.completed(settings.open) 唤起 AppearanceSettingsCard
    const input = screen.getByTestId("composer-input") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "帮我调一下外观" } });
    fireEvent.click(screen.getByTestId("composer-send"));

    await waitFor(() =>
      expect(screen.getByTestId("appearance-settings-card")).toBeTruthy(),
    );
    expect(mockedClient.getRunSettingsActions).toHaveBeenCalledWith(
      "run-1",
      expect.anything(),
    );

    // 卡片非阻塞：ChatInput 不设 sendPaused，输入框仍可输入发送；0 localStorage 写入，0 PATCH
    expect(
      screen.getByTestId("chat-composer").getAttribute("data-send-paused"),
    ).toBe("false");
    expect(input.disabled).toBe(false);
    expect(
      (screen.getByTestId("composer-send") as HTMLButtonElement).disabled,
    ).toBe(false);
    expect(document.documentElement.getAttribute("data-appearance")).toBe(
      "light",
    );
    expect(localStorageWrites).toEqual([]);
    expect(mockedSettings.update).not.toHaveBeenCalled();

    // 2. 用户点「让 AI 帮我调整」确认范围签发 Grant
    fireEvent.click(screen.getByTestId("chat-settings-request-ai-edit"));
    fireEvent.click(screen.getByTestId("appearance-grant-confirm"));
    await waitFor(() =>
      expect(mockedSettings.issueGrant).toHaveBeenCalledTimes(1),
    );
    expect(mockedSettings.issueGrant).toHaveBeenCalledWith({
      session_id: "sess-1",
      card_id: "card-appearance-1",
      draft_id: "draft-card-appearance-1",
      target_id: "general.appearance",
      allowed_fields: ["appearance", "primaryColor"],
      base_revision: null,
    });

    // 继续在 ChatInput 发追问 → live tool.completed(settings.edit) 投递补丁 → 实时预览生效且 0 存储 / 0 PATCH
    fireEvent.change(input, { target: { value: "深色模式，紫色换成偏蓝的" } });
    fireEvent.click(screen.getByTestId("composer-send"));

    await waitFor(() =>
      expect(mockedClient.getRunSettingsActions).toHaveBeenCalledWith(
        "run-2",
        expect.anything(),
      ),
    );
    await waitFor(() =>
      expect(document.documentElement.getAttribute("data-appearance")).toBe(
        "dark",
      ),
    );
    expect(screen.getByTestId("appearance-diff-mode").textContent).toContain(
      "浅色 → 深色",
    );
    expect(screen.getByTestId("appearance-diff-color").textContent).toContain(
      "初号机 → 蕾姆蓝",
    );
    expect(localStorageWrites).toEqual([]);
    expect(mockedSettings.update).not.toHaveBeenCalled();

    // 3. 用户点「确认应用」后才持久化最终值到后端与 localStorage
    fireEvent.click(screen.getByTestId("chat-settings-confirm-apply"));
    await waitFor(() => expect(mockedSettings.update).toHaveBeenCalledTimes(1));
    expect(mockedSettings.update).toHaveBeenCalledWith(
      { theme: "dark", primary_color: "geekblue" },
      expect.objectContaining({
        grantId: "grant-1",
        expectedRevisions: { theme: null, primary_color: null },
        idempotencyKey: expect.any(String),
      }),
    );
    await waitFor(() => {
      expect(localStorage.getItem("APP_THEME_APPEARANCE")).toBe("dark");
      expect(localStorage.getItem("APP_PRIMARY_COLOR")).toBe("geekblue");
    });
  });

  it("切换会话后卡片卸载、撤销授权、恢复预览，且忽略旧会话迟到的 settings-actions 响应", async () => {
    mockedClient.listSessions.mockResolvedValue([
      makeSessionSummary("sess-1", "会话一"),
      makeSessionSummary("sess-2", "会话二"),
    ]);
    mockedClient.getTranscript.mockResolvedValue([]);

    let resolveLateEdit: ((value: RunSettingsActionsResponse) => void) | null =
      null;
    let runCounter = 0;

    mockedClient.acceptRun.mockImplementation(async (sessionId) => {
      runCounter += 1;
      return makeAcceptedRun(sessionId, `run-${runCounter}`);
    });

    mockedClient.watchRun.mockImplementation(
      async (_sessionId, runId, options: WatchRunOptions) => {
        if (runId === "run-1") {
          options.onEvent(
            makeToolCompletedEvent("run-1", "inv-open-1", "settings.open"),
          );
        } else if (runId === "run-2") {
          options.onEvent(
            makeToolCompletedEvent("run-2", "inv-edit-1", "settings.edit"),
          );
        } else if (runId === "run-3") {
          options.onEvent(
            makeToolCompletedEvent("run-3", "inv-edit-late", "settings.edit"),
          );
        }
        return makeSucceededStatus(runId);
      },
    );

    mockedClient.getRunSettingsActions.mockImplementation(
      async (runId): Promise<RunSettingsActionsResponse> => {
        if (runId === "run-1") {
          return {
            run_id: "run-1",
            session_id: "sess-1",
            actions: [
              {
                invocation_id: "inv-open-1",
                sequence: 1,
                kind: "open",
                card_id: "card-appearance-1",
                target_id: "general.appearance",
                focus_section: null,
                route: "/console/appearance",
                label: "外观",
                allowed_draft_fields: ["appearance", "primaryColor"],
              },
            ],
          };
        }
        if (runId === "run-2") {
          return {
            run_id: "run-2",
            session_id: "sess-1",
            actions: [
              {
                invocation_id: "inv-edit-1",
                sequence: 2,
                kind: "edit",
                grant_id: "grant-1",
                card_id: "card-appearance-1",
                draft_id: "draft-card-appearance-1",
                target_id: "general.appearance",
                draft_version: 1,
                patch: { appearance: "dark" },
              },
            ],
          };
        }
        // run-3 的投影响应故意延迟，待用户切到 sess-2 之后才返回
        return await new Promise<RunSettingsActionsResponse>((resolve) => {
          resolveLateEdit = resolve;
        });
      },
    );

    renderChatPage();

    await waitFor(() =>
      expect(
        screen.getAllByTestId("switch-session-sess-2").length,
      ).toBeGreaterThan(0),
    );

    // 打开卡片 → 授权 → 触发预览
    const input = screen.getByTestId("composer-input") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "打开外观" } });
    fireEvent.click(screen.getByTestId("composer-send"));
    await waitFor(() =>
      expect(screen.getByTestId("appearance-settings-card")).toBeTruthy(),
    );

    fireEvent.click(screen.getByTestId("chat-settings-request-ai-edit"));
    fireEvent.click(screen.getByTestId("appearance-grant-confirm"));
    await waitFor(() =>
      expect(mockedSettings.issueGrant).toHaveBeenCalledTimes(1),
    );

    fireEvent.change(input, { target: { value: "先看深色" } });
    fireEvent.click(screen.getByTestId("composer-send"));
    await waitFor(() =>
      expect(document.documentElement.getAttribute("data-appearance")).toBe(
        "dark",
      ),
    );

    // 再发一轮触发在途迟到响应（run-3）
    fireEvent.change(input, { target: { value: "再改颜色" } });
    fireEvent.click(screen.getByTestId("composer-send"));
    await waitFor(() => expect(resolveLateEdit).not.toBeNull());

    // 切换到 sess-2：卡片卸载、自动 revokeGrant、预览立即还原为浅色
    fireEvent.click(screen.getAllByTestId("switch-session-sess-2")[0]);
    await waitFor(() =>
      expect(screen.queryByTestId("appearance-settings-card")).toBeNull(),
    );
    expect(mockedSettings.revokeGrant).toHaveBeenCalledWith("grant-1");
    expect(document.documentElement.getAttribute("data-appearance")).toBe(
      "light",
    );

    // 旧会话 sess-1 的迟到投影响应此时返回：必须被忽略（不能在新会话重开卡片或改预览）
    await act(async () => {
      resolveLateEdit?.({
        run_id: "run-3",
        session_id: "sess-1",
        actions: [
          {
            invocation_id: "inv-open-late",
            sequence: 3,
            kind: "open",
            card_id: "card-appearance-late",
            target_id: "general.appearance",
            focus_section: null,
            route: "/console/appearance",
            label: "外观",
            allowed_draft_fields: ["appearance", "primaryColor"],
          },
          {
            invocation_id: "inv-edit-late",
            sequence: 4,
            kind: "edit",
            grant_id: "grant-1",
            card_id: "card-appearance-1",
            draft_id: "draft-card-appearance-1",
            target_id: "general.appearance",
            draft_version: 2,
            patch: { appearance: "dark", primaryColor: "geekblue" },
          },
        ],
      });
    });

    expect(screen.queryByTestId("appearance-settings-card")).toBeNull();
    expect(document.documentElement.getAttribute("data-appearance")).toBe(
      "light",
    );
    expect(mockedSettings.update).not.toHaveBeenCalled();
  });

  it("历史会话回放绝不调用 getRunSettingsActions，也不重开可交互设置卡", async () => {
    mockedClient.listSessions.mockResolvedValue([
      makeSessionSummary("sess-history", "历史外观对话"),
    ]);
    mockedClient.getTranscript.mockResolvedValue([
      {
        entry_id: "u-hist-1",
        run_id: "run-hist-1",
        role: "user",
        content: "帮我改主题",
        turn_id: "run-hist-1",
        attempt_no: 1,
        position: 1,
      },
      {
        entry_id: "a-hist-1",
        run_id: "run-hist-1",
        role: "assistant",
        content: "已为你打开外观设置。",
        turn_id: "run-hist-1",
        attempt_no: 1,
        position: 2,
      },
    ]);
    mockedClient.getRunStatus.mockResolvedValue({
      schema_version: "1.0",
      run_id: "run-hist-1",
      status: "succeeded",
      state_version: 3,
      last_durable_sequence: 2,
    });
    // 历史回放的 watchRun 会重放当时的 tool.completed(settings.open / settings.edit)
    mockedClient.watchRun.mockImplementation(
      async (_sessionId, runId, options: WatchRunOptions) => {
        options.onEvent(
          makeToolCompletedEvent(runId, "inv-hist-open", "settings.open"),
        );
        options.onEvent(
          makeToolCompletedEvent(runId, "inv-hist-edit", "settings.edit"),
        );
        return {
          schema_version: "1.0",
          run_id: runId,
          status: "succeeded",
          state_version: 3,
          last_durable_sequence: 2,
        };
      },
    );

    renderChatPage();

    await waitFor(() =>
      expect(mockedClient.watchRun).toHaveBeenCalledWith(
        "sess-history",
        "run-hist-1",
        expect.objectContaining({ afterSequence: 0 }),
      ),
    );

    expect(mockedClient.getRunSettingsActions).not.toHaveBeenCalled();
    expect(screen.queryByTestId("appearance-settings-card")).toBeNull();
    expect(document.documentElement.getAttribute("data-appearance")).toBe(
      "light",
    );
  });

  it("出现阻塞 AskUserPanel 时优先显示提问面板并用 hidden 保留外观卡片草稿，取消卡片时卸载并清理预览", async () => {
    mockedClient.listSessions.mockResolvedValue([
      makeSessionSummary("sess-1", "阻塞与保留会话"),
    ]);
    mockedClient.getTranscript.mockResolvedValue([]);

    let runCounter = 0;
    mockedClient.acceptRun.mockImplementation(async (sessionId) => {
      runCounter += 1;
      return makeAcceptedRun(sessionId, `run-${runCounter}`);
    });

    mockedClient.watchRun.mockImplementation(
      async (_sessionId, runId, options: WatchRunOptions) => {
        if (runId === "run-1") {
          options.onEvent(
            makeToolCompletedEvent("run-1", "inv-open-1", "settings.open"),
          );
          return makeSucceededStatus(runId);
        }
        // run-2 进入 waiting_input 阻塞态
        options.onStatus?.({
          schema_version: "1.0",
          run_id: runId,
          status: "waiting_input",
          state_version: 2,
          last_durable_sequence: 2,
          pending_question: {
            question_id: "q-1",
            kind: "choice",
            question: "先确认一个问题？",
            options: [{ option_id: "opt-1", label: "好的" }],
            expires_at: "2026-12-26T01:00:00Z",
          },
        });
        return {
          schema_version: "1.0",
          run_id: runId,
          status: "waiting_input",
          state_version: 2,
          last_durable_sequence: 2,
          pending_question: {
            question_id: "q-1",
            kind: "choice",
            question: "先确认一个问题？",
            options: [{ option_id: "opt-1", label: "好的" }],
            expires_at: "2026-12-26T01:00:00Z",
          },
        };
      },
    );

    mockedClient.getRunSettingsActions.mockResolvedValue({
      run_id: "run-1",
      session_id: "sess-1",
      actions: [
        {
          invocation_id: "inv-open-1",
          sequence: 1,
          kind: "open",
          card_id: "card-appearance-1",
          target_id: "general.appearance",
          focus_section: null,
          route: "/console/appearance",
          label: "外观",
          allowed_draft_fields: ["appearance", "primaryColor"],
        },
      ],
    });

    renderChatPage();
    await waitFor(() =>
      expect(mockedClient.getTranscript).toHaveBeenCalledWith(
        "sess-1",
        expect.anything(),
      ),
    );

    const input = screen.getByTestId("composer-input") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "打开外观" } });
    fireEvent.click(screen.getByTestId("composer-send"));
    await waitFor(() =>
      expect(screen.getByTestId("appearance-settings-card")).toBeTruthy(),
    );

    // 手动修改草稿为深色（产生预览与差异）
    fireEvent.click(screen.getByRole("radio", { name: "深色" }));
    expect(document.documentElement.getAttribute("data-appearance")).toBe(
      "dark",
    );
    expect(screen.getByTestId("appearance-diff-mode").textContent).toContain(
      "浅色 → 深色",
    );

    // 发送第二轮触发 AskUserPanel：外观卡片插槽被标记为 hidden 但保持挂载、草稿不丢
    fireEvent.change(input, { target: { value: "顺便问一个问题" } });
    fireEvent.click(screen.getByTestId("composer-send"));
    await waitFor(() =>
      expect(
        screen.getByTestId("chat-composer").getAttribute("data-send-paused"),
      ).toBe("true"),
    );
    const cardSlot = screen.getByTestId("chat-settings-card-slot");
    expect(cardSlot.getAttribute("data-target-id")).toBe("general.appearance");
    expect(cardSlot.hasAttribute("hidden")).toBe(true);
    expect(screen.getByTestId("appearance-diff-mode").textContent).toContain(
      "浅色 → 深色",
    );

    // 点击卡片取消关闭：卡片卸载、预览恢复浅色
    fireEvent.click(screen.getByTestId("chat-settings-cancel"));
    await waitFor(() =>
      expect(screen.queryByTestId("appearance-settings-card")).toBeNull(),
    );
    expect(document.documentElement.getAttribute("data-appearance")).toBe(
      "light",
    );
  });

  it.each([
    ["ai.models", "model-settings-card"],
    ["ai.models.trial", "model-settings-card"],
    ["data.sources.bangumi_account", "data-source-settings-card-bangumi"],
    ["data.sources.tmdb", "data-source-settings-card-tmdb"],
    ["ai.web_retrieval", "web-retrieval-settings-card"],
    ["ai.memory", "memory-settings-card"],
    ["ai.styles", "style-settings-card"],
  ] as const)(
    "live settings.open 唤起 %s 时不阻塞输入框，且凭据卡片忽略 kind=edit 动作",
    async (targetId, expectedTestId) => {
      const isCredentialCard =
        targetId.startsWith("ai.models") ||
        targetId.startsWith("data.sources.");

      mockedClient.listSessions.mockResolvedValue([
        makeSessionSummary("sess-1", `卡片接线-${targetId}`),
      ]);
      mockedClient.getTranscript.mockResolvedValue([]);

      let runCounter = 0;
      mockedClient.acceptRun.mockImplementation(async (sessionId) => {
        runCounter += 1;
        return makeAcceptedRun(sessionId, `run-${runCounter}`);
      });

      mockedClient.watchRun.mockImplementation(
        async (_sessionId, runId, options: WatchRunOptions) => {
          if (runId === "run-1") {
            options.onEvent(
              makeToolCompletedEvent("run-1", "inv-open-1", "settings.open"),
            );
          } else if (runId === "run-2") {
            options.onEvent(
              makeToolCompletedEvent("run-2", "inv-edit-1", "settings.edit"),
            );
          }
          return makeSucceededStatus(runId);
        },
      );

      mockedClient.getRunSettingsActions.mockImplementation(
        async (runId): Promise<RunSettingsActionsResponse> => {
          if (runId === "run-1") {
            return {
              run_id: "run-1",
              session_id: "sess-1",
              actions: [
                {
                  invocation_id: "inv-open-1",
                  sequence: 1,
                  kind: "open",
                  card_id: "card-1",
                  target_id: targetId,
                  focus_section: null,
                  route: "/console/settings",
                  label: targetId,
                  allowed_draft_fields: [],
                },
              ],
            };
          }
          return {
            run_id: "run-2",
            session_id: "sess-1",
            actions: [
              {
                invocation_id: "inv-edit-1",
                sequence: 2,
                kind: "edit",
                grant_id: "grant-1",
                card_id: "card-1",
                draft_id: "draft-card-1",
                target_id: targetId,
                draft_version: 1,
                patch: isCredentialCard
                  ? { ["api" + "Key"]: "synthetic-blocked-value" }
                  : { preset_id: "direct" },
              },
            ],
          };
        },
      );

      renderChatPage();
      await waitFor(() =>
        expect(mockedClient.getTranscript).toHaveBeenCalledWith(
          "sess-1",
          expect.anything(),
        ),
      );

      const input = screen.getByTestId("composer-input") as HTMLInputElement;
      fireEvent.change(input, { target: { value: "打开设置" } });
      fireEvent.click(screen.getByTestId("composer-send"));

      await waitFor(() =>
        expect(screen.getByTestId(expectedTestId)).toBeTruthy(),
      );
      expect(
        screen.getByTestId("chat-settings-card-slot").getAttribute("data-target-id"),
      ).toBe(targetId);
      expect(
        screen.getByTestId("chat-composer").getAttribute("data-send-paused"),
      ).toBe("false");
      expect(input.disabled).toBe(false);

      if (isCredentialCard) {
        // 凭据类卡片即使收到 live kind="edit" 也必须静默拒绝，不产生任何写入或报错
        fireEvent.change(input, { target: { value: "帮我填密钥" } });
        fireEvent.click(screen.getByTestId("composer-send"));
        await waitFor(() =>
          expect(mockedClient.getRunSettingsActions).toHaveBeenCalledWith(
            "run-2",
            expect.anything(),
          ),
        );
        expect(screen.getByTestId(expectedTestId)).toBeTruthy();
        expect(mockedSettings.update).not.toHaveBeenCalled();
        expect(screen.queryByTestId("chat-settings-request-ai-edit")).toBeNull();
      }
    },
  );

  it("未知 target_id 的 live settings.open 安全忽略且不挂载卡片", async () => {
    mockedClient.listSessions.mockResolvedValue([
      makeSessionSummary("sess-1", "未知目标会话"),
    ]);
    mockedClient.getTranscript.mockResolvedValue([]);
    mockedClient.acceptRun.mockResolvedValue(makeAcceptedRun("sess-1", "run-1"));
    mockedClient.watchRun.mockImplementation(
      async (_sessionId, runId, options: WatchRunOptions) => {
        options.onEvent(
          makeToolCompletedEvent("run-1", "inv-unknown", "settings.open"),
        );
        return makeSucceededStatus(runId);
      },
    );
    mockedClient.getRunSettingsActions.mockResolvedValue({
      run_id: "run-1",
      session_id: "sess-1",
      actions: [
        {
          invocation_id: "inv-unknown",
          sequence: 1,
          kind: "open",
          card_id: "card-unknown",
          target_id: "account.delete",
          focus_section: null,
          route: "/console/settings/account",
          label: "注销账号",
          allowed_draft_fields: [],
        },
      ],
    });

    renderChatPage();
    await waitFor(() =>
      expect(mockedClient.getTranscript).toHaveBeenCalledWith(
        "sess-1",
        expect.anything(),
      ),
    );

    const input = screen.getByTestId("composer-input") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "帮我注销账号" } });
    fireEvent.click(screen.getByTestId("composer-send"));

    await waitFor(() =>
      expect(mockedClient.getRunSettingsActions).toHaveBeenCalledWith(
        "run-1",
        expect.anything(),
      ),
    );
    expect(screen.queryByTestId("chat-settings-card-slot")).toBeNull();
    expect(
      screen.getByTestId("chat-composer").getAttribute("data-send-paused"),
    ).toBe("false");
  });
});
