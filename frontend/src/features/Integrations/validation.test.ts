import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { INTEGRATIONS_STORAGE_KEY } from "./data";
import {
  createEmptyIntegrationsState,
  createExternalDraft,
  isToolEnabled,
  normalizeIntegrationsState,
  readIntegrationsState,
  removeDraft,
  setToolPreference,
  upsertDraft,
  writeIntegrationsState,
} from "./storage";
import type { ExternalMCPServerDraft, MCPIntegrationsState } from "./types";
import {
  EMPTY_DRAFT_FORM_ERRORS,
  hasDraftFormErrors,
  validateDraftForm,
  validateMcpServerName,
  validateMcpServerUrl,
} from "./validation";

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("validateMcpServerName", () => {
  it("空字符串或纯空白返回错误", () => {
    expect(validateMcpServerName("")).toBe("请输入服务名称。");
    expect(validateMcpServerName("   ")).toBe("请输入服务名称。");
  });

  it("有内容时通过", () => {
    expect(validateMcpServerName("My Search MCP")).toBeNull();
    expect(validateMcpServerName("  My Search MCP  ")).toBeNull();
  });
});

describe("validateMcpServerUrl", () => {
  it("空地址返回错误", () => {
    expect(validateMcpServerUrl("")).toBe("请输入服务器地址。");
    expect(validateMcpServerUrl("  ")).toBe("请输入服务器地址。");
  });

  it("无法解析的地址返回格式错误", () => {
    expect(validateMcpServerUrl("not-a-url")).toBe(
      "请输入有效的服务器地址，例如 https://example.com/mcp。",
    );
    expect(validateMcpServerUrl("/relative/mcp")).toBe(
      "请输入有效的服务器地址，例如 https://example.com/mcp。",
    );
  });

  it("非 http(s) 协议被拒绝", () => {
    expect(validateMcpServerUrl("ftp://example.com/mcp")).toBe(
      "服务器地址必须以 http:// 或 https:// 开头。",
    );
    expect(validateMcpServerUrl("file:///tmp/mcp")).toBe(
      "服务器地址必须以 http:// 或 https:// 开头。",
    );
  });

  it("http 与 https 地址通过", () => {
    expect(validateMcpServerUrl("https://example.com/mcp")).toBeNull();
    expect(validateMcpServerUrl("http://127.0.0.1:8080/mcp")).toBeNull();
    expect(validateMcpServerUrl("  https://example.com/mcp  ")).toBeNull();
  });
});

describe("validateDraftForm / hasDraftFormErrors", () => {
  it("同时校验名称与地址", () => {
    expect(validateDraftForm({ name: "", url: "" })).toEqual({
      name: "请输入服务名称。",
      url: "请输入服务器地址。",
    });
    expect(validateDraftForm({ name: "Demo", url: "https://example.com/mcp" })).toEqual(
      EMPTY_DRAFT_FORM_ERRORS,
    );
    expect(hasDraftFormErrors(EMPTY_DRAFT_FORM_ERRORS)).toBe(false);
    expect(
      hasDraftFormErrors({ name: null, url: "请输入服务器地址。" }),
    ).toBe(true);
  });
});

function createDraft(overrides: Partial<ExternalMCPServerDraft> = {}): ExternalMCPServerDraft {
  return {
    id: "mcp_demo",
    name: "Demo MCP",
    url: "https://example.com/mcp",
    transport: "streamable-http",
    authType: "none",
    createdAt: "2026-01-01T00:00:00.000Z",
    updatedAt: "2026-01-01T00:00:00.000Z",
    ...overrides,
  };
}

describe("createExternalDraft", () => {
  it("生成 mcp_ 前缀 id 并清洗名称与地址空白", () => {
    const draft = createExternalDraft({
      name: "  My Search MCP  ",
      url: "  https://example.com/mcp  ",
      authType: "bearer",
    });
    expect(draft.id.startsWith("mcp_")).toBe(true);
    expect(draft.name).toBe("My Search MCP");
    expect(draft.url).toBe("https://example.com/mcp");
    expect(draft.transport).toBe("streamable-http");
    expect(draft.authType).toBe("bearer");
    expect(draft.createdAt).toBeTruthy();
  });
});

