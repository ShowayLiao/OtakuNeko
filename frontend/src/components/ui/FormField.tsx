"use client";

import type { ReactNode } from "react";
import { theme } from "antd";

/**
 * F1 — 表单字段的标签与校验错误行（AntD Form 之外的轻量表单共用）。
 * 仅表现层：不读取表单状态、不发请求、不依赖 store 或权限。
 */
export interface FieldLabelProps {
  htmlFor: string;
  children: ReactNode;
}

export function FieldLabel({ htmlFor, children }: FieldLabelProps) {
  const { token } = theme.useToken();
  return (
    <label
      htmlFor={htmlFor}
      className="mb-1.5 block text-sm font-medium"
      style={{ color: token.colorTextSecondary }}
    >
      {children}
    </label>
  );
}

export interface FieldErrorProps {
  testId: string;
  message: ReactNode;
}

export function FieldError({ testId, message }: FieldErrorProps) {
  const { token } = theme.useToken();
  return (
    <p
      data-testid={testId}
      className="mt-1 text-xs"
      style={{ color: token.colorError }}
    >
      {message}
    </p>
  );
}
