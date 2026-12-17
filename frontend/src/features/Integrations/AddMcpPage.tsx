"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  App,
  Button,
  Input,
  InputNumber,
  Select,
  theme,
} from "antd";
import {
  ChevronDown,
  ChevronUp,
  Plus,
  Trash2,
} from "lucide-react";
import { FieldError, FieldLabel } from "@/components/ui/FormField";
import {
  ConsoleCard,
  ConsoleEmptyHint,
  ConsolePageHeader,
  ConsoleScrollPage,
} from "@/features/AIConsole/ConsolePage";
import { INTEGRATIONS_PATH } from "@/features/AIConsole/nav";
import {
  mcpService,
  type McpAuthType,
  type McpProbeResultView,
} from "@/services/v2/mcp";
import { IntegrationsBackLink } from "./IntegrationsBackLink";
import {
  MCP_AUTH_LABELS,
  MCP_PROBE_AUTH_TYPE_OPTIONS,
  MCP_TRANSPORT_LABELS,
  mcpErrorMessage,
} from "./data";
import {
  EMPTY_MCP_SERVER_FORM_ERRORS,
  buildMcpServerCandidate,
  createMcpServerForm,
  hasMcpServerFormErrors,
  headersToRecord,
  validateMcpServerForm,
  type McpHeaderRow,
  type McpServerFormErrors,
  type McpServerFormState,
} from "./mcpServerForm";
import {
  readIntegrationsState,
  removeDraft,
  writeIntegrationsState,
} from "./storage";
import type {
  ExternalMCPServerDraft,
  MCPAuthType,
  MCPIntegrationsState,
} from "./types";

const LEGACY_DRAFT_MESSAGE =
  "检测到旧版本保存在本地的 MCP 草稿。新流程不再保存本地草稿与凭据，也不会自动上传：你可以查看、重新提交，确认后清理这些旧数据。";

/** 旧草稿的认证方式映射到当前表单可用的取值；OAuth 授权尚未接入。 */
function legacyAuthType(authType: MCPAuthType): McpAuthType {
  return authType === "bearer" || authType === "headers" ? authType : "none";
}

/**
 * 添加 MCP Server：测试连接（probe，不落库）→ 展示发现结果 → 确认添加。
 *
 * 凭据只保存在组件内存和请求体里；任何字段变化都会让上一次探测结果失效，
 * 必须重新测试后才能添加。
 */
