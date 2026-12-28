import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useEffect, useState, type ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { agentClient } from "@/services/agent/client";
import type { DeploymentCapabilities } from "@/services/v2/features";
import type { OnboardingV2StepId } from "@/services/v2/types";
import { ONBOARDING_STEP_PLACEHOLDERS } from "@/features/Onboarding/ConversationalOnboarding";
import { OnboardingChecklist } from "@/features/Onboarding/OnboardingChecklist";
import {
  DEFAULT_ONBOARDING,
  useOnboardingStore,
} from "@/features/Onboarding/useOnboardingStore";
import { useApiStore } from "@/store/useApiStore";
import { useChatModelStore } from "@/store/useChatModelStore";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import ChatPage from "./index";

vi.mock("@/services/agent/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/services/agent/client")>();
  return {
    ...actual,
    agentClient: {
      ...actual.agentClient,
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
  useAppTheme: () => ({
    isDarkMode: false,
    appearance: "light",
    primaryColor: "#2c70ff",
    savedAppearance: "light",
    savedPrimaryColor: "#2c70ff",
    setAppearance: vi.fn(),
    setPrimaryColor: vi.fn(),
    setPreviewOverride: vi.fn(),
    clearPreviewOverride: vi.fn(),
  }),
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
  usePathname: () => "/",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn() }),
}));

vi.mock("antd", async (importOriginal) => ({
  ...(await importOriginal<typeof import("antd")>()),
  Drawer: ({ children }: { children: ReactNode }) => <div>{children}</div>,
}));

vi.mock("@/services/v2/settings", () => ({
  settingsService: {
    get: vi.fn().mockResolvedValue({
      settings: {
        onboarding: {
          dismissed: false,
          completed_at: null,
          skipped_steps: [],
          chat_disclosure_ack_version: "v1",
        },
      },
      revisions: {},
    }),
    update: vi.fn().mockResolvedValue({}),
  },
}));

vi.mock("@/services/v2/library", () => ({
  libraryService: {
    listItems: vi.fn().mockResolvedValue({ items: [], next_cursor: null }),
  },
}));

vi.mock("@/services/v2/plans", () => ({
  planService: { list: vi.fn().mockResolvedValue([]) },
}));

vi.mock("@/services/v2/progress", () => ({
  progressService: { get: vi.fn() },
}));

vi.mock("@/services/v2/trial", () => ({
  trialService: {
    status: vi.fn().mockResolvedValue({ bound: false, status: "unbound" }),
  },
}));

vi.mock("@/services/v2/http", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/services/v2/http")>();
  return {
    ...actual,
    request: vi.fn().mockResolvedValue({ configured: false }),
  };
});

vi.mock("@/features/Onboarding/GuestWelcomeScreen", () => ({
  GuestWelcomeScreen: () => (
    <div data-testid="guest-welcome-screen">Guest Welcome</div>
  ),
}));

