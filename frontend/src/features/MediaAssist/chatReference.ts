/**
 * 作品引用从作品卡片/详情弹窗进入聊天输入框的桥。
 *
 * 发送链路携带结构化引用（`input: { text, references }`，见
 * `services/agent/client.ts`）。这里只把「可信媒体身份」交给输入框作为可移除
 * chip，不自动发送、不注入整段 JSON；发送时由聊天页把 chip 转成
 * `media` ReferenceItem（本地 catalog 优先，否则 external triple）。
 *
 * 另带一个「在新对话中讨论」意图：引用必须落在新会话，而不是用户上次停留的
 * 旧会话；聊天页挂载并完成身份水合后消费一次。
 */

/** 与 `components/chat/SearchBar` 的 `SearchResultItem` 结构兼容（少一个可选 catalogItem）。 */
export interface MediaChatReference {
  id: string;
  title: string;
  cover: string;
  score: number;
  tags: string[];
  hasCollection: boolean;
  source: string;
  sourceId: string | number;
  entityType?: string;
  /** 外部实体（无本地 media_id 时）转成 external 引用 triple 所需字段。 */
  provider?: string;
  externalId?: string;
}

export const MEDIA_REFERENCE_EVENT = "otakuneko:chat:media-reference";

let queued: MediaChatReference | null = null;

/** 排队一个作品引用；聊天页已挂载时通过事件立即贴到输入框。 */
export function queueMediaChatReference(reference: MediaChatReference): void {
  queued = reference;
  if (typeof window === "undefined") return;
  window.dispatchEvent(
    new CustomEvent<MediaChatReference>(MEDIA_REFERENCE_EVENT, {
      detail: reference,
    }),
  );
}

/** 读取并清空「聊天页未挂载时」排队的作品引用。 */
export function consumeQueuedMediaChatReference(): MediaChatReference | null {
  const reference = queued;
  queued = null;
  return reference;
}

let newChatIntent = false;

/** 排队「在新对话中讨论」意图；重复点击只保留一次。 */
export function queueNewChatIntent(): void {
  newChatIntent = true;
}

/** 聊天页消费该意图：代替恢复上次会话，直接新建一个空会话。 */
export function consumeNewChatIntent(): boolean {
  const intent = newChatIntent;
  newChatIntent = false;
  return intent;
}

let queuedPrompt: string | null = null;

/** 排队一段预填提问（作品点评/契合度分析/相似推荐），由输入框消费一次。 */
export function queueMediaChatPrompt(prompt: string): void {
  queuedPrompt = prompt;
}

/** 读取并清空预填提问；没有时返回 null。 */
export function consumeMediaChatPrompt(): string | null {
  const prompt = queuedPrompt;
  queuedPrompt = null;
  return prompt;
}

/** 校验并归一化事件载荷；只接受 id + title 为字符串的可信身份。 */
export function readMediaChatReferenceEvent(
  event: Event,
): MediaChatReference | null {
  const detail = (event as CustomEvent<Partial<MediaChatReference>>).detail;
  if (
    !detail ||
    typeof detail.id !== "string" ||
    typeof detail.title !== "string"
  )
    return null;
  return {
    id: detail.id,
    title: detail.title,
    cover: typeof detail.cover === "string" ? detail.cover : "",
    score: typeof detail.score === "number" ? detail.score : 0,
    tags: Array.isArray(detail.tags)
      ? detail.tags.filter((tag): tag is string => typeof tag === "string")
      : [],
    hasCollection: detail.hasCollection === true,
    source:
      typeof detail.source === "string" ? detail.source : "media-library",
    sourceId:
      typeof detail.sourceId === "string" || typeof detail.sourceId === "number"
        ? detail.sourceId
        : detail.id,
    entityType:
      typeof detail.entityType === "string" ? detail.entityType : undefined,
    provider:
      typeof detail.provider === "string" ? detail.provider : undefined,
    externalId:
      typeof detail.externalId === "string" ? detail.externalId : undefined,
  };
}
