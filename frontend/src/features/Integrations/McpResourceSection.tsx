"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Alert, Button, theme } from "antd";

import { MetaTag } from "@/components/ui/MetaList";
import {
  ConsoleCard,
  ConsoleEmptyHint,
} from "@/features/AIConsole/ConsolePage";
import {
  mcpService,
  type McpPageSectionView,
  type McpResourceItemView,
  type McpResourceListView,
} from "@/services/v2/mcp";

import { isInternalHref, resourceErrorCopy } from "./mcpDetailText";

function ResourceItem({ item }: { item: McpResourceItemView }) {
  const { token } = theme.useToken();
  const href = isInternalHref(item.href) ? item.href : null;
  const [hovered, setHovered] = useState(false);

  const body = (
    <ConsoleCard
      padding="sm"
      style={
        href
          ? {
              background: hovered
                ? "var(--surface-hover)"
                : "var(--surface-main)",
            }
          : undefined
      }
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span
              className="text-sm font-semibold"
              style={{ color: "var(--text-primary)" }}
            >
              {item.title}
            </span>
            {item.status ? (
              <MetaTag testId={`resource-status-${item.id}`}>
                {item.status}
              </MetaTag>
            ) : null}
          </div>
          {item.description ? (
            <p
              className="mt-1 text-[13px] leading-5"
              style={{ color: "var(--text-secondary)" }}
            >
              {item.description}
            </p>
          ) : null}
          {item.details.length > 0 ? (
            <dl className="m-0 mt-2 flex flex-col gap-1 text-xs">
              {item.details.map((detail) => (
                <div
                  key={`${detail.label}-${detail.value}`}
                  className="flex flex-wrap items-baseline justify-between gap-2"
                >
                  <dt style={{ color: token.colorTextTertiary }}>
                    {detail.label}
                  </dt>
                  <dd
                    className="m-0 break-all"
                    style={{ color: "var(--text-secondary)" }}
                  >
                    {detail.value}
                  </dd>
                </div>
              ))}
            </dl>
          ) : null}
          {href ? (
            <span
              className="mt-2 inline-block text-sm font-medium"
              style={{ color: token.colorPrimaryText }}
            >
              查看详情 →
            </span>
          ) : null}
        </div>
      </div>
    </ConsoleCard>
  );

  if (!href) {
    return <div data-testid={`resource-item-${item.id}`}>{body}</div>;
  }

  return (
    <Link
      href={href}
      data-testid={`resource-item-${item.id}`}
      className="block rounded-xl focus-visible:outline-2 focus-visible:outline-offset-2"
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
    >
      {body}
    </Link>
  );
}

/** `resource_list` 区块：独立请求后端资源目录，自带 loading / error / 空态。 */
export function McpResourceSection({
  serverId,
  section,
  refreshToken,
}: {
  serverId: string;
  section: McpPageSectionView;
  /** 目录刷新时递增，让已打开的页签也重新读取一次。 */
  refreshToken: number;
}) {
  const uri = section.resource_uri ?? null;
  const [resource, setResource] = useState<McpResourceListView | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const requestIdRef = useRef(0);

  const fetchResource = useCallback(
    (requestId: number) => {
      if (!uri) return;
      mcpService
        .readResource(serverId, uri)
        .then((value) => {
          if (requestIdRef.current !== requestId) return;
          setResource(value.resource);
          setError(null);
          setLoading(false);
        })
        .catch((error: unknown) => {
          if (requestIdRef.current !== requestId) return;
          setResource(null);
          setError(resourceErrorCopy(error));
          setLoading(false);
        });
    },
    [serverId, uri],
  );

  useEffect(() => {
    if (!uri) return;
    const requestId = ++requestIdRef.current;
    fetchResource(requestId);
    return () => {
      requestIdRef.current += 1;
    };
  }, [uri, reloadKey, refreshToken, fetchResource]);

  const retryResource = useCallback(() => {
    setLoading(true);
    setError(null);
    setReloadKey((key) => key + 1);
  }, []);

  if (!uri) {
    return (
      <Alert
        type="warning"
        showIcon
        data-testid="mcp-resource-error"
        message="该数据源未声明资源地址。"
      />
    );
  }
  if (loading) {
    return (
      <ConsoleEmptyHint testId="mcp-resource-loading">
        正在读取数据源…
      </ConsoleEmptyHint>
    );
  }
  if (error) {
    return (
      <Alert
        type="warning"
        showIcon
        data-testid="mcp-resource-error"
        message={error}
        action={
          <Button
            size="small"
            data-testid="mcp-resource-retry"
            onClick={retryResource}
          >
            重试
          </Button>
        }
      />
    );
  }
  const items = resource?.items ?? [];
  if (items.length === 0) {
    return (
      <ConsoleEmptyHint testId="mcp-resource-empty">
        暂无数据源。
      </ConsoleEmptyHint>
    );
  }
  return (
    <div className="flex flex-col gap-3">
      {items.map((item) => (
        <ResourceItem key={item.id} item={item} />
      ))}
    </div>
  );
}
