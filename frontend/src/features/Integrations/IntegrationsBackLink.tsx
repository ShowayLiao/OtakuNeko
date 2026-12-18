"use client";

import Link from "next/link";
import type { MouseEvent } from "react";
import { ArrowLeft } from "lucide-react";

/**
 * 「插件与 MCP」页面内部的返回入口。
 *
 * 壳层的 ConsolePageHeader 只接受 href/label，无法给返回链接附加
 * data-testid，因此这里沿用相同的视觉样式单独实现。
 */
export interface IntegrationsBackLinkProps {
  href: string;
  label: string;
  testId?: string;
  onClick?: (event: MouseEvent<HTMLAnchorElement>) => void;
}

export function IntegrationsBackLink({
  href,
  label,
  testId,
  onClick,
}: IntegrationsBackLinkProps) {
  return (
    <Link
      href={href}
      data-testid={testId}
      onClick={onClick}
      className="mb-4 inline-flex min-h-9 items-center gap-1.5 rounded-lg pr-2 text-sm transition-colors hover:bg-[var(--surface-hover)] hover:underline focus-visible:outline-2 focus-visible:outline-offset-2"
      style={{ color: "var(--text-secondary)" }}
    >
      <ArrowLeft size={16} aria-hidden="true" />
      <span>{label}</span>
    </Link>
  );
}
