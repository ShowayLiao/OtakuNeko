"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { App, Button, Space, Tag } from "antd";
import {
  CalendarPlus,
  ChevronRight,
  Compass,
  Heart,
  MessageSquare,
  MessageSquareText,
} from "lucide-react";

import { ExpandableText } from "@/components/media/ExpandableText";
import { AddToPlanDialog } from "@/features/MediaPlan/AddToPlanDialog";
import {
  mediaDisplayTitle,
  type MediaDisplayModel,
} from "@/services/media/displayModel";
import { closeMediaDetail } from "@/services/media/detailController";
import {
  mediaAssistClient,
  type MediaPreferenceMatchLevel,
  type MediaPreferenceOutput,
} from "@/services/agent/assist";
import { MediaAssistResultPanel } from "./MediaAssistResultPanel";
import { mediaAssistErrorMessage } from "./assistError";
import {
  queueMediaChatPrompt,
  queueMediaChatReference,
  queueNewChatIntent,
  type MediaChatReference,
} from "./chatReference";

export interface MediaAssistApi {
  /**
   * 把当前作品作为可移除引用放进**新对话**的聊天输入框（必要时路由到聊天页）。
   * 不自动发送、不创建 Run、不改动任何收藏/进度状态。
   */
  discuss(media: MediaDisplayModel): void;
  /**
   * 同 `discuss`，但额外预填一段提问（相似推荐等仍走聊天通道）。
   * 只复用 Agent 对话通道，不新增模型调用通道。
   */
  ask(media: MediaDisplayModel, prompt: string, notice: string): void;
}

/** 由可信 `MediaDisplayModel` 构造输入框引用，不使用本地猜测字段。 */
export function mediaChatReferenceOf(
  media: MediaDisplayModel,
): MediaChatReference {
  return {
    id: media.mediaId,
    title: mediaDisplayTitle(media),
    cover: media.coverUrl ?? "",
    score: media.communityRating?.score ?? 0,
    tags: [...media.metadata.genres],
    hasCollection: media.collection !== null,
    source: "media-library",
    sourceId: media.mediaId,
    entityType: media.entityKind,
  };
}

export function useMediaAssist(): MediaAssistApi {
  const router = useRouter();
  const { message } = App.useApp();

  const shareToNewChat = useCallback(
    (media: MediaDisplayModel, prompt: string | null, notice: string) => {
      const reference = mediaChatReferenceOf(media);
      // 详情弹窗是全局挂载的，路由切换不会让它消失，必须显式关闭；
      // 同时排队「新对话」意图，避免引用落进用户上次停留的会话。
      closeMediaDetail();
      queueNewChatIntent();
      // 提问先入队：聊天页已挂载时，引用事件会同步消费它。
      if (prompt) queueMediaChatPrompt(prompt);
      queueMediaChatReference(reference);
      if (
        typeof window !== "undefined" &&
        window.location.pathname !== "/"
      ) {
        router.push("/");
      }
      message.info(notice);
    },
    [message, router],
  );

  const discuss = useCallback(
    (media: MediaDisplayModel) => {
      shareToNewChat(
        media,
        null,
        `已将《${mediaDisplayTitle(media)}》作为引用放入新对话的输入框，可继续补充问题后再发送。`,
      );
    },
    [shareToNewChat],
  );

  const ask = useCallback(
    (media: MediaDisplayModel, prompt: string, notice: string) => {
      shareToNewChat(media, prompt, notice);
    },
    [shareToNewChat],
  );

  return useMemo(() => ({ discuss, ask }), [discuss, ask]);
}

/**
 * 详情顶部的常用操作：与 AI 讨论作品、加入观看计划。
 *
 * 「与 AI 讨论作品」= 引用入新对话输入框（Agent Run 模式）；
 * 「加入观看计划」= 真实写入观看计划。
 */
export function MediaAssistActions({
  media,
}: {
  media: MediaDisplayModel;
}) {
  const { discuss } = useMediaAssist();
  const [planOpen, setPlanOpen] = useState(false);

  return (
    <Space size={8} wrap>
      <Button
        icon={<MessageSquare size={16} />}
        onClick={() => discuss(media)}
      >
        与 AI 讨论作品
      </Button>
      <Button
        icon={<CalendarPlus size={16} />}
        onClick={() => setPlanOpen(true)}
      >
        加入观看计划
      </Button>
      <AddToPlanDialog
        open={planOpen}
        media={media}
        onClose={() => setPlanOpen(false)}
      />
    </Space>
  );
}

type InlineFeature = "review" | "preference";

