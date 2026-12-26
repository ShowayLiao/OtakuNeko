import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  DEFAULT_PROVIDER_CONFIG,
  useApiStore,
  type ProviderConfig,
  type ProviderKey,
} from "@/store/useApiStore";
import { useChatModelStore } from "@/store/useChatModelStore";

const mocks = vi.hoisted(() => ({
  push: vi.fn(),
  provider: "openai",
}));

vi.mock("next/navigation", () => ({
  useParams: () => ({ provider: mocks.provider }),
  useRouter: () => ({ push: mocks.push, replace: vi.fn(), back: vi.fn() }),
}));

vi.mock("@lobehub/icons", () => {
  const createIcon = () => ({ Avatar: () => null });
  return {
    Anthropic: createIcon(),
    Azure: createIcon(),
    DeepSeek: createIcon(),
    Google: createIcon(),
    Groq: createIcon(),
    Minimax: createIcon(),
    Mistral: createIcon(),
    Moonshot: createIcon(),
    Ollama: createIcon(),
    OpenAI: createIcon(),
    Perplexity: createIcon(),
    Qwen: createIcon(),
    Stepfun: createIcon(),
    Yi: createIcon(),
    Zhipu: createIcon(),
  };
});

import { ProviderSettingsPage } from "./ProviderSettingsPage";

function fetchResponse(code: string | null, status: number) {
  return Response.json(
    code === null
      ? { schema_version: "1.0", status: "ok" }
      : { error: { code } },
    { status },
  );
}

function resetStore() {
  useApiStore.setState({
    config: JSON.parse(JSON.stringify(DEFAULT_PROVIDER_CONFIG)),
  });
}

function configureProvider(
  provider: ProviderKey,
  config: Partial<ProviderConfig>,
) {
  useApiStore.setState((state) => ({
    config: {
      ...state.config,
      [provider]: { ...state.config[provider], ...config },
    },
  }));
}

function renderSettings(fetchMock: ReturnType<typeof vi.fn>) {
  vi.stubGlobal("location", { protocol: "https:" });
  vi.stubGlobal("fetch", fetchMock);
  render(<ProviderSettingsPage />);
  return screen.getByTestId("provider-check-connection") as HTMLButtonElement;
}

function lastModelCheckRequest(fetchMock: ReturnType<typeof vi.fn>) {
  const call = fetchMock.mock.calls.at(-1);
  expect(call).toBeDefined();
  const [url, init] = call as [string, RequestInit];
  return {
    url,
    method: init.method,
    headers: init.headers as Record<string, string>,
    body: JSON.parse(init.body as string) as unknown,
  };
}

