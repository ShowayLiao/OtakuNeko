import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  request: vi.fn(),
}));

vi.mock("@/services/v2/http", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/services/v2/http")>();
  return { ...actual, request: mocks.request };
});

import { ApiError } from "@/services/v2/http";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import { GUIDE_EVENTS } from "@/features/Onboarding/useOnboardingStore";
import { PersonalTmdb } from "./PersonalTmdb";

function setCapabilities(personalTmdb: boolean) {
  useFeatureStore.setState({
    status: "ready",
    error: null,
    snapshot: {
      entries: [],
      byId: new Map(),
      capabilities: {
        deployment_mode: "server_multi_user",
        personal_tmdb: personalTmdb,
        trial_model: { available: false, paused: false },
        bangumi_sync: { available: false },
        personal_background_learning: { available: false },
        mcp_dynamic_registration: { available: false },
        web_retrieval: { available: false, billing_mode: "user_self_billed" },
        conversation_retention_days: 14,
      },
      backendKey: "http://localhost:3000",
      instanceId: null,
      identityEpoch: 1,
      stale: false,
    },
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  useAuthStore.setState({ status: "authenticated", identityEpoch: 1 });
  setCapabilities(true);
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  useFeatureStore.setState({ status: "idle", snapshot: null, error: null });
});

describe("PersonalTmdb", () => {
  it("is hidden when the deployment does not expose personal TMDB credentials", () => {
    setCapabilities(false);
    render(<PersonalTmdb />);

    expect(screen.queryByTestId("tmdb-personal-credential")).toBeNull();
    expect(mocks.request).not.toHaveBeenCalled();
  });

  it("loads state, saves a token without echoing it, and emits the guide event", async () => {
    mocks.request
      .mockResolvedValueOnce({ configured: false })
      .mockResolvedValueOnce({ configured: true });
    const onTmdb = vi.fn();
    window.addEventListener(GUIDE_EVENTS.TMDB, onTmdb);
    try {
      render(<PersonalTmdb />);

      await waitFor(() =>
        expect(screen.getByTestId("tmdb-credential-state").textContent).toBe("未配置"),
      );
      expect(mocks.request).toHaveBeenCalledWith("/tmdb/credential", {
        signal: expect.any(AbortSignal),
      });
      const input = screen.getByLabelText("TMDB Token") as HTMLInputElement;
      const token = "eyJ.synthetic-read-token";
      fireEvent.change(input, { target: { value: token } });
      fireEvent.click(screen.getByRole("button", { name: /保\s*存/ }));

      await waitFor(() =>
        expect(screen.getByTestId("tmdb-credential-state").textContent).toBe("已配置"),
      );
      expect(mocks.request).toHaveBeenCalledTimes(2);
      expect(mocks.request.mock.calls[1]).toEqual([
        "/tmdb/credential",
        { method: "PUT", body: { token } },
      ]);
      expect(input.value).toBe("");
      expect(document.body.textContent).not.toContain(token);
      expect(window.localStorage.length).toBe(0);
      expect(screen.getByRole("status").textContent).toContain("凭据已保存");
      expect(onTmdb).toHaveBeenCalledTimes(1);
      expect((onTmdb.mock.calls[0][0] as CustomEvent).detail).toEqual({ configured: true });
    } finally {
      window.removeEventListener(GUIDE_EVENTS.TMDB, onTmdb);
    }
  });

  it("supports replacing and removing an existing credential", async () => {
    mocks.request
      .mockResolvedValueOnce({ configured: true })
      .mockResolvedValueOnce({ configured: true })
      .mockResolvedValueOnce({ configured: false });
    render(<PersonalTmdb />);

    await waitFor(() =>
      expect(screen.getByTestId("tmdb-credential-state").textContent).toBe("已配置"),
    );
    const input = screen.getByLabelText("TMDB Token") as HTMLInputElement;
    expect(input.placeholder).toContain("替换");
    fireEvent.change(input, { target: { value: "eyJ.replacement-token" } });
    fireEvent.click(screen.getByRole("button", { name: /保\s*存/ }));
    await waitFor(() => expect(mocks.request).toHaveBeenCalledTimes(2));
    expect(mocks.request.mock.calls[1][1]).toEqual({
      method: "PUT",
      body: { token: "eyJ.replacement-token" },
    });

    fireEvent.click(screen.getByRole("button", { name: /移\s*除/ }));
    await waitFor(() =>
      expect(screen.getByTestId("tmdb-credential-state").textContent).toBe("未配置"),
    );
    expect(mocks.request.mock.calls[2]).toEqual(["/tmdb/credential", { method: "DELETE" }]);
    expect(screen.getByRole("status").textContent).toContain("凭据已移除");
  });

  it("reports load failures without offering a write and can retry", async () => {
    mocks.request
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce({ configured: false });
    render(<PersonalTmdb />);

    expect((await screen.findByRole("alert")).textContent).toContain("无法读取 TMDB 凭据状态");
    expect(screen.getByTestId("tmdb-credential-state").textContent).toBe("状态未知");
    expect((screen.getByLabelText("TMDB Token") as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: /保\s*存/ }) as HTMLButtonElement).disabled).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: "重试读取" }));
    await waitFor(() =>
      expect(screen.getByTestId("tmdb-credential-state").textContent).toBe("未配置"),
    );
    expect((screen.getByLabelText("TMDB Token") as HTMLInputElement).disabled).toBe(false);
  });

  it("shows a clear backend denial and keeps the configured state unchanged", async () => {
    mocks.request
      .mockResolvedValueOnce({ configured: false })
      .mockRejectedValueOnce(new ApiError(403, "permission_denied", "PUT /api/v2/tmdb/credential"));
    render(<PersonalTmdb />);

    await waitFor(() =>
      expect(screen.getByTestId("tmdb-credential-state").textContent).toBe("未配置"),
    );
    fireEvent.change(screen.getByLabelText("TMDB Token"), {
      target: { value: "eyJ.rejected-token" },
    });
    fireEvent.click(screen.getByRole("button", { name: /保\s*存/ }));

    expect((await screen.findByRole("alert")).textContent).toBe(
      "当前账号无权修改 TMDB 凭据。",
    );
    expect(screen.getByTestId("tmdb-credential-state").textContent).toBe("未配置");
  });
});
