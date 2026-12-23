import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  settingsGet: vi.fn(),
  settingsUpdate: vi.fn(),
}));

vi.mock("@/services/v2/settings", () => ({
  settingsService: {
    get: mocks.settingsGet,
    update: mocks.settingsUpdate,
  },
}));

import type { DeploymentCapabilities } from "@/services/v2/features";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import {
  CHAT_DISCLOSURE_VERSION,
  ChatDisclosureBanner,
  CostSourceBadge,
  useChatDisclosure,
} from "./ChatDisclosure";

const CLOUD_CAPS: DeploymentCapabilities = {
  deployment_mode: "server_multi_user",
  trial_model: { available: true, paused: false },
  bangumi_sync: { available: true },
  personal_background_learning: { available: false },
  mcp_dynamic_registration: { available: false },
  web_retrieval: { available: false, billing_mode: "user_self_billed" },
  conversation_retention_days: 14,
};

const LOCAL_CAPS: DeploymentCapabilities = {
  deployment_mode: "local_single_user",
  trial_model: { available: false, paused: false },
  bangumi_sync: { available: false },
  personal_background_learning: { available: true },
  mcp_dynamic_registration: { available: true },
  web_retrieval: { available: false, billing_mode: "user_self_billed" },
  conversation_retention_days: 0,
};

function setCaps(capabilities: DeploymentCapabilities | null) {
  useFeatureStore.setState({
    status: "ready",
    error: null,
    snapshot: {
      entries: [],
      byId: new Map(),
      capabilities,
      backendKey: "http://localhost:3000",
      instanceId: null,
      identityEpoch: 0,
      stale: false,
    },
  });
}

function Harness({ provider }: { provider: string }) {
  const disclosure = useChatDisclosure();
  return (
    <div>
      <CostSourceBadge selectedProvider={provider} />
      <button type="button" onClick={() => disclosure.gateSend()}>
        send
      </button>
      {disclosure.promptVisible && (
        <ChatDisclosureBanner
          capabilities={disclosure.capabilities}
          selectedProvider={provider}
          onAcknowledge={() => void disclosure.acknowledge()}
          onDismiss={disclosure.dismissPrompt}
        />
      )}
    </div>
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  useAuthStore.setState({ status: "authenticated", identityEpoch: 1 });
  mocks.settingsGet.mockResolvedValue({
    settings: {
      onboarding: {
        dismissed: true,
        completed_at: null,
        skipped_steps: ["library"],
        chat_disclosure_ack_version: null,
      },
    },
    revisions: {},
  });
  mocks.settingsUpdate.mockResolvedValue({});
});

describe("ChatDisclosure", () => {
  it("switches cost-source badge between managed_trial, BYOK, and local", () => {
    setCaps(CLOUD_CAPS);
    const { rerender } = render(<CostSourceBadge selectedProvider="managed_trial" />);
    expect(screen.getByTestId("cost-source-badge").textContent).toBe("体验额度 · 14 天清理");

    rerender(<CostSourceBadge selectedProvider="openai" />);
    expect(screen.getByTestId("cost-source-badge").textContent).toBe("BYOK · 14 天清理");

    act(() => setCaps(LOCAL_CAPS));
    rerender(<CostSourceBadge selectedProvider="openai" />);
    expect(screen.getByTestId("cost-source-badge").textContent).toBe("本机");
  });

  it("gates first send until acknowledged and preserves other onboarding fields", async () => {
    setCaps(CLOUD_CAPS);
    render(<Harness provider="managed_trial" />);

    await waitFor(() => expect(mocks.settingsGet).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    await waitFor(() => expect(screen.getByTestId("chat-disclosure-banner")).toBeTruthy());

    fireEvent.click(screen.getByRole("button", { name: "已知晓并继续" }));
    await waitFor(() =>
      expect(mocks.settingsUpdate).toHaveBeenCalledWith({
        onboarding: {
          dismissed: true,
          completed_at: null,
          skipped_steps: ["library"],
          chat_disclosure_ack_version: CHAT_DISCLOSURE_VERSION,
        },
      }),
    );
    expect(screen.queryByTestId("chat-disclosure-banner")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "send" }));
    expect(screen.queryByTestId("chat-disclosure-banner")).toBeNull();
  });
});