type AssistShortcutId = InlineFeature | "similar";

interface AssistShortcut {
  id: AssistShortcutId;
  label: string;
  description: string;
  icon: typeof MessageSquareText;
}

/**
 * 概览底部的三个紧凑 AI 功能卡片。作品点评与契合度分析在弹窗内联完成
 * （单次 Infer 调用），相似推荐仍把结构化引用与提问放进新对话。
 */
const ASSIST_SHORTCUTS: readonly AssistShortcut[] = [
  {
    id: "review",
    label: "作品点评",
    description: "解读作品与角色",
    icon: MessageSquareText,
  },
  {
    id: "preference",
    label: "契合度分析",
    description: "分析与你的契合度",
    icon: Heart,
  },
  {
    id: "similar",
    label: "相似推荐",
    description: "发现更多喜欢的作品",
    icon: Compass,
  },
];

const SIMILAR_PROMPT = (title: string) =>
  `根据《${title}》，推荐几部我可能喜欢的相似作品，并说明推荐理由。`;

interface AssistState<T> {
  status: "idle" | "loading" | "error" | "success";
  error: string | null;
  result: T | null;
}

const INITIAL_REVIEW: AssistState<{ review: string }> = {
  status: "idle",
  error: null,
  result: null,
};

const INITIAL_PREFERENCE: AssistState<MediaPreferenceOutput> = {
  status: "idle",
  error: null,
  result: null,
};

const MATCH_LEVEL_LABELS: Record<MediaPreferenceMatchLevel, string> = {
  high: "高度契合",
  medium: "部分契合",
  low: "契合度较低",
};

const MATCH_LEVEL_TONES: Record<MediaPreferenceMatchLevel, string> = {
  high: "green",
  medium: "gold",
  low: "default",
};

