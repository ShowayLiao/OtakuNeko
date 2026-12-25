"use client";

import { useCallback, useEffect, useRef, type ReactNode } from "react";
import { usePathname, useRouter } from "next/navigation";
import { rememberChatSessionId } from "@/components/chat/sessionResume";
import { useChatNavigation } from "@/features/ChatNavigation";
import { handleChatApplicationEvent } from "@/features/Notifications/chatNotificationPolicy";
import { NotificationToastBridge } from "@/features/Notifications/NotificationToastBridge";
import { notificationService } from "@/features/Notifications/notificationService";
import {
  agentClient,
  type AgentActiveRun,
  type AgentApplicationEvent,
  type AgentEventsSnapshot,
  type AgentSessionActivity,
} from "@/services/agent/client";
import { useAuthStore } from "@/stores/useAuthStore";
import { useConnectionStore } from "@/stores/useConnectionStore";
import useRunExecutionStore, {
  TERMINAL_RUN_STATUSES,
  type RunExecutionStatus,
  type SessionActivityMeta,
} from "@/stores/useRunExecutionStore";
import {
  CHAT_RESULT_READABLE_EVENT,
  sessionMetaFromActivity,
  statusIsActive,
  toExecutionStatus,
  type ChatResultReadableDetail,
} from "./projection";

export { CHAT_RESULT_READABLE_EVENT, sessionMetaFromActivity, toExecutionStatus };
export type { ChatResultReadableDetail };

const RECONCILE_INTERVAL_MS = 60_000;
const STREAM_RETRY_MS = 1_000;
const MAX_RECONCILE_RUNS = 100;

function isChatPath(pathname: string | null): boolean {
  return pathname === "/" || (pathname?.includes("/chat") ?? false);
}

function applyRunProjection(run: AgentActiveRun, claimActive = true): void {
  const status = toExecutionStatus(run.status);
  if (status === null) return;
  useRunExecutionStore.getState().applyRunObservation({
    runId: run.run_id,
    sessionId: run.session_id,
    status,
    stateVersion: run.state_version,
    durableSequence: run.last_durable_sequence,
    errorMessage: run.safe_error_code ?? null,
    claimActive,
  });
}

function applySnapshot(snapshot: AgentEventsSnapshot): void {
  const store = useRunExecutionStore.getState();
  // Live pointers and terminal convergence are applied first; the server's
  // Session activity projection is authoritative and is written last so stale
  // Run observations cannot overwrite a newer pointer or read watermark.
  for (const run of snapshot.active_runs) applyRunProjection(run);
  // Terminal Runs in the snapshot converge a page that was closed while they
  // finished, including their final error state.
  for (const item of snapshot.sessions) {
    const lastRun = item.last_run;
    if (!lastRun || statusIsActive(lastRun.status)) continue;
    const status = toExecutionStatus(lastRun.status);
    if (status === null) continue;
    store.applyRunObservation({
      runId: lastRun.run_id,
      sessionId: item.session_id,
      status,
      stateVersion: lastRun.state_version,
      durableSequence: lastRun.last_durable_sequence,
      errorMessage: lastRun.safe_error_code ?? null,
      claimActive: false,
    });
  }
  store.replaceSessionMeta(snapshot.sessions.map(sessionMetaFromActivity));
}

/**
 * Initial-state recovery and low-frequency consistency check: it never infers a
 * terminal state from absence in the active list. A Run that disappeared is
 * queried for its authoritative status instead.
 */