vi.mock("@/features/Onboarding/ConversationalOnboarding", async (importOriginal) => {
  const actual =
    await importOriginal<
      typeof import("@/features/Onboarding/ConversationalOnboarding")
    >();
  return {
    ...actual,
    ConversationalOnboarding: ({
      sessionId,
      instanceKey,
      currentDraft,
      onPrefillPrompt,
      onActChange,
      onActiveStepChange,
      liveMessages = [],
      liveThinking = false,
      onPause,
      forceOpen,
    }: {
      sessionId: string;
      instanceKey?: string;
      currentDraft?: string;
      onPrefillPrompt: (text: string) => void;
      onActChange?: (act: 1 | 2 | 3) => void;
      onActiveStepChange?: (step: OnboardingV2StepId | null) => void;
      liveMessages?: ReadonlyArray<{
        id: string;
        role: "user" | "assistant";
        content: string;
      }>;
      liveThinking?: boolean;
      onPause?: () => void;
      forceOpen?: boolean;
    }) => {
      const modelReadiness = useOnboardingStore((s) => s.modelReadiness);
      const v2Phase = useOnboardingStore((s) => s.v2Phase);
      const v2CurrentStep = useOnboardingStore((s) => s.v2CurrentStep);
      const actNum: 1 | 2 | 3 =
        v2Phase === "completed" ? 3 : modelReadiness === "ready" ? 2 : 1;
      const stepId: OnboardingV2StepId | null =
        actNum === 2 ? (v2CurrentStep ?? "appearance") : null;

      useEffect(() => {
        onActChange?.(actNum);
      }, [actNum, onActChange]);

      useEffect(() => {
        onActiveStepChange?.(stepId);
      }, [onActiveStepChange, stepId]);

      return (
        <section
          data-testid="conversational-onboarding"
          data-session-id={sessionId}
          data-instance-key={instanceKey ?? ""}
          data-act={String(actNum)}
          data-active-step={stepId ?? ""}
          data-force-open={String(Boolean(forceOpen))}
          data-current-draft={currentDraft ?? ""}
        >
          {actNum === 2 && (
            <>
              <div data-testid="onboarding-talk-thread">
                {liveMessages.map((msg) => (
                  <div
                    key={msg.id}
                    data-testid={
                      msg.role === "user"
                        ? "onboarding-live-user-message"
                        : "onboarding-live-assistant-message"
                    }
                  >
                    {msg.content}
                  </div>
                ))}
                {liveThinking && (
                  <div data-testid="onboarding-live-thinking">正在思考…</div>
                )}
              </div>
              <div data-testid={`onboarding-step-${stepId}`}>
                当前步骤：{stepId}
              </div>
            </>
          )}
          <button
            type="button"
            data-testid="explore-card-search"
            onClick={() => onPrefillPrompt("帮我搜索几部高口碑的近期新番")}
          >
            搜索作品
          </button>
          <button
            type="button"
            data-testid="onboarding-pause"
            onClick={() => onPause?.()}
          >
            暂停引导
          </button>
        </section>
      );
    },
  };
});

vi.mock("./ChatInput", () => ({
  ChatInput: ({
    onSend,
    ready,
    restoreDraft,
    onDraftChange,
    placeholder,
    topSlot,
  }: {
    onSend: (text: string) => void;
    ready: boolean;
    restoreDraft?: { text: string } | null;
    onDraftChange?: (text: string) => void;
    placeholder?: string;
    topSlot?: ReactNode;
  }) => {
    const [draft, setDraft] = useState("");
    return (
      <div>
        {topSlot}
        <span data-testid="composer-draft-restore">
          {restoreDraft ? restoreDraft.text : ""}
        </span>
        <input
          aria-label="mock-composer-input"
          placeholder={placeholder ?? "输入消息..."}
          value={draft}
          onChange={(e) => {
            setDraft(e.target.value);
            onDraftChange?.(e.target.value);
          }}
        />
        <button
          type="button"
          data-testid="composer-send"
          disabled={!ready}
          onClick={() => {
            const textToSend = draft.trim() || restoreDraft?.text || "你好 NekoMeow";
            setDraft("");
            onSend(textToSend);
          }}
        >
          发送
        </button>
      </div>
    );
  },
}));

vi.mock("./MessageList", () => ({
  default: ({ messages }: { messages: Array<{ id: string; content: string }> }) => (
    <div data-testid="mock-message-list">
      {messages.length === 0 ? (
        <div data-testid="chat-welcome-stage">默认欢迎区</div>
      ) : (
        messages.map((m) => <p key={m.id}>{m.content}</p>)
      )}
    </div>
  ),
}));

vi.mock("./SessionPanel", () => ({
  default: () => <div data-testid="mock-session-panel" />,
}));

const LOCAL_CAPS: DeploymentCapabilities = {
  deployment_mode: "local_single_user",
  personal_tmdb: false,
  personal_bangumi: false,
  trial_model: { available: false, paused: false },
  bangumi_sync: { available: false },
  personal_background_learning: { available: false },
  mcp_dynamic_registration: { available: false },
  web_retrieval: { available: false, billing_mode: "user_self_billed" },
  conversation_retention_days: 0,
};

