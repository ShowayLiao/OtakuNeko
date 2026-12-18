/**
 * Generic application notification service.
 *
 * Business modules submit a `NotificationInput`; this service owns the queue,
 * the dedupe rules and the lifetime of the visible notifications. It knows
 * nothing about Chat, Runs or React component lifetimes, so other features can
 * reuse it without depending on the Chat page.
 */

export type NotificationSeverity = "success" | "info" | "warning" | "error";

export interface NotificationAction {
  label: string;
  /** Verifiable navigation target; validated again when the user clicks it. */
  sessionId?: string;
}

export interface NotificationInput {
  type: NotificationSeverity;
  title: string;
  description?: string;
  /** Emitting module, used for debugging and future per-source policy. */
  source: string;
  /** Stable semantic key: the same business fact never notifies twice. */
  dedupeKey: string;
  groupKey?: string;
  duration?: number;
  action?: NotificationAction;
}

export interface NotificationRecord extends NotificationInput {
  id: string;
  identityEpoch: number;
}

export interface NotificationHandle {
  close: () => void;
}

type Sink = (record: NotificationRecord) => NotificationHandle | null;

const MAX_VISIBLE = 3;
const MAX_PENDING = 3;
const SEEN_STORAGE_KEY = "otakuneko:notifications:seen";
const MAX_SEEN_KEYS = 200;
const CHANNEL_NAME = "otakuneko:notifications";

function readSeen(): Set<string> {
  try {
    const raw = window.sessionStorage.getItem(SEEN_STORAGE_KEY);
    if (!raw) return new Set();
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return new Set();
    return new Set(parsed.filter((item): item is string => typeof item === "string"));
  } catch {
    return new Set();
  }
}

function writeSeen(keys: Set<string>): void {
  try {
    const values = [...keys].slice(-MAX_SEEN_KEYS);
    window.sessionStorage.setItem(SEEN_STORAGE_KEY, JSON.stringify(values));
  } catch {
    // Notification dedupe degrades to in-memory only.
  }
}

class NotificationService {
  private sink: Sink | null = null;
  private active = new Map<string, NotificationHandle>();
  private pending: NotificationRecord[] = [];
  private seen = readSeen();
  private identityEpoch = 0;
  private channel: BroadcastChannel | null = null;
  private sequence = 0;

  setIdentityEpoch(epoch: number): void {
    if (epoch === this.identityEpoch) return;
    this.identityEpoch = epoch;
    this.reset();
  }

  /** Identity/backend-origin switch: old notifications must not survive. */
  reset(): void {
    for (const handle of this.active.values()) handle.close();
    this.active.clear();
    this.pending = [];
    this.seen.clear();
    writeSeen(this.seen);
  }

  setSink(sink: Sink | null): void {
    this.sink = sink;
  }

  /** Visible notification count; used by tests and diagnostics. */
  visibleCount(): number {
    return this.active.size;
  }

  notify(input: NotificationInput): void {
    const key = `${this.identityEpoch}:${input.dedupeKey}`;
    if (this.seen.has(key)) return;
    // A hidden tab must not claim the notification: it only records the
    // business fact as seen so a replay cannot notify twice, and it must not
    // broadcast "shown" (the foreground tab would suppress its own Toast).
    if (
      typeof document !== "undefined" &&
      document.visibilityState === "hidden"
    ) {
      this.seen.add(key);
      writeSeen(this.seen);
      return;
    }
    this.seen.add(key);
    writeSeen(this.seen);
    this.broadcast(key);

    const record: NotificationRecord = {
      ...input,
      id: `notification-${++this.sequence}`,
      identityEpoch: this.identityEpoch,
    };
    if (this.active.size >= MAX_VISIBLE) {
      this.pending.push(record);
      if (this.pending.length > MAX_PENDING) this.pending.shift();
      return;
    }
    this.show(record);
  }

  /** Called by the toast bridge when a notification is dismissed. */
  release(id: string): void {
    this.active.delete(id);
    const next = this.pending.shift();
    if (next) this.show(next);
  }

  private show(record: NotificationRecord): void {
    const sink = this.sink;
    if (!sink) {
      // No host mounted yet: keep the notification pending instead of losing
      // it, but never grow the queue without bound.
      this.pending.unshift(record);
      if (this.pending.length > MAX_PENDING) this.pending.pop();
      return;
    }
    const handle = sink(record);
    if (handle) this.active.set(record.id, handle);
  }

  private broadcast(key: string): void {
    try {
      this.channel ??= new BroadcastChannel(CHANNEL_NAME);
      this.channel.postMessage({ type: "shown", key });
    } catch {
      // BroadcastChannel is a best-effort duplicate-suppression optimisation.
    }
  }

  /** Another tab already showed this notification. */
  suppressFromOtherTab(key: string): void {
    if (this.seen.has(key)) return;
    this.seen.add(key);
    writeSeen(this.seen);
  }

  listenForOtherTabs(): void {
    try {
      this.channel ??= new BroadcastChannel(CHANNEL_NAME);
      this.channel.onmessage = (message: MessageEvent<unknown>) => {
        const data = message.data;
        if (
          typeof data === "object" &&
          data !== null &&
          (data as { type?: unknown }).type === "shown" &&
          typeof (data as { key?: unknown }).key === "string"
        ) {
          this.suppressFromOtherTab((data as { key: string }).key);
        }
      };
    } catch {
      // No cross-tab coordination available.
    }
  }
}

export const notificationService = new NotificationService();