async function reconcileOnce(signal: AbortSignal): Promise<number> {
  const snapshot = await agentClient.getEventsSnapshot(signal);
  applySnapshot(snapshot);

  const store = useRunExecutionStore.getState();
  const activeIds = new Set(snapshot.active_runs.map((run) => run.run_id));
  const missing = [...store.runs.values()]
    .filter((run) => !TERMINAL_RUN_STATUSES.has(run.status) && !activeIds.has(run.runId))
    .map((run) => run.runId)
    .slice(0, MAX_RECONCILE_RUNS);
  if (missing.length > 0) {
    const statuses = await agentClient.getRunStatuses(missing, signal);
    // Status reconciliation is a stale-arbitration path: it may refresh an
    // existing Run, but it must never take a free Session pointer.
    for (const run of statuses) applyRunProjection(run, false);
    // A Run the server did not return is left untouched: neither the active
    // list nor the status response is allowed to fabricate a terminal state.
  }
  return snapshot.cursor;
}

function sleep(milliseconds: number, signal: AbortSignal): Promise<void> {
  if (signal.aborted) return Promise.resolve();
  return new Promise((resolve) => {
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", onAbort);
      resolve();
    }, milliseconds);
    const onAbort = () => {
      clearTimeout(timer);
      resolve();
    };
    signal.addEventListener("abort", onAbort, { once: true });
  });
}

/**
 * Application-level global event client.
 *
 * It owns exactly one global connection for this browser tab, independent of
 * the current Session, of whether the Chat page is mounted and of the per-Run
 * SSE stream used for the currently visible Run's detailed content.
 */
