import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { WebRetrievalConfig } from "@/services/agent/client";
import { ApiError } from "@/services/v2/http";

const agentActions = vi.hoisted(() => ({
  getWebRetrievalConfig: vi.fn(),
  updateWebRetrievalConfig: vi.fn(),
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
vi.mock("@/services/v2/settings", () => ({ settingsService: {} }));

import { WebRetrievalSettings, formatBilledPrincipal } from "./WebRetrievalSettings";

const SERVER_PARAMS = {
  max_calls_per_run: 5,
  max_fetch_urls_per_run: 4,
  default_search_results: 5,
  search_timeout_seconds: 10,
  fetch_timeout_seconds: 20,
  max_response_bytes: 524288,
};

const PARAMETER_LIMITS = {
  max_calls_per_run: { min: 1, max: 8 },
  max_fetch_urls_per_run: { min: 1, max: 4 },
  default_search_results: { min: 1, max: 10 },
  search_timeout_seconds: { min: 1, max: 30 },
  fetch_timeout_seconds: { min: 1, max: 30 },
  max_response_bytes: { min: 1024, max: 1048576 },
};

function config(
  overrides: {
    deployment?: Partial<WebRetrievalConfig["deployment"]>;
  } = {},
): WebRetrievalConfig {
  return {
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
      revision: 3,
      updated_at: null,
      parameters: SERVER_PARAMS,
      parameter_limits: PARAMETER_LIMITS,
      max_calls_per_run: 8,
      max_fetch_urls_per_run: 4,
      max_search_results: 10,
      last_outcome: null,
      billed_principal: "团队付费主体",
      estimated_unit_price: "¥0.02/次",
      credential_storage: "encrypted_local",
      ...overrides.deployment,
    },
  };
}

function neverConfiguredConfig(): WebRetrievalConfig {
  return config({
    deployment: {
      available: false,
      unavailable_reason: "web_retrieval_unconfigured",
      configured: false,
      key_configured: false,
      enabled: false,
      paused: false,
      revision: null,
      updated_at: null,
      last_outcome: null,
    },
  });
}

function pausedConfig(): WebRetrievalConfig {
  return config({
    deployment: {
      available: false,
      unavailable_reason: "web_retrieval_paused",
      enabled: false,
      paused: true,
      revision: 4,
    },
  });
}

describe("WebRetrievalSettings", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    if (typeof globalThis.ResizeObserver === "undefined") {
      vi.stubGlobal(
        "ResizeObserver",
        class {
          observe() {}
          unobserve() {}
          disconnect() {}
        },
      );
    }
    agentActions.getWebRetrievalConfig.mockResolvedValue(config());
  });

  it("declutters duplicated copy, maps billed_principal enums to Chinese, and keeps folded advanced params", async () => {
    agentActions.getWebRetrievalConfig.mockResolvedValue(
      config({ deployment: { billed_principal: "deployment_owner" } }),
    );
    render(<WebRetrievalSettings />);

    expect(await screen.findByText("已启用")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "返回聊天" })).toBeNull();
    expect(screen.getByText("费用承担方")).toBeTruthy();
    expect(screen.getByTestId("web-retrieval-billed-principal").textContent).toBe(
      "部署方承担",
    );
    const pageText = screen.getByTestId("web-retrieval-settings").textContent ?? "";
    expect(pageText).not.toContain("deployment_owner");
    expect(pageText).not.toContain("手动模式逐次确认");
    expect(pageText).not.toContain("只重置本页草稿");
    expect(screen.getAllByText(/可能产生费用/).length).toBe(1);
    // 高级参数默认折叠，首屏聚焦单次检索上限与每次结果数
    expect(screen.getByLabelText("单次检索上限")).toBeTruthy();
    expect(screen.getByLabelText("每次结果数")).toBeTruthy();
    expect(screen.queryByLabelText("搜索超时")).toBeNull();
  });

  it("maps all billing principal enum variants to plain Chinese and never leaks snake_case", () => {
    expect(formatBilledPrincipal("deployment_owner")).toBe("部署方承担");
    expect(formatBilledPrincipal("deployment-owner")).toBe("部署方承担");
    expect(formatBilledPrincipal("user")).toBe("本人自付");
    expect(formatBilledPrincipal("self")).toBe("本人自付");
    expect(formatBilledPrincipal("byok")).toBe("本人自付");
    expect(formatBilledPrincipal("user_self_billed")).toBe("本人自付");
    expect(formatBilledPrincipal("unknown_raw_enum")).toBe("以部署配置为准");
    expect(formatBilledPrincipal("")).toBe("以部署配置为准");
    expect(formatBilledPrincipal("团队付费主体")).toBe("团队付费主体");
  });

  it("never configured: configures key inside dedicated dialog with idempotency and never echoes key", async () => {
    agentActions.getWebRetrievalConfig.mockResolvedValue(neverConfiguredConfig());
    agentActions.updateWebRetrievalConfig.mockResolvedValue(config());

    render(<WebRetrievalSettings />);

    expect(
      (await screen.findByTestId("web-retrieval-status")).getAttribute("data-state"),
    ).toBe("never_configured");
    expect(screen.queryByLabelText("DeepSeek API Key")).toBeNull();

    fireEvent.click(screen.getByTestId("web-retrieval-manage-key"));
    const dialog = await screen.findByTestId("web-retrieval-key-dialog");
    const input = within(dialog).getByLabelText("DeepSeek API Key") as HTMLInputElement;
    expect(input.type).toBe("password");
    expect(within(dialog).getAllByText(/保存不会发起检索/).length).toBeGreaterThan(0);

    const submitBtn = within(dialog).getByTestId("web-retrieval-key-submit");
    expect(submitBtn.hasAttribute("disabled")).toBe(true);

    fireEvent.change(input, { target: { value: "your-api-key" } });
    expect(submitBtn.hasAttribute("disabled")).toBe(false);
    fireEvent.click(submitBtn);

    await waitFor(() =>
      expect(agentActions.updateWebRetrievalConfig).toHaveBeenCalledTimes(1),
    );
    expect(agentActions.updateWebRetrievalConfig).toHaveBeenCalledWith(
      {
        expected_revision: null,
        action: "save",
        api_key: "your-api-key",
        parameters: SERVER_PARAMS,
      },
      { idempotencyKey: expect.any(String) },
    );
    expect(await screen.findByText("已启用")).toBeTruthy();
    expect(screen.queryByLabelText("DeepSeek API Key")).toBeNull();
    expect(screen.getByTestId("web-retrieval-key-configured")).toBeTruthy();
    expect(document.body.textContent).not.toContain("your-api-key");
  });

  it("configured: hides the key, separates save from verification, saves changed parameters", async () => {
    agentActions.updateWebRetrievalConfig.mockResolvedValue(
      config({ deployment: { revision: 4 } }),
    );

    render(<WebRetrievalSettings />);

    expect(await screen.findByText("已启用")).toBeTruthy();
    expect(screen.getByText("已保存 · 尚未验证")).toBeTruthy();
    expect(screen.queryByLabelText("DeepSeek API Key")).toBeNull();
    const primary = screen.getByTestId("web-retrieval-primary") as HTMLButtonElement;
    expect(primary.hasAttribute("disabled")).toBe(true);

    fireEvent.change(screen.getByLabelText("单次检索上限"), {
      target: { value: "4" },
    });
    expect(screen.getByTestId("web-retrieval-dirty-hint")).toBeTruthy();
    expect(primary.hasAttribute("disabled")).toBe(false);
    fireEvent.click(primary);

    await waitFor(() =>
      expect(agentActions.updateWebRetrievalConfig).toHaveBeenCalledWith(
        {
          expected_revision: 3,
          action: "save",
          parameters: { ...SERVER_PARAMS, max_calls_per_run: 4 },
        },
        { idempotencyKey: expect.any(String) },
      ),
    );
    expect(await screen.findByText("设置已保存")).toBeTruthy();
  });

  it("shows the last verified outcome without leaking the credential", async () => {
    agentActions.getWebRetrievalConfig.mockResolvedValue(
      config({
        deployment: {
          last_outcome: { status: "failed", error_code: "credential_rejected" },
        },
      }),
    );

    render(<WebRetrievalSettings />);

    expect(await screen.findByText("凭据被拒绝，请更换密钥")).toBeTruthy();
    expect(document.body.textContent).not.toContain("sk-");
  });

  it("shows a successful real call separately from having saved", async () => {
    agentActions.getWebRetrievalConfig.mockResolvedValue(
      config({ deployment: { last_outcome: { status: "succeeded" } } }),
    );

    render(<WebRetrievalSettings />);

    expect(await screen.findByText("最近调用成功")).toBeTruthy();
  });

  it("pauses only after confirmation and keeps the saved key", async () => {
    agentActions.updateWebRetrievalConfig.mockResolvedValue(pausedConfig());

    render(<WebRetrievalSettings />);

    fireEvent.click(await screen.findByRole("button", { name: "暂停使用" }));
    fireEvent.click(screen.getAllByRole("button", { name: "暂停使用" }).at(-1)!);

    await waitFor(() =>
      expect(agentActions.updateWebRetrievalConfig).toHaveBeenCalledWith(
        { expected_revision: 3, action: "pause" },
        { idempotencyKey: expect.any(String) },
      ),
    );
    expect(await screen.findByText("已暂停")).toBeTruthy();
    expect(screen.getByTestId("web-retrieval-key-configured")).toBeTruthy();
    expect(screen.getByTestId("web-retrieval-primary").textContent).toBe("重新启用");
  });

  it("locks parameter and key edits while paused and submits only resume", async () => {
    agentActions.getWebRetrievalConfig.mockResolvedValue(pausedConfig());
    agentActions.updateWebRetrievalConfig.mockResolvedValue(
      config({ deployment: { revision: 5 } }),
    );

    render(<WebRetrievalSettings />);

    const calls = (await screen.findByLabelText(
      "单次检索上限",
    )) as HTMLInputElement;
    expect(calls.disabled).toBe(true);

    // 暂停时打开密钥管理弹窗，禁止更换密钥但仍可移除密钥
    fireEvent.click(screen.getByTestId("web-retrieval-manage-key"));
    const dialog = await screen.findByTestId("web-retrieval-key-dialog");
    expect(within(dialog).queryByLabelText("DeepSeek API Key")).toBeNull();
    expect(within(dialog).getByRole("button", { name: "移除密钥" })).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: /取\s*消/ }));

    const primary = screen.getByTestId("web-retrieval-primary");
    expect(primary.textContent).toBe("重新启用");
    fireEvent.click(primary);

    await waitFor(() =>
      expect(agentActions.updateWebRetrievalConfig).toHaveBeenCalledWith(
        { expected_revision: 4, action: "resume" },
        { idempotencyKey: expect.any(String) },
      ),
    );
  });

  it("removes the key inside dedicated dialog only after a destructive confirmation", async () => {
    agentActions.updateWebRetrievalConfig.mockResolvedValue({
      ...neverConfiguredConfig(),
      deployment: {
        ...neverConfiguredConfig().deployment,
        revision: 4,
      },
    });

    render(<WebRetrievalSettings />);

    fireEvent.click(await screen.findByTestId("web-retrieval-manage-key"));
    const dialog = await screen.findByTestId("web-retrieval-key-dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "移除密钥" }));
    fireEvent.click(screen.getAllByRole("button", { name: "移除密钥" }).at(-1)!);

    await waitFor(() =>
      expect(agentActions.updateWebRetrievalConfig).toHaveBeenCalledWith(
        { expected_revision: 3, action: "remove" },
        { idempotencyKey: expect.any(String) },
      ),
    );
    expect(await screen.findByTestId("web-retrieval-key-empty")).toBeTruthy();
  });

  it("keeps a failed save draft in the key dialog and never pretends success", async () => {
    agentActions.getWebRetrievalConfig.mockResolvedValue(neverConfiguredConfig());
    agentActions.updateWebRetrievalConfig.mockRejectedValueOnce(
      new Error("network down"),
    );

    render(<WebRetrievalSettings />);
    fireEvent.click(await screen.findByTestId("web-retrieval-manage-key"));
    const input = (await screen.findByLabelText("DeepSeek API Key")) as HTMLInputElement;
    fireEvent.change(input, { target: { value: "sk-synthetic-draft" } });
    fireEvent.click(screen.getByTestId("web-retrieval-key-submit"));

    expect(await screen.findByTestId("web-retrieval-save-error")).toBeTruthy();
    expect(input.value).toBe("sk-synthetic-draft");
    expect(
      screen.getByTestId("web-retrieval-status").getAttribute("data-state"),
    ).toBe("never_configured");
    expect(screen.queryByText("✓ 已保存并启用")).toBeNull();
  });

  it("surfaces a revision conflict, keeps the draft, and reloads on demand", async () => {
    agentActions.getWebRetrievalConfig.mockResolvedValue(neverConfiguredConfig());
    agentActions.updateWebRetrievalConfig.mockRejectedValueOnce(
      new ApiError(409, "revision_mismatch", "PATCH web retrieval"),
    );

    render(<WebRetrievalSettings />);
    fireEvent.click(await screen.findByTestId("web-retrieval-manage-key"));
    const input = (await screen.findByLabelText("DeepSeek API Key")) as HTMLInputElement;
    fireEvent.change(input, { target: { value: "sk-synthetic-conflict" } });
    fireEvent.click(screen.getByTestId("web-retrieval-key-submit"));

    expect(await screen.findByText("配置版本冲突")).toBeTruthy();
    expect(input.value).toBe("sk-synthetic-conflict");
    fireEvent.click(screen.getByRole("button", { name: /重新载入/ }));
    await waitFor(() =>
      expect(agentActions.getWebRetrievalConfig).toHaveBeenCalledTimes(2),
    );
    expect(input.value).toBe("");
  });

  it("validates parameter ranges in place and blocks submission", async () => {
    render(<WebRetrievalSettings />);

    const calls = (await screen.findByLabelText("单次检索上限")) as HTMLInputElement;
    fireEvent.change(calls, { target: { value: "" } });

    expect(
      await screen.findByTestId("web-retrieval-error-max_calls_per_run"),
    ).toBeTruthy();
    expect(
      (screen.getByTestId("web-retrieval-primary") as HTMLButtonElement).disabled,
    ).toBe(true);
  });

  it("rejects a syntactically short key before any request", async () => {
    agentActions.getWebRetrievalConfig.mockResolvedValue(neverConfiguredConfig());
    render(<WebRetrievalSettings />);

    fireEvent.click(await screen.findByTestId("web-retrieval-manage-key"));
    const input = await screen.findByLabelText("DeepSeek API Key");
    fireEvent.change(input, { target: { value: "short" } });

    expect(await screen.findByText("密钥至少 8 个字符")).toBeTruthy();
    expect(
      (screen.getByTestId("web-retrieval-key-submit") as HTMLButtonElement).disabled,
    ).toBe(true);
    expect(agentActions.updateWebRetrievalConfig).not.toHaveBeenCalled();
  });

  it("restore defaults only touches the draft and does not submit or enable", async () => {
    render(<WebRetrievalSettings />);

    const calls = (await screen.findByLabelText("单次检索上限")) as HTMLInputElement;
    fireEvent.change(calls, { target: { value: "6" } });
    expect(screen.getByTestId("web-retrieval-dirty-hint")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "恢复默认" }));

    expect(calls.value).toBe("5");
    expect(screen.queryByTestId("web-retrieval-dirty-hint")).toBeNull();
    expect(agentActions.updateWebRetrievalConfig).not.toHaveBeenCalled();
  });

  it("replaces the key inside the dedicated dialog without ever showing the stored value", async () => {
    agentActions.updateWebRetrievalConfig.mockResolvedValue(
      config({ deployment: { revision: 4 } }),
    );
    render(<WebRetrievalSettings />);

    fireEvent.click(await screen.findByTestId("web-retrieval-manage-key"));
    const input = (await screen.findByLabelText("DeepSeek API Key")) as HTMLInputElement;
    expect(input.value).toBe("");
    fireEvent.change(input, { target: { value: "your-openai-api-key" } });
    fireEvent.click(screen.getByTestId("web-retrieval-key-submit"));

    await waitFor(() =>
      expect(agentActions.updateWebRetrievalConfig).toHaveBeenCalledWith(
        {
          expected_revision: 3,
          action: "replace_key",
          api_key: "your-openai-api-key",
        },
        { idempotencyKey: expect.any(String) },
      ),
    );
  });

  it("marks a disabled deployment read-only and hides key management entry", async () => {
    agentActions.getWebRetrievalConfig.mockResolvedValue(
      config({
        deployment: {
          available: false,
          feature_enabled: false,
          unavailable_reason: "web_retrieval_disabled",
        },
      }),
    );
    render(<WebRetrievalSettings />);

    expect(await screen.findByText("部署已禁用")).toBeTruthy();
    expect(screen.getByText(/当前为只读状态/)).toBeTruthy();
    expect(screen.queryByTestId("web-retrieval-primary")).toBeNull();
    expect(screen.queryByTestId("web-retrieval-manage-key")).toBeNull();
    expect(
      (screen.getByLabelText("单次检索上限") as HTMLInputElement).disabled,
    ).toBe(true);
  });

  it("marks a non-owner deployment read-only", async () => {
    agentActions.getWebRetrievalConfig.mockResolvedValue(
      config({
        deployment: {
          available: false,
          owner_managed: false,
          unavailable_reason: "web_retrieval_not_authorized",
        },
      }),
    );
    render(<WebRetrievalSettings />);

    expect(await screen.findByText("权限受限")).toBeTruthy();
    expect(screen.getByText(/不在部署允许使用网页检索的名单中/)).toBeTruthy();
    expect(screen.queryByTestId("web-retrieval-primary")).toBeNull();
    expect(screen.queryByTestId("web-retrieval-manage-key")).toBeNull();
    expect(screen.queryByRole("button", { name: "暂停使用" })).toBeNull();
  });

  it("keeps a retry affordance when the config cannot be read", async () => {
    agentActions.getWebRetrievalConfig.mockRejectedValueOnce(new Error("offline"));
    render(<WebRetrievalSettings />);

    expect(await screen.findByTestId("web-retrieval-load-error")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /重\s*试/ }));

    expect(await screen.findByText("已启用")).toBeTruthy();
    expect(agentActions.getWebRetrievalConfig).toHaveBeenCalledTimes(2);
  });
});
