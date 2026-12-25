import { App } from "antd";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  connect: vi.fn(),
  disconnect: vi.fn(),
  test: vi.fn(),
  startAuthorization: vi.fn(),
}));

vi.mock("@/services/v2/bangumiAccount", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/services/v2/bangumiAccount")>();
  return { ...actual, bangumiAccountService: mocks };
});

import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import type { PersonalBangumiAccount as AccountView } from "@/services/v2/bangumiAccount";
import { PersonalBangumiAccount } from "./PersonalBangumiAccount";

function view(overrides: { connected?: boolean; testState?: "untested" | "success" } = {}): AccountView {
  const connected = overrides.connected ?? false;
  const base = {
    provider: "bangumi" as const,
    source_id: "bangumi.account",
    source_enabled: true,
    oauth_available: false,
    oauth_hint: "尚未配置 OAuth 应用",
    auth: {
      required: true,
      status: connected ? "connected" : "disconnected",
      methods: ["oauth", "access_token"],
      oauth_available: false,
      oauth_hint: "尚未配置 OAuth 应用",
      binding_id: connected ? "binding-1" : null,
      identity: connected
        ? { display_name: "Alice", username: "alice", avatar_url: null, external_account_id: "12345" }
        : null,
      method: connected ? "access_token" : null,
      credential_status: connected ? "valid" : "missing",
      credential_expires_at: null,
      last_checked_at: null,
      capabilities: [
        { id: "account.identity.read", label: "读取账户身份", state: "available", note: null },
        { id: "collection.write", label: "修改收藏及评分", state: "not_implemented", note: "尚未实现" },
      ],
    },
    last_test: {
      state: overrides.testState ?? "untested",
      ok: overrides.testState === "success" ? true : null,
      error_code: null,
      message: null,
      checked_at: overrides.testState === "success" ? "2026-12-24T05:00:00+00:00" : null,
    },
  };
  return base as unknown as AccountView;
}

