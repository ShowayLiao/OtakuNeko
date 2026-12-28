"use client";

import { useId, useState } from "react";
import { Button } from "antd";
import { ChevronRight } from "lucide-react";
import { NekoMascot } from "@/components/brand";
import type { AgentApprovalDetail } from "@/services/agent/client";
import { toolSummary } from "@/lib/activityTimeline";
import { safeExternalHost } from "@/lib/safeExternalLink";
import { InteractionPanel } from "./InteractionPanel";
import styles from "./ApprovalPanel.module.css";

export interface ApprovalPanelProps {
  approvalId: string;
  invocationId?: string | null;
  capabilityId?: string | null;
  actionId?: string | null;
  /** Authoritative detail projection; never fabricated by the client. */
  detail?: AgentApprovalDetail | null;
  /** Set only while the detail request is still in flight. */
  detailLoading?: boolean;
  submitting?: boolean;
  error?: string | null;
  /**
   * Deployment pricing facts for paid web retrieval. Display-only; only read
   * when the pending capability is "web-retrieval".
   */
  webRetrievalPricing?: {
    estimatedUnitPrice: string | null;
    maxCallsPerModelCall: number;
  } | null;
  onApprove: () => void;
  onReject: () => void;
}

const APPROVAL_STATUS_LABELS: Record<string, string> = {
  pending: "待批准",
  approved: "已允许",
  consumed: "已批准",
  granted: "已允许",
  authorized: "已允许",
  dispatched: "已外呼",
  executing: "已外呼",
  called: "已外呼",
  rejected: "本地拒绝",
  denied: "本地拒绝",
  expired: "已失效",
  revoked: "已失效",
  failed: "执行失败",
};

function approvalStatusLabel(status: string | null | undefined): string {
  if (!status) return "待批准";
  return APPROVAL_STATUS_LABELS[status] ?? "未知";
}

/** Arg keys that must never be echoed into an approval card. */
const SENSITIVE_ARG_PATTERN =
  /(api[_-]?key|token|secret|password|passwd|credential|authorization|bearer|session)/i;

function redactArguments(
  entries: [string, unknown][],
): [string, unknown][] {
  return entries.map(([key, value]) => [
    key,
    SENSITIVE_ARG_PATTERN.test(key) ? "［已隐藏］" : value,
  ]);
}

function redactRecord(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(redactRecord);
  if (value && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value as Record<string, unknown>).map(([key, item]) => [
        key,
        SENSITIVE_ARG_PATTERN.test(key) ? "［已隐藏］" : redactRecord(item),
      ]),
    );
  }
  return value;
}

const formatValue = (value: unknown): string => {
  if (value === null || value === undefined) return "—";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  try {
    return JSON.stringify(value);
  } catch {
    return "—";
  }
};

const REVIEW_OUTCOME_LABELS: Record<string, string> = {
  escalated: "自动审批未通过",
  unavailable: "自动审批不可用，已转为人工审批",
  failed: "自动审批调用失败，已转为人工审批",
  timed_out: "自动审批超时，已转为人工审批",
  budget_exhausted: "自动审批预算不足，已转为人工审批",
};

/**
 * Approval card. Content is driven by the public approval-detail projection:
 * tool identity, redacted display arguments, optional structured change
 * preview and the real automatic-review outcome/reason. When the backend does
 * not expose a field, the panel falls back to the generic identity instead of
 * inventing values.
 */
