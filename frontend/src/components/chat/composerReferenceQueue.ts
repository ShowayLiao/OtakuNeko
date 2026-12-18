/**
 * 把选区引用（以及将来其他入口构造的引用）送进 Composer 的轻量桥。
 *
 * 与 MediaAssist/chatReference 相同策略：聊天页已挂载时通过事件立即追加；
 * 未挂载时先排队，Composer 挂载后消费一次，避免重复消费。
 */

import type { AgentReferenceItem } from "@/services/agent/client";
import type { ComposerReference } from "./references";

export const COMPOSER_REFERENCE_EVENT = "otakuneko:chat:composer-reference";

let queued: ComposerReference[] = [];

export function queueComposerReference(reference: ComposerReference): void {
  queued = [...queued, reference];
  if (typeof window === "undefined") return;
  window.dispatchEvent(
    new CustomEvent<ComposerReference>(COMPOSER_REFERENCE_EVENT, {
      detail: reference,
    }),
  );
}

export function consumeQueuedComposerReferences(): ComposerReference[] {
  const references = queued;
  queued = [];
  return references;
}

function isAgentReference(value: unknown): value is AgentReferenceItem {
  if (!value || typeof value !== "object") return false;
  const item = value as Partial<AgentReferenceItem> & { target?: unknown };
  return (
    typeof item.id === "string" &&
    (item.type === "media" ||
      item.type === "quote" ||
      item.type === "image" ||
      item.type === "file" ||
      item.type === "ui_selection") &&
    Boolean(item.target) &&
    typeof item.target === "object"
  );
}

/** 校验并归一化事件载荷；非法载荷直接丢弃。 */
export function readComposerReferenceEvent(event: Event): ComposerReference | null {
  const detail = (event as CustomEvent<ComposerReference>).detail;
  if (!isAgentReference(detail)) return null;
  return detail;
}
