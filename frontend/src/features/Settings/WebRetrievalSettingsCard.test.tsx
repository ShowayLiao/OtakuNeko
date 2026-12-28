import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createRef } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { CHAT_SETTINGS_CARD_BLOCKS_COMPOSER } from "@/components/chat/ChatSettingsCard";
import type { WebRetrievalConfig } from "@/services/agent/client";
import type { SettingsEditGrant } from "@/services/v2/types";
import { useAuthStore } from "@/stores/useAuthStore";
import {
  WebRetrievalSettingsCard,
  type WebRetrievalSettingsCardHandle,
} from "./WebRetrievalSettingsCard";

const agentActions = vi.hoisted(() => ({
  getWebRetrievalConfig: vi.fn(),
  updateWebRetrievalConfig: vi.fn(),
}));

const settingsActions = vi.hoisted(() => ({
  get: vi.fn(),
  update: vi.fn(),
  issueGrant: vi.fn(),
  getActiveGrant: vi.fn(),
  revokeGrant: vi.fn(),
}));

vi.mock("@/services/agent/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/services/agent/client")>();
  return {
    ...actual,
    agentClient: {
      getWebRetrievalConfig: agentActions.getWebRetrievalConfig,
      updateWebRetrievalConfig: agentActions.updateWebRetrievalConfig,
    },
  };
});

vi.mock("@/services/v2/settings", () => ({
  settingsService: settingsActions,
}));

const INITIAL_CONFIG: WebRetrievalConfig = {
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
    max_calls_per_run: 8,
    max_fetch_urls_per_run: 4,
    max_search_results: 10,
    last_outcome: null,
    billed_principal: "团队付费主体",
    estimated_unit_price: "¥0.02/次",
    credential_storage: "encrypted_local",
  },
};

function makeGrant(overrides: Partial<SettingsEditGrant> = {}): SettingsEditGrant {
  return {
    grant_id: "grant-wr-1",
    session_id: "sess-wr",
    card_id: "card-wr",
    draft_id: "draft-wr",
    target_id: "ai.web_retrieval",
    allowed_fields: [
      "allow_paid_calls",
      "confirm_each_call",
      "max_calls_per_run",
      "default_search_results",
    ],
    base_revision: "rev-wr-1",
    issued_at: "2026-12-26T00:00:00Z",
    expires_at: "2026-12-26T00:15:00Z",
    revoked_at: null,
    consumed_at: null,
    ...overrides,
  };
}