function setCapability(value: boolean | undefined) {
  useFeatureStore.setState({
    status: "ready",
    error: null,
    snapshot: {
      entries: [],
      byId: new Map(),
      capabilities: {
        deployment_mode: "server_multi_user",
        personal_tmdb: false,
        personal_bangumi: value,
        trial_model: { available: false, paused: false },
        bangumi_sync: { available: true },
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

function renderPanel() {
  render(
    <App>
      <PersonalBangumiAccount />
    </App>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
  useAuthStore.setState({ status: "authenticated", identityEpoch: 1 });
  setCapability(true);
  mocks.get.mockResolvedValue(view());
});

afterEach(() => {
  cleanup();
  useFeatureStore.setState({ status: "idle", snapshot: null, error: null });
});

describe("PersonalBangumiAccount", () => {
  it("is hidden when the deployment does not expose per-user Bangumi accounts", () => {
    setCapability(undefined);
    renderPanel();
    expect(screen.queryByTestId("personal-bangumi-account")).toBeNull();
    expect(mocks.get).not.toHaveBeenCalled();
  });

  it("waits for initial auth hydration before mounting the token form", async () => {
    useAuthStore.setState({ status: "idle", identityEpoch: 0 });
    renderPanel();
    expect(screen.getByTestId("personal-bangumi-loading")).toBeTruthy();
    expect(mocks.get).not.toHaveBeenCalled();

    act(() => {
      useAuthStore.setState({ status: "authenticated", identityEpoch: 1 });
    });
    expect(await screen.findByTestId("personal-bangumi-account")).toBeTruthy();
    expect(mocks.get).toHaveBeenCalledTimes(1);
  });

  it("loads own state, shows OAuth-disabled explanation, binds with Access Token, and never echoes it", async () => {
    const token = "synthetic-personal-bangumi-ui-token";
    mocks.connect.mockResolvedValue(view({ connected: true }));
    mocks.test.mockResolvedValue(view({ connected: true, testState: "success" }));
    renderPanel();

    expect(await screen.findByTestId("personal-bangumi-account")).toBeTruthy();
    expect(await screen.findByText("未连接账户")).toBeTruthy();
    expect(screen.queryByTestId("data-source-account-enabled")).toBeNull();
    // OAuth is unavailable in this deployment: selecting it explains why and
    // disables the OAuth button, while the Access Token path stays usable.
    fireEvent.click(screen.getByText("OAuth 授权"));
    expect((screen.getByTestId("data-source-account-oauth-start") as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByTestId("data-source-account-oauth-hint").textContent).toContain("尚未配置 OAuth 应用");
    fireEvent.click(screen.getByText("Access Token"));
    const input = screen.getByLabelText("Bangumi Access Token") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "  " + token + "  " } });
    fireEvent.click(screen.getByTestId("data-source-account-token-submit"));

    await waitFor(() =>
      expect(mocks.connect).toHaveBeenCalledWith(token, {
        idempotencyKey: expect.any(String),
      }),
    );
    expect(await screen.findByText("Alice")).toBeTruthy();
    expect(screen.getByTestId("data-source-account-identity").textContent).toContain("@alice");
    expect(screen.queryByLabelText("Bangumi Access Token")).toBeNull();
    expect(document.body.textContent).not.toContain(token);
    expect(window.localStorage.length).toBe(0);
    expect(screen.getByTestId("data-source-account-capability-account.identity.read").textContent).toContain("可用");
    expect(screen.getByTestId("data-source-account-capability-collection.write").textContent).toContain("尚未实现");
    expect(screen.getByText("个人收藏同步")).toBeTruthy();

    fireEvent.click(screen.getByTestId("data-source-account-check"));
    await waitFor(() => expect(mocks.test).toHaveBeenCalledTimes(1));
    expect(await screen.findByTestId("data-source-account-check-status")).toBeTruthy();
  });

  it("shows a read error and retries without leaving a loading state", async () => {
    mocks.get.mockRejectedValueOnce(new Error("offline"));
    renderPanel();
    expect((await screen.findByRole("alert")).textContent).toContain("无法读取 Bangumi 账户状态");
    fireEvent.click(screen.getByRole("button", { name: /重\s*试/ }));
    expect(await screen.findByText("未连接账户")).toBeTruthy();
    expect(mocks.get).toHaveBeenCalledTimes(2);
  });

  it("keeps one stable operation key across an unresolved retry, then rotates it for edited credentials", async () => {
    mocks.get.mockReset();
    mocks.connect.mockReset();
    mocks.get.mockResolvedValue(view());
    mocks.connect
      .mockRejectedValueOnce(new TypeError("synthetic response lost"))
      .mockRejectedValueOnce(new TypeError("synthetic still offline"))
      .mockResolvedValueOnce(view({ connected: true }));
    renderPanel();
    await screen.findByTestId("personal-bangumi-account");
    fireEvent.click(screen.getByText("Access Token"));
    const tokenOne = "synthetic-retry-token-one";
    const input = screen.getByLabelText("Bangumi Access Token") as HTMLInputElement;
    fireEvent.change(input, { target: { value: tokenOne } });
    fireEvent.click(screen.getByTestId("data-source-account-token-submit"));
    await waitFor(() => expect(mocks.connect).toHaveBeenCalledTimes(1));
    const firstCall = mocks.connect.mock.calls[0] as [string, { idempotencyKey: string }];
    expect(firstCall[0]).toBe(tokenOne);
    expect(typeof firstCall[1].idempotencyKey).toBe("string");
    const firstKey = firstCall[1].idempotencyKey;
    expect(firstKey.length).toBeGreaterThan(0);
    expect(await screen.findByTestId("data-source-account-token-error")).toBeTruthy();

    // Same credential, same unresolved intent: reconcile first, then reuse key.
    fireEvent.click(screen.getByTestId("data-source-account-token-submit"));
    await waitFor(() => expect(mocks.connect).toHaveBeenCalledTimes(2));
    expect(mocks.get).toHaveBeenCalledTimes(2);
    const secondKey = (mocks.connect.mock.calls[1][1] as { idempotencyKey: string }).idempotencyKey;
    expect(secondKey).toBe(firstKey);
    expect(await screen.findByTestId("data-source-account-token-error")).toBeTruthy();

    // Editing the credential creates a new user intent/key.
    fireEvent.change(input, { target: { value: "synthetic-retry-token-two" } });
    fireEvent.click(screen.getByTestId("data-source-account-token-submit"));
    await waitFor(() => expect(mocks.connect).toHaveBeenCalledTimes(3));
    const thirdKey = (mocks.connect.mock.calls[2][1] as { idempotencyKey: string }).idempotencyKey;
    expect(thirdKey).not.toBe(firstKey);
    expect(await screen.findByText("Alice")).toBeTruthy();
  });

  it("reconciles a lost successful response instead of blindly writing again", async () => {
    mocks.get.mockReset();
    mocks.connect.mockReset();
    mocks.get
      .mockResolvedValueOnce(view())
      .mockResolvedValueOnce(view({ connected: true }));
    mocks.connect.mockRejectedValueOnce(new TypeError("synthetic response lost"));
    renderPanel();
    await screen.findByTestId("personal-bangumi-account");
    fireEvent.click(screen.getByText("Access Token"));
    fireEvent.change(screen.getByLabelText("Bangumi Access Token"), {
      target: { value: "synthetic-completed-then-lost" },
    });
    fireEvent.click(screen.getByTestId("data-source-account-token-submit"));
    await waitFor(() => expect(mocks.connect).toHaveBeenCalledTimes(1));
    expect(await screen.findByTestId("data-source-account-token-error")).toBeTruthy();

    fireEvent.click(screen.getByTestId("data-source-account-token-submit"));
    expect(await screen.findByText("Alice")).toBeTruthy();
    expect(mocks.connect).toHaveBeenCalledTimes(1);
    expect(mocks.get).toHaveBeenCalledTimes(2);
    expect(screen.queryByTestId("data-source-account-token-error")).toBeNull();
  });

  it("does not reuse an unfinished connect intent after switching accounts", async () => {
    mocks.get.mockReset();
    mocks.connect.mockReset();
    mocks.get.mockResolvedValue(view());
    mocks.connect.mockRejectedValue(new TypeError("synthetic response lost"));
    renderPanel();
    await screen.findByTestId("personal-bangumi-account");
    fireEvent.click(screen.getByText("Access Token"));
    fireEvent.change(screen.getByLabelText("Bangumi Access Token"), {
      target: { value: "synthetic-shared-token-input" },
    });
    fireEvent.click(screen.getByTestId("data-source-account-token-submit"));
    await waitFor(() => expect(mocks.connect).toHaveBeenCalledTimes(1));
    const accountAKey = (mocks.connect.mock.calls[0][1] as { idempotencyKey: string }).idempotencyKey;

    act(() => {
      useAuthStore.setState({ status: "authenticated", identityEpoch: 2 });
    });
    await waitFor(() => expect(mocks.get).toHaveBeenCalledTimes(2));
    fireEvent.click(screen.getByText("Access Token"));
    fireEvent.change(screen.getByLabelText("Bangumi Access Token"), {
      target: { value: "synthetic-shared-token-input" },
    });
    fireEvent.click(screen.getByTestId("data-source-account-token-submit"));
    await waitFor(() => expect(mocks.connect).toHaveBeenCalledTimes(2));
    const accountBKey = (mocks.connect.mock.calls[1][1] as { idempotencyKey: string }).idempotencyKey;
    expect(accountBKey).not.toBe(accountAKey);
  });

  it("reconciles an interrupted disconnect and never replays it against a newer binding", async () => {
    mocks.get.mockReset();
    mocks.disconnect.mockReset();
    mocks.get.mockResolvedValueOnce(view({ connected: true }));
    mocks.disconnect.mockRejectedValueOnce(new TypeError("synthetic response lost"));
    renderPanel();
    await screen.findByTestId("data-source-account-identity");
    fireEvent.click(screen.getByTestId("data-source-account-disconnect"));
    await screen.findAllByText("解除 Bangumi 账户连接？");
    const confirm = async () => {
      const dialogs = document.querySelectorAll<HTMLElement>(".ant-modal-confirm");
      fireEvent.click(within(dialogs[dialogs.length - 1]).getByRole("button", { name: "解除连接" }));
    };
    await confirm();
    await waitFor(() => expect(mocks.disconnect).toHaveBeenCalledTimes(1));
    const firstKey = (mocks.disconnect.mock.calls[0][0] as { idempotencyKey: string }).idempotencyKey;
    expect(typeof firstKey).toBe("string");
    expect(await screen.findByTestId("data-source-account-error")).toBeTruthy();

    // The server completed, but the response was lost: reconciliation confirms
    // it and no second write is sent.
    mocks.get.mockResolvedValueOnce(view());
    fireEvent.click(screen.getByTestId("data-source-account-disconnect"));
    await confirm();
    await waitFor(() => expect(screen.getByTestId("data-source-account-disconnected")).toBeTruthy());
    expect(mocks.disconnect).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("data-source-account-error")).toBeNull();
  });

  it("does not let an old unresolved disconnect revoke a binding replaced by another tab", async () => {
    mocks.get.mockReset();
    mocks.disconnect.mockReset();
    mocks.get.mockResolvedValueOnce(view({ connected: true }));
    mocks.disconnect.mockRejectedValueOnce(new TypeError("synthetic response lost"));
    renderPanel();
    await screen.findByTestId("data-source-account-identity");
    fireEvent.click(screen.getByTestId("data-source-account-disconnect"));
    await screen.findAllByText("解除 Bangumi 账户连接？");
    const dialogs = document.querySelectorAll<HTMLElement>(".ant-modal-confirm");
    fireEvent.click(within(dialogs[dialogs.length - 1]).getByRole("button", { name: "解除连接" }));
    await waitFor(() => expect(mocks.disconnect).toHaveBeenCalledTimes(1));
    expect(await screen.findByTestId("data-source-account-error")).toBeTruthy();

    const replaced = view({ connected: true });
    replaced.auth.binding_id = "binding-new-from-another-tab";
    mocks.get.mockResolvedValueOnce(replaced);
    fireEvent.click(screen.getByTestId("data-source-account-disconnect"));
    await screen.findAllByText("解除 Bangumi 账户连接？");
    const secondDialogs = document.querySelectorAll<HTMLElement>(".ant-modal-confirm");
    fireEvent.click(
      within(secondDialogs[secondDialogs.length - 1]).getByRole("button", { name: "解除连接" }),
    );
    await waitFor(() =>
      expect(screen.getByTestId("data-source-account-error").textContent).toContain("账户绑定已变更"),
    );
    expect(mocks.disconnect).toHaveBeenCalledTimes(1);
  });

  it("ignores an old connection-check response that arrives after reauthorization", async () => {
    mocks.get.mockReset();
    mocks.test.mockReset();
    mocks.connect.mockReset();
    const initial = view({ connected: true });
    const renamed = view({ connected: true });
    renamed.auth.identity = {
      display_name: "Alice Renamed",
      username: "alice_renamed",
      avatar_url: null,
      external_account_id: "12346",
    };
    mocks.get.mockResolvedValueOnce(initial).mockResolvedValueOnce(renamed);
    let resolveOldProbe: ((value: AccountView) => void) | undefined;
    mocks.test.mockImplementationOnce(
      () =>
        new Promise<AccountView>((resolve) => {
          resolveOldProbe = resolve;
        }),
    );
    mocks.connect.mockResolvedValue(renamed);
    renderPanel();
    await screen.findByTestId("data-source-account-identity");

    fireEvent.click(screen.getByTestId("data-source-account-check"));
    await waitFor(() => expect(mocks.test).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByTestId("data-source-account-reauth"));
    fireEvent.change(screen.getByLabelText("Bangumi Access Token"), {
      target: { value: "synthetic-new-reauth-token" },
    });
    fireEvent.click(screen.getByTestId("data-source-account-token-submit"));
    await waitFor(() => expect(screen.getByTestId("data-source-account-identity").textContent).toContain("Alice Renamed"));
    expect(mocks.connect).toHaveBeenCalledTimes(1);

    await act(async () => {
      resolveOldProbe?.(
        view({ connected: true, testState: "success" }),
      );
      await Promise.resolve();
    });
    await waitFor(() => expect(mocks.get).toHaveBeenCalledTimes(2));
    expect(screen.getByTestId("data-source-account-identity").textContent).toContain("Alice Renamed");
    expect(screen.queryByTestId("data-source-account-check-status")).toBeNull();
  });
});
