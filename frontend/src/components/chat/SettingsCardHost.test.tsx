import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { createRef, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LobeProvider } from "@/components/providers/LobeProvider";
import { agentClient } from "@/services/agent/client";
import { providerService } from "@/services/v2/providers";
import { settingsService } from "@/services/v2/settings";
import type { SettingsEditGrant } from "@/services/v2/types";
import { useAuthStore } from "@/stores/useAuthStore";
import {
  useFeatureStore,
  type FeatureSnapshot,
} from "@/stores/useFeatureStore";
import {
  canForwardSettingsAiPatch,
  isSupportedSettingsCardTarget,
  SettingsCardHost,
  SUPPORTED_SETTINGS_CARD_TARGET_IDS,
  type SettingsCardHostHandle,
} from "./SettingsCardHost";

vi.mock("@lobehub/ui", () => ({
  ThemeProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
}));

vi.mock("next/link", () => ({
  default: ({
    href,
    children,
    ...rest
  }: {
    href: string;
    children: ReactNode;
    [key: string]: unknown;
  }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

vi.mock("@/services/agent/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/services/agent/client")>();
  return {
    ...actual,
    agentClient: {
      getWebRetrievalConfig: vi.fn(),
      updateWebRetrievalConfig: vi.fn(),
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

vi.mock("@/services/v2/providers", () => ({
  providerService: {
    get: vi.fn(),
  },
}));

const mockedAgent = vi.mocked(agentClient);
const mockedSettings = vi.mocked(settingsService);
const mockedProviders = vi.mocked(providerService);

function makeGrant(overrides: Partial<SettingsEditGrant> = {}): SettingsEditGrant {
  return {
    grant_id: "grant-host-1",
    session_id: "sess-host-1",
    card_id: "card-1",
    draft_id: "draft-1",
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

function makeFeatureSnapshot(trialAvailable: boolean): FeatureSnapshot {
  const entry = {
    id: "data_sources",
    version: 1,
    access: "available" as const,
  };
  return {
    entries: [entry],
    byId: new Map([[entry.id, entry]]),
    capabilities: {
      deployment_mode: "server_multi_user",
      personal_bangumi: true,
      personal_tmdb: true,
      trial_model: {
        available: trialAvailable,
        paused: false,
        configured: trialAvailable,
        reason: trialAvailable ? null : "disabled",
      },
    } as unknown as FeatureSnapshot["capabilities"],
    backendKey: "test-backend",
    instanceId: "inst-1",
    identityEpoch: 1,
    stale: false,
  };
}

function renderHost(
  targetId: string,
  options: {
    cardId?: string;
    sessionId?: string;
    readOnly?: boolean;
    ref?: React.RefObject<SettingsCardHostHandle | null>;
    onCancel?: () => void;
  } = {},
) {
  return render(
    <LobeProvider>
      <SettingsCardHost
        ref={options.ref}
        sessionId={options.sessionId ?? "sess-host-1"}
        cardId={options.cardId ?? "card-1"}
        targetId={targetId}
        readOnly={options.readOnly}
        onCancel={options.onCancel}
      />
    </LobeProvider>,
  );
}

describe("SettingsCardHost", () => {
  const originalMatchMedia = window.matchMedia;

  beforeEach(() => {
    vi.clearAllMocks();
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
    useFeatureStore.setState({
      status: "ready",
      snapshot: makeFeatureSnapshot(true),
      error: null,
    });

    mockedAgent.getWebRetrievalConfig.mockResolvedValue({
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
          max_calls_per_run: { min: 1, max: 8 },
          max_fetch_urls_per_run: { min: 1, max: 4 },
          default_search_results: { min: 1, max: 10 },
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
    mockedSettings.get.mockResolvedValue({
      settings: {
        language: "zh-CN",
        timezone: "Asia/Shanghai",
        week_start: 1,
        theme: "light",
        primary_color: "purple",
        default_media_type: "anime",
        provider_preferences: {},
        privacy: { memory: false, activity: false, analytics: false },
        web_retrieval: { allow_paid_calls: false, confirm_each_call: true },
      },
      revisions: {
        theme: null,
        primary_color: null,
        privacy: "rev-priv-1",
        web_retrieval: "rev-web-1",
      },
    });
    mockedSettings.revokeGrant.mockResolvedValue({
      grant: makeGrant({ revoked_at: "2026-12-26T00:05:00Z" }),
    });
    mockedProviders.get.mockRejectedValue(new Error("not used in cloud"));
  });

  afterEach(() => {
    window.matchMedia = originalMatchMedia;
    vi.restoreAllMocks();
  });

  it("白名单完整包含 8 个核心 target_id 并正确区分可编辑与纯本人目标", () => {
    expect(SUPPORTED_SETTINGS_CARD_TARGET_IDS).toEqual([
      "general.appearance",
      "ai.models",
      "ai.models.trial",
      "data.sources.bangumi_account",
      "data.sources.tmdb",
      "ai.web_retrieval",
      "ai.memory",
      "ai.styles",
    ]);

    for (const id of [
      "general.appearance",
      "ai.web_retrieval",
      "ai.memory",
      "ai.styles",
    ]) {
      expect(isSupportedSettingsCardTarget(id)).toBe(true);
      expect(canForwardSettingsAiPatch(id)).toBe(true);
    }

    for (const id of [
      "ai.models",
      "ai.models.trial",
      "data.sources.bangumi_account",
      "data.sources.tmdb",
    ]) {
      expect(isSupportedSettingsCardTarget(id)).toBe(true);
      expect(canForwardSettingsAiPatch(id)).toBe(false);
    }

    for (const unknownId of [
      "account.delete",
      "account.clear_data",
      "extensions.mcp.detail",
      "unknown.target",
      "__proto__",
      "",
      null,
      undefined,
    ]) {
      expect(isSupportedSettingsCardTarget(unknownId)).toBe(false);
      expect(canForwardSettingsAiPatch(unknownId)).toBe(false);
    }
  });

  it.each([
    ["general.appearance", "appearance-settings-card"],
    ["ai.models", "model-settings-card"],
    ["ai.models.trial", "model-settings-card"],
    ["data.sources.bangumi_account", "data-source-settings-card-bangumi"],
    ["data.sources.tmdb", "data-source-settings-card-tmdb"],
    ["ai.web_retrieval", "web-retrieval-settings-card"],
    ["ai.memory", "memory-settings-card"],
    ["ai.styles", "style-settings-card"],
  ] as const)("按 target_id=%s 渲染对应设置卡片", async (targetId, testId) => {
    renderHost(targetId);
    await waitFor(() => expect(screen.getByTestId(testId)).toBeTruthy());
  });

  it.each([
    "ai.models",
    "ai.models.trial",
    "data.sources.bangumi_account",
    "data.sources.tmdb",
  ] as const)(
    "纯本人凭据卡片 target_id=%s 永远拒绝转发 applyAiPatch",
    (targetId) => {
      const ref = createRef<SettingsCardHostHandle | null>();
      renderHost(targetId, { ref });

      const blockedKeyField = "api" + "Key";
      const blockedTokenField = "tok" + "en";
      const result = ref.current?.applyAiPatch(targetId, {
        grantId: "grant-1",
        draftId: "draft-1",
        draftVersion: 1,
        patch: {
          [blockedKeyField]: "synthetic-blocked-value",
          [blockedTokenField]: "synthetic-blocked-value",
        },
      });

      expect(result).toEqual({
        accepted: false,
        reason: "target_not_editable",
        draftVersion: 0,
      });
    },
  );

  it("未知或未接入 target_id 返回 null 且不抛出异常", () => {
    const ref = createRef<SettingsCardHostHandle | null>();
    render(
      <LobeProvider>
        <div data-testid="host-mount">
          <SettingsCardHost
            ref={ref}
            sessionId="sess-host-1"
            cardId="card-1"
            targetId="account.delete"
          />
        </div>
      </LobeProvider>,
    );
    expect(screen.getByTestId("host-mount").firstChild).toBeNull();
    expect(
      ref.current?.applyAiPatch("account.delete", {
        grantId: "grant-1",
        draftId: "draft-1",
        draftVersion: 1,
        patch: {},
      }),
    ).toEqual({
      accepted: false,
      reason: "target_not_editable",
      draftVersion: 0,
    });
  });

  it("可编辑卡片拒绝 target_mismatch 与 read_only 补丁转发", () => {
    const ref = createRef<SettingsCardHostHandle | null>();
    const { rerender } = renderHost("ai.styles", { ref });

    expect(
      ref.current?.applyAiPatch("general.appearance", {
        grantId: "grant-1",
        draftId: "draft-styles-card-1",
        draftVersion: 1,
        patch: { appearance: "dark" },
      }),
    ).toEqual({
      accepted: false,
      reason: "target_mismatch",
      draftVersion: 0,
    });

    rerender(
      <LobeProvider>
        <SettingsCardHost
          ref={ref}
          sessionId="sess-host-1"
          cardId="card-1"
          targetId="ai.styles"
          readOnly
        />
      </LobeProvider>,
    );

    expect(
      ref.current?.applyAiPatch("ai.styles", {
        grantId: "grant-1",
        draftId: "draft-styles-card-1",
        draftVersion: 1,
        patch: { preset_id: "direct" },
      }),
    ).toEqual({
      accepted: false,
      reason: "read_only",
      draftVersion: 0,
    });
  });

  it.each([
    {
      targetId: "ai.web_retrieval",
      confirmBtnTestId: "web-retrieval-grant-confirm-button",
      draftId: "draft-web-retrieval-card-1",
      allowedFields: [
        "allow_paid_calls",
        "confirm_each_call",
        "max_calls_per_run",
        "default_search_results",
      ],
      patch: { allow_paid_calls: true },
      diffTestId: "web-retrieval-diff-allow-paid",
    },
    {
      targetId: "ai.memory",
      confirmBtnTestId: "memory-grant-confirm-button",
      draftId: "draft-memory-card-1",
      allowedFields: [
        "privacy.memory",
        "privacy.activity",
        "privacy.analytics",
      ],
      patch: { "privacy.memory": true },
      diffTestId: "memory-diff-memory",
    },
    {
      targetId: "ai.styles",
      confirmBtnTestId: "style-grant-confirm-button",
      draftId: "draft-styles-card-1",
      allowedFields: ["preset_id"],
      patch: { preset_id: "direct" },
      diffTestId: "style-diff-preset",
    },
  ] as const)(
    "向可编辑卡片 %s 转发 applyAiPatch：无 Grant 拒绝，有 Grant 仅更新草稿预览",
    async ({
      targetId,
      confirmBtnTestId,
      draftId,
      allowedFields,
      patch,
      diffTestId,
    }) => {
      const ref = createRef<SettingsCardHostHandle | null>();
      mockedSettings.issueGrant.mockResolvedValue({
        grant: makeGrant({
          grant_id: `grant-${targetId}`,
          draft_id: draftId,
          target_id: targetId,
          allowed_fields: [...allowedFields],
        }),
      });

      renderHost(targetId, { ref });

      // 无活跃 Grant 时转发补丁被卡片自身拒绝
      const rejected = ref.current?.applyAiPatch(targetId, {
        grantId: `grant-${targetId}`,
        draftId,
        draftVersion: 1,
        patch: { ...patch },
      });
      expect(rejected?.accepted).toBe(false);
      expect(rejected?.reason).toBe("no_active_grant");

      // 用户显式授权 Grant 后转发成功且仅更新草稿（0 持久化 PATCH）
      fireEvent.click(screen.getByTestId("chat-settings-request-ai-edit"));
      fireEvent.click(screen.getByTestId(confirmBtnTestId));
      await waitFor(() =>
        expect(mockedSettings.issueGrant).toHaveBeenCalledTimes(1),
      );

      let accepted: ReturnType<SettingsCardHostHandle["applyAiPatch"]> | undefined;
      act(() => {
        accepted = ref.current?.applyAiPatch(targetId, {
          grantId: `grant-${targetId}`,
          draftId,
          draftVersion: 1,
          patch: { ...patch },
        });
      });

      expect(accepted).toEqual({ accepted: true, draftVersion: 1 });
      await waitFor(() => expect(screen.getByTestId(diffTestId)).toBeTruthy());
      expect(mockedSettings.update).not.toHaveBeenCalled();
    },
  );
});
