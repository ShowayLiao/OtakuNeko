/**
 * Chat notification policy.
 *
 * The event transport (global Run state stream) is policy-free: it always
 * applies state. This module decides whether a given Run fact deserves a
 * notification, based on what the user is currently looking at.
 */
import type { AgentApplicationEvent } from "@/services/agent/client";
import { notificationService } from "./notificationService";

export interface ChatNotificationContext {
  identityEpoch: number;
  activeSessionId: string | null;
  /** True when the Chat page is the visible application page. */
  chatPageVisible: boolean;
  /** The browser tab is visible and focused enough to be "viewing". */
  documentVisible: boolean;
  sessionTitle: (sessionId: string) => string | null;
  openSession: (sessionId: string) => void;
}

function payloadString(
  payload: Record<string, unknown>,
  key: string,
): string | null {
  const value = payload[key];
  return typeof value === "string" && value ? value : null;
}

function sessionIdOf(event: AgentApplicationEvent): string | null {
  return (
    (typeof event.session_id === "string" && event.session_id) ||
    payloadString(event.payload, "session_id")
  );
}

function isViewingSession(
  context: ChatNotificationContext,
  sessionId: string | null,
): boolean {
  return (
    sessionId !== null &&
    context.chatPageVisible &&
    context.documentVisible &&
    context.activeSessionId === sessionId
  );
}

function titleOf(
  context: ChatNotificationContext,
  sessionId: string | null,
): string {
  if (sessionId === null) return "对话";
  return context.sessionTitle(sessionId) ?? "对话";
}

/** Apply the first Chat policy version to one global application event. */
export function handleChatApplicationEvent(
  event: AgentApplicationEvent,
  context: ChatNotificationContext,
): void {
  const sessionId = sessionIdOf(event);
  const runId = payloadString(event.payload, "run_id");
  if (runId === null) return;

  if (event.event_type === "run.state") {
    const status = payloadString(event.payload, "status");
    // A user-initiated cancellation is a deliberate action, not a failure: it
    // stays inside the Session instead of producing a notification.
    if (status !== "failed" && status !== "timed_out") return;
    if (isViewingSession(context, sessionId)) return;
    notificationService.notify({
      type: status === "timed_out" ? "warning" : "error",
      title: status === "timed_out" ? "回复超时" : "回复失败",
      description: titleOf(context, sessionId),
      source: "chat",
      dedupeKey: `${runId}:${status}`,
      groupKey: sessionId ?? undefined,
      duration: 5000,
      action: sessionId ? { label: "查看对话", sessionId } : undefined,
    });
    return;
  }

  if (event.event_type === "run.result_readable") {
    // A Run can finish while the user is looking at that Session; showing a
    // toast for content already on screen would be noise.
    if (isViewingSession(context, sessionId)) return;
    notificationService.notify({
      type: "success",
      title: "回复已完成",
      description: titleOf(context, sessionId),
      source: "chat",
      dedupeKey: `${runId}:succeeded`,
      groupKey: sessionId ?? undefined,
      duration: 5000,
      action: sessionId ? { label: "查看对话", sessionId } : undefined,
    });
  }
}

/** Used by the notification action to validate the target before navigating. */
export function openNotificationSession(
  context: Pick<ChatNotificationContext, "identityEpoch" | "openSession">,
  sessionId: string,
  expectedIdentityEpoch: number,
): void {
  // An old identity's notification must never open a page in a new identity.
  if (context.identityEpoch !== expectedIdentityEpoch) return;
  context.openSession(sessionId);
}