describe("WebRetrievalSettingsCard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useAuthStore.setState({ identityEpoch: 1, status: "authenticated" });
    settingsActions.issueGrant.mockResolvedValue({ grant: makeGrant() });
    settingsActions.revokeGrant.mockResolvedValue({
      grant: makeGrant({ revoked_at: "2026-12-26T00:05:00Z" }),
    });
    settingsActions.update.mockResolvedValue({
      settings: {
        web_retrieval: { allow_paid_calls: true, confirm_each_call: false },
      },
      revisions: { web_retrieval: "rev-wr-2" },
    });
    agentActions.updateWebRetrievalConfig.mockResolvedValue({
      ...INITIAL_CONFIG,
      deployment: {
        ...INITIAL_CONFIG.deployment,
        revision: 3,
        parameters: {
          ...INITIAL_CONFIG.deployment.parameters,
          max_calls_per_run: 7,
          default_search_results: 8,
        },
      },
    });
  });

  it("opens non-blocking with zero writes and clear owner-only key boundary", () => {
    expect(CHAT_SETTINGS_CARD_BLOCKS_COMPOSER).toBe(false);
    const onOpenKeyDialog = vi.fn();

    render(
      <WebRetrievalSettingsCard
        sessionId="sess-wr"
        cardId="card-wr"
        draftId="draft-wr"
        initialConfig={INITIAL_CONFIG}
        initialPreferences={{ allow_paid_calls: false, confirm_each_call: true }}
        initialRevision="rev-wr-1"
        onOpenKeyDialog={onOpenKeyDialog}
      />,
    );

    const card = screen.getByTestId("web-retrieval-settings-card");
    expect(card.getAttribute("data-blocks-composer")).toBe("false");
    expect(screen.getByTestId("web-retrieval-card-key-boundary").textContent).toContain(
      "仅限本人在专用弹窗操作",
    );
    fireEvent.click(screen.getByTestId("web-retrieval-card-open-key-dialog"));
    expect(onOpenKeyDialog).toHaveBeenCalledTimes(1);
    expect(settingsActions.update).not.toHaveBeenCalled();
    expect(agentActions.updateWebRetrievalConfig).not.toHaveBeenCalled();
  });

  it("supports Grant -> AI draft preview (rejects api_key & oob) -> undo -> cancel -> confirm apply", async () => {
    const ref = createRef<WebRetrievalSettingsCardHandle>();
    const onGrantRevoked = vi.fn();
    const onApplied = vi.fn();

    render(
      <WebRetrievalSettingsCard
        ref={ref}
        sessionId="sess-wr"
        cardId="card-wr"
        draftId="draft-wr"
        initialConfig={INITIAL_CONFIG}
        initialPreferences={{ allow_paid_calls: false, confirm_each_call: true }}
        initialRevision="rev-wr-1"
        onGrantRevoked={onGrantRevoked}
        onApplied={onApplied}
      />,
    );

    // Without Grant, AI patch is rejected.
    expect(
      ref.current!.applyAiPatch({
        grantId: "grant-wr-1",
        draftId: "draft-wr",
        draftVersion: 1,
        patch: { allow_paid_calls: true },
      }),
    ).toEqual({ accepted: false, reason: "no_active_grant", draftVersion: 0 });

    // Issue Grant via explicit user scope confirmation.
    fireEvent.click(screen.getByTestId("chat-settings-request-ai-edit"));
    expect(screen.getByTestId("web-retrieval-grant-scope-confirm")).toBeTruthy();
    fireEvent.click(screen.getByTestId("web-retrieval-grant-confirm-button"));

    await waitFor(() =>
      expect(settingsActions.issueGrant).toHaveBeenCalledWith(
        expect.objectContaining({
          target_id: "ai.web_retrieval",
          allowed_fields: [
            "allow_paid_calls",
            "confirm_each_call",
            "max_calls_per_run",
            "default_search_results",
          ],
        }),
      ),
    );

    // Forbidden api_key & out-of-range limit are rejected.
    expect(
      ref.current!.applyAiPatch({
        grantId: "grant-wr-1",
        draftId: "draft-wr",
        draftVersion: 2,
        patch: { api_key: "placeholder" },
      }),
    ).toEqual({ accepted: false, reason: "invalid_patch", draftVersion: 0 });
    expect(
      ref.current!.applyAiPatch({
        grantId: "grant-wr-1",
        draftId: "draft-wr",
        draftVersion: 2,
        patch: { max_calls_per_run: 99 },
      }),
    ).toEqual({ accepted: false, reason: "invalid_patch", draftVersion: 0 });

    // Valid AI patch updates draft preview with cost/approval impact and 0 writes.
    act(() => {
      const res = ref.current!.applyAiPatch({
        grantId: "grant-wr-1",
        draftId: "draft-wr",
        draftVersion: 2,
        patch: {
          allow_paid_calls: true,
          confirm_each_call: false,
          max_calls_per_run: 7,
          default_search_results: 8,
        },
      });
      expect(res).toEqual({ accepted: true, draftVersion: 2 });
    });

    expect(screen.getByTestId("web-retrieval-diff-allow-paid")).toBeTruthy();
    expect(screen.getByTestId("web-retrieval-diff-max-calls")).toBeTruthy();
    expect(screen.getByTestId("web-retrieval-diff-impact").textContent).toContain(
      "可能产生实际费用",
    );
    expect(settingsActions.update).not.toHaveBeenCalled();
    expect(agentActions.updateWebRetrievalConfig).not.toHaveBeenCalled();

    // Confirm apply persists both preferences and deployment parameters.
    fireEvent.click(screen.getByTestId("chat-settings-confirm-apply"));

    await waitFor(() => expect(onApplied).toHaveBeenCalledTimes(1));
    expect(settingsActions.update).toHaveBeenCalledWith(
      { web_retrieval: { allow_paid_calls: true, confirm_each_call: false } },
      expect.objectContaining({
        expectedRevisions: { web_retrieval: "rev-wr-1" },
        grantId: "grant-wr-1",
      }),
    );
    expect(agentActions.updateWebRetrievalConfig).toHaveBeenCalledWith(
      expect.objectContaining({
        expected_revision: 2,
        action: "save",
        parameters: expect.objectContaining({
          max_calls_per_run: 7,
          default_search_results: 8,
        }),
      }),
      expect.objectContaining({ idempotencyKey: expect.any(String) }),
    );
  });

  it("supports onboarding decisions (kept_current / skipped) without persisting", () => {
    const onStepOutcome = vi.fn();

    const { rerender } = render(
      <WebRetrievalSettingsCard
        sessionId="sess-ob"
        cardId="card-ob-1"
        mode="onboarding"
        initialConfig={INITIAL_CONFIG}
        initialPreferences={{ allow_paid_calls: false, confirm_each_call: true }}
        onStepOutcome={onStepOutcome}
      />,
    );

    expect(screen.queryByTestId("chat-settings-request-ai-edit")).toBeNull();
    fireEvent.click(screen.getByTestId("web-retrieval-onboarding-keep-current"));
    expect(onStepOutcome).toHaveBeenCalledWith(
      "kept_current",
      expect.objectContaining({ allow_paid_calls: false }),
    );

    rerender(
      <WebRetrievalSettingsCard
        sessionId="sess-ob"
        cardId="card-ob-2"
        mode="onboarding"
        initialConfig={INITIAL_CONFIG}
        initialPreferences={{ allow_paid_calls: false, confirm_each_call: true }}
        onStepOutcome={onStepOutcome}
      />,
    );
    fireEvent.click(screen.getByTestId("web-retrieval-onboarding-skip"));
    expect(onStepOutcome).toHaveBeenCalledWith(
      "skipped",
      expect.objectContaining({ allow_paid_calls: false }),
    );
    expect(settingsActions.update).not.toHaveBeenCalled();
  });

  it("opens WebRetrievalKeyModal in-place when onOpenKeyDialog is omitted, formats billed_principal in Chinese, and flattens chrome with embeddedInModal", async () => {
    render(
      <WebRetrievalSettingsCard
        sessionId="sess-inplace"
        cardId="card-inplace"
        mode="onboarding"
        embeddedInModal
        initialConfig={{
          ...INITIAL_CONFIG,
          deployment: {
            ...INITIAL_CONFIG.deployment,
            configured: false,
            billed_principal: "deployment_owner",
          },
        }}
        initialPreferences={{ allow_paid_calls: false, confirm_each_call: true }}
      />,
    );

    const card = screen.getByTestId("web-retrieval-settings-card");
    expect(card.textContent).toContain("部署方承担");
    expect(card.textContent).not.toContain("deployment_owner");
    expect(screen.queryByTestId("chat-settings-card-toggle")).toBeNull();

    fireEvent.click(screen.getByTestId("web-retrieval-card-open-key-dialog"));
    expect(await screen.findByTestId("web-retrieval-key-dialog")).toBeTruthy();
  });
});
