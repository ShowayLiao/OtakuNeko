import { describe, expect, it } from "vitest";
import type { McpRegisteredServerView } from "@/services/v2/mcp";
import {
  EMPTY_MCP_SERVER_FORM,
  buildMcpServerCandidate,
  buildMcpServerPatch,
  createMcpServerForm,
  formFromRegisteredServer,
  hasMcpServerFormErrors,
  headersToRecord,
  validateMcpServerForm,
} from "./mcpServerForm";

const SERVER: McpRegisteredServerView = {
  server_id: "mcp-abc",
  display_name: "Demo MCP",
  origin: "user_registered",
  endpoint: "https://example.com/mcp",
  transport: "streamable_http",
  auth_type: "bearer",
  auth_status: "configured",
  auth_configured: true,
  enabled: true,
  status: "available",
  tool_count: 2,
  tools: [],
  last_error_code: null,
  last_checked_at: null,
  last_success_at: null,
  config_revision: 3,
  discovery_revision: 1,
  created_at: "2026-11-20T00:00:00Z",
  updated_at: "2026-11-20T00:00:00Z",
};

describe("headersToRecord", () => {
  it("忽略空行、裁剪空白，并让同名 Header 后者覆盖前者", () => {
    expect(
      headersToRecord([
        { name: " X-Api-Key ", value: " one " },
        { name: "", value: "" },
        { name: "X-Only-Name", value: "  " },
        { name: "X-Api-Key", value: "two" },
      ]),
    ).toEqual({ "X-Api-Key": "two" });
  });
});

describe("validateMcpServerForm", () => {
  it("校验 Endpoint 与 Bearer Token", () => {
    const errors = validateMcpServerForm(
      createMcpServerForm({ authType: "bearer" }),
      { credentialRequired: true },
    );
    expect(errors.endpoint).toBe("请输入服务器地址。");
    expect(errors.bearerToken).toBe("请输入 Bearer Token。");
    expect(hasMcpServerFormErrors(errors)).toBe(true);
  });

  it("无认证方式下不需要凭据，合法地址通过", () => {
    const errors = validateMcpServerForm(
      createMcpServerForm({ endpoint: "http://127.0.0.1:8000/mcp" }),
      { credentialRequired: true },
    );
    expect(hasMcpServerFormErrors(errors)).toBe(false);
    expect(errors.endpoint).toBeNull();
  });

  it("自定义 Header 认证必须至少提供一组完整 Header", () => {
    const missing = validateMcpServerForm(
      createMcpServerForm({
        endpoint: "https://example.com/mcp",
        authType: "headers",
      }),
      { credentialRequired: true },
    );
    expect(missing.headers).toBe("至少填写一组自定义 Header。");

    const partial = validateMcpServerForm(
      createMcpServerForm({
        endpoint: "https://example.com/mcp",
        authType: "headers",
        headers: [{ name: "X-Api-Key", value: "" }],
      }),
      { credentialRequired: true },
    );
    expect(partial.headers).toBe("Header 名称与值都需要填写。");
  });

  it("编辑时凭据留空表示保留，不报 Bearer Token 缺失", () => {
    const errors = validateMcpServerForm(
      createMcpServerForm({
        displayName: "Demo MCP",
        endpoint: "https://example.com/mcp",
        authType: "bearer",
      }),
      { credentialRequired: false, displayNameRequired: true },
    );
    expect(errors.bearerToken).toBeNull();
  });

  it("编辑时服务名称不能为空且超时时间限制在 1-120 秒", () => {
    const errors = validateMcpServerForm(
      createMcpServerForm({
        endpoint: "https://example.com/mcp",
        timeoutSeconds: 0,
      }),
      { credentialRequired: true, displayNameRequired: true },
    );
    expect(errors.displayName).toBe("请输入服务名称。");
    expect(errors.timeoutSeconds).toBe("超时时间必须是 1 到 120 之间的秒数。");
  });
});

describe("buildMcpServerCandidate", () => {
  it("Bearer 认证只发送 credential，不带 headers", () => {
    expect(
      buildMcpServerCandidate(
        createMcpServerForm({
          endpoint: " https://example.com/mcp ",
          authType: "bearer",
          bearerToken: "secret-token",
        }),
      ),
    ).toEqual({
      endpoint: "https://example.com/mcp",
      transport: "streamable_http",
      auth_type: "bearer",
      credential: { kind: "bearer", token: "secret-token" },
    });
  });

  it("自定义 Header 认证发送顶层 headers，而非 credential", () => {
    expect(
      buildMcpServerCandidate(
        createMcpServerForm({
          displayName: " Demo MCP ",
          endpoint: "https://example.com/mcp",
          authType: "headers",
          headers: [{ name: "X-Api-Key", value: "abc" }],
          timeoutSeconds: 20,
        }),
      ),
    ).toEqual({
      display_name: "Demo MCP",
      endpoint: "https://example.com/mcp",
      transport: "streamable_http",
      auth_type: "headers",
      headers: { "X-Api-Key": "abc" },
      timeout_seconds: 20,
    });
  });

  it("显示名称留空时交给后端使用主机名默认值", () => {
    const candidate = buildMcpServerCandidate(
      createMcpServerForm({ endpoint: "https://example.com/mcp" }),
    );
    expect("display_name" in candidate).toBe(false);
    expect("credential" in candidate).toBe(false);
    expect("headers" in candidate).toBe(false);
    expect("timeout_seconds" in candidate).toBe(false);
  });
});

describe("buildMcpServerPatch", () => {
  it("凭证与 Header 留空时不发送，凭版本号做并发保护", () => {
    const form = formFromRegisteredServer(SERVER);
    expect(buildMcpServerPatch(form, SERVER, true)).toEqual({
      display_name: "Demo MCP",
      endpoint: "https://example.com/mcp",
      auth_type: "bearer",
      expected_config_revision: 3,
    });
  });

  it("填入新 Token 与停用开关时一并发送", () => {
    const form = createMcpServerForm({
      ...formFromRegisteredServer(SERVER),
      bearerToken: "new-token",
    });
    expect(buildMcpServerPatch(form, SERVER, false)).toEqual({
      display_name: "Demo MCP",
      endpoint: "https://example.com/mcp",
      auth_type: "bearer",
      credential: { kind: "bearer", token: "new-token" },
      enabled: false,
      expected_config_revision: 3,
    });
  });
});

describe("formFromRegisteredServer", () => {
  it("不把已存凭据回填到表单", () => {
    const form = formFromRegisteredServer(SERVER);
    expect(form.bearerToken).toBe("");
    expect(form.timeoutSeconds).toBeNull();
    expect(EMPTY_MCP_SERVER_FORM.headers).toEqual([{ name: "", value: "" }]);
  });
});
