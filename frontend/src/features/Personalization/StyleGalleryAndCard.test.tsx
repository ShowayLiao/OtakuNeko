import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { App } from "antd";
import { createRef } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { SettingsEditGrant } from "@/services/v2/types";
import { useAuthStore } from "@/stores/useAuthStore";
import { STYLE_PREFERENCES_KEY } from "./storage";
import { StyleGallery } from "./StyleGallery";
import {
  StyleSettingsCard,
  type StyleSettingsCardHandle,
} from "./StyleSettingsCard";

const routerPush = vi.hoisted(() => vi.fn());
const settingsActions = vi.hoisted(() => ({
  get: vi.fn(),
  update: vi.fn(),
  issueGrant: vi.fn(),
  getActiveGrant: vi.fn(),
  revokeGrant: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: routerPush }),
}));

vi.mock("@/services/v2/settings", () => ({
  settingsService: settingsActions,
}));

function makeGrant(overrides: Partial<SettingsEditGrant> = {}): SettingsEditGrant {
  return {
    grant_id: "grant-style-1",
    session_id: "sess-style",
    card_id: "card-style",
    draft_id: "draft-style",
    target_id: "ai.styles",
    allowed_fields: ["preset_id"],
    base_revision: null,
    issued_at: "2026-12-26T00:00:00Z",
    expires_at: "2026-12-26T00:15:00Z",
    revoked_at: null,
    consumed_at: null,
    ...overrides,
  };
}

describe("StyleGallery and StyleSettingsCard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    useAuthStore.setState({ identityEpoch: 1, status: "authenticated" });
    settingsActions.issueGrant.mockResolvedValue({ grant: makeGrant() });
    settingsActions.revokeGrant.mockResolvedValue({
      grant: makeGrant({ revoked_at: "2026-12-26T00:05:00Z" }),
    });
  });

  it("StyleGallery: clicking whole preset card selects with checkmark and distinguishes saved vs local-only", () => {
    render(
      <App>
        <StyleGallery />
      </App>,
    );

    const note = screen.getByTestId("style-local-only-note");
    expect(note.textContent).toContain("仅本地保存");
    expect(note.textContent).toContain("尚未应用于对话");

    const naturalCard = screen.getByTestId("style-card-natural");
    expect(naturalCard.getAttribute("data-selected")).toBe("false");
    fireEvent.click(naturalCard);

    expect(naturalCard.getAttribute("data-selected")).toBe("true");
    expect(screen.getByTestId("style-use-natural").textContent).toContain("已保存");
    expect(
      JSON.parse(window.localStorage.getItem(STYLE_PREFERENCES_KEY) ?? "{}")
        .activeProfileId,
    ).toBe("natural");
  });

  it("StyleSettingsCard: zero localStorage writes during preview, writes only on confirm apply", async () => {
    const setItemSpy = vi.spyOn(Storage.prototype, "setItem");
    const ref = createRef<StyleSettingsCardHandle>();
    const onApplied = vi.fn();

    render(
      <StyleSettingsCard
        ref={ref}
        sessionId="sess-style"
        cardId="card-style"
        draftId="draft-style"
        initialPresetId="default"
        onApplied={onApplied}
      />,
    );

    expect(screen.getByTestId("style-card-local-only-notice").textContent).toContain(
      "仅本地保存",
    );
    expect(setItemSpy).not.toHaveBeenCalled();

    // Grant -> AI draft edit -> rejects unknown preset or api_key.
    fireEvent.click(screen.getByTestId("chat-settings-request-ai-edit"));
    fireEvent.click(screen.getByTestId("style-grant-confirm-button"));
    await waitFor(() =>
      expect(settingsActions.issueGrant).toHaveBeenCalledWith(
        expect.objectContaining({
          target_id: "ai.styles",
          allowed_fields: ["preset_id"],
        }),
      ),
    );

    expect(
      ref.current!.applyAiPatch({
        grantId: "grant-style-1",
        draftId: "draft-style",
        draftVersion: 2,
        patch: { preset_id: "unknown-preset" },
      }),
    ).toEqual({ accepted: false, reason: "invalid_patch", draftVersion: 0 });
    expect(
      ref.current!.applyAiPatch({
        grantId: "grant-style-1",
        draftId: "draft-style",
        draftVersion: 2,
        patch: { api_key: "placeholder" },
      }),
    ).toEqual({ accepted: false, reason: "invalid_patch", draftVersion: 0 });

    // Valid preset draft preview still performs 0 localStorage writes.
    act(() => {
      const res = ref.current!.applyAiPatch({
        grantId: "grant-style-1",
        draftId: "draft-style",
        draftVersion: 2,
        patch: { preset_id: "direct" },
      });
      expect(res).toEqual({ accepted: true, draftVersion: 2 });
    });

    expect(screen.getByTestId("style-diff-preset").textContent).toContain("直接高效");
    expect(setItemSpy).not.toHaveBeenCalled();

    // Explicit confirm apply saves to localStorage and revokes grant.
    fireEvent.click(screen.getByTestId("chat-settings-confirm-apply"));
    expect(onApplied).toHaveBeenCalledWith(
      "direct",
      expect.objectContaining({ activeProfileId: "direct" }),
    );
    expect(
      JSON.parse(window.localStorage.getItem(STYLE_PREFERENCES_KEY) ?? "{}")
        .activeProfileId,
    ).toBe("direct");
    expect(settingsActions.revokeGrant).toHaveBeenCalledWith("grant-style-1");
  });
});