export const ApprovalPanel = ({
  approvalId,
  invocationId,
  capabilityId,
  actionId,
  detail,
  detailLoading = false,
  submitting = false,
  error,
  webRetrievalPricing,
  onApprove,
  onReject,
}: ApprovalPanelProps) => {
  const [detailsOpen, setDetailsOpen] = useState(false);
  const detailsId = useId();
  const resolvedCapabilityId = detail?.capability_id ?? capabilityId ?? null;
  const resolvedActionId = detail?.action_id ?? actionId ?? null;
  const resolvedInvocationId = detail?.invocation_id ?? invocationId ?? null;
  const toolName =
    typeof resolvedCapabilityId === "string" && resolvedCapabilityId.length > 0
      ? toolSummary(resolvedCapabilityId)
      : "工具调用";
  const reason = detail?.review?.reason ?? null;
  const reviewOutcome = detail?.review?.outcome ?? null;
  const reviewTitle = reviewOutcome ? REVIEW_OUTCOME_LABELS[reviewOutcome] : null;
  const changePreview = detail?.change_preview?.items ?? [];
  const argumentsEntries = detail ? Object.entries(detail.display_arguments) : [];
  const scopes = detail?.available_authorization_scopes ?? ["once"];
  // Paid web retrieval gets a dedicated summary; its query/url would otherwise
  // repeat in the generic argument list.
  const isWebRetrieval = resolvedCapabilityId === "web-retrieval";
  const webRetrievalQuery = isWebRetrieval
    ? detail?.display_arguments.query
    : undefined;
  const webRetrievalUrl = isWebRetrieval
    ? detail?.display_arguments.url
    : undefined;
  const rawVisibleArguments = isWebRetrieval
    ? argumentsEntries.filter(
        ([key]) => key !== "query" && key !== "url" && key !== "remaining_calls",
      )
    : argumentsEntries;
  const visibleArguments = redactArguments(rawVisibleArguments);
  const webRetrievalAction =
    typeof resolvedActionId === "string" ? resolvedActionId.toLowerCase() : "";
  const webRetrievalOperation = isWebRetrieval
    ? webRetrievalAction.includes("fetch")
      ? "网页读取（Fetch）"
      : webRetrievalAction.includes("search")
        ? "搜索（Search）"
        : "检索调用"
    : null;
  const webRetrievalSite =
    typeof webRetrievalUrl === "string" ? safeExternalHost(webRetrievalUrl) : null;
  // The server may include a verifiable remaining-call count in the approval
  // payload; surface it with its own label instead of leaking the snake_case
  // key into the generic argument list. Never invent it when absent.
  const webRetrievalRemainingCalls = isWebRetrieval
    ? detail?.display_arguments.remaining_calls
    : undefined;
  const remainingCallsLabel =
    typeof webRetrievalRemainingCalls === "number"
      ? `${webRetrievalRemainingCalls} 次`
      : typeof webRetrievalRemainingCalls === "string" &&
          webRetrievalRemainingCalls.trim() !== ""
        ? webRetrievalRemainingCalls
        : null;
  const quotaKnown =
    webRetrievalPricing?.maxCallsPerModelCall != null &&
    Number.isFinite(webRetrievalPricing.maxCallsPerModelCall);
  const statusLabel = approvalStatusLabel(detail?.status ?? null);

  return (
    <InteractionPanel
      ariaLabel="待审批操作"
      testId="approval-panel"
      busy={submitting}
      icon={<NekoMascot action="approval" play="still" size={36} decorative />}
      title="允许执行此操作？"
      footerLeft={
        <button
          type="button"
          className={styles.detailsToggle}
          aria-expanded={detailsOpen}
          aria-controls={detailsId}
          onClick={() => setDetailsOpen((open) => !open)}
        >
          <ChevronRight
            size={14}
            strokeWidth={2}
            aria-hidden="true"
            className={detailsOpen ? styles.chevronOpen : undefined}
          />
          <span>查看详情</span>
        </button>
      }
      footerRight={
        <>
          <Button
            className={styles.secondary}
            autoInsertSpace={false}
            disabled={submitting}
            onClick={onReject}
          >
            拒绝
          </Button>
          <Button
            type="primary"
            className={styles.primary}
            aria-label="允许本次操作"
            loading={submitting}
            disabled={submitting}
            onClick={onApprove}
          >
            允许本次操作
          </Button>
        </>
      }
    >
      <div className={styles.operation}>
        <div className={styles.operationHead}>
          <p className={styles.operationName}>{toolName}</p>
          <span
            className={styles.status}
            data-testid="approval-status"
            data-status={detail?.status ?? "pending"}
          >
            {statusLabel}
          </span>
        </div>
        {detail?.capability_description && (
          <p className={styles.operationMeta}>{detail.capability_description}</p>
        )}
        <p className={styles.operationMeta}>授权范围：本次工具调用</p>
        <p className={styles.operationMeta}>
          {isWebRetrieval
            ? "批准后 Agent 将继续执行该操作；拒绝则不会执行，也不会产生费用。"
            : "批准后 Agent 将继续执行该操作；拒绝则不会执行，Agent 会根据你的决定继续回复。"}
        </p>
      </div>
      {isWebRetrieval && (
        <div className={styles.webRetrieval} data-testid="web-retrieval-approval">
          <p className={styles.operationName}>付费网页检索</p>
          <dl className={styles.webRetrievalFacts}>
            <dt>本次操作</dt>
            <dd data-testid="web-retrieval-operation">{webRetrievalOperation}</dd>
            {webRetrievalQuery !== undefined && (
              <>
                <dt>搜索词</dt>
                <dd>{String(webRetrievalQuery)}</dd>
              </>
            )}
            {webRetrievalSite && (
              <>
                <dt>目标站点</dt>
                <dd>{webRetrievalSite}</dd>
              </>
            )}
            <dt>估算单价</dt>
            <dd>{webRetrievalPricing?.estimatedUnitPrice ?? "部署未公布"}</dd>
            <dt>单次模型调用的检索额度</dt>
            <dd data-testid="web-retrieval-quota">
              {quotaKnown
                ? `设置上限 ${webRetrievalPricing?.maxCallsPerModelCall} 次`
                : "审批载荷未提供额度字段，以服务端审批结果为准"}
            </dd>
            {remainingCallsLabel && (
              <>
                <dt>服务端剩余额度</dt>
                <dd data-testid="web-retrieval-remaining">
                  {remainingCallsLabel}
                </dd>
              </>
            )}
          </dl>
          <p className={styles.operationMeta}>
            允许后按部署配置调用 DeepSeek 付费检索；费用由上面的计费主体承担，
            实际费用以服务端账单为准。
          </p>
        </div>
      )}
      {changePreview.length > 0 && (
        <div className={styles.changePreview} data-testid="approval-change-preview">
          {changePreview.map((item) => (
            <div key={item.field} className={styles.changeRow}>
              <span className={styles.changeLabel}>{item.label ?? item.field}</span>
              <span className={styles.changeValue}>
                <span className={styles.changeBefore}>{formatValue(item.before)}</span>
                <span className={styles.changeArrow} aria-hidden="true">
                  →
                </span>
                <span className={styles.changeAfter}>{formatValue(item.after)}</span>
              </span>
            </div>
          ))}
        </div>
      )}
      {visibleArguments.length > 0 && changePreview.length === 0 && (
        <dl className={styles.arguments} data-testid="approval-arguments">
          {visibleArguments.map(([key, value]) => (
            <div key={key} className={styles.argumentRow}>
              <dt className={styles.argumentKey}>{key}</dt>
              <dd className={styles.argumentValue}>{formatValue(value)}</dd>
            </div>
          ))}
        </dl>
      )}
      {detailLoading && (
        <p className={styles.operationMeta} data-testid="approval-detail-loading">
          正在加载审批详情...
        </p>
      )}
      {(reviewTitle || reason) && (
        <div className={styles.review}>
          <p className={styles.reviewTitle}>{reviewTitle ?? "自动审批未通过"}</p>
          {reason && <p className={styles.reviewBody}>{reason}</p>}
        </div>
      )}
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
      {detailsOpen && (
        <dl className={styles.details} id={detailsId}>
          <dt>工具</dt>
          <dd>{resolvedCapabilityId ?? "未提供"}</dd>
          <dt>操作</dt>
          <dd>{resolvedActionId ?? "未提供"}</dd>
          <dt>审批 ID</dt>
          <dd>{approvalId}</dd>
          <dt>调用 ID</dt>
          <dd>{resolvedInvocationId ?? "未提供"}</dd>
          <dt>授权来源</dt>
          <dd>{detail ? "人工审批" : "等待审批详情"}</dd>
          <dt>授权范围</dt>
          <dd>{scopes.length === 1 ? "仅本次调用" : scopes.join("、")}</dd>
          <dt>请求时间</dt>
          <dd>{detail?.requested_at ?? "未提供"}</dd>
          <dt>过期时间</dt>
          <dd>{detail?.expires_at ?? "未提供"}</dd>
          <dt>原始参数</dt>
          <dd className={styles.detailsArguments}>
            {argumentsEntries.length > 0
              ? formatValue(redactRecord(detail?.display_arguments))
              : "后端未提供"}
          </dd>
        </dl>
      )}
    </InteractionPanel>
  );
};

export default ApprovalPanel;
