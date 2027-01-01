import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  status: vi.fn(),
  redeem: vi.fn(),
  checkModelConnection: vi.fn(),
}));

vi.mock("@/services/v2/trial", () => ({
  trialService: {
    status: mocks.status,
    redeem: mocks.redeem,
  },
}));

vi.mock("@/services/agent/modelCheck", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/services/agent/modelCheck")>();
  return {
    ...actual,
    checkModelConnection: mocks.checkModelConnection,
  };
});

import type { DeploymentCapabilities } from "@/services/v2/features";
import { ApiError } from "@/services/v2/http";
import type { TrialStatusResponse } from "@/services/v2/trial";
import { useApiStore } from "@/store/useApiStore";
import { useChatModelStore } from "@/store/useChatModelStore";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import { MANAGED_TRIAL_PROVIDER, useTrialStore } from "@/stores/useTrialStore";
import { TrialModelCard } from "./TrialModelCard";

const CLOUD_CAPS: DeploymentCapabilities = {
  deployment_mode: "server_multi_user",
  trial_model: { available: true, paused: false },
  bangumi_sync: { available: false },
  personal_background_learning: { available: false },
  mcp_dynamic_registration: { available: false },
  web_retrieval: { available: false, billing_mode: "user_self_billed" },
  conversation_retention_days: 14,
};

const UNBOUND_TRIAL: TrialStatusResponse = {
  service_enabled: true,
  paused: false,
  bound: false,
  profile: null,
  display_name: null,
  model_name: null,
  reasoning_policy: null,
  granted_micro: 0,
  spent_micro: 0,
  reserved_micro: 0,
  available_micro: 0,
  status: "unbound",
  redeemed_at: null,
  updated_at: null,
};

const BOUND_TRIAL: TrialStatusResponse = {
  service_enabled: true,
  paused: false,
  bound: true,
  profile: "deepseek_chat",
  display_name: "Trial DeepSeek",
  model_name: "deepseek-chat",
  reasoning_policy: "high",
  granted_micro: 5_000_000,
  spent_micro: 450_000,
  reserved_micro: 10_000,
  available_micro: 4_540_000,
  status: "active",
  redeemed_at: "2026-12-22T00:00:00Z",
  updated_at: "2026-12-22T00:00:00Z",
};

