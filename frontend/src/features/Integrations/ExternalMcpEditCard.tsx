"use client";

import { Button, Input, Select, Switch, theme } from "antd";
import { Plus, Trash2 } from "lucide-react";

import {
  ConsoleCard,
  ConsoleSectionHeader,
} from "@/features/AIConsole/ConsolePage";
import { FieldError, FieldLabel } from "@/components/ui/FormField";
import type { McpAuthType } from "@/services/v2/mcp";

import type { ExternalMcpDetailState } from "./useExternalMcpDetail";

/** Edit form for a user-added MCP server; credentials left blank are kept. */
export function ExternalMcpEditCard({
  detail,
}: {
  detail: ExternalMcpDetailState;
}) {
  const { token } = theme.useToken();
  const {
    form,
    formErrors,
    enabled,
    saving,
    credentialRequired,
    isOAuth,
    authOptions,
    setEnabled,
    updateForm,
    updateHeader,
    addHeaderRow,
    removeHeaderRow,
    handleSave,
    cancelEditing,
  } = detail;

  return (
    <section aria-label="编辑配置">
      <ConsoleSectionHeader
        title="编辑配置"
        meta="凭据与 Header 留空表示保留当前值"
      />
      <ConsoleCard>
        <div className="flex flex-col gap-4">
          <div>
            <FieldLabel htmlFor="external-name">服务名称</FieldLabel>
            <Input
              id="external-name"
              data-testid="external-name-input"
              value={form.displayName}
              status={formErrors.displayName ? "error" : undefined}
              onChange={(event) =>
                updateForm({ displayName: event.target.value })
              }
            />
            {formErrors.displayName ? (
              <FieldError
                testId="external-name-error"
                message={formErrors.displayName}
              />
            ) : null}
          </div>

          <div>
            <FieldLabel htmlFor="external-url">服务器地址</FieldLabel>
            <Input
              id="external-url"
              data-testid="external-url-input"
              value={form.endpoint}
              disabled={isOAuth}
              status={formErrors.endpoint ? "error" : undefined}
              onChange={(event) =>
                updateForm({ endpoint: event.target.value })
              }
            />
            {formErrors.endpoint ? (
              <FieldError
                testId="external-url-error"
                message={formErrors.endpoint}
              />
            ) : null}
          </div>

          <div>
            <FieldLabel htmlFor="external-auth">认证方式</FieldLabel>
            <Select<McpAuthType>
              id="external-auth"
              data-testid="external-auth-select"
              className="w-full"
              value={form.authType}
              disabled={isOAuth}
              options={authOptions}
              onChange={(value) =>
                updateForm({ authType: value, bearerToken: "" })
              }
            />
            {isOAuth ? (
              <span
                data-testid="external-oauth-edit-hint"
                className="mt-1 block text-xs"
                style={{ color: "var(--text-secondary)" }}
              >
                OAuth 服务仅支持修改服务名称；如需更换地址或认证方式，请删除后重新添加。
              </span>
            ) : null}
          </div>

          {form.authType === "bearer" ? (
            <div>
              <FieldLabel htmlFor="external-bearer">Bearer Token</FieldLabel>
              <Input.Password
                id="external-bearer"
                data-testid="external-bearer-input"
                placeholder={
                  credentialRequired
                    ? "请输入 Bearer Token"
                    : "留空表示保留当前 Token"
                }
                value={form.bearerToken}
                status={formErrors.bearerToken ? "error" : undefined}
                onChange={(event) =>
                  updateForm({ bearerToken: event.target.value })
                }
              />
              {formErrors.bearerToken ? (
                <FieldError
                  testId="external-bearer-error"
                  message={formErrors.bearerToken}
                />
              ) : null}
            </div>
          ) : null}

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
                  data-testid="external-header-add"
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
                      data-testid={`external-header-name-${index}`}
                      placeholder="X-Api-Key"
                      value={row.name}
                      onChange={(event) =>
                        updateHeader(index, { name: event.target.value })
                      }
                      className="min-w-32 flex-1"
                    />
                    <Input.Password
                      aria-label={`Header 值 ${index + 1}`}
                      data-testid={`external-header-value-${index}`}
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
                      data-testid={`external-header-remove-${index}`}
                      onClick={() => removeHeaderRow(index)}
                      icon={<Trash2 size={14} aria-hidden="true" />}
                    />
                  </div>
                ))}
              </div>
              {formErrors.headers ? (
                <FieldError
                  testId="external-headers-error"
                  message={formErrors.headers}
                />
              ) : null}
            </div>
          ) : null}

          <div className="flex flex-wrap items-center justify-between gap-2">
            <span
              className="text-sm font-medium"
              style={{ color: token.colorTextSecondary }}
            >
              启用服务
            </span>
            <Switch
              data-testid="external-enabled-switch"
              checked={enabled}
              onChange={setEnabled}
            />
          </div>

          <div className="max-w-52">
            <p
              className="m-0 text-xs"
              style={{ color: token.colorTextTertiary }}
            >
              超时时间在添加时设置，如需调整可删除后重新添加。
            </p>
          </div>
        </div>

        <div
          className="mt-6 flex flex-wrap items-center justify-end gap-2 border-t pt-4"
          style={{ borderColor: "var(--border-subtle)" }}
        >
          <Button
            data-testid="external-cancel-edit-footer"
            onClick={cancelEditing}
          >
            取消
          </Button>
          <Button
            type="primary"
            data-testid="external-save-button"
            loading={saving}
            onClick={handleSave}
          >
            保存
          </Button>
        </div>
      </ConsoleCard>
    </section>
  );
}
