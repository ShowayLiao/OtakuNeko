"use client";

import { LoaderCircle, RotateCcw } from "lucide-react";
import { runFailureMessage } from "@/lib/runFailure";
import { ChatErrorNotice } from "./ChatErrorNotice";

interface FinalAnswerBlockProps {
  isStreaming: boolean;
  hasContent: boolean;
  terminalStatus?: "succeeded" | "failed" | "cancelled" | "timeout" | null;
  /** Masked backend error code of the failed Run (e.g. budget_exhausted). */
  safeErrorCode?: string | null;
  /** Budget that ran out, when the backend reports one. */
  budgetDimension?: "steps" | "model_calls" | "tool_calls" | null;
  recovering?: boolean;
  /**
   * Resend the failed Run's original request as a new Run. Only supplied for a
   * Run the backend has already terminated, never as an invented recovery.
   */
  onRetry?: () => void;
  /** The retried Run is being accepted; the button must not fire twice. */
  retryPending?: boolean;
  children: React.ReactNode;
}

function terminalNotice(
  terminalStatus: FinalAnswerBlockProps["terminalStatus"],
  hasContent: boolean,
  safeErrorCode: string | null | undefined,
  budgetDimension: "steps" | "model_calls" | "tool_calls" | null | undefined,
): string {
  if (terminalStatus === "failed") {
    // A retained partial answer is labeled as partial; a Run without an answer
    // explains the mapped backend reason instead of a bare "failed".
    return hasContent
      ? "运行失败，以下是已生成的部分答复。"
      : runFailureMessage(safeErrorCode, budgetDimension);
  }
  if (terminalStatus === "cancelled") {
    return hasContent ? "运行已取消，以下是已生成的部分答复。" : "运行已取消。";
  }
  if (terminalStatus === "timeout") {
    return hasContent ? "运行超时，以下是已生成的部分答复。" : "运行超时。";
  }
  return "";
}

export default function FinalAnswerBlock({
  isStreaming,
  hasContent,
  terminalStatus,
  safeErrorCode,
  budgetDimension,
  recovering = false,
  onRetry,
  retryPending = false,
  children,
}: FinalAnswerBlockProps) {
  if (!hasContent && !isStreaming && !terminalStatus && !recovering)
    return null;

  if (!hasContent && isStreaming && !terminalStatus && !recovering) return null;

  const notice = terminalNotice(
    terminalStatus,
    hasContent,
    safeErrorCode,
    budgetDimension,
  );
  const recoveryLabel = recovering ? "运行中断，正在重新连接。" : "";

  return (
    <div className="w-full">
      {notice && terminalStatus === "failed" ? (
        <ChatErrorNotice
          role="status"
          message={notice}
          code={safeErrorCode || "run_failed"}
          detail={budgetDimension ?? null}
          bottomMargin={hasContent}
        />
      ) : notice || recoveryLabel ? (
        <div
          role="status"
          className={`flex items-center gap-3 px-3.5 py-2.5 text-sm leading-6 font-normal text-[var(--ds-text-secondary)]${hasContent ? " mb-2" : ""}`}
          style={{
            borderRadius: "var(--ds-radius-lg)",
            background: "var(--ds-surface-track)",
          }}
        >
          <span>{notice || recoveryLabel}</span>
        </div>
      ) : null}
      {children}
      {onRetry && terminalStatus === "failed" && !isStreaming && (
        <button
          type="button"
          onClick={onRetry}
          disabled={retryPending}
          aria-busy={retryPending || undefined}
          className="mt-2 inline-flex h-7 items-center gap-1.5 rounded-[7px] border border-[var(--chat-border)] bg-transparent px-2.5 text-xs font-normal leading-none text-[var(--chat-text-secondary)] transition-colors hover:border-[var(--chat-text-tertiary)] hover:text-[var(--chat-text)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--chat-border)] disabled:cursor-not-allowed disabled:opacity-60 disabled:hover:border-[var(--chat-border)] disabled:hover:text-[var(--chat-text-secondary)]"
        >
          {retryPending ? (
            <LoaderCircle
              size={13}
              strokeWidth={1.5}
              className="animate-spin"
              aria-hidden
            />
          ) : (
            <RotateCcw size={13} strokeWidth={1.5} aria-hidden />
          )}
          {retryPending ? "正在重新尝试…" : "重新尝试"}
        </button>
      )}
    </div>
  );
}