describe("ProviderSettingsPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    resetStore();
    mocks.provider = "openai";
    vi.stubGlobal(
      "ResizeObserver",
      class ResizeObserverMock {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    );
    useChatModelStore.getState().setSelection("", "");
    useApiStore.setState({
      config: {
        ...useApiStore.getState().config,
        openai: {
          ...useApiStore.getState().config.openai,
          enabled: true,
          apiKey: "placeholder",
          endpoint: "https://example.com/v1",
        },
        deepseek: {
          ...useApiStore.getState().config.deepseek,
          enabled: true,
          apiKey: "placeholder",
          endpoint: "https://example.com/v1",
        },
      },
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("shows the configured key without echoing it and keeps edits in draft until saved", async () => {
    const fetchMock = vi.fn().mockResolvedValue(fetchResponse(null, 200));
    renderSettings(fetchMock);

    expect(screen.getByText("API Key 已设置")).toBeTruthy();
    expect(screen.queryByPlaceholderText("输入新的 API Key")).toBeNull();
    expect(screen.getByTestId("provider-key-security-hint").textContent).toContain(
      "仅限本人在此表单输入",
    );

    fireEvent.click(screen.getByRole("button", { name: "更换密钥" }));
    fireEvent.change(screen.getByPlaceholderText("输入新的 API Key"), {
      target: { value: "new-secret-key" },
    });

    // Keystroke must NOT write directly to store.
    expect(useApiStore.getState().config.openai.apiKey).toBe("placeholder");
    expect(screen.getByTestId("config-dirty-state")).toBeTruthy();

    fireEvent.click(screen.getByTestId("provider-save-draft"));

    expect(useApiStore.getState().config.openai.apiKey).toBe("new-secret-key");
    expect(screen.getByText("密钥已更新")).toBeTruthy();
    expect(screen.getByText("API Key 已设置")).toBeTruthy();
    expect(document.body.textContent).not.toContain("new-secret-key");

    // Saving an enabled provider automatically triggers minimal connection check.
    await screen.findByText("连接成功，Key 与模型 gpt-4o 可用。");
    expect(lastModelCheckRequest(fetchMock).headers["X-Model-Credential"]).toBe(
      "new-secret-key",
    );
  });

  it("rejects an empty replacement key without touching store", () => {
    renderSettings(vi.fn());
    fireEvent.click(screen.getByRole("button", { name: "更换密钥" }));
    fireEvent.click(screen.getByTestId("provider-save-draft"));

    expect(screen.getByText("请先输入 API Key。")).toBeTruthy();
    expect(useApiStore.getState().config.openai.apiKey).toBe("placeholder");
  });

  it("does not write store on keystrokes/switch toggles and reverts cleanly on cancel", () => {
    mocks.provider = "deepseek";
    renderSettings(vi.fn());

    fireEvent.click(screen.getByRole("switch"));
    fireEvent.change(screen.getByPlaceholderText("请输入 Endpoint"), {
      target: { value: "https://draft.example.com/v1" },
    });
    fireEvent.change(screen.getByLabelText("上下文窗口"), {
      target: { value: "1000000" },
    });

    // Store still holds original saved values before clicking Save.
    expect(useApiStore.getState().config.deepseek.enabled).toBe(true);
    expect(useApiStore.getState().config.deepseek.endpoint).toBe(
      "https://example.com/v1",
    );
    expect(useApiStore.getState().config.deepseek.contextWindow).toBeUndefined();

    // Cancel discards all draft changes.
    fireEvent.click(screen.getByTestId("provider-cancel-draft"));
    expect(screen.queryByTestId("config-dirty-state")).toBeNull();
    expect(
      (screen.getByPlaceholderText("请输入 Endpoint") as HTMLInputElement).value,
    ).toBe("https://example.com/v1");
    expect(useApiStore.getState().config.deepseek.enabled).toBe(true);
  });

  it("warns before leaving when unsaved draft changes exist", async () => {
    mocks.provider = "deepseek";
    renderSettings(vi.fn());

    fireEvent.change(screen.getByPlaceholderText("请输入 Endpoint"), {
      target: { value: "https://unsaved.example.com/v1" },
    });

    fireEvent.click(screen.getByRole("link", { name: "返回模型管理" }));
    expect(await screen.findByText("放弃未保存的更改？")).toBeTruthy();
    expect(mocks.push).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "放弃更改并返回" }));
    expect(mocks.push).toHaveBeenCalledWith("/console/models");
  });

  it("invalidates in-flight connection probe response when config is edited", async () => {
    mocks.provider = "deepseek";
    let resolveFirstProbe!: (value: Response) => void;
    const firstProbePromise = new Promise<Response>((resolve) => {
      resolveFirstProbe = resolve;
    });
    const fetchMock = vi.fn().mockReturnValueOnce(firstProbePromise);
    const checkButton = renderSettings(fetchMock);

    fireEvent.click(checkButton);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledOnce());

    // Edit endpoint while first probe is still in-flight -> increments generation & aborts old probe.
    fireEvent.change(screen.getByPlaceholderText("请输入 Endpoint"), {
      target: { value: "https://changed.example.com/v1" },
    });

    // Resolve stale response; UI must ignore it.
    resolveFirstProbe(fetchResponse(null, 200));
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText(/连接成功/)).toBeNull();
  });

  it("checks the provider key and default model against the backend", async () => {
    const fetchMock = vi.fn().mockResolvedValue(fetchResponse(null, 200));
    const checkButton = renderSettings(fetchMock);
    expect(checkButton.disabled).toBe(false);

    fireEvent.click(checkButton);

    await screen.findByText("连接成功，Key 与模型 gpt-4o 可用。");
    const request = lastModelCheckRequest(fetchMock);
    expect(request.url).toBe("/api/v2/agent/models/check");
    expect(request.method).toBe("POST");
    expect(request.headers["X-Model-Credential"]).toBe("placeholder");
    expect(request.body).toEqual({
      schema_version: "1.0",
      model: { name: "gpt-4o", endpoint: "https://example.com/v1" },
    });
    expect(document.body.textContent).not.toContain("placeholder");
  });

  it("uses the chat model selected for the same provider", async () => {
    mocks.provider = "deepseek";
    useChatModelStore.getState().setSelection("deepseek-flash", "deepseek");
    const fetchMock = vi.fn().mockResolvedValue(fetchResponse(null, 200));
    renderSettings(fetchMock);

    fireEvent.click(screen.getByTestId("provider-check-connection"));

    await screen.findByText("连接成功，Key 与模型 deepseek-flash 可用。");
    expect(lastModelCheckRequest(fetchMock).body).toMatchObject({
      model: { name: "deepseek-flash", endpoint: "https://example.com/v1" },
    });
  });

  it("highlights API Key section and stays on form when provider rejects key", async () => {
    renderSettings(
      vi
        .fn()
        .mockResolvedValue(fetchResponse("provider_authentication_failed", 401)),
    );

    fireEvent.click(screen.getByTestId("provider-check-connection"));

    await screen.findByText("API Key 无效或已被服务商拒绝，请检查 Key。");
    expect(
      screen.getByTestId("provider-apikey-section").getAttribute("data-error-highlight"),
    ).toBe("true");
    expect(mocks.push).not.toHaveBeenCalled();
    expect(document.body.textContent).not.toContain("401");
  });

  it("highlights endpoint section when the model is unavailable", async () => {
    mocks.provider = "deepseek";
    renderSettings(
      vi.fn().mockResolvedValue(fetchResponse("model_not_available", 400)),
    );

    fireEvent.click(screen.getByTestId("provider-check-connection"));

    await screen.findByText(
      "模型 deepseek-flash 不可用，请更换模型或检查 Endpoint。",
    );
    expect(
      screen
        .getByTestId("provider-endpoint-section")
        .getAttribute("data-error-highlight"),
    ).toBe("true");
  });

  it("hides unknown upstream error codes behind the generic message", async () => {
    renderSettings(
      vi
        .fn()
        .mockResolvedValue(fetchResponse("provider_internal_detail", 500)),
    );

    fireEvent.click(screen.getByTestId("provider-check-connection"));

    await screen.findByText("连接检查失败，请检查配置后重试。");
    expect(document.body.textContent).not.toContain("provider_internal_detail");
  });

  it("does not check a provider that is disabled", () => {
    configureProvider("openai", { enabled: false });
    const fetchMock = vi.fn();
    const checkButton = renderSettings(fetchMock);

    expect(checkButton.disabled).toBe(true);
    fireEvent.click(checkButton);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("does not check a provider without an API key", () => {
    configureProvider("openai", { apiKey: "" });
    vi.stubGlobal("location", { protocol: "https:" });
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    render(<ProviderSettingsPage />);

    // Without key, form shows save button and rejects empty key without calling fetch.
    fireEvent.click(screen.getByTestId("provider-save-draft"));
    expect(screen.getByText("请先输入 API Key。")).toBeTruthy();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("keeps the local Ollama check available without an API key", async () => {
    mocks.provider = "ollama";
    useApiStore.setState((state) => ({
      config: {
        ...state.config,
        ollama: {
          ...state.config.ollama,
          enabled: true,
          apiKey: "",
          endpoint: "http://localhost:11434/v1",
        },
      },
    }));
    const fetchMock = vi.fn().mockResolvedValue(fetchResponse(null, 200));
    renderSettings(fetchMock);

    const checkButton = screen.getByTestId(
      "provider-check-connection",
    ) as HTMLButtonElement;
    expect(checkButton.disabled).toBe(false);

    fireEvent.click(checkButton);

    await waitFor(() => expect(fetchMock).toHaveBeenCalledOnce());
    expect(lastModelCheckRequest(fetchMock).headers["X-Model-Credential"]).toBe(
      "ollama",
    );
  });

  it("persists the enable switch, endpoint, and token limits only after saving, and clears them on remove", async () => {
    mocks.provider = "deepseek";
    const fetchMock = vi.fn().mockResolvedValue(fetchResponse(null, 200));
    renderSettings(fetchMock);

    fireEvent.change(screen.getByPlaceholderText("请输入 Endpoint"), {
      target: { value: "https://proxy.example.com/v1" },
    });
    fireEvent.change(screen.getByLabelText("上下文窗口"), {
      target: { value: "1000000" },
    });
    fireEvent.change(screen.getByLabelText("单次最大输出"), {
      target: { value: "384000" },
    });

    // Not persisted yet.
    expect(useApiStore.getState().config.deepseek.endpoint).toBe(
      "https://example.com/v1",
    );

    fireEvent.click(screen.getByTestId("provider-save-draft"));

    expect(useApiStore.getState().config.deepseek.endpoint).toBe(
      "https://proxy.example.com/v1",
    );
    expect(useApiStore.getState().config.deepseek.contextWindow).toBe(1000000);
    expect(useApiStore.getState().config.deepseek.maxOutputTokens).toBe(384000);
    expect(screen.getByTestId("config-save-state")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "移除服务商配置" }));
    const confirm = await screen.findByRole("button", { name: /^移\s*除$/ });
    fireEvent.click(confirm);
    expect(useApiStore.getState().config.deepseek.contextWindow).toBeUndefined();
    expect(useApiStore.getState().config.deepseek.maxOutputTokens).toBeUndefined();
    expect(mocks.push).toHaveBeenCalledWith("/console/models");
  });
});