describe("本地草稿合并逻辑", () => {
  it("新增草稿后追加到列表末尾", () => {
    const first = createDraft({ id: "mcp_a" });
    const second = createDraft({ id: "mcp_b" });
    const state = upsertDraft(upsertDraft(createEmptyIntegrationsState(), first), second);
    expect(state.drafts.map((draft) => draft.id)).toEqual(["mcp_a", "mcp_b"]);
  });

  it("更新草稿保留原 createdAt 且不重复插入", () => {
    const original = createDraft({ id: "mcp_a" });
    const state = upsertDraft(createEmptyIntegrationsState(), original);
    const updated = upsertDraft(state, {
      ...original,
      name: "Renamed MCP",
      url: "https://new.example.com/mcp",
    });
    expect(updated.drafts).toHaveLength(1);
    expect(updated.drafts[0].name).toBe("Renamed MCP");
    expect(updated.drafts[0].url).toBe("https://new.example.com/mcp");
    expect(updated.drafts[0].createdAt).toBe(original.createdAt);
  });

  it("删除草稿只移除目标条目", () => {
    const state = upsertDraft(
      upsertDraft(createEmptyIntegrationsState(), createDraft({ id: "mcp_a" })),
      createDraft({ id: "mcp_b" }),
    );
    const next = removeDraft(state, "mcp_a");
    expect(next.drafts.map((draft) => draft.id)).toEqual(["mcp_b"]);
  });

  it("工具期望状态新增、覆盖，缺省视为启用", () => {
    const base = createEmptyIntegrationsState();
    expect(isToolEnabled(base, "media_search")).toBe(true);

    const disabled = setToolPreference(base, "media_search", false);
    expect(disabled.toolPreferences).toEqual([{ toolName: "media_search", enabled: false }]);
    expect(isToolEnabled(disabled, "media_search")).toBe(false);

    const reenabled = setToolPreference(disabled, "media_search", true);
    expect(reenabled.toolPreferences).toEqual([{ toolName: "media_search", enabled: true }]);
    expect(isToolEnabled(reenabled, "media_search")).toBe(true);
  });
});

describe("normalizeIntegrationsState", () => {
  it("非法输入回退为空状态", () => {
    expect(normalizeIntegrationsState(null)).toEqual(createEmptyIntegrationsState());
    expect(normalizeIntegrationsState("oops")).toEqual(createEmptyIntegrationsState());
    expect(normalizeIntegrationsState({ drafts: "nope", toolPreferences: 1 })).toEqual(
      createEmptyIntegrationsState(),
    );
  });

  it("丢弃缺字段草稿并按 id 去重，工具同名后写覆盖先写", () => {
    const state = normalizeIntegrationsState({
      schemaVersion: 999,
      drafts: [
        createDraft({ id: "mcp_a", name: "A" }),
        createDraft({ id: "mcp_a", name: "A duplicate" }),
        { id: "mcp_b", name: "", url: "https://example.com/mcp" },
        { id: "", name: "C", url: "https://example.com/mcp" },
        "junk",
      ],
      toolPreferences: [
        { toolName: "media_search", enabled: false },
        { toolName: "media_search", enabled: true },
        { toolName: "", enabled: false },
      ],
    });

    expect(state.schemaVersion).toBe(1);
    expect(state.drafts).toHaveLength(1);
    expect(state.drafts[0].name).toBe("A");
    expect(state.drafts[0].transport).toBe("streamable-http");
    expect(state.toolPreferences).toEqual([{ toolName: "media_search", enabled: true }]);
  });

  it("补齐缺失的认证方式与时间字段", () => {
    const state = normalizeIntegrationsState({
      drafts: [{ id: "mcp_x", name: "X", url: "https://example.com/mcp" }],
    });
    expect(state.drafts[0].authType).toBe("none");
    expect(state.drafts[0].createdAt).toBeTruthy();
    expect(state.drafts[0].updatedAt).toBe(state.drafts[0].createdAt);
  });
});

describe("本地存储读写", () => {
  it("写入后可读回同样的草稿与期望状态", () => {
    const state: MCPIntegrationsState = setToolPreference(
      upsertDraft(
        createEmptyIntegrationsState(),
        createDraft({ id: "mcp_a", name: "Demo MCP" }),
      ),
      "media_search",
      false,
    );

    const writeResult = writeIntegrationsState(state);
    expect(writeResult).toEqual({ ok: true, error: null });

    const { state: restored, error } = readIntegrationsState();
    expect(error).toBeNull();
    expect(restored.drafts).toEqual(state.drafts);
    expect(restored.toolPreferences).toEqual(state.toolPreferences);
  });

  it("localStorage 为空时返回默认状态且无错误", () => {
    const { state, error } = readIntegrationsState();
    expect(error).toBeNull();
    expect(state).toEqual(createEmptyIntegrationsState());
  });

  it("损坏的 JSON 返回可展示错误并回退默认状态", () => {
    window.localStorage.setItem(INTEGRATIONS_STORAGE_KEY, "{not-json");
    const { state, error } = readIntegrationsState();
    expect(error).not.toBeNull();
    expect(state).toEqual(createEmptyIntegrationsState());
  });

  it("写入失败时返回错误信息而不抛出异常", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("quota exceeded", "QuotaExceededError");
    });
    const result = writeIntegrationsState(createEmptyIntegrationsState());
    expect(result.ok).toBe(false);
    expect(result.error).toBe("浏览器本地存储空间不足，配置未能保存。");
  });
});