function MediaPreferenceReport({ output }: { output: MediaPreferenceOutput }) {
  return (
    <div className="media-detail__assist-result">
      <div className="media-detail__assist-match">
        <Tag color={MATCH_LEVEL_TONES[output.match_level]} variant="filled">
          {MATCH_LEVEL_LABELS[output.match_level]}
        </Tag>
        <span className="media-detail__hint">
          {output.evidence_sufficiency === "sufficient"
            ? "基于足够的收藏与评价证据"
            : "证据有限，仅供参考"}
        </span>
      </div>
      <p className="media-detail__text">{output.summary}</p>
      {output.matched_preferences.length > 0 ? (
        <div className="media-detail__assist-section">
          <span className="media-detail__assist-section-title">契合点</span>
          <ul className="media-detail__assist-list">
            {output.matched_preferences.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {output.potential_mismatches.length > 0 ? (
        <div className="media-detail__assist-section">
          <span className="media-detail__assist-section-title">可能的差异</span>
          <ul className="media-detail__assist-list">
            {output.potential_mismatches.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}

/** 概览底部的 AI 作品助手入口（紧凑单行卡片，桌面端三列等宽）。 */
export function MediaAssistShortcuts({
  media,
  onFillReview,
}: {
  media: MediaDisplayModel;
  /** 把点评填入「我的评价」草稿；只改草稿，不自动保存。 */
  onFillReview: (review: string) => void;
}) {
  const { ask } = useMediaAssist();
  const title = mediaDisplayTitle(media);
  const [expanded, setExpanded] = useState<InlineFeature | null>(null);
  const [review, setReview] = useState<AssistState<{ review: string }>>(INITIAL_REVIEW);
  const [preference, setPreference] =
    useState<AssistState<MediaPreferenceOutput>>(INITIAL_PREFERENCE);
  const controllersRef = useRef<Record<InlineFeature, AbortController | null>>({
    review: null,
    preference: null,
  });
  const requestSeqRef = useRef<Record<InlineFeature, number>>({
    review: 0,
    preference: 0,
  });
  const mediaIdRef = useRef(media.mediaId);

  // 关闭弹窗或离开详情：终止仍在进行的模型调用。
  useEffect(() => {
    const controllers = controllersRef.current;
    return () => {
      controllers.review?.abort();
      controllers.preference?.abort();
    };
  }, []);

  // 切换作品：作废旧请求与旧结果，避免上一部作品的输出落到新作品上。
  useEffect(() => {
    mediaIdRef.current = media.mediaId;
    controllersRef.current.review?.abort();
    controllersRef.current.preference?.abort();
    requestSeqRef.current.review += 1;
    requestSeqRef.current.preference += 1;
    // 重置由 media.mediaId 派生出的 UI 状态，等价于 React 的 key 重置语义；
    // 该同步重置只在外部作品身份变化时发生，不影响渲染期状态一致性。
    /* eslint-disable react-hooks/set-state-in-effect */
    setExpanded(null);
    setReview(INITIAL_REVIEW);
    setPreference(INITIAL_PREFERENCE);
    /* eslint-enable react-hooks/set-state-in-effect */
  }, [media.mediaId]);

  const runFeature = useCallback(
    async (feature: InlineFeature) => {
      controllersRef.current[feature]?.abort();
      const controller = new AbortController();
      controllersRef.current[feature] = controller;
      const seq = (requestSeqRef.current[feature] += 1);
      const mediaId = media.mediaId;
      if (feature === "review") {
        setReview({ status: "loading", error: null, result: null });
      } else {
        setPreference({ status: "loading", error: null, result: null });
      }
      const isStale = () =>
        controller.signal.aborted ||
        requestSeqRef.current[feature] !== seq ||
        mediaIdRef.current !== mediaId;
      const isAbort = (error: unknown) =>
        error instanceof DOMException && error.name === "AbortError";
      try {
        if (feature === "review") {
          const inference = await mediaAssistClient.inferMediaReview(
            mediaId,
            undefined,
            { signal: controller.signal },
          );
          if (isStale()) return;
          setReview({
            status: "success",
            error: null,
            result: inference.output,
          });
        } else {
          const inference = await mediaAssistClient.analyzeMediaPreference(
            mediaId,
            { signal: controller.signal },
          );
          if (isStale()) return;
          setPreference({
            status: "success",
            error: null,
            result: inference.output,
          });
        }
      } catch (error) {
        if (isStale() || isAbort(error)) return;
        const message = mediaAssistErrorMessage(error);
        if (feature === "review") {
          setReview({ status: "error", error: message, result: null });
        } else {
          setPreference({ status: "error", error: message, result: null });
        }
      }
    },
    [media.mediaId],
  );

  const toggleFeature = (feature: InlineFeature) => {
    if (expanded === feature) {
      setExpanded(null);
      return;
    }
    setExpanded(feature);
    const state = feature === "review" ? review : preference;
    // 已有结果或正在生成时只展开面板，不重复消耗一次模型调用。
    if (state.status === "idle" || state.status === "error") {
      void runFeature(feature);
    }
  };

  const panelStatus = (state: AssistState<unknown>) =>
    state.status === "idle" ? "loading" : state.status;

  return (
    <div className="media-detail__assist-block">
      <div className="media-detail__assist" role="group" aria-label="AI 作品助手">
        {ASSIST_SHORTCUTS.map((shortcut) => {
          const Icon = shortcut.icon;
          const isInline = shortcut.id !== "similar";
          return (
            <button
              key={shortcut.id}
              type="button"
              className="media-detail__assist-action"
              title={shortcut.description}
              aria-label={`${shortcut.label}：${shortcut.description}`}
              aria-expanded={isInline ? expanded === shortcut.id : undefined}
              onClick={() => {
                if (shortcut.id === "similar") {
                  ask(media, SIMILAR_PROMPT(title), "已在新对话中准备「相似推荐」。");
                  return;
                }
                toggleFeature(shortcut.id);
              }}
            >
              <Icon size={16} aria-hidden="true" />
              <span className="media-detail__assist-action-label">
                {shortcut.label}
              </span>
              <ChevronRight
                size={14}
                className="media-detail__assist-action-arrow"
                aria-hidden="true"
              />
            </button>
          );
        })}
      </div>

      {expanded === "review" ? (
        <MediaAssistResultPanel
          title="作品点评"
          status={panelStatus(review)}
          errorMessage={review.error}
          onRetry={() => void runFeature("review")}
          onClose={() => setExpanded(null)}
        >
          {review.result ? (
            <div className="media-detail__assist-result">
              <ExpandableText text={review.result.review} lines={8} />
              <Button
                size="small"
                onClick={() => onFillReview(review.result?.review ?? "")}
              >
                填入我的评价
              </Button>
            </div>
          ) : null}
        </MediaAssistResultPanel>
      ) : null}

      {expanded === "preference" ? (
        <MediaAssistResultPanel
          title="契合度分析"
          status={panelStatus(preference)}
          errorMessage={preference.error}
          onRetry={() => void runFeature("preference")}
          onClose={() => setExpanded(null)}
        >
          {preference.result ? (
            <MediaPreferenceReport output={preference.result} />
          ) : null}
        </MediaAssistResultPanel>
      ) : null}
    </div>
  );
}