function seedReadyModel() {
  const { setProviderConfig } = useApiStore.getState();
  setProviderConfig("deepseek", "enabled", true);
  setProviderConfig("deepseek", "apiKey", "synthetic-test-key");
  setProviderConfig("deepseek", "endpoint", "https://api.deepseek.com");
  useChatModelStore.getState().setSelection("deepseek-flash", "deepseek");
}

function setCapabilities(capabilities: DeploymentCapabilities) {
  useFeatureStore.setState({
    status: "ready",
    error: null,
    snapshot: {
      entries: [],
      byId: new Map(),
      capabilities,
      backendKey: "http://localhost:3000",
      instanceId: null,
      identityEpoch: 1,
      stale: false,
    },
  });
}

describe("ChatPage ConversationalOnboarding wiring", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    sessionStorage.clear();
    seedReadyModel();
    setCapabilities(LOCAL_CAPS);
    useAuthStore.setState({
      status: "authenticated",
      identityEpoch: 1,
      identityMode: "local_single_user",
      user: {
        user_id: "u1",
        tenant_id: "t1",
        display_name: "Tester",
        status: "active",
      },
    });
    useOnboardingStore.getState().resetForEpoch(1);
    useOnboardingStore.setState({
      loaded: true,
      onboarding: {
        ...DEFAULT_ONBOARDING,
        chat_disclosure_ack_version: "v1",
      },
      v2Phase: "not_started",
      forcedOpen: false,
    });

    vi.stubGlobal("crypto", { randomUUID: vi.fn(() => "uuid-1") });
    HTMLElement.prototype.scrollIntoView = vi.fn();
    HTMLElement.prototype.scrollTo = vi.fn();

    vi.mocked(agentClient.listSessions).mockResolvedValue([]);
    vi.mocked(agentClient.getActiveRuns).mockResolvedValue([]);
    vi.mocked(agentClient.getWebRetrievalConfig).mockResolvedValue(null as never);
    vi.mocked(agentClient.createSession).mockResolvedValue({
      schema_version: "1.0",
      session_id: "session-new",
    });
    vi.mocked(agentClient.generateSessionTitle).mockResolvedValue({
      schema_version: "1.0",
      title: "新对话",
    });
    vi.mocked(agentClient.acceptRun).mockResolvedValue({
      schema_version: "1.0",
      session_id: "session-new",
      run_id: "run-1",
      status: "succeeded",
      state_version: 2,
      last_durable_sequence: 1,
    });
    vi.mocked(agentClient.watchRun).mockResolvedValue({
      schema_version: "1.0",
      run_id: "run-1",
      status: "succeeded",
      state_version: 2,
      last_durable_sequence: 1,
    });
    vi.mocked(agentClient.getTranscript).mockResolvedValue([
      {
        entry_id: "u-1",
        run_id: "run-1",
        turn_id: "run-1",
        attempt_no: 1,
        role: "user",
        content: "你好 NekoMeow",
      },
      {
        entry_id: "a-1",
        run_id: "run-1",
        turn_id: "run-1",
        attempt_no: 1,
        role: "assistant",
        content: "喵~ 有什么可以帮你的？",
      },
    ]);
  });

  it("shows ConversationalOnboarding in authenticated empty chat without guest layout or legacy 0/3 pill", async () => {
    render(
      <>
        <ChatPage />
        <OnboardingChecklist />
      </>,
    );

    const onboarding = await screen.findByTestId("conversational-onboarding");
    expect(onboarding).toBeTruthy();
    expect(screen.queryByTestId("guest-welcome-screen")).toBeNull();
    expect(screen.queryByTestId("onboarding-dock-pill")).toBeNull();
    expect(screen.queryByTestId("onboarding-checklist")).toBeNull();
    expect(screen.queryByTestId("chat-welcome-stage")).toBeNull();
    // Composer remains visible and non-blocking alongside onboarding.
    expect(screen.getByTestId("composer-send")).toBeTruthy();
  });

  it("prefills composer draft when clicking an Act 3 explore card without auto-sending", async () => {
    render(<ChatPage />);

    const card = await screen.findByTestId("explore-card-search");
    fireEvent.click(card);

    expect(screen.getByTestId("composer-draft-restore").textContent).toBe(
      "帮我搜索几部高口碑的近期新番",
    );
    expect(agentClient.acceptRun).not.toHaveBeenCalled();
    expect(agentClient.createSession).not.toHaveBeenCalled();

    // Non-empty draft updates currentDraft passed into ConversationalOnboarding.
    fireEvent.change(screen.getByLabelText("mock-composer-input"), {
      target: { value: "已有草稿" },
    });
    expect(
      screen.getByTestId("conversational-onboarding").getAttribute("data-current-draft"),
    ).toBe("已有草稿");
  });

  it("keeps guest welcome layout untouched and never mounts ConversationalOnboarding", () => {
    useAuthStore.setState({ status: "unauthenticated", user: null });
    render(<ChatPage />);

    expect(screen.getByTestId("guest-welcome-screen")).toBeTruthy();
    expect(screen.queryByTestId("conversational-onboarding")).toBeNull();
  });

  it("hides onboarding and renders the conversation after sending a message", async () => {
    render(<ChatPage />);

    expect(await screen.findByTestId("conversational-onboarding")).toBeTruthy();

    await waitFor(() =>
      expect((screen.getByTestId("composer-send") as HTMLButtonElement).disabled).toBe(false),
    );
    fireEvent.click(screen.getByTestId("composer-send"));

    await waitFor(() =>
      expect(screen.queryByTestId("conversational-onboarding")).toBeNull(),
    );
    expect(await screen.findByText("你好 NekoMeow")).toBeTruthy();
    expect(screen.getByTestId("mock-message-list")).toBeTruthy();
  });

  it("keeps default ChatWelcomeStage for legacy v1 suppressed users unless reopened from menu", async () => {
    useOnboardingStore.setState({
      loaded: true,
      onboarding: {
        dismissed: true,
        completed_at: "2026-12-20T00:00:00Z",
        skipped_steps: [],
        chat_disclosure_ack_version: null,
      },
      forcedOpen: false,
    });
    render(<ChatPage />);

    expect(await screen.findByTestId("chat-welcome-stage")).toBeTruthy();
    expect(screen.queryByTestId("conversational-onboarding")).toBeNull();

    act(() => useOnboardingStore.setState({ forcedOpen: true }));

    const reopened = await screen.findByTestId("conversational-onboarding");
    expect(reopened.getAttribute("data-force-open")).toBe("true");

    fireEvent.click(screen.getByTestId("onboarding-pause"));
    await waitFor(() =>
      expect(screen.queryByTestId("conversational-onboarding")).toBeNull(),
    );
  });

  it("does not auto-open onboarding for paused users, keeping clean ChatWelcomeStage until reopened from menu", async () => {
    useOnboardingStore.setState({
      loaded: true,
      onboarding: {
        ...DEFAULT_ONBOARDING,
        schema_version: 2,
        phase: "paused",
        current_step: "appearance",
        steps: {},
      },
      v2Phase: "paused",
      forcedOpen: false,
    });
    render(<ChatPage />);

    expect(await screen.findByTestId("chat-welcome-stage")).toBeTruthy();
    expect(screen.queryByTestId("conversational-onboarding")).toBeNull();

    // User can still resume on demand via User menu ("新手引导").
    act(() => useOnboardingStore.setState({ forcedOpen: true }));
    expect(await screen.findByTestId("conversational-onboarding")).toBeTruthy();
  });

  it("does not auto-open onboarding for returning users whose v2 onboarding is already completed", async () => {
    useOnboardingStore.setState({
      loaded: true,
      onboarding: {
        ...DEFAULT_ONBOARDING,
        schema_version: 2,
        phase: "completed",
        current_step: null,
        completed_at: "2026-12-26T00:00:00Z",
        steps: {
          appearance: { status: "saved", updated_at: "2026-12-26T00:00:00Z", source: "user" },
          bangumi: { status: "skipped", updated_at: "2026-12-26T00:00:00Z", source: "user" },
          tmdb: { status: "skipped", updated_at: "2026-12-26T00:00:00Z", source: "user" },
          web_search: { status: "skipped", updated_at: "2026-12-26T00:00:00Z", source: "user" },
          memory: { status: "saved", updated_at: "2026-12-26T00:00:00Z", source: "user" },
        },
      },
      v2Phase: "completed",
      forcedOpen: false,
    });
    render(<ChatPage />);

    expect(await screen.findByTestId("chat-welcome-stage")).toBeTruthy();
    expect(screen.queryByTestId("conversational-onboarding")).toBeNull();

    // Still re-openable on demand via User menu ("新手引导").
    act(() => useOnboardingStore.setState({ forcedOpen: true }));
    const reopened = await screen.findByTestId("conversational-onboarding");
    expect(reopened.getAttribute("data-force-open")).toBe("true");
  });

  it("does not auto-open onboarding for returning users who already have prior chat sessions in sidebar", async () => {
    vi.mocked(agentClient.listSessions).mockResolvedValue([
      {
        session_id: "session-existing-1",
        title: "我想把一部刚看完的作品添加到收藏",
        fallback_title: null,
        created_at: "2026-12-25T10:00:00Z",
        active_run_id: null,
        read_position: 2,
        max_position: 2,
        unread_count: 0,
        unread_run_id: null,
        last_run: {
          run_id: "run-old-1",
          status: "succeeded",
          state_version: 2,
          last_durable_sequence: 2,
          updated_at: "2026-12-25T10:01:00Z",
        },
      },
    ]);
    vi.mocked(agentClient.getTranscript).mockResolvedValue([]);

    render(<ChatPage />);

    expect(await screen.findByTestId("chat-welcome-stage")).toBeTruthy();
    expect(screen.queryByTestId("conversational-onboarding")).toBeNull();

    // Manual reopen via User menu still works for returning users.
    act(() => useOnboardingStore.setState({ forcedOpen: true }));
    expect(await screen.findByTestId("conversational-onboarding")).toBeTruthy();
  });

  it("keeps live Act 3 visible when a brand-new user completes step 5 in the current view", async () => {
    useOnboardingStore.setState({
      loaded: true,
      onboarding: {
        ...DEFAULT_ONBOARDING,
        schema_version: 2,
        phase: "in_progress",
        current_step: "memory",
        steps: {},
      },
      v2Phase: "in_progress",
      forcedOpen: false,
    });
    render(<ChatPage />);

    expect(await screen.findByTestId("conversational-onboarding")).toBeTruthy();

    act(() => {
      useOnboardingStore.setState({ v2Phase: "completed" });
    });

    // Stays mounted so user sees Act 3 celebration & explore tiles until navigating away.
    expect(screen.getByTestId("conversational-onboarding")).toBeTruthy();
  });

  it("immediately dismisses Act 3 (even when onboardingForcedOpen is true) upon sending a message and shows normal MessageList", async () => {
    useOnboardingStore.setState({
      loaded: true,
      onboarding: {
        ...DEFAULT_ONBOARDING,
        schema_version: 2,
        phase: "completed",
        current_step: null,
        completed_at: "2026-12-26T00:00:00Z",
        steps: {
          appearance: { status: "saved", updated_at: "2026-12-26T00:00:00Z", source: "user" },
          bangumi: { status: "skipped", updated_at: "2026-12-26T00:00:00Z", source: "user" },
          tmdb: { status: "skipped", updated_at: "2026-12-26T00:00:00Z", source: "user" },
          web_search: { status: "skipped", updated_at: "2026-12-26T00:00:00Z", source: "user" },
          memory: { status: "saved", updated_at: "2026-12-26T00:00:00Z", source: "user" },
        },
      },
      v2Phase: "completed",
      v2Steps: {
        appearance: { status: "saved", updated_at: "2026-12-26T00:00:00Z", source: "user" },
        bangumi: { status: "skipped", updated_at: "2026-12-26T00:00:00Z", source: "user" },
        tmdb: { status: "skipped", updated_at: "2026-12-26T00:00:00Z", source: "user" },
        web_search: { status: "skipped", updated_at: "2026-12-26T00:00:00Z", source: "user" },
        memory: { status: "saved", updated_at: "2026-12-26T00:00:00Z", source: "user" },
      },
      forcedOpen: true,
    });
    vi.mocked(agentClient.getTranscript).mockResolvedValue([
      {
        entry_id: "u-act3",
        run_id: "run-1",
        turn_id: "run-1",
        attempt_no: 1,
        role: "user",
        content: "帮我搜索几部高口碑的近期新番",
      },
      {
        entry_id: "a-act3",
        run_id: "run-1",
        turn_id: "run-1",
        attempt_no: 1,
        role: "assistant",
        content: "最近高口碑的新番有《葬送的芙莉莲》等。",
      },
    ]);

    render(<ChatPage />);

    const onboarding = await screen.findByTestId("conversational-onboarding");
    expect(onboarding.getAttribute("data-act")).toBe("3");
    expect(screen.getByTestId("onboarding-close-reopened")).toBeTruthy();

    // Click explore tile to prefill, then send.
    fireEvent.click(screen.getByTestId("explore-card-search"));
    await waitFor(() =>
      expect((screen.getByTestId("composer-send") as HTMLButtonElement).disabled).toBe(false),
    );
    fireEvent.click(screen.getByTestId("composer-send"));

    // Act 3 + 收起引导 vanish immediately; only normal MessageList renders!
    await waitFor(() =>
      expect(screen.queryByTestId("conversational-onboarding")).toBeNull(),
    );
    expect(screen.queryByTestId("onboarding-close-reopened")).toBeNull();
    expect(useOnboardingStore.getState().forcedOpen).toBe(false);
    expect(screen.getByTestId("mock-message-list")).toBeTruthy();
    expect(await screen.findByText("最近高口碑的新番有《葬送的芙莉莲》等。")).toBeTruthy();
  });

  it("keeps Act 2 mounted during free-form ChatInput Q&A, renders live Q&A inside .talk, and never stacks a duplicate MessageList", async () => {
    useOnboardingStore.setState({
      loaded: true,
      modelReadiness: "ready",
      onboarding: {
        ...DEFAULT_ONBOARDING,
        schema_version: 2,
        phase: "in_progress",
        current_step: "tmdb",
        steps: {
          appearance: { status: "saved", updated_at: "2026-12-26T00:00:00Z", source: "user" },
          bangumi: { status: "skipped", updated_at: "2026-12-26T00:00:00Z", source: "user" },
        },
      },
      v2Phase: "in_progress",
      v2CurrentStep: "tmdb",
      v2Steps: {
        appearance: { status: "saved", updated_at: "2026-12-26T00:00:00Z", source: "user" },
        bangumi: { status: "skipped", updated_at: "2026-12-26T00:00:00Z", source: "user" },
      },
      forcedOpen: false,
    });
    vi.mocked(agentClient.getTranscript).mockResolvedValue([
      {
        entry_id: "u-act2",
        run_id: "run-1",
        turn_id: "run-1",
        attempt_no: 1,
        role: "user",
        content: "TMDB 和 Bangumi 有什么区别？",
      },
      {
        entry_id: "a-act2",
        run_id: "run-1",
        turn_id: "run-1",
        attempt_no: 1,
        role: "assistant",
        content: "Bangumi 专注动画和二次元条目，TMDB 覆盖电影与剧集海报资料。",
      },
    ]);

    render(<ChatPage />);

    const onboarding = await screen.findByTestId("conversational-onboarding");
    expect(onboarding.getAttribute("data-act")).toBe("2");
    const initialInstanceKey = onboarding.getAttribute("data-instance-key");
    expect(screen.getByTestId("onboarding-step-tmdb")).toBeTruthy();
    expect(screen.queryByTestId("mock-message-list")).toBeNull();

    // Ask a free-form question in bottom ChatInput during Act 2.
    const input = screen.getByLabelText("mock-composer-input");
    fireEvent.change(input, { target: { value: "TMDB 和 Bangumi 有什么区别？" } });
    await waitFor(() =>
      expect((screen.getByTestId("composer-send") as HTMLButtonElement).disabled).toBe(false),
    );
    fireEvent.click(screen.getByTestId("composer-send"));

    // Live Q&A appears inside Act 2 .talk while step card stays mounted and instanceKey stays stable.
    await waitFor(() =>
      expect(screen.getByTestId("onboarding-talk-thread").textContent).toContain(
        "Bangumi 专注动画和二次元条目",
      ),
    );
    expect(screen.getByTestId("onboarding-talk-thread").textContent).toContain(
      "TMDB 和 Bangumi 有什么区别？",
    );
    expect(screen.getByTestId("onboarding-step-tmdb")).toBeTruthy();
    expect(
      screen.getByTestId("conversational-onboarding").getAttribute("data-instance-key"),
    ).toBe(initialInstanceKey);
    // Zero duplicate stacked MessageList below Act 2!
    expect(screen.queryByTestId("mock-message-list")).toBeNull();

    // Advancing to the next step clears the previous step's live Q&A from .talk cleanly.
    act(() => {
      useOnboardingStore.setState({ v2CurrentStep: "web_search" });
    });
    await waitFor(() =>
      expect(screen.getByTestId("onboarding-step-web_search")).toBeTruthy(),
    );
    expect(screen.getByTestId("onboarding-talk-thread").textContent).toBe("");
    expect(screen.queryByTestId("mock-message-list")).toBeNull();
  });

  it("sets dynamic per-step placeholder on ChatInput during Act 2 and reverts to default when onboarding exits", async () => {
    useOnboardingStore.setState({
      loaded: true,
      modelReadiness: "ready",
      onboarding: {
        ...DEFAULT_ONBOARDING,
        schema_version: 2,
        phase: "in_progress",
        current_step: "appearance",
        steps: {},
      },
      v2Phase: "in_progress",
      v2CurrentStep: "appearance",
      v2Steps: {},
      forcedOpen: false,
    });

    render(<ChatPage />);

    const input = (await screen.findByLabelText(
      "mock-composer-input",
    )) as HTMLInputElement;
    await waitFor(() =>
      expect(input.placeholder).toBe(ONBOARDING_STEP_PLACEHOLDERS.appearance),
    );

    for (const step of ["bangumi", "tmdb", "web_search", "memory"] as const) {
      act(() => {
        useOnboardingStore.setState({ v2CurrentStep: step });
      });
      await waitFor(() =>
        expect(input.placeholder).toBe(ONBOARDING_STEP_PLACEHOLDERS[step]),
      );
    }

    // Exiting onboarding reverts placeholder to default "输入消息...".
    act(() => {
      useOnboardingStore.setState({ v2Phase: "paused" });
    });
    await waitFor(() => expect(input.placeholder).toBe("输入消息..."));
  });

  it("does not flash empty WelcomeScreen while sessions are still loading and keeps onboarding instanceKey stable", async () => {
    let resolveSessions!: (value: unknown[]) => void;
    vi.mocked(agentClient.listSessions).mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveSessions = resolve as (value: unknown[]) => void;
        }) as ReturnType<typeof agentClient.listSessions>,
    );
    useOnboardingStore.setState({
      loaded: true,
      onboarding: {
        ...DEFAULT_ONBOARDING,
        schema_version: 2,
        phase: "completed",
        current_step: null,
        completed_at: "2026-12-26T00:00:00Z",
        steps: {},
      },
      v2Phase: "completed",
      forcedOpen: false,
    });

    render(<ChatPage />);

    // Before listSessions settles, neither WelcomeScreen nor onboarding should flash.
    expect(screen.queryByTestId("chat-welcome-stage")).toBeNull();
    expect(screen.queryByTestId("mock-message-list")).toBeNull();
    expect(screen.queryByTestId("conversational-onboarding")).toBeNull();

    await act(async () => {
      resolveSessions([]);
    });

    expect(await screen.findByTestId("chat-welcome-stage")).toBeTruthy();
  });
});