export function AddMcpPage() {
  const { token } = theme.useToken();
  const router = useRouter();
  const { message, modal } = App.useApp();

  const [form, setForm] = useState<McpServerFormState>(() =>
    createMcpServerForm(),
  );
  const [errors, setErrors] = useState<McpServerFormErrors>(
    EMPTY_MCP_SERVER_FORM_ERRORS,
  );
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [probing, setProbing] = useState(false);
  const [creating, setCreating] = useState(false);
  const [probeResult, setProbeResult] = useState<McpProbeResultView | null>(
    null,
  );
  const [probeError, setProbeError] = useState<string | null>(null);
  const [legacySnapshot] = useState(() => readIntegrationsState());
  const [legacyState, setLegacyState] = useState<MCPIntegrationsState>(
    legacySnapshot.state,
  );
  const [legacyDrafts, setLegacyDrafts] = useState<ExternalMCPServerDraft[]>(
    () => legacySnapshot.state.drafts,
  );
  const [legacyVisible, setLegacyVisible] = useState(false);
  const oauthSelected = form.authType === "oauth";

  useEffect(() => {
    if (legacySnapshot.error) message.error(legacySnapshot.error);
  }, [legacySnapshot.error, message]);

  const updateForm = (patch: Partial<McpServerFormState>) => {
    setForm((current) => ({ ...current, ...patch }));
    // 配置变化后，上一次探测结果不再可信。
    setProbeResult(null);
    setProbeError(null);
  };

  const updateHeader = (
    index: number,
    patch: Partial<McpHeaderRow>,
  ) => {
    setForm((current) => ({
      ...current,
      headers: current.headers.map((row, rowIndex) =>
        rowIndex === index ? { ...row, ...patch } : row,
      ),
    }));
    setProbeResult(null);
    setProbeError(null);
  };

  const addHeaderRow = () => {
    setForm((current) => ({
      ...current,
      headers: [...current.headers, { name: "", value: "" }],
    }));
    setAdvancedOpen(true);
    setProbeResult(null);
  };

  const removeHeaderRow = (index: number) => {
    setForm((current) => ({
      ...current,
      headers:
        current.headers.length > 1
          ? current.headers.filter((_, rowIndex) => rowIndex !== index)
          : [{ name: "", value: "" }],
    }));
    setProbeResult(null);
    setProbeError(null);
  };

  const handleProbe = () => {
    const nextErrors = validateMcpServerForm(form, {
      credentialRequired: true,
    });
    setErrors(nextErrors);
    if (hasMcpServerFormErrors(nextErrors)) return;

    setProbing(true);
    setProbeError(null);
    mcpService
      .probe(buildMcpServerCandidate(form))
      .then((result) => {
        setProbeResult(result);
      })
      .catch((error: unknown) => {
        setProbeResult(null);
        setProbeError(mcpErrorMessage(error));
      })
      .finally(() => {
        setProbing(false);
      });
  };

  const handleConfirm = () => {
    if (probeResult === null && !oauthSelected) return;
    const nextErrors = validateMcpServerForm(form, {
      credentialRequired: true,
    });
    setErrors(nextErrors);
    if (hasMcpServerFormErrors(nextErrors)) return;

    setCreating(true);
    mcpService
      .createServer(buildMcpServerCandidate(form))
      .then((created) => {
        if (oauthSelected) {
          message.success("已添加 MCP 服务，请在详情页完成授权。");
          router.push(
            `${INTEGRATIONS_PATH}/mcp/${encodeURIComponent(created.server_id)}`,
          );
          return;
        }
        message.success("已添加 MCP 服务。");
        router.push(INTEGRATIONS_PATH);
      })
      .catch((error: unknown) => {
        message.error(mcpErrorMessage(error));
      })
      .finally(() => {
        setCreating(false);
      });
  };

  const handleResubmitLegacy = (draft: ExternalMCPServerDraft) => {
    const authType = legacyAuthType(draft.authType);
    setForm((current) => ({
      ...current,
      displayName: draft.name,
      endpoint: draft.url,
      authType,
      bearerToken: "",
      headers: [{ name: "", value: "" }],
    }));
    setErrors(EMPTY_MCP_SERVER_FORM_ERRORS);
    setProbeResult(null);
    setProbeError(null);
    if (authType === "headers") setAdvancedOpen(true);
    message.info("已填入旧草稿的名称与地址，请重新填写凭据并测试连接。");
  };

  const handleDeleteLegacy = (draft: ExternalMCPServerDraft) => {
    const nextState = removeDraft(legacyState, draft.id);
    const result = writeIntegrationsState(nextState);
    if (!result.ok) {
      message.error(result.error ?? "旧草稿未能删除。");
      return;
    }
    setLegacyState(nextState);
    setLegacyDrafts(nextState.drafts);
  };

  const handleClearLegacy = () => {
    modal.confirm({
      title: "清理旧版本 MCP 草稿？",
      content: "清理后本地不再保留这些草稿，且无法恢复。",
      okText: "清理",
      okButtonProps: { danger: true },
      cancelText: "取消",
      onOk: () => {
        const nextState: MCPIntegrationsState = {
          ...legacyState,
          drafts: [],
        };
        const result = writeIntegrationsState(nextState);
        if (!result.ok) {
          message.error(result.error ?? "旧草稿未能清理。");
          return;
        }
        setLegacyState(nextState);
        setLegacyDrafts([]);
        message.success("已清理旧草稿。");
      },
    });
  };

  const headerCount = Object.keys(headersToRecord(form.headers)).length;
  const probeTools = probeResult?.tools ?? [];
  const shownTools = probeTools.slice(0, 5);

  return (
    <ConsoleScrollPage>
      <IntegrationsBackLink
        href={INTEGRATIONS_PATH}
        label="插件与 MCP"
        testId="add-mcp-back-link"
      />
      <ConsolePageHeader
        title="添加 MCP Server"
        subtitle="连接一个第三方 MCP 服务，先测试连接再添加"
      />

      {legacyDrafts.length > 0 ? (
        <div
          className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border px-3 py-2.5"
          style={{ borderColor: "var(--border-subtle)" }}
          data-testid="add-mcp-legacy-drafts"
        >
          <p
            className="m-0 min-w-0 flex-1 text-[13px] leading-5"
            style={{ color: "var(--text-secondary)" }}
          >
            {LEGACY_DRAFT_MESSAGE}
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="small"
              data-testid="add-mcp-legacy-view-toggle"
              onClick={() => setLegacyVisible((value) => !value)}
            >
              {legacyVisible ? "收起旧草稿" : "查看旧草稿"}
            </Button>
            <Button
              size="small"
              danger
              data-testid="add-mcp-legacy-clear-button"
              onClick={handleClearLegacy}
            >
              清理旧草稿
            </Button>
          </div>
        </div>
      ) : null}

      {legacyDrafts.length > 0 && legacyVisible ? (
        <ConsoleCard className="mb-4">
          <ul className="m-0 flex flex-col gap-3 p-0">
            {legacyDrafts.map((draft) => (
              <li
                key={draft.id}
                data-testid={`add-mcp-legacy-draft-${draft.id}`}
                className="flex flex-wrap items-start justify-between gap-3 border-b pb-3 last:border-b-0 last:pb-0"
                style={{ borderColor: "var(--border-subtle)" }}
              >
                <div className="min-w-0">
                  <p
                    className="m-0 text-sm font-semibold"
                    style={{ color: token.colorText }}
                  >
                    {draft.name}
                  </p>
                  <p
                    className="m-0 mt-1 break-all text-xs"
                    style={{ color: token.colorTextSecondary }}
                  >
                    {draft.url}
                  </p>
                  <div className="mt-1 flex flex-wrap items-center gap-2 text-xs">
                    <span style={{ color: token.colorTextTertiary }}>
                      {MCP_TRANSPORT_LABELS[draft.transport]} ·{" "}
                      {MCP_AUTH_LABELS[draft.authType]}
                    </span>
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <Button
                    size="small"
                    data-testid={`add-mcp-legacy-resubmit-${draft.id}`}
                    onClick={() => handleResubmitLegacy(draft)}
                  >
                    重新填写
                  </Button>
                  <Button
                    size="small"
                    type="text"
                    danger
                    data-testid={`add-mcp-legacy-delete-${draft.id}`}
                    onClick={() => handleDeleteLegacy(draft)}
                  >
                    删除
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        </ConsoleCard>
      ) : null}

      <ConsoleCard>
        <div className="flex flex-col gap-4">
          <div>
            <FieldLabel htmlFor="add-mcp-name">服务名称</FieldLabel>
            <Input
              id="add-mcp-name"
              data-testid="add-mcp-name-input"
              placeholder="留空则使用服务器主机名"
              value={form.displayName}
              status={errors.displayName ? "error" : undefined}
              onChange={(event) =>
                updateForm({ displayName: event.target.value })
              }
            />
            {errors.displayName ? (
              <FieldError
                testId="add-mcp-name-error"
                message={errors.displayName}
              />
            ) : null}
          </div>

          <div>
            <FieldLabel htmlFor="add-mcp-url">服务器地址</FieldLabel>
            <Input
              id="add-mcp-url"
              data-testid="add-mcp-url-input"
              placeholder="https://example.com/mcp"
              value={form.endpoint}
              status={errors.endpoint ? "error" : undefined}
              onChange={(event) => updateForm({ endpoint: event.target.value })}
            />
            {errors.endpoint ? (
              <FieldError
                testId="add-mcp-url-error"
                message={errors.endpoint}
              />
            ) : null}
          </div>

          <div>
            <FieldLabel htmlFor="add-mcp-auth">认证方式</FieldLabel>
            <Select<McpAuthType>
              id="add-mcp-auth"
              data-testid="add-mcp-auth-select"
              className="w-full"
              value={form.authType}
              options={MCP_PROBE_AUTH_TYPE_OPTIONS}
              onChange={(value) => {
                updateForm({ authType: value, bearerToken: "" });
                setProbeResult(null);
                setProbeError(null);
                if (value === "headers") setAdvancedOpen(true);
              }}
            />
          </div>

          {form.authType === "bearer" ? (
            <div>
              <FieldLabel htmlFor="add-mcp-bearer">Bearer Token</FieldLabel>
              <Input.Password
                id="add-mcp-bearer"
                data-testid="add-mcp-bearer-input"
                placeholder="仅保存在当前页面内存"
                value={form.bearerToken}
                status={errors.bearerToken ? "error" : undefined}
                onChange={(event) =>
                  updateForm({ bearerToken: event.target.value })
                }
              />
              {errors.bearerToken ? (
                <FieldError
                  testId="add-mcp-bearer-error"
                  message={errors.bearerToken}
                />
              ) : null}
            </div>
          ) : null}

          {form.authType === "headers" && !advancedOpen ? (
            <p
              className="m-0 text-xs"
              style={{ color: token.colorTextTertiary }}
            >
              自定义 Header 在「高级设置」中填写。
            </p>
          ) : null}

          <div>
            <Button
              type="text"
              size="small"
              data-testid="add-mcp-advanced-toggle"
              icon={
                advancedOpen ? (
                  <ChevronUp size={14} aria-hidden="true" />
                ) : (
                  <ChevronDown size={14} aria-hidden="true" />
                )
              }
              onClick={() => setAdvancedOpen((value) => !value)}
            >
              高级设置
            </Button>
          </div>

          {advancedOpen ? (
            <div
              className="flex flex-col gap-4 border-l-2 pl-4"
              style={{ borderColor: "var(--border-subtle)" }}
            >
              {form.authType === "headers" ? (
                <div>
                  <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
                    <span
                      className="text-sm font-medium"
                      style={{ color: token.colorTextSecondary }}
                    >
                      自定义 Header
                    </span>
                    <Button
                      size="small"
                      type="text"
                      data-testid="add-mcp-header-add"
                      icon={<Plus size={14} aria-hidden="true" />}
                      onClick={addHeaderRow}
                    >
                      添加
                    </Button>
                  </div>
                  <div className="flex flex-col gap-2">
                    {form.headers.map((row, index) => (
                      <div
                        key={index}
                        className="flex flex-wrap items-center gap-2"
                      >
                        <Input
                          aria-label={`Header 名称 ${index + 1}`}
                          data-testid={`add-mcp-header-name-${index}`}
                          placeholder="X-Api-Key"
                          value={row.name}
                          onChange={(event) =>
                            updateHeader(index, { name: event.target.value })
                          }
                          className="min-w-32 flex-1"
                        />
                        <Input.Password
                          aria-label={`Header 值 ${index + 1}`}
                          data-testid={`add-mcp-header-value-${index}`}
                          placeholder="Header 值"
                          value={row.value}
                          onChange={(event) =>
                            updateHeader(index, { value: event.target.value })
                          }
                          className="min-w-32 flex-1"
                        />
                        <Button
                          type="text"
                          size="small"
                          aria-label="删除该 Header"
                          data-testid={`add-mcp-header-remove-${index}`}
                          onClick={() => removeHeaderRow(index)}
                          icon={<Trash2 size={14} aria-hidden="true" />}
                        />
                      </div>
                    ))}
                  </div>
                  <p
                    className="m-0 mt-1 text-xs"
                    style={{ color: token.colorTextTertiary }}
                  >
                    已填写 {headerCount} 组 Header。
                  </p>
                  {errors.headers ? (
                    <FieldError
                      testId="add-mcp-headers-error"
                      message={errors.headers}
                    />
                  ) : null}
                </div>
              ) : (
                <p className="m-0 text-xs" style={{ color: token.colorTextTertiary }}>
                  自定义 Header 仅用于「自定义 Header」认证方式。
                </p>
              )}

              <div className="max-w-52">
                <FieldLabel htmlFor="add-mcp-timeout">超时时间（秒）</FieldLabel>
                <InputNumber<number>
                  id="add-mcp-timeout"
                  data-testid="add-mcp-timeout-input"
                  className="w-full"
                  min={1}
                  max={120}
                  placeholder="默认 10"
                  value={form.timeoutSeconds}
                  status={errors.timeoutSeconds ? "error" : undefined}
                  onChange={(value) => {
                    updateForm({
                      timeoutSeconds:
                        typeof value === "number" ? value : null,
                    });
                  }}
                />
                {errors.timeoutSeconds ? (
                  <FieldError
                    testId="add-mcp-timeout-error"
                    message={errors.timeoutSeconds}
                  />
                ) : null}
              </div>
            </div>
          ) : null}
        </div>

        {oauthSelected ? (
          <p
            className="m-0 mt-4 text-xs leading-5"
            style={{ color: "var(--text-secondary)" }}
            data-testid="add-mcp-oauth-hint"
          >
            OAuth 服务需要先保存，然后在详情页点击「授权」在浏览器完成登录，授权成功后会自动发现工具。
          </p>
        ) : null}

        {probeError ? (
          <p
            className="m-0 mt-4 text-[13px] leading-5"
            style={{ color: token.colorError }}
            data-testid="add-mcp-probe-error"
          >
            {probeError}
          </p>
        ) : null}

        <div
          className="mt-6 flex flex-wrap items-center justify-end gap-2 border-t pt-4"
          style={{ borderColor: "var(--border-subtle)" }}
        >
          <Button
            data-testid="add-mcp-cancel-button"
            onClick={() => router.push(INTEGRATIONS_PATH)}
          >
            取消
          </Button>
          {oauthSelected ? null : (
            <Button
              type="primary"
              data-testid="add-mcp-probe-button"
              loading={probing}
              onClick={handleProbe}
            >
              测试连接
            </Button>
          )}
          {oauthSelected || probeResult ? (
            <Button
              type="primary"
              data-testid="add-mcp-confirm-button"
              loading={creating}
              onClick={handleConfirm}
            >
              {oauthSelected ? "添加并授权" : "确认添加"}
            </Button>
          ) : null}
        </div>
      </ConsoleCard>

      {probeResult ? (
        <div className="mt-4" data-testid="add-mcp-probe-result">
          <ConsoleCard>
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0">
                <p
                  className="m-0 text-sm font-semibold"
                  style={{ color: token.colorText }}
                >
                  {probeResult.server.server_name ??
                    probeResult.server.display_name}
                </p>
                <p
                  className="m-0 mt-1 break-all text-xs"
                  style={{ color: token.colorTextSecondary }}
                >
                  {probeResult.server.endpoint}
                </p>
              </div>
              <span className="text-xs" style={{ color: token.colorTextTertiary }}>
                尚未保存，确认后才会添加
              </span>
            </div>
            <div className="mt-3 flex flex-wrap items-center gap-2 text-sm">
              <span style={{ color: token.colorTextSecondary }}>连接成功</span>
              <span style={{ color: token.colorTextTertiary }}>·</span>
              <span style={{ color: token.colorText }}>
                {probeResult.tool_count} 个工具
              </span>
              {probeResult.server.protocol_version ? (
                <>
                  <span style={{ color: token.colorTextTertiary }}>·</span>
                  <span style={{ color: token.colorTextSecondary }}>
                    协议 {probeResult.server.protocol_version}
                  </span>
                </>
              ) : null}
            </div>
            {shownTools.length > 0 ? (
              <div className="mt-3">
                <p
                  className="m-0 mb-1.5 text-xs"
                  style={{ color: token.colorTextTertiary }}
                >
                  部分工具
                </p>
                <ul className="m-0 flex flex-col gap-1.5 p-0">
                  {shownTools.map((tool) => (
                    <li
                      key={tool.tool_name}
                      className="flex flex-wrap items-baseline gap-2 text-sm"
                    >
                      <span
                        className="break-all font-mono text-xs"
                        style={{ color: token.colorText }}
                      >
                        {tool.tool_name}
                      </span>
                      <span
                        className="break-all text-xs"
                        style={{ color: token.colorTextSecondary }}
                      >
                        {tool.title ?? tool.description}
                      </span>
                    </li>
                  ))}
                </ul>
                {probeTools.length > shownTools.length ? (
                  <p
                    className="m-0 mt-1.5 text-xs"
                    style={{ color: token.colorTextTertiary }}
                  >
                    还有 {probeTools.length - shownTools.length} 个工具，添加后可在详情页查看。
                  </p>
                ) : null}
              </div>
            ) : (
              <ConsoleEmptyHint testId="add-mcp-probe-no-tools">
                该服务没有声明任何工具。
              </ConsoleEmptyHint>
            )}
          </ConsoleCard>
        </div>
      ) : null}

      <p className="mt-3 text-xs" style={{ color: token.colorTextTertiary }}>
        凭据只保存在当前页面内存与请求体中；测试连接和添加时会提交给本地后端，
        不会写入浏览器本地存储。
      </p>
    </ConsoleScrollPage>
  );
}