function setCaps(capabilities: DeploymentCapabilities | null) {
  useFeatureStore.setState({
    status: "ready",
    error: null,
    snapshot: {
      entries: [],
      byId: new Map(),
      capabilities,
      backendKey: "https://app.example.com",
      instanceId: null,
      identityEpoch: 1,
      stale: false,
    },
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  useTrialStore.getState().reset();
  useAuthStore.setState({ status: "authenticated", identityEpoch: 1 });
  useChatModelStore.setState({ selection: null });
  const emptyConfig = Object.fromEntries(
    Object.entries(useApiStore.getState().config).map(([k, v]) => [
      k,
      { ...v, enabled: false, apiKey: "" },
    ]),
  ) as ReturnType<typeof useApiStore.getState>["config"];
  useApiStore.setState({ config: emptyConfig });
});

describe("TrialModelCard", () => {
  it("renders nothing when trial_model.available is false (local/desktop)", () => {
    setCaps({ ...CLOUD_CAPS, trial_model: { available: false, paused: false } });
    const { container } = render(<TrialModelCard />);
    expect(container.firstChild).toBeNull();
  });

  it("shows U3 quota disclosure before submit, redeems and runs real minimal probe serially", async () => {
    setCaps(CLOUD_CAPS);
    mocks.status
      .mockResolvedValueOnce(UNBOUND_TRIAL)
      .mockResolvedValueOnce(BOUND_TRIAL);
    mocks.redeem.mockResolvedValueOnce(BOUND_TRIAL);
    mocks.checkModelConnection.mockResolvedValueOnce({
      schema_version: "1.0",
      status: "ok",
    });

    const onVerified = vi.fn();
    render(<TrialModelCard onVerified={onVerified} />);
    await waitFor(() =>
      expect(
        screen.getByPlaceholderText("输入体验邀请码（NEKO-XXXX-XXXX）"),
      ).toBeTruthy(),
    );

    expect(screen.getByTestId("trial-quota-disclosure").textContent).toContain(
      "正常最小计量",
    );

    fireEvent.change(screen.getByLabelText("体验邀请码"), {
      target: { value: "NEKO-2345-6789" },
    });
    fireEvent.click(screen.getByRole("button", { name: "兑换体验额度" }));

    await waitFor(() =>
      expect(screen.getByTestId("trial-balance-summary").textContent).toContain(
        "剩余 ¥4.54 / ¥5.00（91%）",
      ),
    );
    expect(mocks.redeem).toHaveBeenCalledWith("NEKO-2345-6789");
    expect(mocks.checkModelConnection).toHaveBeenCalledWith(
      { mode: "managed_trial" },
      null,
      expect.any(AbortSignal),
    );
    expect(
      screen.getByTestId("trial-step-redeem").getAttribute("data-step-status"),
    ).toBe("success");
    expect(
      screen.getByTestId("trial-step-probe").getAttribute("data-step-status"),
    ).toBe("success");
    expect(screen.getByTestId("trial-reserved-hint").textContent).toBe(
      "冻结中 ¥0.01",
    );
    expect(screen.getByText("模型与思考模式已锁定")).toBeTruthy();
    expect(screen.getByText("星空苏打体验通道 · 锁定高思考")).toBeTruthy();
    expect(screen.getByText(/锁定高思考模式/)).toBeTruthy();
    expect(useChatModelStore.getState().selection).toEqual({
      modelId: "deepseek-chat",
      provider: MANAGED_TRIAL_PROVIDER,
    });
    expect(onVerified).toHaveBeenCalledOnce();
  });

  it("does not display 无思考 when unbound", async () => {
    setCaps(CLOUD_CAPS);
    mocks.status.mockResolvedValueOnce(UNBOUND_TRIAL);

    render(<TrialModelCard />);
    await waitFor(() => expect(screen.getByLabelText("体验邀请码")).toBeTruthy());

    expect(
      screen.getByText("星空苏打体验通道 · 服务端锁定模型与思考档位"),
    ).toBeTruthy();
    expect(document.body.textContent).not.toContain("无思考");
  });

  it("does not trigger model probe when invite code is invalid or expired", async () => {
    setCaps(CLOUD_CAPS);
    mocks.status.mockResolvedValueOnce(UNBOUND_TRIAL);
    mocks.redeem.mockRejectedValueOnce(
      new ApiError(400, "invalid_invite_code", "redeem"),
    );

    render(<TrialModelCard />);
    await waitFor(() => expect(screen.getByLabelText("体验邀请码")).toBeTruthy());

    fireEvent.change(screen.getByLabelText("体验邀请码"), {
      target: { value: "otk1.secret-canary" },
    });
    fireEvent.click(screen.getByRole("button", { name: "兑换体验额度" }));

    await waitFor(() =>
      expect(screen.getAllByText("邀请码无效，请核对后重试。").length).toBeGreaterThan(
        0,
      ),
    );
    expect(mocks.checkModelConnection).not.toHaveBeenCalled();
    expect(document.body.textContent).not.toContain("otk1.secret-canary");
  });

  it("preserves binding when step-2 probe fails and retests connection without re-redeeming", async () => {
    setCaps(CLOUD_CAPS);
    mocks.status
      .mockResolvedValueOnce(UNBOUND_TRIAL)
      .mockResolvedValueOnce(BOUND_TRIAL)
      .mockResolvedValueOnce(BOUND_TRIAL);
    mocks.redeem.mockResolvedValueOnce(BOUND_TRIAL);
    mocks.checkModelConnection
      .mockRejectedValueOnce(new ApiError(503, "provider_unavailable", "check"))
      .mockResolvedValueOnce({ schema_version: "1.0", status: "ok" });

    const onProbeFailed = vi.fn();
    const onVerified = vi.fn();
    render(
      <TrialModelCard onProbeFailed={onProbeFailed} onVerified={onVerified} />,
    );
    await waitFor(() => expect(screen.getByLabelText("体验邀请码")).toBeTruthy());

    fireEvent.change(screen.getByLabelText("体验邀请码"), {
      target: { value: "NEKO-2345-6789" },
    });
    fireEvent.click(screen.getByRole("button", { name: "兑换体验额度" }));

    await waitFor(() =>
      expect(
        screen.getByTestId("trial-step-probe").getAttribute("data-step-status"),
      ).toBe("error"),
    );
    expect(
      screen.getByTestId("trial-step-redeem").getAttribute("data-step-status"),
    ).toBe("success");
    // Binding is preserved and balance is visible; not auto-selected as verified.
    expect(screen.getByTestId("trial-balance-summary")).toBeTruthy();
    expect(onProbeFailed).toHaveBeenCalledOnce();
    expect(onVerified).not.toHaveBeenCalled();

    // Clicking "重新测试连接" runs ONLY probe, NEVER redeem again.
    fireEvent.click(screen.getByTestId("trial-retest-connection"));
    await waitFor(() =>
      expect(
        screen.getByTestId("trial-step-probe").getAttribute("data-step-status"),
      ).toBe("success"),
    );
    expect(mocks.redeem).toHaveBeenCalledTimes(1);
    expect(mocks.checkModelConnection).toHaveBeenCalledTimes(2);
    expect(onVerified).toHaveBeenCalledOnce();
  });

  it("maps invite_code_limit_reached error returned by backend", async () => {
    setCaps(CLOUD_CAPS);
    mocks.status.mockResolvedValueOnce(UNBOUND_TRIAL);
    mocks.redeem.mockRejectedValueOnce(
      new ApiError(409, "invite_code_limit_reached", "redeem"),
    );

    render(<TrialModelCard />);
    await waitFor(() => expect(screen.getByLabelText("体验邀请码")).toBeTruthy());

    fireEvent.change(screen.getByLabelText("体验邀请码"), {
      target: { value: "NEKO-ABCD-EFGH" },
    });
    fireEvent.click(screen.getByRole("button", { name: "兑换体验额度" }));

    await waitFor(() =>
      expect(
        screen.getAllByText("当前账号已绑定过体验邀请码（单人限领一次）。").length,
      ).toBeGreaterThan(0),
    );
    expect(mocks.checkModelConnection).not.toHaveBeenCalled();
  });
});