export function GlobalEventsProvider({ children }: { children: ReactNode }) {
  const identityEpoch = useAuthStore((state) => state.identityEpoch);
  const authStatus = useAuthStore((state) => state.status);
  const pathname = usePathname();
  const router = useRouter();
  const { openSession } = useChatNavigation();

  const pathnameRef = useRef(pathname);
  const openSessionRef = useRef(openSession);
  const routerRef = useRef(router);
  const epochRef = useRef(identityEpoch);

  // The stream loop outlives individual renders; refs keep its callbacks on the
  // latest props without restarting the connection.
  useEffect(() => {
    pathnameRef.current = pathname;
    openSessionRef.current = openSession;
    routerRef.current = router;
    epochRef.current = identityEpoch;
  }, [identityEpoch, openSession, pathname, router]);

  useEffect(() => {
    notificationService.setIdentityEpoch(identityEpoch);
  }, [identityEpoch]);

  const handleOpenSession = useCallback((sessionId: string) => {
    if (openSessionRef.current(sessionId)) return;
    // Not on the Chat page: route there and let it restore the target Session.
    rememberChatSessionId(sessionId);
    routerRef.current.push("/");
  }, []);

  useEffect(() => {
    // Anonymous visitors have no application events to recover. Starting the
    // stream here caused a continuous snapshot/watch 401 loop. The cleanup
    // below aborts the old subscription on logout or expiry; a later login
    // starts a fresh stream for the new identity epoch.
    if (authStatus !== "authenticated") return;
    const controller = new AbortController();
    const signal = controller.signal;
    let disposed = false;

    const isViewing = (sessionId: string | null): boolean => {
      const store = useRunExecutionStore.getState();
      return (
        sessionId !== null &&
        store.activeSessionId === sessionId &&
        isChatPath(pathnameRef.current) &&
        (typeof document === "undefined" ||
          document.visibilityState === "visible")
      );
    };

    const handleEvent = (event: AgentApplicationEvent) => {
      const store = useRunExecutionStore.getState();
      const sessionId =
        event.session_id ??
        (typeof event.payload.session_id === "string"
          ? event.payload.session_id
          : null);
      const runId =
        typeof event.payload.run_id === "string" ? event.payload.run_id : null;
      if (runId === null) return;

      if (event.event_type === "run.state") {
        const status = toExecutionStatus(String(event.payload.status ?? ""));
        if (status === null || sessionId === null) return;
        const stateVersion = Number(event.payload.state_version);
        const durableSequence = Number(event.payload.last_durable_sequence);
        store.applyRunObservation({
          runId,
          sessionId,
          status,
          stateVersion: Number.isInteger(stateVersion) ? stateVersion : 0,
          durableSequence: Number.isInteger(durableSequence)
            ? durableSequence
            : 0,
          errorMessage:
            typeof event.payload.error_code === "string"
              ? event.payload.error_code
              : null,
        });
      } else if (event.event_type === "run.result_readable") {
        const position = Number(event.payload.position);
        if (sessionId === null || !Number.isInteger(position) || position <= 0)
          return;
        store.applyResultReadable({ sessionId, runId, position });
        if (isViewing(sessionId)) {
          // The page is already showing this Session: reload the now-readable
          // result and acknowledge the read position only on load success.
          window.dispatchEvent(
            new CustomEvent<ChatResultReadableDetail>(
              CHAT_RESULT_READABLE_EVENT,
              { detail: { sessionId, runId, position } },
            ),
          );
        }
      } else {
        return;
      }

      // Notification policy is evaluated for every event, but never changes
      // whether the state above was applied.
      const current = useRunExecutionStore.getState();
      handleChatApplicationEvent(event, {
        identityEpoch: epochRef.current,
        activeSessionId: current.activeSessionId,
        chatPageVisible: isChatPath(pathnameRef.current),
        documentVisible:
          typeof document === "undefined" ||
          document.visibilityState === "visible",
        sessionTitle: (id) => {
          const meta = current.sessionMeta.get(id);
          return meta?.title ?? meta?.fallbackTitle ?? null;
        },
        openSession: handleOpenSession,
      });
    };

    // Highest global sequence this tab has already delivered or converged on.
    // It survives stream restarts so a transient reconnect resumes from the
    // last delivered event instead of skipping everything between the cursor
    // and the freshly fetched snapshot head.
    let lastCursor: number | null = null;

    const reconcile = async (): Promise<void> => {
      const head = await reconcileOnce(signal);
      lastCursor = Math.max(lastCursor ?? 0, head);
    };

    const ensureCursor = async (): Promise<number | null> => {
      if (lastCursor !== null) return lastCursor;
      await reconcile();
      return lastCursor;
    };

    const loop = async () => {
      while (!disposed && !signal.aborted) {
        let cursor: number;
        try {
          const ensured = await ensureCursor();
          if (ensured === null) {
            await sleep(STREAM_RETRY_MS, signal);
            continue;
          }
          cursor = ensured;
        } catch {
          if (disposed || signal.aborted) return;
          await sleep(STREAM_RETRY_MS, signal);
          continue;
        }
        if (disposed || signal.aborted) return;
        try {
          await agentClient.watchApplicationEvents({
            after: cursor,
            signal,
            onEvent: handleEvent,
            onCursor: (next) => {
              lastCursor = Math.max(lastCursor ?? 0, next);
            },
            // A cursor the server no longer retains (or a reset journal) cannot
            // be resumed: drop it and rebuild from a snapshot next iteration.
            onSnapshotRequired: () => {
              lastCursor = null;
            },
          });
        } catch {
          if (disposed || signal.aborted) return;
        }
        if (disposed || signal.aborted) return;
        await sleep(STREAM_RETRY_MS, signal);
      }
    };

    void loop();

    // Recovery: a new backend instance or a reconnected transport may have
    // missed events, so reconcile immediately instead of waiting for the timer.
    const unsubscribeConnection = useConnectionStore.subscribe(
      (state, previous) => {
        if (state.eventSeq === previous.eventSeq) return;
        if (
          state.event === "reconnected" ||
          state.event === "backend_restarted" ||
          state.event === "backend_changed"
        ) {
          void reconcile().catch(() => undefined);
        }
      },
    );

    const timer = window.setInterval(() => {
      void reconcile().catch(() => undefined);
    }, RECONCILE_INTERVAL_MS);

    return () => {
      disposed = true;
      controller.abort();
      unsubscribeConnection();
      window.clearInterval(timer);
    };
  }, [authStatus, handleOpenSession, identityEpoch]);

  return (
    <>
      {children}
      <NotificationToastBridge
        identityEpoch={identityEpoch}
        onOpenSession={handleOpenSession}
      />
    </>
  );
}
