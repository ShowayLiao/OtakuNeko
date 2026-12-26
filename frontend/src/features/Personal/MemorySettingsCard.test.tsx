import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createRef } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { CHAT_SETTINGS_CARD_BLOCKS_COMPOSER } from "@/components/chat/ChatSettingsCard";
import type { SettingsEditGrant } from "@/services/v2/types";
import { useAuthStore } from "@/stores/useAuthStore";
import {
  MemorySettingsCard,
  type MemorySettingsCardHandle,
} from "./MemorySettingsCard";

const settingsActions = vi.hoisted(() => ({
  get: vi.fn(),
  update: vi.fn(),
  issueGrant: vi.fn(),
  getActiveGrant: vi.fn(),
  revokeGrant: vi.fn(),
}));

vi.mock("@/services/v2/settings", () => ({
  settingsService: settingsActions,
}));

function makeGrant(overrides: Partial<SettingsEditGrant> = {}): SettingsEditGrant {
  return {
    grant_id: "grant-mem-1",
    session_id: "sess-mem",
    card_id: "card-mem",
    draft_id: "draft-mem",
    target_id: "ai.memory",
    allowed_fields: ["privacy.memory", "privacy.activity", "privacy.analytics"],
    base_revision: "rev-privacy-1",
    issued_at: "2026-12-26T00:00:00Z",
    expires_at: "2026-12-26T00:15:00Z",
    revoked_at: null,
    consumed_at: null,
    ...overrides,
  };
}

describe("MemorySettingsCard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useAuthStore.setState({ identityEpoch: 1, status: "authenticated" });
    settingsActions.issueGrant.mockResolvedValue({ grant: makeGrant() });
    settingsActions.revokeGrant.mockResolvedValue({
      grant: makeGrant({ revoked_at: "2026-12-26T00:05:00Z" }),
    });
    settingsActions.update.mockResolvedValue({
      settings: {
        privacy: { memory: true, activity: false, analytics: true },
      },
      revisions: { privacy: "rev-privacy-2" },
    });
  });

  it("opens non-blocking with owner-only background model boundary and zero writes", () => {
    expect(CHAT_SETTINGS_CARD_BLOCKS_COMPOSER).toBe(false);

    render(
      <MemorySettingsCard
        sessionId="sess-mem"
        cardId="card-mem"
        draftId="draft-mem"
        initialPrivacy={{ memory: false, activity: false, analytics: false }}
        initialRevision="rev-privacy-1"
      />,
    );

    const card = screen.getByTestId("memory-settings-card");
    expect(card.getAttribute("data-blocks-composer")).toBe("false");
    expect(screen.getByTestId("memory-card-owner-boundary").textContent).toContain(
      "后台模型授权",
    );
    expect(settingsActions.update).not.toHaveBeenCalled();
  });

  it("supports Grant -> AI privacy draft (rejects credentials & content) -> impact preview -> confirm apply", async () => {
    const ref = createRef<MemorySettingsCardHandle>();
    const onApplied = vi.fn();

    render(
      <MemorySettingsCard
        ref={ref}
        sessionId="sess-mem"
        cardId="card-mem"
        draftId="draft-mem"
        initialPrivacy={{ memory: false, activity: false, analytics: false }}
        initialRevision="rev-privacy-1"
        onApplied={onApplied}
      />,
    );

    fireEvent.click(screen.getByTestId("chat-settings-request-ai-edit"));
    fireEvent.click(screen.getByTestId("memory-grant-confirm-button"));

    await waitFor(() =>
      expect(settingsActions.issueGrant).toHaveBeenCalledWith(
        expect.objectContaining({
          target_id: "ai.memory",
          allowed_fields: [
            "privacy.memory",
            "privacy.activity",
            "privacy.analytics",
          ],
        }),
      ),
    );

    // Rejects background model credential or memory content patches.
    expect(
      ref.current!.applyAiPatch({
        grantId: "grant-mem-1",
        draftId: "draft-mem",
        draftVersion: 2,
        patch: { background_model_key: "synthetic-bg-val" },
      }),
    ).toEqual({ accepted: false, reason: "invalid_patch", draftVersion: 0 });
    expect(
      ref.current!.applyAiPatch({
        grantId: "grant-mem-1",
        draftId: "draft-mem",
        draftVersion: 2,
        patch: { memory_content: "forged preference" },
      }),
    ).toEqual({ accepted: false, reason: "invalid_patch", draftVersion: 0 });

    // Valid boolean patch previews impact with 0 writes.
    act(() => {
      const res = ref.current!.applyAiPatch({
        grantId: "grant-mem-1",
        draftId: "draft-mem",
        draftVersion: 2,
        patch: { "privacy.memory": true, "privacy.analytics": true },
      });
      expect(res).toEqual({ accepted: true, draftVersion: 2 });
    });

    expect(screen.getByTestId("memory-diff-memory")).toBeTruthy();
    expect(screen.getByTestId("memory-diff-impact").textContent).toContain(
      "后台模型调用",
    );
    expect(settingsActions.update).not.toHaveBeenCalled();

    // Confirm apply persists privacy with expectedRevisions and grantId.
    fireEvent.click(screen.getByTestId("chat-settings-confirm-apply"));

    await waitFor(() => expect(onApplied).toHaveBeenCalledTimes(1));
    expect(settingsActions.update).toHaveBeenCalledWith(
      { privacy: { memory: true, activity: false, analytics: true } },
      expect.objectContaining({
        expectedRevisions: { privacy: "rev-privacy-1" },
        grantId: "grant-mem-1",
      }),
    );
  });

  it("supports onboarding kept_current / skipped / saved outcomes", async () => {
    const onStepOutcome = vi.fn();

    const { rerender } = render(
      <MemorySettingsCard
        sessionId="sess-ob"
        cardId="card-ob-mem-1"
        mode="onboarding"
        initialPrivacy={{ memory: false, activity: false, analytics: false }}
        onStepOutcome={onStepOutcome}
      />,
    );

    fireEvent.click(screen.getByTestId("memory-onboarding-keep-current"));
    expect(onStepOutcome).toHaveBeenCalledWith("kept_current", {
      memory: false,
      activity: false,
      analytics: false,
    });

    rerender(
      <MemorySettingsCard
        sessionId="sess-ob"
        cardId="card-ob-mem-2"
        mode="onboarding"
        initialPrivacy={{ memory: false, activity: false, analytics: false }}
        onStepOutcome={onStepOutcome}
      />,
    );
    fireEvent.click(screen.getByTestId("memory-onboarding-skip"));
    expect(onStepOutcome).toHaveBeenCalledWith("skipped", {
      memory: false,
      activity: false,
      analytics: false,
    });

    rerender(
      <MemorySettingsCard
        sessionId="sess-ob"
        cardId="card-ob-mem-3"
        mode="onboarding"
        initialPrivacy={{ memory: false, activity: false, analytics: false }}
        initialRevision="rev-privacy-1"
        onStepOutcome={onStepOutcome}
      />,
    );
    fireEvent.click(screen.getByRole("switch", { name: "个人记忆收集与参考" }));
    fireEvent.click(screen.getByTestId("chat-settings-confirm-apply"));
    await waitFor(() =>
      expect(onStepOutcome).toHaveBeenCalledWith(
        "saved",
        expect.objectContaining({ memory: true }),
      ),
    );
  });
});
