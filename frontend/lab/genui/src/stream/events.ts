/**
 * Local scripted stream: the L2 replacement for a model/SSE stream.
 *
 * A script is an ordered list of entries. `materializeStream` turns it into the
 * exact messages the reducer consumes (text delta, block payload, block-ready,
 * ignored/unknown event). The page re-plays these in order with local timers,
 * so nothing is fetched, no SSE/backend is involved, and the sequence is fully
 * deterministic and testable.
 */

export type StreamMessage =
  | { eventId: string; turnId: string; kind: "text"; text: string }
  | {
      eventId: string;
      turnId: string;
      kind: "block";
      blockId: string;
      payload: unknown;
    }
  | { eventId: string; turnId: string; kind: "block-ready"; blockId: string }
  | { eventId: string; kind: "ignored"; label: string };

export type StreamEntry =
  | { eventId: string; kind: "text"; text: string }
  | { eventId: string; kind: "block"; blockId: string; payload: unknown }
  | { eventId: string; kind: "block-ready"; blockId: string }
  | { eventId: string; kind: "ignored"; label: string };

export interface StreamScript {
  id: string;
  /** One answer = one assistant message; segments are appended in order. */
  answerId: string;
  /** Delay between events when auto-playing. */
  tickMs: number;
  entries: StreamEntry[];
}

const MAX_STREAM_EVENTS = 120;
const MAX_STREAM_TEXT = 4000;

export interface StreamScriptValidation {
  ok: boolean;
  errors: string[];
  messages: StreamMessage[];
}

/**
 * Validates script structure (unique event ids, block-ready refers to an earlier
 * block, payload size) and materialises reducer messages. Payload *content* is
 * intentionally not validated here — invalid specs must reach the renderer as
 * degraded blocks, exactly like a real stream would.
 */
export function validateStreamScript(script: StreamScript): StreamScriptValidation {
  const errors: string[] = [];
  const messages: StreamMessage[] = [];
  if (typeof script.answerId !== "string" || script.answerId.length === 0) {
    errors.push("script.answerId 必须是非空字符串");
  }
  if (!Array.isArray(script.entries) || script.entries.length === 0) {
    errors.push("script.entries 必须是非空数组");
    return { ok: false, errors, messages };
  }
  if (script.entries.length > MAX_STREAM_EVENTS) {
    errors.push(`脚本事件过多（${script.entries.length} > ${MAX_STREAM_EVENTS}）`);
  }
  const seenEventIds = new Set<string>();
  const seenBlockIds = new Set<string>();
  for (const [index, entry] of script.entries.entries()) {
    if (!entry || typeof entry.eventId !== "string" || entry.eventId.length === 0) {
      errors.push(`entries[${index}] 缺少 eventId`);
      continue;
    }
    if (seenEventIds.has(entry.eventId)) {
      errors.push(`entries[${index}] eventId 重复：${entry.eventId}`);
      continue;
    }
    seenEventIds.add(entry.eventId);
    switch (entry.kind) {
      case "text": {
        if (typeof entry.text !== "string" || entry.text.length === 0) {
          errors.push(`entries[${index}] 文本事件缺少 text`);
          continue;
        }
        if (entry.text.length > MAX_STREAM_TEXT) {
          errors.push(`entries[${index}] 文本事件超长（> ${MAX_STREAM_TEXT}）`);
          continue;
        }
        messages.push({
          eventId: entry.eventId,
          turnId: script.answerId,
          kind: "text",
          text: entry.text,
        });
        break;
      }
      case "block": {
        if (typeof entry.blockId !== "string" || entry.blockId.length === 0) {
          errors.push(`entries[${index}] block 事件缺少 blockId`);
          continue;
        }
        if (seenBlockIds.has(entry.blockId)) {
          errors.push(`entries[${index}] blockId 重复：${entry.blockId}`);
          continue;
        }
        seenBlockIds.add(entry.blockId);
        messages.push({
          eventId: entry.eventId,
          turnId: script.answerId,
          kind: "block",
          blockId: entry.blockId,
          payload: entry.payload,
        });
        break;
      }
      case "block-ready": {
        if (!seenBlockIds.has(entry.blockId)) {
          errors.push(`entries[${index}] block-ready 引用了尚未出现的 blockId：${entry.blockId}`);
          continue;
        }
        messages.push({
          eventId: entry.eventId,
          turnId: script.answerId,
          kind: "block-ready",
          blockId: entry.blockId,
        });
        break;
      }
      case "ignored": {
        messages.push({
          eventId: entry.eventId,
          kind: "ignored",
          label: typeof entry.label === "string" ? entry.label : "未知事件",
        });
        break;
      }
      default: {
        errors.push(`entries[${index}] 未知事件类型：${String((entry as { kind?: string }).kind)}`);
      }
    }
  }
  return { ok: errors.length === 0, errors, messages };
}

/** Convenience for the page: materialise and throw on an internal script bug. */
export function materializeStream(script: StreamScript): StreamMessage[] {
  const result = validateStreamScript(script);
  if (!result.ok) {
    throw new Error(`stream script 非法：${result.errors.join("；")}`);
  }
  return result.messages;
}
