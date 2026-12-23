export type ProcessNodeType = "thought" | "tool_call";
export type ProcessNodeStatus =
  | "pending"
  | "success"
  | "error"
  | "interrupted"
  | "denied"
  | "cancelled"
  | "timeout";

export interface ProcessNode {
  id: string;
  stepNumber: number;
  type: ProcessNodeType;
  status: ProcessNodeStatus;
  title: string;
  duration?: number;
  details?: unknown;
  output?: unknown;
  errorCode?: string;
  name?: string;
  reason?: string;
}

export type MessageStatus =
  | "thinking"
  | "generating"
  | "recovering"
  | "completed"
  | "failed"
  | "cancelled"
  | "timeout"
  | "error";

export type RunTerminalStatus = "succeeded" | "failed" | "cancelled" | "timeout";

export type RunView = {
  runId: string | null;
  lastSequence: number;
  durable: boolean | null;
  phase:
    | "thinking"
    | "executing"
    | "responding"
    | "recovering"
    | "completed"
    | "failed"
    | "cancelled"
    | "timeout";
  terminalStatus: RunTerminalStatus | null;
  /** The Run is parked until a manual reconciliation resumes it. */
  waitingReconciliation?: boolean;
  /** The Run is parked awaiting explicit user approval of a tool call. */
  waitingApproval?: boolean;
  /** The Run is parked awaiting the user's answer to a pending question. */
  waitingInput?: boolean;
  errorCode?: string | null;
  safeErrorCode?: string | null;
  budgetDimension?: "steps" | "model_calls" | "tool_calls" | null;
  connectionStatus?: "connected" | "connecting" | "disconnected";
  cancelling?: boolean;
};
