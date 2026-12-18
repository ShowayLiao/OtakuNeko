"use client";

import { Input, InputNumber, Select, Switch, theme } from "antd";

import type { ProviderConfigurationField } from "@/services/v2/providers";

export type ConfigDraft = Record<string, unknown>;

/** 用后端当前值/默认值生成草稿；secret 字段永远留空表示「保持不变」。 */
export function initialDraft(
  schema: ProviderConfigurationField[],
  values: Record<string, unknown> | undefined,
): ConfigDraft {
  const draft: ConfigDraft = {};
  for (const field of schema) {
    if (field.type === "secret") {
      draft[field.key] = "";
      continue;
    }
    const current = values?.[field.key];
    if (current !== undefined) {
      draft[field.key] = current;
    } else if (field.default !== undefined) {
      draft[field.key] = field.default;
    } else if (field.type === "boolean") {
      draft[field.key] = false;
    } else if (field.type === "integer") {
      draft[field.key] = null;
    } else {
      draft[field.key] = "";
    }
  }
  return draft;
}

/** 提交体：空的普通字段传 null 表示「回到默认」，空 secret 表示「不修改」。 */
export function draftPayload(
  schema: ProviderConfigurationField[],
  draft: ConfigDraft,
): Record<string, unknown> {
  const payload: Record<string, unknown> = {};
  for (const field of schema) {
    const value = draft[field.key];
    if (field.type === "secret") {
      if (typeof value === "string" && value.trim() !== "") {
        payload[field.key] = value.trim();
      }
      continue;
    }
    payload[field.key] = value === "" ? null : value;
  }
  return payload;
}

/** 当前草稿相对后端值是否真的发生修改（决定是否显示保存/撤销）。 */
export function isDraftDirty(
  schema: ProviderConfigurationField[],
  draft: ConfigDraft,
  values: Record<string, unknown> | undefined,
): boolean {
  const base = initialDraft(schema, values);
  return schema.some((field) => draft[field.key] !== base[field.key]);
}

/**
 * 按后端 `configuration_schema` 渲染可编辑字段。
 * 数据源详情页共用同一份渲染，避免公开源与 Archive 的配置表单漂移。
 */
export function ProviderConfigurationForm({
  schema,
  draft,
  disabled,
  onChange,
}: {
  schema: ProviderConfigurationField[];
  draft: ConfigDraft;
  disabled?: boolean;
  onChange: (field: ProviderConfigurationField, value: unknown) => void;
}) {
  const { token } = theme.useToken();
  return (
    <div className="flex flex-col gap-3">
      {schema.map((field) => {
        const value = draft[field.key];
        const locked = field.locked === true;
        return (
          <div key={field.key} className="flex flex-col gap-1">
            <label
              htmlFor={`config-${field.key}`}
              className="text-xs"
              style={{ color: token.colorTextSecondary }}
            >
              {field.label || field.key}
              {field.required ? " *" : ""}
              {locked ? "（部署锁定）" : ""}
            </label>
            {field.type === "boolean" ? (
              <Switch
                id={`config-${field.key}`}
                checked={value === true}
                disabled={locked || disabled}
                data-testid={`data-source-config-${field.key}`}
                onChange={(checked) => onChange(field, checked)}
              />
            ) : field.type === "integer" ? (
              <InputNumber
                id={`config-${field.key}`}
                value={typeof value === "number" ? value : null}
                disabled={locked || disabled}
                min={field.minimum}
                max={field.maximum}
                data-testid={`data-source-config-${field.key}`}
                onChange={(next) => onChange(field, next ?? null)}
              />
            ) : field.type === "enum" ? (
              <Select
                id={`config-${field.key}`}
                value={typeof value === "string" && value !== "" ? value : undefined}
                disabled={locked || disabled}
                options={(field.choices ?? []).map((choice) => ({
                  value: choice,
                  label: choice,
                }))}
                data-testid={`data-source-config-${field.key}`}
                onChange={(next) => onChange(field, next)}
              />
            ) : field.type === "secret" ? (
              <Input.Password
                id={`config-${field.key}`}
                value={typeof value === "string" ? value : ""}
                disabled={locked || disabled}
                autoComplete="off"
                placeholder="留空表示保持不变"
                data-testid={`data-source-config-${field.key}`}
                onChange={(event) => onChange(field, event.target.value)}
              />
            ) : (
              <Input
                id={`config-${field.key}`}
                value={typeof value === "string" ? value : ""}
                disabled={locked || disabled}
                data-testid={`data-source-config-${field.key}`}
                onChange={(event) => onChange(field, event.target.value)}
              />
            )}
            {field.description ? (
              <span className="text-xs" style={{ color: token.colorTextTertiary }}>
                {field.description}
              </span>
            ) : null}
          </div>
        );
      })}
    </div>
  );
}
