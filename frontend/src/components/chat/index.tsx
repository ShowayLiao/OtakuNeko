"use client";

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type Dispatch,
  type SetStateAction,
} from "react";
import { Drawer } from "antd";
import { useRouter } from "next/navigation";
import { useAppTheme } from "@/components/providers/LobeProvider";
import { useChatNavigation } from "@/features/ChatNavigation";
import {
  CHAT_RESULT_READABLE_EVENT,
  sessionMetaFromActivity,
} from "@/features/GlobalEvents";
import { consumeNewChatIntent } from "@/features/MediaAssist/chatReference";
import { useAuthStore } from "@/stores/useAuthStore";
import { IDENTITY_CHANGED_EVENT } from "@/services/agent/identity";
import {
  agentModelTargetErrorMessage,
  resolveAgentModelTarget,
} from "@/services/agent/modelTarget";
import { useFeatureStore } from "@/stores/useFeatureStore";
import {
  ConversationalOnboarding,
  ONBOARDING_STEP_PLACEHOLDERS,
  type OnboardingLiveMessage,
} from "@/features/Onboarding/ConversationalOnboarding";
import { GuestWelcomeScreen } from "@/features/Onboarding/GuestWelcomeScreen";
import {
  GUIDE_EVENTS,
  isLegacyV1Suppressed,
  isTerminalV2StepStatus,
  isV2StepsComplete,
  resolveNextV2Step,
  useOnboardingStore,
} from "@/features/Onboarding/useOnboardingStore";
import type { OnboardingV2StepId } from "@/services/v2/types";
import {
  canForwardSettingsAiPatch,
  isSupportedSettingsCardTarget,
  SettingsCardHost,
  type SettingsCardHostHandle,
  type SupportedSettingsCardTargetId,
} from "./SettingsCardHost";
import {
  ChatDisclosureBanner,
  ChatDisclosureInlineCard,
  useChatDisclosure,
} from "./ChatDisclosure";
import { MANAGED_TRIAL_PROVIDER, useTrialStore } from "@/stores/useTrialStore";
import { useApiStore } from "@/store/useApiStore";
import {
  useChatModelStore,
  type ReasoningSelection,
} from "@/store/useChatModelStore";
import { ApiError } from "@/services/v2/http";
import { AskUserPanel } from "./AskUserPanel";
import { ApprovalPanel } from "./ApprovalPanel";
import { ChatErrorNotice, type ChatErrorFeedback } from "./ChatErrorNotice";
import type { TrialQuotaSummary } from "./RunUsageStatus";
import {
  ChatInput,
  type ChatDraftRestore,
  type WebRetrievalComposerState,
} from "./ChatInput";
import {
  InteractionSummary,
  type ResolvedInteraction,
} from "./InteractionSummary";
import MessageList from "./MessageList";
import {
  createFollowScrollWriter,
  resolveFollowAfterScroll,
} from "./followScroll";
import SessionPanel from "./SessionPanel";
import { queueComposerReference } from "./composerReferenceQueue";
import {
  referenceDisplayOf,
  toAgentReferences,
  type ComposerReference,
} from "./references";
import {
  chatDraftScope,
  clearChatDraftsForEpoch,
  migrateChatDraft,
  readChatSessionId,
  rememberChatSessionId,
} from "./sessionResume";
import type { Message, Session } from "@/stores/useChatStore";
import type { ResolvedRestrictedNavTarget } from "@/lib/navigation/restrictedTargets";
import useRunExecutionStore, {
  TERMINAL_RUN_STATUSES as RUN_EXECUTION_TERMINAL_STATUSES,
  type RunExecutionStatus,
  type SessionActivityMeta,
} from "@/stores/useRunExecutionStore";
import { useConnectionStore } from "@/stores/useConnectionStore";
import type { RunTerminalStatus, RunView } from "./chatDisplayTypes";
import {
  applyActivityEvent,
  toolSummary,
  type ChatActivity,
} from "@/lib/activityTimeline";
import {
  applyModelCallEvent,
  emptyRunUsage,
  type RunUsageSummary as RunUsageState,
} from "@/lib/agentRunUsage";
import { knownFailureMessage } from "@/lib/runFailure";
import { clearGenuiSelectionsForReferences } from "@/components/genui/cardState";
import { GENUI_COMPOSE_PROMPT } from "@/components/genui/prompt";
import {
  invalidateGenuiSupport,
  isGenuiCapabilityChangeError,
  resolveGenuiSupport,
} from "@/services/agent/genuiCapability";
import {
  agentClient,
  WEB_RETRIEVAL_UNAVAILABLE_REASON_LABELS,
  type AgentApprovalDetail,
  type AgentEventEnvelope,
  type AgentModelTarget,
  type AgentReferenceDisplayItem,
  type AgentReferenceItem,
  type AgentRunAccepted,
  type AgentRunStatus,
  type AgentSessionSummary,
  type PermissionMode,
  type PendingQuestionAnswer,
  type TranscriptEntry,
  type WebRetrievalConfig,
} from "@/services/agent/client";

const TERMINAL_STATUSES = new Set([
  "succeeded",
  "failed",
  "cancelled",
  "timed_out",
]);
const RECOVERABLE_STATUSES = new Set(["interrupted", "recovering"]);
// A decided interaction stays readable for a moment after the decision: the
// resumed Run can report its first activity within a few frames of the command
// returning, which used to erase the summary before it could be read.
const RESOLVED_INTERACTION_MIN_VISIBLE_MS = 2000;

// The execution store speaks the backend's RunStatus vocabulary; page-level
// statuses that are not Run execution statuses collapse onto their nearest
// projection without pretending a Run reached a terminal state.
function toRunExecutionStatus(status: string): RunExecutionStatus {
  if (
    status === "interrupted" ||
    status === "recovering" ||
    status === "waiting_child"
  ) {
    return "running";
  }
  return status as RunExecutionStatus;
}

function durableRunStatus(eventType: string): RunExecutionStatus | undefined {
  if (eventType === "run.completed") return "succeeded";
  if (eventType === "run.failed") return "failed";
  if (eventType === "run.cancelled") return "cancelled";
  return undefined;
}

function missingModelKeyMessage(provider: string): string {
  return `请先在 API 设置中填写 ${provider} 的 API Key。`;
}

function missingModelEndpointMessage(provider: string): string {
  return `请先在 API 设置中填写 ${provider} 的 Endpoint。`;
}

type ActiveRun = AgentRunStatus & { sessionId: string };
type IdentityRequest = {
  epoch: number;
  principalEpoch: number;
  controller: AbortController;
};
type SessionOperation = {
  identity: IdentityRequest;
  sessionId: string;
  runId?: string;
};

interface ActiveSettingsCardState {
  cardId: string;
  sessionId: string;
  targetId: SupportedSettingsCardTargetId;
  focusSection?: string | null;
  openedByRunId: string;
}

interface PendingSettingsAiPatch {
  sessionId: string;
  cardId: string;
  targetId: string;
  grantId: string;
  draftId: string;
  draftVersion: number;
  patch: Record<string, unknown>;
}

const SETTINGS_ACTION_CAPABILITIES = new Set([
  "settings.open",
  "settings.edit",
]);

function newId(): string {
  return globalThis.crypto.randomUUID();
}

function sessionView(summary: AgentSessionSummary): Session {
  const title = summary.title?.trim();
  const fallback = summary.fallback_title?.trim();
  // The sidebar shows the newest activity, not the Session creation time.
  const activityAt = summary.last_run?.updated_at ?? summary.created_at;
  return {
    id: summary.session_id,
    title: title || fallback || "新对话",
    updatedAt: activityAt ? new Date(activityAt) : null,
  };
}

type ProjectedTurn = {
  turnId: string;
  attemptNo: number;
  /** Entries of the latest attempt, in transcript order. */
  latestEntries: TranscriptEntry[];
  user: TranscriptEntry | null;
  assistant: TranscriptEntry | null;
  latestRunId: string;
};

// One logical turn per user request: retries append a new attempt but the chat
// shows the original user message and only the latest attempt's answer.
function transcriptTurns(entries: TranscriptEntry[]): ProjectedTurn[] {
  const byTurn = new Map<string, TranscriptEntry[]>();
  const order: string[] = [];
  for (const entry of entries) {
    const turnId = entry.turn_id || entry.run_id;
    const existing = byTurn.get(turnId);
    if (existing) {
      existing.push(entry);
    } else {
      byTurn.set(turnId, [entry]);
      order.push(turnId);
    }
  }
  const turns: ProjectedTurn[] = [];
  for (const turnId of order) {
    const turnEntries = byTurn.get(turnId) ?? [];
    const latestAttempt = Math.max(
      ...turnEntries.map((entry) => entry.attempt_no || 1),
    );
    const latest = turnEntries.filter(
      (entry) => (entry.attempt_no || 1) === latestAttempt,
    );
    const user = latest.find((entry) => entry.role === "user") ?? null;
    const latestRunId =
      user?.run_id ??
      latest.find((entry) => entry.role === "assistant")?.run_id ??
      turnId;
    turns.push({
      turnId,
      attemptNo: latestAttempt,
      latestEntries: latest,
      user,
      assistant: latest.find((entry) => entry.role === "assistant") ?? null,
      latestRunId,
    });
  }
  return turns;
}

/**
 * Map a transcript's negotiated interactive-output version to the renderer tag:
 * v3 gets the v3 renderer, v2 rich content gets the v2 renderer, v1 history
 * keeps the v1 renderer. Unknown/absent versions stay plain Markdown.
 */
function interactiveUiFromSpecVersion(
  specVersion: number | null | undefined,
): 1 | 2 | 3 | undefined {
  if (specVersion === null || specVersion === undefined) return undefined;
  if (specVersion === 3) return 3;
  if (specVersion === 2) return 2;
  if (specVersion === 1) return 1;
  return undefined;
}

function transcriptAssistantMessage(
  entry: TranscriptEntry,
  turnId: string,
  attemptNo: number,
): Message {
  const interactiveUi = interactiveUiFromSpecVersion(entry.genui?.spec_version);
  // Fail-closed receipt provenance for v3 ScheduleTimeline: only true when the
  // server projection explicitly verified every timeline block with zero downgrades.
  const richServerVerified =
    interactiveUi === 3 &&
    Array.isArray(entry.schedule_provenance) &&
    entry.schedule_provenance.length > 0 &&
    entry.schedule_provenance.every(
      (item) => item.server_verified === true && item.downgraded === false,
    );
  return {
    id: entry.entry_id,
    entryId: entry.entry_id,
    sourceVersion: entry.source_version ?? null,
    role: "assistant",
    content: entry.content,
    createdAt: null,
    runId: entry.run_id,
    turnId,
    attemptNo,
    activityTerminalStatus: null,
    citations: entry.citations,
    unresolvedCitationCount: entry.unresolved_citation_count ?? null,
    // GENUI: only answers whose Run negotiated the format are parsed/rendered;
    // historical/pre-capability answers keep the Markdown fast path.
    ...(interactiveUi === undefined ? {} : { interactiveUi }),
    ...(richServerVerified ? { richServerVerified: true } : {}),
  };
}

function transcriptMessages(entries: TranscriptEntry[]): Message[] {
  const messages: Message[] = [];
  for (const turn of transcriptTurns(entries)) {
    if (!turn.user) {
      // Legacy transcripts may not carry the user entry; keep their answers.
      for (const entry of turn.latestEntries) {
        if (entry.role === "assistant") {
          messages.push(
            transcriptAssistantMessage(entry, turn.turnId, turn.attemptNo),
          );
        }
      }
      continue;
    }
    messages.push({
      id: turn.user.entry_id,
      entryId: turn.user.entry_id,
      sourceVersion: turn.user.source_version ?? null,
      role: "user",
      content: turn.user.content,
      createdAt: null,
      runId: turn.user.run_id,
      turnId: turn.turnId,
      attemptNo: turn.attemptNo,
      // History refs render from the server display snapshot; the submitted
      // references only supply the target needed by "查看来源".
      extra:
        turn.user.display?.length || turn.user.references?.length
          ? {
              references: turn.user.references,
              referenceDisplay: turn.user.display,
            }
          : undefined,
    });
    messages.push(
      turn.assistant
        ? transcriptAssistantMessage(
            turn.assistant,
            turn.turnId,
            turn.attemptNo,
          )
        : {
            // A failed attempt persists no assistant entry; keep its placeholder
            // bound to the attempt so activity replay can report the failure.
            id: `assistant-${turn.latestRunId}`,
            role: "assistant",
            content: "",
            createdAt: null,
            runId: turn.latestRunId,
            turnId: turn.turnId,
            attemptNo: turn.attemptNo,
            activityTerminalStatus: null,
          },
    );
  }
  return messages;
}

function transcriptVisibleRunIds(entries: TranscriptEntry[]): Set<string> {
  const visible = new Set<string>();
  for (const message of transcriptMessages(entries)) {
    if (message.role === "assistant" && message.runId)
      visible.add(message.runId);
  }
  return visible;
}

function runView(
  run: ActiveRun,
  waitOverrides?: { waitingApproval?: boolean; waitingInput?: boolean },
): RunView {
  const terminalStatus: RunView["terminalStatus"] =
    run.status === "succeeded" ||
    run.status === "failed" ||
    run.status === "cancelled"
      ? run.status
      : run.status === "timed_out"
        ? "timeout"
        : null;
  const phase: RunView["phase"] =
    run.status === "recovering" || run.status === "interrupted"
      ? "recovering"
      : run.status === "failed"
        ? "failed"
        : run.status === "cancelled"
          ? "cancelled"
          : run.status === "timed_out"
            ? "timeout"
            : run.status === "succeeded"
              ? "completed"
              : run.status === "waiting_approval"
                ? "executing"
                : "thinking";
  return {
    runId: run.run_id,
    lastSequence: run.last_durable_sequence,
    durable: true,
    phase,
    terminalStatus,
    // The Run is parked until a resume reconciles the unknown tool result.
    waitingReconciliation: run.status === "waiting_reconciliation",
    waitingApproval:
      waitOverrides?.waitingApproval ?? run.status === "waiting_approval",
    waitingInput:
      waitOverrides?.waitingInput ?? run.status === "waiting_input",
    safeErrorCode: run.safe_error_code ?? null,
    budgetDimension: run.budget_dimension ?? null,
  };
}

function ensureTerminalAssistant(
  messages: Message[],
  run: ActiveRun,
): Message[] {
  if (!new Set(["failed", "cancelled", "timed_out"]).has(run.status))
    return messages;
  if (
    messages.some(
      (message) => message.role === "assistant" && message.runId === run.run_id,
    )
  ) {
    return messages;
  }
  return [
    ...messages,
    {
      id: `assistant-${run.run_id}`,
      runId: run.run_id,
      role: "assistant",
      content: "",
      createdAt: null,
      activityTerminalStatus: runTerminalStatus(run.status),
    },
  ];
}

/**
 * Transport failures that mean the live stream was interrupted (backend down,
 * proxy/gateway failure), not a rejected command or a caller-initiated abort.
 */
function isRecoverableStreamFailure(error: unknown): boolean {
  if (error instanceof TypeError) return true;
  if (error instanceof ApiError) return error.status >= 500;
  return false;
}

function safeErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 429 && error.code === "rate_limited" && error.retryAfterSeconds) {
      return `请求过于频繁或已有任务正在运行，请等待 ${error.retryAfterSeconds} 秒后再试。`;
    }
    const modelMessage = knownFailureMessage(error.code);
    if (modelMessage) return modelMessage;
  }
  if (error && typeof error === "object" && "status" in error) {
    const status = (error as { status?: unknown }).status;
    if (status === 400) return "请求参数无效或会话协议不匹配，请刷新页面后重试。";
    if (status === 401) return "登录状态已失效，请重新登录后继续。";
    if (status === 403) return "当前操作没有权限，请检查登录或连接方式。";
    if (status === 404) return "会话或 Run 已不可用。";
    if (status === 409) return "状态已变化，请刷新后再操作。";
    if (status === 429) return "请求过于频繁或并发已达上限，请稍后重试。";
    if (typeof status === "number" && status >= 500) {
      return "Agent 服务处理异常，请稍后刷新查看会话状态。";
    }
  }
  return "Agent 服务暂时不可用，请稍后查看会话状态。";
}

function safeErrorFeedback(error: unknown): ChatErrorFeedback {
  const message = safeErrorMessage(error);
  if (error instanceof ApiError) {
    const code =
      error.code && error.code !== "http_error" ? error.code : null;
    const detailParts = [`HTTP ${error.status}`];
    const reason =
      error.details && typeof error.details.reason === "string"
        ? error.details.reason
        : null;
    if (reason) detailParts.push(reason);
    if (error.status === 429 && error.retryAfterSeconds) {
      detailParts.push(`${error.retryAfterSeconds}s`);
    }
    return {
      message,
      code,
      detail: detailParts.join(" · "),
    };
  }
  if (error && typeof error === "object" && "status" in error) {
    const status = (error as { status?: unknown }).status;
    if (typeof status === "number") {
      return { message, code: null, detail: `HTTP ${status}` };
    }
  }
  return { message, code: null, detail: null };
}

function isTerminal(status: string): boolean {
  return TERMINAL_STATUSES.has(status);
}

type ModelCommandTarget = {
  modelCredential: string | null;
  model: AgentModelTarget;
};

function resolveMaxContextTokens(
  providerConfig: { contextWindow?: number } | undefined,
): number | undefined {
  const value = providerConfig?.contextWindow;
  if (
    typeof value !== "number" ||
    !Number.isInteger(value) ||
    value < 1024 ||
    value > 2_000_000
  ) {
    return undefined;
  }
  return value;
}

function resolveMaxOutputTokens(
  providerConfig: { maxOutputTokens?: number } | undefined,
): number | undefined {
  const value = providerConfig?.maxOutputTokens;
  if (
    typeof value !== "number" ||
    !Number.isInteger(value) ||
    value < 1 ||
    value > 2_000_000
  ) {
    return undefined;
  }
  return value;
}

function resolveModelCommandTarget():
  | { target: ModelCommandTarget }
  | { error: string } {
  const state = useChatModelStore.getState();
  const selection = state.selection;
  if (!selection) {
    return { error: "请先在 API 设置中选择聊天模型。" };
  }
  if (selection.provider === MANAGED_TRIAL_PROVIDER) {
    const resolved = resolveAgentModelTarget();
    if (!resolved.ok) {
      return { error: agentModelTargetErrorMessage(resolved.error) };
    }
    return {
      target: {
        modelCredential: resolved.target.credential,
        model: resolved.target.model,
      },
    };
  }
  const config = useApiStore.getState().config;
  const providerConfig = config[selection.provider as keyof typeof config];
  const apiKey = providerConfig?.apiKey.trim();
  const endpoint = providerConfig?.endpoint?.trim();
  const modelCredential =
    selection.provider === "ollama" ? apiKey || "ollama" : apiKey;
  if (!modelCredential) {
    return { error: missingModelKeyMessage(selection.provider) };
  }
  if (!endpoint) {
    return { error: missingModelEndpointMessage(selection.provider) };
  }
  return {
    target: {
      modelCredential,
      model: {
        name: selection.modelId,
        endpoint,
        max_context_tokens: resolveMaxContextTokens(providerConfig),
        max_output_tokens: resolveMaxOutputTokens(providerConfig),
      },
    },
  };
}

function resolveReasoningSelection(): ReasoningSelection {
  const state = useChatModelStore.getState();
  if (
    state.reasoningStatus === "ready" &&
    !state.reasoningSelections.includes(state.reasoning)
  ) {
    return "auto";
  }
  return state.reasoning;
}

function appendDraft(
  messages: Message[],
  text: string,
  runId: string,
  references?: {
    references: AgentReferenceItem[];
    referenceDisplay: AgentReferenceDisplayItem[];
  },
): Message[] {
  return [
    ...messages,
    {
      id: `user-${runId}`,
      runId,
      turnId: runId,
      attemptNo: 1,
      role: "user",
      content: text,
      createdAt: null,
      extra: references,
    },
    {
      id: `assistant-${runId}`,
      runId,
      turnId: runId,
      attemptNo: 1,
      role: "assistant",
      content: "",
      createdAt: null,
    },
  ];
}

function findAssistantIndex(messages: Message[], runId: string): number {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index];
    if (message.role === "assistant" && message.runId === runId) {
      return index;
    }
  }
  return -1;
}

function appendDelta(
  messages: Message[],
  runId: string,
  text: string,
): Message[] {
  const assistantId = `assistant-${runId}`;
  // After a transcript reload the same turn is keyed by its transcript entry id,
  // so fall back to the last assistant message of this run instead of starting a
  // second bubble.
  const byId = messages.findIndex((message) => message.id === assistantId);
  const index = byId >= 0 ? byId : findAssistantIndex(messages, runId);
  if (index < 0) {
    return [
      ...messages,
      {
        id: assistantId,
        runId,
        role: "assistant",
        content: text,
        createdAt: null,
      },
    ];
  }
  const next = [...messages];
  next[index] = { ...next[index], content: next[index].content + text };
  return next;
}

// Activity rows are projected from durable public run events (model calls,
// tool invocations, approvals). The journal keeps those events, so a refresh
// that replays the run can rebuild the same timeline without extra persistence.
function applyActivityEventToMessages(
  messages: Message[],
  runId: string,
  event: AgentEventEnvelope,
): Message[] {
  const assistantId = `assistant-${runId}`;
  const byId = messages.findIndex((message) => message.id === assistantId);
  const assistantIndex = byId >= 0 ? byId : findAssistantIndex(messages, runId);
  if (assistantIndex < 0) {
    const assistant: Message = {
      id: assistantId,
      runId,
      role: "assistant",
      content: "",
      createdAt: null,
    };
    const activities = applyActivityEvent([], event);
    return activities ? [...messages, { ...assistant, activities }] : messages;
  }
  const assistant = messages[assistantIndex];
  const activities = applyActivityEvent(assistant.activities ?? [], event);
  if (!activities) return messages;
  const next = [...messages];
  next[assistantIndex] = { ...assistant, activities };
  return next;
}

type RunActivityProjection = Pick<
  Message,
  "activities" | "activityTerminalStatus"
>;

/**
 * A transcript reload is authoritative for message text and identities, but it
 * carries no per-Run activity timeline. Keep the already projected activities
 * and terminal outcome for the same Run so a readable-result reload cannot
 * erase the thinking/tool rows that were already on screen.
 */
function preserveRunActivityProjection(
  next: Message[],
  current: readonly Message[],
): Message[] {
  const projected = new Map<string, RunActivityProjection>();
  for (const message of current) {
    if (message.role !== "assistant" || !message.runId) continue;
    const kept: RunActivityProjection = {};
    if (message.activities && message.activities.length > 0) {
      kept.activities = message.activities;
    }
    if (message.activityTerminalStatus != null) {
      kept.activityTerminalStatus = message.activityTerminalStatus;
    }
    if (kept.activities || kept.activityTerminalStatus) {
      projected.set(message.runId, kept);
    }
  }
  if (projected.size === 0) return next;
  return next.map((message) => {
    if (message.role !== "assistant" || !message.runId) return message;
    const kept = projected.get(message.runId);
    return kept ? { ...message, ...kept } : message;
  });
}

function mergeRunActivities(
  messages: Message[],
  runId: string,
  activities: ChatActivity[],
): Message[] {
  if (activities.length === 0) return messages;
  let assistantIndex = -1;
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index];
    if (message.role === "assistant" && message.runId === runId) {
      assistantIndex = index;
      break;
    }
  }
  if (assistantIndex < 0) {
    return [
      ...messages,
      {
        id: `assistant-${runId}`,
        runId,
        role: "assistant",
        content: "",
        createdAt: null,
        activities,
      },
    ];
  }
  const next = [...messages];
  next[assistantIndex] = { ...next[assistantIndex], activities };
  return next;
}

function applyActivityTerminalStatus(
  messages: Message[],
  runId: string,
  terminalStatus: RunTerminalStatus | null,
): Message[] {
  let assistantIndex = -1;
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index];
    if (message.role === "assistant" && message.runId === runId) {
      assistantIndex = index;
      break;
    }
  }
  if (assistantIndex < 0) return messages;
  const next = [...messages];
  next[assistantIndex] = {
    ...next[assistantIndex],
    activityTerminalStatus: terminalStatus,
  };
  return next;
}

function rememberActivity(
  byRun: Map<string, ChatActivity[]>,
  runId: string,
  event: AgentEventEnvelope,
): void {
  const activities = applyActivityEvent(byRun.get(runId) ?? [], event);
  if (activities) byRun.set(runId, activities);
}

/**
 * 按 Run 累积公开模型用量；只有 durable 的 model.* 事件会生效，
 * 重复/乱序事件由 applyModelCallEvent 按 model_call_id 幂等合并。
 */
function rememberRunUsage(
  setRunUsages: Dispatch<SetStateAction<Map<string, RunUsageState>>>,
  runId: string,
  event: AgentEventEnvelope,
  cache?: Map<string, RunUsageState>,
  sessionId?: string,
): void {
  const cacheKey = sessionId ? `${sessionId}:${runId}` : null;
  if (cache && cacheKey) {
    const previous = cache.get(cacheKey) ?? emptyRunUsage(runId);
    const next = applyModelCallEvent(previous, event);
    if (next !== previous) {
      cache.set(cacheKey, next);
    }
  }
  setRunUsages((current) => {
    const previous = current.get(runId) ?? emptyRunUsage(runId);
    const next = applyModelCallEvent(previous, event);
    if (next === previous) return current;
    const updated = new Map(current);
    updated.set(runId, next);
    return updated;
  });
}

function runTerminalStatus(status: string): RunTerminalStatus | null {
  if (status === "succeeded") return "succeeded";
  if (status === "failed") return "failed";
  if (status === "cancelled") return "cancelled";
  if (status === "timed_out") return "timeout";
  return null;
}

/**
 * Keep the error code carried by a durable `run.failed` event when the status
 * endpoint does not give a specific one (older backends masked every failure as
 * `run_failed`). The status response stays the primary source.
 */
function withObservedRunError(
  status: AgentRunStatus,
  observedErrorCode: string | undefined,
): AgentRunStatus {
  if (status.status !== "failed" || !observedErrorCode) return status;
  if (status.safe_error_code && status.safe_error_code !== "run_failed") {
    return status;
  }
  return { ...status, safe_error_code: observedErrorCode };
}

export default function ChatPage({ guestDraft = "", initialEpoch = 0 }: {
  guestDraft?: string;
  initialEpoch?: number;
}) {
  const [openingText] = useState(guestDraft);
  const [firstComposer, setFirstComposer] = useState(true);
  const [sessions, setSessions] = useState<Session[]>([]);
  const [sessionsLoaded, setSessionsLoaded] = useState(false);
  const [showingFreshAct3, setShowingFreshAct3] = useState(false);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  // 记住当前会话，离开聊天页面（如进入自定义设置）再返回时可恢复原会话。
  // 初始挂载时 activeSessionId 为 null，此时不能清空已保存的会话，
  // 否则恢复记录会在 initialize 读取之前被抹掉。
  useEffect(() => {
    if (activeSessionId) rememberChatSessionId(activeSessionId);
  }, [activeSessionId]);
  const [messages, setMessages] = useState<Message[]>([]);
  const [activeRun, setActiveRun] = useState<ActiveRun | null>(null);
  const [loading, setLoading] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [working, setWorking] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [errorFeedback, setErrorFeedback] = useState<ChatErrorFeedback | null>(null);
  const setErrorMessage = useCallback(
    (
      message: string | null,
      meta?: { code?: string | null; detail?: string | null },
    ) => {
      setErrorFeedback(
        message
          ? {
              message,
              code: meta?.code ?? null,
              detail: meta?.detail ?? null,
            }
          : null,
      );
    },
    [],
  );
  const [answeringQuestion, setAnsweringQuestion] = useState(false);
  const [answerError, setAnswerError] = useState<string | null>(null);
  const [decidingApproval, setDecidingApproval] = useState(false);
  // Set once the approval receipt is durable: the decision is recorded and the
  // execution it authorized now runs on its own. The approval card is already
  // collapsed, so the bottom bar carries the execution state instead.
  const [authorizedExecution, setAuthorizedExecution] = useState<string | null>(
    null,
  );
  const [reconciling, setReconciling] = useState(false);
  const [resolvedInteraction, setResolvedInteraction] =
    useState<ResolvedInteraction | null>(null);
  // Approvals whose command receipt is already durable. The cached Run status can
  // keep naming a decided approval while the resume command it authorized runs, so
  // this local receipt record decides whether the approval form is still actionable.
  const [decidedApprovalIds, setDecidedApprovalIds] = useState<
    ReadonlySet<string>
  >(() => new Set());
  const [approvalDetail, setApprovalDetail] = useState<AgentApprovalDetail | null>(
    null,
  );
  const [approvalDetailLoading, setApprovalDetailLoading] = useState(false);
  const [permissionMode, setPermissionMode] =
    useState<PermissionMode>("manual");
  // 网页检索配置来自服务端；choice 是尚未发送的“下一次 Run”意愿，
  // preferences.allow_paid_calls 只是默认值，发送后不再受运行中的切换影响。
  const [webRetrievalConfig, setWebRetrievalConfig] =
    useState<WebRetrievalConfig | null>(null);
  const [webRetrievalConfigLoading, setWebRetrievalConfigLoading] =
    useState(true);
  const [webRetrievalChoice, setWebRetrievalChoice] = useState<boolean | null>(
    null,
  );
  const webRetrievalRunsRef = useRef<Set<string>>(new Set());
  const [answeredQuestionKey, setAnsweredQuestionKey] = useState<string | null>(
    null,
  );
  const [activeSettingsCard, setActiveSettingsCard] =
    useState<ActiveSettingsCardState | null>(null);
  const settingsCardHostRef = useRef<SettingsCardHostHandle | null>(null);
  const mountedSettingsCardRef = useRef<ActiveSettingsCardState | null>(null);
  const processedSettingsInvocationsRef = useRef<Set<string>>(new Set());
  const pendingAiPatchesRef = useRef<PendingSettingsAiPatch[]>([]);
  const [sessionSearch, setSessionSearch] = useState("");
  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const nearBottomRef = useRef(true);
  const lastScrollTopRef = useRef(0);
  const scrollSessionRef = useRef<string | null>(null);
  const forceScrollRef = useRef(false);
  const activeSessionRef = useRef<string | null>(null);
  const activeRunRef = useRef<ActiveRun | null>(null);
  const watchControllerRef = useRef<AbortController | null>(null);
  const watchGenerationRef = useRef(0);
  const restoreGenerationRef = useRef(0);
  const identityEpochRef = useRef(0);
  const principalEpochRef = useRef(initialEpoch);
  const identityRequestRef = useRef<IdentityRequest | null>(null);
  const busyTokenSequenceRef = useRef(0);
  const workingTokenRef = useRef<number | null>(null);
  const cancellationTokenRef = useRef<number | null>(null);
  const runActivitiesRef = useRef<Map<string, ChatActivity[]>>(new Map());
  // 同一身份世代内缓存已终态 Run 的公开用量摘要（按 sessionId:runId 隔离），
  // 切换会话 A→B→A 跳过二次 watchRun 时同步恢复 run-usage-status；切换身份立即清空。
  const runUsageCacheRef = useRef<Map<string, RunUsageState>>(new Map());
  // 当前页面按 Run 保存公开用量摘要；Session 切换时清空，由缓存或 durable 重放重建。
  const [runUsages, setRunUsages] = useState<Map<string, RunUsageState>>(
    () => new Map(),
  );
  const messagesRef = useRef<Message[]>([]);
  useEffect(() => {
    messagesRef.current = messages;
  }, [messages]);
  const resolvedInteractionShownAtRef = useRef(0);
  const resolvedInteractionDismissTimerRef = useRef<number | null>(null);
  // Per-Session / per-Run projections live outside this page so a Session
  // switch neither loses the other Sessions' state nor aborts their Runs.
  const cachedSessions = useRunExecutionStore((state) => state.sessions);
  const cachedRuns = useRunExecutionStore((state) => state.runs);
  // Server-owned Session activity + unread watermark, kept in the same store so
  // the sidebar does not need a second source of truth.
  const cachedSessionMeta = useRunExecutionStore((state) => state.sessionMeta);
  const sessionRunStatuses = useMemo(() => {
    const statuses = new Map<string, RunExecutionStatus>();
    for (const [sessionId, view] of cachedSessions) {
      if (!view.activeRunId) continue;
      const run = cachedRuns.get(view.activeRunId);
      if (!run || RUN_EXECUTION_TERMINAL_STATUSES.has(run.status)) continue;
      statuses.set(sessionId, run.status);
    }
    const currentRun = activeRun;
    if (
      activeSessionId &&
      currentRun &&
      currentRun.sessionId === activeSessionId &&
      !TERMINAL_STATUSES.has(currentRun.status)
    ) {
      statuses.set(activeSessionId, toRunExecutionStatus(currentRun.status));
    }
    return statuses;
  }, [activeRun, activeSessionId, cachedRuns, cachedSessions]);
  const runEventErrorsRef = useRef<Map<string, string>>(new Map());
  // Historical attempt replays each get their own controller so a session switch
  // or a newer restore can stop them before they touch the current view.
  const replayControllersRef = useRef<Set<AbortController>>(new Set());
  const [composerIdentityEpoch, setComposerIdentityEpoch] = useState(0);
  // 发送确定失败后回填到 Composer 的输入快照；token 保证只恢复一次，
  // 且 Composer 只填充仍为空的部分，不覆盖用户较新的编辑。
  const [draftRestore, setDraftRestore] = useState<ChatDraftRestore | null>(null);
  const [currentComposerDraft, setCurrentComposerDraft] = useState("");
  // 草稿按「身份代次 + Session」隔离；activeSessionId 为空时用临时作用域。
  const draftScope = chatDraftScope(
    principalEpochRef.current,
    activeSessionId,
  );
  useEffect(() => {
    if (activeSessionId) setFirstComposer(false);
    setDraftRestore(null);
    setCurrentComposerDraft("");
  }, [activeSessionId, composerIdentityEpoch]);
  const { isDarkMode } = useAppTheme();
  const router = useRouter();
  const authStatus = useAuthStore((s) => s.status);
  const authIdentityEpoch = useAuthStore((s) => s.identityEpoch);
  const onboardingLoaded = useOnboardingStore((s) => s.loaded);
  const onboardingSettings = useOnboardingStore((s) => s.onboarding);
  const onboardingForcedOpen = useOnboardingStore((s) => s.forcedOpen);
  const onboardingV2Phase = useOnboardingStore((s) => s.v2Phase);
  const onboardingV2CurrentStep = useOnboardingStore((s) => s.v2CurrentStep);
  const onboardingV2Steps = useOnboardingStore((s) => s.v2Steps);
  const onboardingModelReadiness = useOnboardingStore((s) => s.modelReadiness);
  const [reportedOnboardingAct, setReportedOnboardingAct] = useState<
    1 | 2 | 3 | null
  >(null);
  const [reportedOnboardingStep, setReportedOnboardingStep] =
    useState<OnboardingV2StepId | null>(null);
  const [act2InlineChat, setAct2InlineChat] = useState<{
    sessionId: string | null;
    startIndex: number;
  } | null>(null);
  const [onboardingInstanceEpoch, setOnboardingInstanceEpoch] = useState(0);
  const prevOnboardingStepRef = useRef<OnboardingV2StepId | null>(null);
  const lastAuthIdentityEpochRef = useRef(authIdentityEpoch);

  useEffect(() => {
    return useOnboardingStore.subscribe((next, prev) => {
      if (prev.v2Phase === "in_progress" && next.v2Phase === "completed") {
        setShowingFreshAct3(true);
      } else if (next.v2Phase !== "completed") {
        setShowingFreshAct3(false);
      }
    });
  }, []);
  const chatDisclosure = useChatDisclosure();
  const pendingDisclosureSendRef = useRef<{
    text: string;
    references: ComposerReference[];
  } | null>(null);
  // 重新读取服务端网页检索配置。403/不可读时清空本地投影并给出可读原因；
  // 网络错误保留旧值，避免把“暂时读不到”误判成“未配置”。
  const webOff = useFeatureStore(s => s.snapshot?.capabilities?.web_retrieval.available === false);
  const refreshWebRetrievalConfig = useCallback(async (signal?: AbortSignal) => {
    try {
      if (useFeatureStore.getState().snapshot?.capabilities?.web_retrieval.available === false) return null;
      const config = await agentClient.getWebRetrievalConfig(signal);
      if (signal?.aborted) return null;
      setWebRetrievalConfig(config);
      setWebRetrievalConfigLoading(false);
      return config;
    } catch (error) {
      if (signal?.aborted) return null;
      setWebRetrievalConfigLoading(false);
      if (error instanceof ApiError && (error.status === 403 || error.status === 401)) {
        setWebRetrievalConfig(null);
        setErrorMessage("无法读取网页检索配置：当前账号没有权限。");
      }
      return null;
    }
  }, [setErrorMessage]);
  const selection = useChatModelStore((state) => state.selection);
  const setChatSelection = useChatModelStore((state) => state.setSelection);
  const apiConfig = useApiStore((state) => state.config);
  const trialCap = useFeatureStore(
    (state) => state.snapshot?.capabilities?.trial_model ?? null,
  );
  const trialData = useTrialStore((state) => state.data);
  const {
    isHistoryOpen,
    closeHistory,
    registerNewChatAction,
    registerOpenSession,
  } = useChatNavigation();

  const selectedProviderConfig = selection
    ? apiConfig[selection.provider as keyof typeof apiConfig]
    : undefined;
  const trialSelectionUsable = Boolean(
    selection?.provider === MANAGED_TRIAL_PROVIDER &&
      trialCap?.available &&
      !trialCap.paused &&
      trialData?.bound &&
      !trialData.paused &&
      trialData.status === "active",
  );
  const trialQuota = useMemo<TrialQuotaSummary | null>(() => {
    if (selection?.provider !== MANAGED_TRIAL_PROVIDER || !trialData?.bound) {
      return null;
    }
    return {
      availableMicro: trialData.available_micro,
      grantedMicro: trialData.granted_micro,
      status: trialData.status,
    };
  }, [selection?.provider, trialData]);
  const selectionUsable =
    trialSelectionUsable ||
    Boolean(
      selection &&
        selectedProviderConfig?.enabled &&
        (selectedProviderConfig.apiKey || selection.provider === "ollama") &&
        selectedProviderConfig.endpoint,
    );
  // Resuming a parked Run sends a model command, so the action is only offered
  // when the same credential/model resolution the resume path uses succeeds.
  const reconcileModelTarget = useMemo(
    () => resolveModelCommandTarget(),
    [selection, apiConfig, trialCap, trialData],
  );
  const reconcileBlockedReason =
    "error" in reconcileModelTarget ? reconcileModelTarget.error : null;

  // GENUI availability follows the currently selected model/deployment. Start
  // fail-closed and force-revalidate on mount, session switches and whenever the
  // stable model target changes. Refreshing unrelated apiConfig/trial object
  // identities (for example a trial balance refresh after a Run) must not force
  // another POST /agent/models/capabilities for the same model.
  const genuiModel = "error" in reconcileModelTarget ? null : reconcileModelTarget.target.model;
  const genuiModelKey = genuiModel === null
    ? null
    : "mode" in genuiModel
      ? "managed_trial"
      : `${genuiModel.endpoint}\n${genuiModel.name}`;
  const [genuiAvailable, setGenuiAvailable] = useState(false);
  useEffect(() => {
    let cancelled = false;
    const sessionId = activeSessionId;
    setGenuiAvailable(false);
    if (genuiModelKey === null) return;
    const modelCommand = resolveModelCommandTarget();
    if ("error" in modelCommand) return;
    void resolveGenuiSupport(modelCommand.target.model, { force: true }).then(
      (support) => {
        if (cancelled || activeSessionRef.current !== sessionId) return;
        setGenuiAvailable(support.supported && support.specVersion !== null);
      },
    );
  return () => {
      cancelled = true;
    };
  }, [activeSessionId, genuiModelKey]);

  const handleModelChange = useCallback(
    (modelId: string, provider: string) => {
      setChatSelection(modelId, provider);
    },
    [setChatSelection],
  );

  const updateActiveRun = useCallback(
    (status: AgentRunStatus, sessionId: string) => {
      const run = { ...status, sessionId };
      activeRunRef.current = run;
      setActiveRun(run);
      // Mirror the authoritative Run status so the sidebar keeps showing it
      // while the user is looking at another Session.
      const store = useRunExecutionStore.getState();
      const projection = toRunExecutionStatus(status.status);
      store.saveRunSnapshot({
        runId: status.run_id,
        sessionId,
        status: projection,
        stateVersion: status.state_version,
        activities: runActivitiesRef.current.get(status.run_id) ?? [],
        durableSequence: status.last_durable_sequence ?? 0,
      });
      if (
        (status.status === "succeeded" ||
          status.status === "failed" ||
          status.status === "cancelled" ||
          status.status === "timed_out") &&
        useChatModelStore.getState().selection?.provider === MANAGED_TRIAL_PROVIDER
      ) {
        void useTrialStore.getState().refresh();
      }
    },
    [],
  );

  const isCurrentIdentity = useCallback((identity: IdentityRequest) => {
  return (
      identityEpochRef.current === identity.epoch &&
      !identity.controller.signal.aborted
    );
  }, []);

  // Background Run state lives in the application-level projection: the global
  // event client and its reconciler own that projection, ChatPage only reports
  // which Session the user is currently looking at (used for read + policy).
  useEffect(() => {
    useRunExecutionStore.getState().setActiveSession(activeSessionId);
  }, [activeSessionId]);

  const operationForSession = useCallback(
    (sessionId: string, runId?: string): SessionOperation | null => {
      const identity = identityRequestRef.current;
      if (
        !identity ||
        !isCurrentIdentity(identity) ||
        activeSessionRef.current !== sessionId
      ) {
        return null;
      }
      return { identity, sessionId, runId };
    },
    [isCurrentIdentity],
  );

  const isCurrentOperation = useCallback(
    (operation: SessionOperation) =>
      isCurrentIdentity(operation.identity) &&
      activeSessionRef.current === operation.sessionId &&
      (operation.runId === undefined ||
        activeRunRef.current?.run_id === operation.runId),
    [isCurrentIdentity],
  );

  const acquireWorkingToken = useCallback(() => {
    const token = ++busyTokenSequenceRef.current;
    workingTokenRef.current = token;
    setWorking(true);
    return token;
  }, []);

  const releaseWorkingToken = useCallback((token: number) => {
    if (workingTokenRef.current !== token) return;
    workingTokenRef.current = null;
    setWorking(false);
  }, []);

  const acquireCancellationToken = useCallback(() => {
    const token = ++busyTokenSequenceRef.current;
    cancellationTokenRef.current = token;
    setCancelling(true);
    return token;
  }, []);

  const releaseCancellationToken = useCallback((token: number) => {
    if (cancellationTokenRef.current !== token) return;
    cancellationTokenRef.current = null;
    setCancelling(false);
  }, []);

  const markResolvedInteractionShown = useCallback(() => {
    resolvedInteractionShownAtRef.current = Date.now();
    if (resolvedInteractionDismissTimerRef.current !== null) {
      window.clearTimeout(resolvedInteractionDismissTimerRef.current);
      resolvedInteractionDismissTimerRef.current = null;
    }
  }, []);

  const clearResolvedInteraction = useCallback(() => {
    if (resolvedInteractionDismissTimerRef.current !== null) {
      window.clearTimeout(resolvedInteractionDismissTimerRef.current);
      resolvedInteractionDismissTimerRef.current = null;
    }
    setResolvedInteraction(null);
    setAuthorizedExecution(null);
  }, []);

  // Both a decided approval and an answered question leave a read-only
  // summary in the composer slot. The resumed Run reports activity almost
  // immediately, so honoring the first activity event verbatim made the
  // summary unreadable; keep it on screen for a short minimum instead.
  const requestResolvedInteractionDismiss = useCallback(() => {
    setAuthorizedExecution(null);
    if (resolvedInteractionDismissTimerRef.current !== null) return;
    const remaining =
      RESOLVED_INTERACTION_MIN_VISIBLE_MS -
      (Date.now() - resolvedInteractionShownAtRef.current);
    if (remaining <= 0) {
      setResolvedInteraction(null);
      return;
    }
    resolvedInteractionDismissTimerRef.current = window.setTimeout(() => {
      resolvedInteractionDismissTimerRef.current = null;
      setResolvedInteraction(null);
    }, remaining);
  }, []);

  useEffect(
    () => () => {
      if (resolvedInteractionDismissTimerRef.current !== null) {
        window.clearTimeout(resolvedInteractionDismissTimerRef.current);
        resolvedInteractionDismissTimerRef.current = null;
      }
    },
    [],
  );

  const acknowledgeRead = useCallback(
    async (sessionId: string, position: number, signal?: AbortSignal) => {
      if (position <= 0) return;
      try {
        const state = await agentClient.markSessionRead(
          sessionId,
          position,
          signal,
        );
        // The server owns the watermark: mirror its monotonic answer, never the
        // requested position, so a stale tab cannot roll the read cursor back.
        useRunExecutionStore
          .getState()
          .markSessionRead(sessionId, state.read_position, {
            maxPosition: state.max_position,
            unreadCount: state.unread_count,
            unreadRunId: state.unread_run_id ?? null,
          });
      } catch {
        // A failed acknowledgement must leave the unread marker in place.
      }
    },
    [],
  );

  const loadTranscript = useCallback(
    async (
      sessionId: string,
      identity?: IdentityRequest,
      restoreGeneration?: number,
      // A terminal transcript must not overwrite the view of a newer attempt.
      expectedRunId?: string,
    ): Promise<TranscriptEntry[] | null> => {
      const isCurrentLoad = () =>
        (!identity ||
          (isCurrentIdentity(identity) &&
            activeSessionRef.current === sessionId)) &&
        (restoreGeneration === undefined ||
          restoreGenerationRef.current === restoreGeneration) &&
        (expectedRunId === undefined ||
          activeRunRef.current?.run_id === expectedRunId);
      if (!isCurrentLoad()) return null;
      const transcript = await agentClient.getTranscript(
        sessionId,
        identity?.controller.signal,
      );
      if (!isCurrentLoad()) return null;
      setMessages((current) =>
        isCurrentLoad()
          ? preserveRunActivityProjection(transcriptMessages(transcript), current)
          : current,
      );
      // The Transcript loaded, so this Session's readable results have actually
      // been shown. Only now is it safe to advance the durable read watermark.
      if (activeSessionRef.current === sessionId) {
        const position = transcript.reduce(
          (max, entry) => Math.max(max, entry.position ?? 0),
          0,
        );
        void acknowledgeRead(sessionId, position, identity?.controller.signal);
      }
      return transcript;
    },
    [acknowledgeRead, isCurrentIdentity],
  );

  const clearSettingsCardState = useCallback(
    (options?: { resetProcessed?: boolean }) => {
      setActiveSettingsCard(null);
      mountedSettingsCardRef.current = null;
      pendingAiPatchesRef.current = [];
      if (options?.resetProcessed) {
        processedSettingsInvocationsRef.current.clear();
      }
    },
    [],
  );

  const flushPendingAiPatches = useCallback(
    (card: ActiveSettingsCardState | null) => {
      if (!card) return;
      if (activeSessionRef.current !== card.sessionId) return;
      const handle = settingsCardHostRef.current;
      if (!handle) return;
      const remaining: PendingSettingsAiPatch[] = [];
      for (const item of pendingAiPatchesRef.current) {
        if (item.sessionId === card.sessionId && item.cardId === card.cardId) {
          if (
            item.targetId === card.targetId &&
            canForwardSettingsAiPatch(item.targetId)
          ) {
            handle.applyAiPatch(item.targetId, {
              grantId: item.grantId,
              draftId: item.draftId,
              draftVersion: item.draftVersion,
              patch: item.patch,
            });
          }
        } else if (item.sessionId === card.sessionId) {
          remaining.push(item);
        }
      }
      pendingAiPatchesRef.current = remaining;
    },
    [],
  );

  useEffect(() => {
    mountedSettingsCardRef.current = activeSettingsCard;
    if (activeSettingsCard) {
      flushPendingAiPatches(activeSettingsCard);
    }
  }, [activeSettingsCard, flushPendingAiPatches]);

  useEffect(() => {
    if (lastAuthIdentityEpochRef.current === authIdentityEpoch) return;
    lastAuthIdentityEpochRef.current = authIdentityEpoch;
    clearSettingsCardState({ resetProcessed: true });
    setAct2InlineChat(null);
    setReportedOnboardingAct(null);
    setReportedOnboardingStep(null);
    setOnboardingInstanceEpoch((n) => n + 1);
  }, [authIdentityEpoch, clearSettingsCardState]);

  const handleCloseSettingsCard = useCallback(() => {
    clearSettingsCardState();
  }, [clearSettingsCardState]);

  const syncRunSettingsActions = useCallback(
    async (
      runId: string,
      sessionId: string,
      identity: IdentityRequest,
    ): Promise<void> => {
      const capturedAuthEpoch = useAuthStore.getState().identityEpoch;
      try {
        const response = await agentClient.getRunSettingsActions(
          runId,
          identity.controller.signal,
        );
        if (!isCurrentIdentity(identity)) return;
        if (useAuthStore.getState().identityEpoch !== capturedAuthEpoch) return;
        if (
          response.session_id !== sessionId ||
          activeSessionRef.current !== sessionId
        ) {
          return;
        }
        const orderedActions = [...response.actions].sort(
          (a, b) => a.sequence - b.sequence,
        );
        for (const action of orderedActions) {
          if (processedSettingsInvocationsRef.current.has(action.invocation_id)) {
            continue;
          }
          processedSettingsInvocationsRef.current.add(action.invocation_id);
          if (
            action.kind === "open" &&
            isSupportedSettingsCardTarget(action.target_id)
          ) {
            const nextTargetId = action.target_id;
            setActiveSettingsCard((current) => {
              if (
                current &&
                current.sessionId === sessionId &&
                current.cardId === action.card_id &&
                current.targetId === nextTargetId
              ) {
                return current;
              }
              return {
                cardId: action.card_id,
                sessionId,
                targetId: nextTargetId,
                focusSection: action.focus_section ?? null,
                openedByRunId: runId,
              };
            });
          } else if (
            action.kind === "edit" &&
            canForwardSettingsAiPatch(action.target_id)
          ) {
            pendingAiPatchesRef.current.push({
              sessionId,
              cardId: action.card_id,
              targetId: action.target_id,
              grantId: action.grant_id,
              draftId: action.draft_id,
              draftVersion: action.draft_version,
              patch: action.patch,
            });
            const mounted = mountedSettingsCardRef.current;
            if (
              mounted &&
              mounted.sessionId === sessionId &&
              mounted.cardId === action.card_id &&
              mounted.targetId === action.target_id &&
              settingsCardHostRef.current
            ) {
              flushPendingAiPatches(mounted);
            }
          }
        }
      } catch {
        // Projection fetch failure must not break the live chat stream.
      }
    },
    [flushPendingAiPatches, isCurrentIdentity],
  );

  const watchRun = useCallback(
    async (
      sessionId: string,
      runId: string,
      afterSequence: number,
      requestedIdentity?: IdentityRequest,
      // Deltas that already landed in the transcript before a reload are replayed
      // by the event log; skip them so the answer text is not duplicated.
      skipAnswerChars = 0,
    ): Promise<void> => {
      const identity = requestedIdentity ?? identityRequestRef.current;
      if (!identity) return;
      const operation = { identity, sessionId, runId };
      if (!isCurrentOperation(operation)) return;
      watchControllerRef.current?.abort();
      const controller = new AbortController();
      const abortForIdentityChange = () => controller.abort();
      identity.controller.signal.addEventListener(
        "abort",
        abortForIdentityChange,
        {
          once: true,
        },
      );
      if (identity.controller.signal.aborted) controller.abort();
      if (controller.signal.aborted) {
        identity.controller.signal.removeEventListener(
          "abort",
          abortForIdentityChange,
        );
        return;
      }
      watchControllerRef.current = controller;
      const generation = ++watchGenerationRef.current;
      const subscriptionId = `${runId}:${generation}`;
      const executionStore = useRunExecutionStore.getState();
      executionStore.saveRunSnapshot({ runId, sessionId, status: "running" });
      executionStore.registerSubscription(runId, subscriptionId);
      setLoading(true);
      setErrorMessage(null);
      const isCurrentWatch = () =>
        generation === watchGenerationRef.current &&
        !controller.signal.aborted &&
        isCurrentOperation(operation);

      const applyStatus = (status: AgentRunStatus) => {
        if (!isCurrentWatch()) return;
        updateActiveRun(status, sessionId);
      };

      let deltaCharsToSkip = skipAnswerChars;

      try {
        const status = await agentClient.watchRun(sessionId, runId, {
          afterSequence,
          signal: controller.signal,
          onEvent: (event: AgentEventEnvelope) => {
            if (!isCurrentWatch()) return;
            if (event.event_type === "run.failed") {
              const errorCode = event.payload.error_code;
              if (typeof errorCode === "string" && errorCode.length > 0) {
                runEventErrorsRef.current.set(runId, errorCode);
              }
            }
            if (
              event.durability === "ephemeral_delta" &&
              event.event_type === "message.delta" &&
              typeof event.payload.text === "string"
            ) {
              const delta = event.payload.text;
              let text = delta;
              if (deltaCharsToSkip > 0) {
                if (delta.length <= deltaCharsToSkip) {
                  deltaCharsToSkip -= delta.length;
                  return;
                }
                text = delta.slice(deltaCharsToSkip);
                deltaCharsToSkip = 0;
              }
              const execution = useRunExecutionStore.getState();
              const currentExecution = execution.runFor(runId);
              if (currentExecution) {
                execution.applyProgressDelta({
                  runId,
                  progressVersion: currentExecution.progressVersion + 1,
                  delta: text,
                });
              }
              setMessages((current) =>
                isCurrentWatch() ? appendDelta(current, runId, text) : current,
              );
            }
            if (event.event_type === "approval.requested") {
              void agentClient
                .getRunStatus(sessionId, runId, controller.signal)
                .then((status) => {
                  if (isCurrentWatch()) applyStatus(status);
                })
                .catch(() => {
                  if (isCurrentWatch()) {
                    setErrorMessage("无法读取审批状态，请刷新会话。");
                  }
                });
            }
            if (
              event.event_type === "user_input.requested" ||
              event.event_type === "user_input.answered"
            ) {
              void agentClient
                .getRunStatus(sessionId, runId, controller.signal)
                .then((status) => {
                  if (isCurrentWatch()) applyStatus(status);
                })
                .catch(() => {
                  if (isCurrentWatch()) {
                    setErrorMessage("无法读取提问状态，请刷新会话。");
                  }
                });
            }
            if (event.durability === "durable_fact") {
              // The recorded approval already continued the run; keep its
              // read-only summary readable for a moment before dismissing it.
              requestResolvedInteractionDismiss();
              rememberActivity(runActivitiesRef.current, runId, event);
              rememberRunUsage(
                setRunUsages,
                runId,
                event,
                runUsageCacheRef.current,
                sessionId,
              );
              if (typeof event.sequence === "number") {
                useRunExecutionStore.getState().applyDurableEvent({
                  runId,
                  sequence: event.sequence,
                  status: durableRunStatus(event.event_type),
                  activities: runActivitiesRef.current.get(runId) ?? [],
                });
              }
              setMessages((current) =>
                isCurrentWatch()
                  ? applyActivityEventToMessages(current, runId, event)
                  : current,
              );
              if (
                event.event_type === "tool.completed" &&
                typeof event.payload.capability_id === "string" &&
                SETTINGS_ACTION_CAPABILITIES.has(event.payload.capability_id)
              ) {
                void syncRunSettingsActions(runId, sessionId, identity);
              }
            }
          },
          onStatus: applyStatus,
        });
        if (!isCurrentWatch()) return;
        const observedErrorCode = runEventErrorsRef.current.get(runId);
        runEventErrorsRef.current.delete(runId);
        const reconciled = withObservedRunError(status, observedErrorCode);
        updateActiveRun(reconciled, sessionId);
        await loadTranscript(sessionId, identity, undefined, runId);
        if (!isCurrentWatch()) return;
        const collectedActivities = runActivitiesRef.current.get(runId) ?? [];
        runActivitiesRef.current.delete(runId);
        const terminal = runTerminalStatus(reconciled.status);
        setMessages((current) => {
          if (!isCurrentOperation(operation)) return current;
          return applyActivityTerminalStatus(
            mergeRunActivities(current, runId, collectedActivities),
            runId,
            terminal,
          );
        });
        if (!isCurrentWatch()) return;
        setMessages((current) => {
          const latestRun = activeRunRef.current;
          if (
            !isCurrentOperation(operation) ||
            latestRun?.run_id !== runId ||
            latestRun.state_version !== reconciled.state_version ||
            latestRun.status !== reconciled.status
          ) {
            return current;
          }
          return ensureTerminalAssistant(current, { ...reconciled, sessionId });
        });
      } catch (error) {
        if (!isCurrentWatch()) return;
        if (isRecoverableStreamFailure(error)) {
          const current = activeRunRef.current;
          if (
            current?.run_id === runId &&
            current.sessionId === sessionId &&
            !isTerminal(current.status)
          ) {
            // Keep the Run live but parked on the existing recovering phase so
            // the avatar shows 24-Offline instead of looping the last activity.
            updateActiveRun({ ...current, status: "recovering" }, sessionId);
            // A gateway 5xx can interrupt the stream before the shared
            // connection store has observed a failed request; probe it now so
            // the offline banner and the later reconnect reload both fire.
            void useConnectionStore.getState().check();
          }
        }
        setErrorFeedback(safeErrorFeedback(error));
      } finally {
        controller.abort();
        useRunExecutionStore
          .getState()
          .clearSubscription(runId, subscriptionId);
        if (generation === watchGenerationRef.current) {
          watchGenerationRef.current += 1;
          setLoading(false);
          watchControllerRef.current = null;
        }
        identity.controller.signal.removeEventListener(
          "abort",
          abortForIdentityChange,
        );
      }
    },
    [
      isCurrentOperation,
      loadTranscript,
      requestResolvedInteractionDismiss,
      setErrorMessage,
      syncRunSettingsActions,
      updateActiveRun,
    ],
  );

  // Rebuild the activity timeline for a run that already finished. The journal
  // keeps its durable events, so replaying them from sequence 0 is enough; live
  // deltas are ignored here because the transcript already has the final text.
  const replayRunActivities = useCallback(
    async (
      sessionId: string,
      runId: string,
      identity: IdentityRequest,
      restoreGeneration?: number,
      visibleRunIds?: Set<string>,
    ): Promise<void> => {
      // Only the attempt currently displayed for its turn may decorate messages.
      if (visibleRunIds && !visibleRunIds.has(runId)) return;
      // A succeeded terminal Run whose durable activity timeline is already in
      // the in-memory projection cache needs no second journal read. Reapply the
      // cached steps to the authoritative transcript that just replaced the
      // optimistic messages. Active, failed or uncached Runs still replay.
      const cachedRun = useRunExecutionStore.getState().runs.get(runId);
      const cachedUsage = runUsageCacheRef.current.get(`${sessionId}:${runId}`);
      if (
        cachedRun?.sessionId === sessionId &&
        cachedRun.status === "succeeded" &&
        cachedRun.activities.length > 0 &&
        cachedUsage !== undefined
      ) {
        const stillCurrent =
          !identity.controller.signal.aborted &&
          isCurrentIdentity(identity) &&
          activeSessionRef.current === sessionId &&
          (restoreGeneration === undefined ||
            restoreGenerationRef.current === restoreGeneration);
        if (!stillCurrent) return;
        setRunUsages((current) => {
          if (current.get(runId) === cachedUsage) return current;
          const updated = new Map(current);
          updated.set(runId, cachedUsage);
          return updated;
        });
        setMessages((current) =>
          applyActivityTerminalStatus(
            mergeRunActivities(current, runId, cachedRun.activities),
            runId,
            "succeeded",
          ),
        );
        return;
      }
      const controller = new AbortController();
      const abortForIdentityChange = () => controller.abort();
      identity.controller.signal.addEventListener(
        "abort",
        abortForIdentityChange,
        {
          once: true,
        },
      );
      if (identity.controller.signal.aborted) return;
      replayControllersRef.current.add(controller);
      const isCurrentReplay = () =>
        !controller.signal.aborted &&
        isCurrentIdentity(identity) &&
        activeSessionRef.current === sessionId &&
        (restoreGeneration === undefined ||
          restoreGenerationRef.current === restoreGeneration) &&
        (!visibleRunIds || visibleRunIds.has(runId));
      try {
        const status = await agentClient.watchRun(sessionId, runId, {
          afterSequence: 0,
          signal: controller.signal,
          onEvent: (event: AgentEventEnvelope) => {
            if (!isCurrentReplay()) return;
            if (event.durability !== "durable_fact") return;
            if (event.event_type === "run.failed") {
              const errorCode = event.payload.error_code;
              if (typeof errorCode === "string" && errorCode.length > 0) {
                runEventErrorsRef.current.set(runId, errorCode);
              }
            }
            // Rows are applied together with the Run outcome below: rendering a
            // partially replayed timeline would advertise an unknown result for
            // a Run whose outcome the journal already knows.
            rememberActivity(runActivitiesRef.current, runId, event);
            rememberRunUsage(
              setRunUsages,
              runId,
              event,
              runUsageCacheRef.current,
              sessionId,
            );
          },
        });
        if (!isCurrentReplay()) return;
        const observedErrorCode = runEventErrorsRef.current.get(runId);
        runEventErrorsRef.current.delete(runId);
        const currentRun = activeRunRef.current;
        if (currentRun?.run_id === runId) {
          const reconciled = withObservedRunError(
            currentRun,
            observedErrorCode,
          );
          if (reconciled !== currentRun) {
            updateActiveRun(reconciled, currentRun.sessionId);
          }
        }
        const activities = runActivitiesRef.current.get(runId) ?? [];
        const terminal = runTerminalStatus(status.status);
        if (terminal !== null && isCurrentReplay()) {
          // Persist the durable timeline in the existing bounded Run snapshot
          // (owned by this identity scope) so returning to this Session can
          // reuse it without a second watchRun. The live ref is still cleared
          // in finally so streaming/error bookkeeping semantics stay unchanged.
          useRunExecutionStore.getState().saveRunSnapshot({
            runId,
            sessionId,
            status: toRunExecutionStatus(status.status),
            stateVersion: status.state_version,
            activities: [...activities],
            durableSequence: status.last_durable_sequence ?? 0,
          });
        }
        setMessages((current) =>
          isCurrentReplay()
            ? applyActivityTerminalStatus(
                mergeRunActivities(current, runId, activities),
                runId,
                terminal,
              )
            : current,
        );
      } catch {
        // Best effort: a failed replay leaves the timeline empty, not broken.
      } finally {
        identity.controller.signal.removeEventListener(
          "abort",
          abortForIdentityChange,
        );
        replayControllersRef.current.delete(controller);
        runActivitiesRef.current.delete(runId);
      }
    },
    [isCurrentIdentity, updateActiveRun],
  );

  const restoreSession = useCallback(
    async (sessionId: string, requestedIdentity?: IdentityRequest) => {
      const identity =
        requestedIdentity ?? identityRequestRef.current ?? undefined;
      if (!identity || !isCurrentIdentity(identity)) return;
      // Hand the outgoing Session's projection to the cache before clearing it,
      // so returning to that Session later restores messages and activity
      // timeline while its backend Run keeps executing.
      const outgoingSessionId = activeSessionRef.current;
      if (outgoingSessionId && outgoingSessionId !== sessionId) {
        const store = useRunExecutionStore.getState();
        store.ensureSession(outgoingSessionId);
        store.setSessionMessages(outgoingSessionId, messagesRef.current);
        const outgoingRun = activeRunRef.current;
        if (outgoingRun && outgoingRun.sessionId === outgoingSessionId) {
          store.saveRunSnapshot({
            runId: outgoingRun.run_id,
            sessionId: outgoingSessionId,
            status: toRunExecutionStatus(outgoingRun.status),
            activities: runActivitiesRef.current.get(outgoingRun.run_id) ?? [],
            durableSequence: outgoingRun.last_durable_sequence ?? 0,
          });
        }
      }
      const restoreGeneration = ++restoreGenerationRef.current;
      const isCurrentRestore = () =>
        restoreGenerationRef.current === restoreGeneration &&
        isCurrentIdentity(identity) &&
        activeSessionRef.current === sessionId;
      activeSessionRef.current = sessionId;
      setActiveSessionId(sessionId);
      clearSettingsCardState();
      activeRunRef.current = null;
      setActiveRun(null);
      setMessages([]);
      runActivitiesRef.current.clear();
      setRunUsages(new Map());
      setErrorMessage(null);
      setAnswerError(null);
      setAnsweringQuestion(false);
      watchControllerRef.current?.abort();
      watchControllerRef.current = null;
      watchGenerationRef.current += 1;
      for (const controller of replayControllersRef.current) controller.abort();
      replayControllersRef.current.clear();
      setLoading(false);
      cancellationTokenRef.current = null;
      setCancelling(false);
      // Paint the cached projection immediately; the transcript fetch below
      // remains authoritative for durable messages.
      const cachedStore = useRunExecutionStore.getState();
      const cachedView = cachedStore.sessions.get(sessionId);
      if (cachedView && cachedView.messages.length > 0) {
        setMessages(cachedView.messages);
      }
      let cachedRunActive = false;
      for (const [runId, cachedRun] of cachedStore.runs) {
        if (cachedRun.sessionId !== sessionId) continue;
        if (cachedRun.activities.length > 0) {
          runActivitiesRef.current.set(runId, cachedRun.activities);
        }
        // The cached projection carries no per-message outcome: apply the last
        // observed Run status so a finished attempt never renders as an unknown
        // result while its activity replay is still in flight.
        const cachedTerminal = runTerminalStatus(cachedRun.status);
        if (cachedTerminal) {
          setMessages((current) =>
            applyActivityTerminalStatus(current, runId, cachedTerminal),
          );
        } else {
          cachedRunActive = true;
        }
      }
      // A Run in this Session was still executing when the projection was
      // cached: stay in the streaming state from the first paint so the
      // composer and timeline do not present an unresolved result.
      if (cachedRunActive) setLoading(true);
      const entries = await loadTranscript(
        sessionId,
        identity,
        restoreGeneration,
      );
      if (!isCurrentRestore()) return;
      if (!entries) return;
      const lastEntry = entries.at(-1);
      if (!lastEntry) return;
      const visibleRunIds = transcriptVisibleRunIds(entries);

      const status = await agentClient.getRunStatus(
        sessionId,
        lastEntry.run_id,
        identity?.controller.signal,
      );
      if (!isCurrentRestore()) return;
      const currentRun = activeRunRef.current as ActiveRun | null;
      if (currentRun && currentRun.run_id !== status.run_id) {
        return;
      }
      updateActiveRun(status, sessionId);
      setMessages((current) => {
        const latestRun = activeRunRef.current as ActiveRun | null;
        if (
          !isCurrentRestore() ||
          latestRun?.run_id !== status.run_id ||
          latestRun.state_version !== status.state_version ||
          latestRun.status !== status.status
        ) {
          return current;
        }
        return ensureTerminalAssistant(current, { ...status, sessionId });
      });
      if (isTerminal(status.status)) {
        setLoading(false);
        void replayRunActivities(
          sessionId,
          lastEntry.run_id,
          identity,
          restoreGeneration,
          visibleRunIds,
        );
      } else {
        // The live run is replayed from sequence 0 so the timeline that the
        // transcript does not carry is rebuilt; streamed text already present in
        // the transcript is skipped to avoid duplicating the partial answer.
        const restoredAnswer =
          [...entries]
            .reverse()
            .find(
              (entry) =>
                entry.role === "assistant" && entry.run_id === lastEntry.run_id,
            )?.content ?? "";
        void watchRun(
          sessionId,
          lastEntry.run_id,
          0,
          identity,
          restoredAnswer.length,
        );
      }
      // Older runs in the session were committed before this page loaded; their
      // timelines are restored from the journal too, newest first and bounded.
      const earlierRunIds: string[] = [];
      const seen = new Set<string>([lastEntry.run_id]);
      for (let index = entries.length - 1; index >= 0; index -= 1) {
        const runId = entries[index].run_id;
        if (seen.has(runId)) continue;
        seen.add(runId);
        earlierRunIds.push(runId);
        if (earlierRunIds.length >= 20) break;
      }
      void (async () => {
        for (const runId of earlierRunIds) {
          if (!isCurrentRestore()) return;
          await replayRunActivities(
            sessionId,
            runId,
            identity,
            restoreGeneration,
            visibleRunIds,
          );
        }
      })();
    },
    [
      clearSettingsCardState,
      isCurrentIdentity,
      loadTranscript,
      replayRunActivities,
      setErrorMessage,
      updateActiveRun,
      watchRun,
    ],
  );

  // A stream that died while the backend was unreachable leaves the active Run
  // parked on the presentation-only "recovering" status. When the shared
  // connection store observes the backend again, reload the authoritative Run
  // and transcript instead of leaving the avatar and timeline stuck offline.
  useEffect(() => {
    let sawDisconnect =
      useConnectionStore.getState().snapshot.state === "disconnected";
    const unsubscribe = useConnectionStore.subscribe((state, previous) => {
      if (state.snapshot.state === "disconnected") {
        sawDisconnect = true;
        return;
      }
      if (
        !sawDisconnect ||
        state.snapshot.state !== "connected" ||
        previous.snapshot.state === "connected"
      ) {
        return;
      }
      sawDisconnect = false;
      const run = activeRunRef.current;
      const sessionId = activeSessionRef.current;
      const identity = identityRequestRef.current;
      if (
        !run ||
        run.status !== "recovering" ||
        !sessionId ||
        run.sessionId !== sessionId ||
        !identity ||
        !isCurrentIdentity(identity)
      ) {
        return;
      }
      void restoreSession(sessionId, identity).catch(() => {
        if (isCurrentIdentity(identity)) {
          setErrorMessage("重连后同步会话失败，请稍后重试。");
        }
      });
    });
    return unsubscribe;
  }, [isCurrentIdentity, restoreSession, setErrorMessage]);

  const refreshSessions = useCallback(
    async (requestedIdentity?: IdentityRequest) => {
      const identity =
        requestedIdentity ?? identityRequestRef.current ?? undefined;
      const summaries = await agentClient.listSessions(
        identity?.controller.signal,
      );
      if (identity && !isCurrentIdentity(identity)) return [];
      const nextSessions = summaries.map(sessionView);
      setSessions(nextSessions);
      setSessionsLoaded(true);
      // Session activity and the durable unread watermark are server-owned:
      // replace the projection instead of deriving it from local timestamps.
      const meta = new Map<string, SessionActivityMeta>();
      for (const summary of summaries) {
        meta.set(
          summary.session_id,
          sessionMetaFromActivity({
            session_id: summary.session_id,
            created_at: summary.created_at,
            title: summary.title ?? null,
            fallback_title: summary.fallback_title ?? null,
            active_run_id: summary.active_run_id ?? null,
            read_position: summary.read_position ?? 0,
            max_position: summary.max_position ?? 0,
            unread_count: summary.unread_count ?? 0,
            unread_run_id: summary.unread_run_id ?? null,
            last_run: summary.last_run ?? null,
          }),
        );
      }
      useRunExecutionStore.getState().replaceSessionMeta([...meta.values()]);
      return nextSessions;
    },
    [isCurrentIdentity],
  );

  const refreshTitleWhenReady = useCallback(
    (sessionId: string, identity: IdentityRequest) => {
      void (async () => {
        // The transcript commit now registers the title job server side, so a couple of bounded
        // refreshes pick up the generated title without any global polling.
        for (const delay of [2000, 6000, 12000]) {
          await new Promise((resolve) => setTimeout(resolve, delay));
          if (!isCurrentIdentity(identity)) return;
          try {
            const summaries = await agentClient.listSessions(
              identity.controller.signal,
            );
            if (!isCurrentIdentity(identity)) return;
            setSessions(summaries.map(sessionView));
            if (
              summaries.some(
                (summary) =>
                  summary.session_id === sessionId &&
                  Boolean(summary.title?.trim()),
              )
            ) {
              return;
            }
          } catch {
            return;
          }
        }
      })();
    },
    [isCurrentIdentity],
  );

  // Shared by the "新建对话" entry and the "在新对话中讨论作品" intent:
  // create the Session, refresh the sidebar list, then make it active.
  const createSession = useCallback(
    async (identity?: IdentityRequest) => {
      const created = await agentClient.createSession(
        newId(),
        identity?.controller.signal,
      );
      if (identity && !isCurrentIdentity(identity)) return;
      // 新会话确认后把临时草稿迁移到该 Session 的键，避免输入丢失。
      migrateChatDraft(
        chatDraftScope(principalEpochRef.current),
        chatDraftScope(principalEpochRef.current, created.session_id),
      );
      await refreshSessions(identity);
      if (identity && !isCurrentIdentity(identity)) return;
      await restoreSession(created.session_id, identity);
    },
    [isCurrentIdentity, refreshSessions, restoreSession],
  );

  const initialize = useCallback(async () => {
    const resumeSessionId = readChatSessionId();
    identityRequestRef.current?.controller.abort();
    const controller = new AbortController();
    const identity: IdentityRequest = {
      epoch: ++identityEpochRef.current,
      principalEpoch: principalEpochRef.current,
      controller,
    };
    identityRequestRef.current = identity;
    watchControllerRef.current?.abort();
    watchGenerationRef.current += 1;
    restoreGenerationRef.current += 1;
    workingTokenRef.current = null;
    cancellationTokenRef.current = null;
    activeSessionRef.current = null;
    activeRunRef.current = null;
    setActiveSessionId(null);
    clearSettingsCardState({ resetProcessed: true });
    setActiveRun(null);
    setMessages([]);
    runActivitiesRef.current.clear();
    runUsageCacheRef.current.clear();
    setRunUsages(new Map());
    setSessions([]);
    setSessionsLoaded(false);
    setShowingFreshAct3(false);
    setLoading(false);
    setCancelling(false);
    setWorking(false);
    setErrorMessage(null);
    setAnswerError(null);
    setAnsweringQuestion(false);
    // A different identity must never see the previous principal's Run
    // projections or cached messages.
    useRunExecutionStore.getState().clearIdentityScope();
    // 网页检索配置随身份切换重新读取；旧身份的偏好与 Run 记录不能复用。
    setWebRetrievalConfig(null);
    setWebRetrievalConfigLoading(true);
    setWebRetrievalChoice(null);
    webRetrievalRunsRef.current.clear();
    if (useFeatureStore.getState().snapshot?.capabilities?.web_retrieval.available === false) setWebRetrievalConfigLoading(false);
    else void agentClient
      .getWebRetrievalConfig(controller.signal)
      .then((config) => {
        if (!isCurrentIdentity(identity)) return;
        setWebRetrievalConfig(config);
      })
      .catch(() => {
        if (!isCurrentIdentity(identity)) return;
        setWebRetrievalConfig(null);
      })
      .finally(() => {
        if (!isCurrentIdentity(identity)) return;
        setWebRetrievalConfigLoading(false);
      });
    const hydrationToken = acquireWorkingToken();
    try {
      const nextSessions = await refreshSessions(identity);
      if (!isCurrentIdentity(identity)) return;
      // 「与 AI 讨论作品」要求引用落在新对话：不恢复上次会话，直接建一个空会话。
      if (consumeNewChatIntent()) {
        await createSession(identity);
        return;
      }
      if (!openingText.trim() && nextSessions.length > 0) {
        const resumed = resumeSessionId
          ? nextSessions.find((session) => session.id === resumeSessionId)
          : undefined;
        await restoreSession((resumed ?? nextSessions[0]).id, identity);
      }
    } catch (error) {
      if (!isCurrentIdentity(identity)) return;
      setErrorFeedback(safeErrorFeedback(error));
    } finally {
      releaseWorkingToken(hydrationToken);
    }
  }, [
    acquireWorkingToken,
    clearSettingsCardState,
    openingText,
    createSession,
    isCurrentIdentity,
    refreshSessions,
    releaseWorkingToken,
    restoreSession,
    setErrorMessage,
  ]);

  // 重新聚焦或回到页面时重读网页检索配置；运行中不会改写已冻结的 Run 意愿。
  useEffect(() => {
    const refreshWhenVisible = () => {
      if (document.visibilityState !== "visible") return;
      void refreshWebRetrievalConfig();
    };
    document.addEventListener("visibilitychange", refreshWhenVisible);
    window.addEventListener("focus", refreshWhenVisible);
  return () => {
      document.removeEventListener("visibilitychange", refreshWhenVisible);
      window.removeEventListener("focus", refreshWhenVisible);
    };
  }, [refreshWebRetrievalConfig]);

  // 单次网页检索意愿只属于当前会话，切会话/另起会话时不携带。
  useEffect(() => {
    setWebRetrievalChoice(null);
  }, [activeSessionId]);

  useEffect(() => {
    void initialize();
    const identityChanged = () => {
      // 旧身份代次的草稿不能带到新身份；临时作用域与各 Session 键一起清理。
      clearChatDraftsForEpoch(principalEpochRef.current);
      principalEpochRef.current += 1;
      setComposerIdentityEpoch((current) => current + 1);
      setDraftRestore(null);
      setSessionSearch("");
      clearSettingsCardState({ resetProcessed: true });
      const { status } = useAuthStore.getState();
      if (status === "unauthenticated" || status === "expired") return;
      void initialize();
    };
    window.addEventListener(IDENTITY_CHANGED_EVENT, identityChanged);
  return () => {
      window.removeEventListener(IDENTITY_CHANGED_EVENT, identityChanged);
      identityRequestRef.current?.controller.abort();
      identityEpochRef.current += 1;
      identityRequestRef.current = null;
      watchControllerRef.current?.abort();
      watchGenerationRef.current += 1;
    };
  }, [clearSettingsCardState, initialize]);

  const followWriterRef = useRef<ReturnType<
    typeof createFollowScrollWriter
  > | null>(null);

  useEffect(() => {
    const writer = createFollowScrollWriter(
      () => {
        const container = scrollContainerRef.current;
        if (!container) return;
        // 单次读 scrollHeight、单次写 scrollTop；统一调度点避免同一帧两个写入者。
        container.scrollTop = container.scrollHeight;
        lastScrollTopRef.current = container.scrollTop;
      },
      () => nearBottomRef.current,
    );
    followWriterRef.current = writer;
  return () => {
      writer.dispose();
      followWriterRef.current = null;
    };
  }, []);

  useEffect(() => {
    const writer = followWriterRef.current;
    const sessionChanged = scrollSessionRef.current !== activeSessionId;
    scrollSessionRef.current = activeSessionId;
    const userJustSent = messages.at(-1)?.role === "user";
    const forceScroll = forceScrollRef.current;
    forceScrollRef.current = false;
    if (sessionChanged || forceScroll || userJustSent) {
      nearBottomRef.current = true;
      // 会话切换/发送/主动回底保持立即定位；先取消在途跟随帧，防止旧目标覆盖。
      writer?.cancel();
      const container = scrollContainerRef.current;
      if (container) {
        container.scrollTop = container.scrollHeight;
        lastScrollTopRef.current = container.scrollTop;
      }
      return;
    }
    if (!nearBottomRef.current) return;
    writer?.schedule();
  }, [activeSessionId, messages]);

  useEffect(() => {
    const container = scrollContainerRef.current;
    const content = container?.firstElementChild;
    if (!container || !content || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      if (!nearBottomRef.current) return;
      // 内容高度变化与消息更新合并到同一帧的同一个写入点。
      followWriterRef.current?.schedule();
    });
    observer.observe(content);
    observer.observe(container);
  return () => observer.disconnect();
  }, [activeSessionId]);

  const handleCreateSession = useCallback(async () => {
    if (working || workingTokenRef.current !== null) return;
    setShowingFreshAct3(false);
    setAct2InlineChat(null);
    setOnboardingInstanceEpoch((n) => n + 1);
    const identity = identityRequestRef.current ?? undefined;
    const workingToken = acquireWorkingToken();
    setErrorMessage(null);
    try {
      await createSession(identity);
    } catch (error) {
      if (!identity || isCurrentIdentity(identity))
        setErrorFeedback(safeErrorFeedback(error));
    } finally {
      releaseWorkingToken(workingToken);
    }
  }, [
    acquireWorkingToken,
    createSession,
    isCurrentIdentity,
    releaseWorkingToken,
    setErrorMessage,
    working,
  ]);

  const handleSwitchSession = useCallback(
    async (sessionId: string) => {
      if (
        sessionId === activeSessionRef.current ||
        working ||
        workingTokenRef.current !== null
      ) {
        return;
      }
      setShowingFreshAct3(false);
      setAct2InlineChat(null);
      setOnboardingInstanceEpoch((n) => n + 1);
      const identity = identityRequestRef.current ?? undefined;
      const workingToken = acquireWorkingToken();
      try {
        await restoreSession(sessionId, identity);
      } catch (error) {
        if (!identity || isCurrentIdentity(identity))
          setErrorFeedback(safeErrorFeedback(error));
      } finally {
        releaseWorkingToken(workingToken);
      }
    },
    [
      acquireWorkingToken,
      isCurrentIdentity,
      releaseWorkingToken,
      restoreSession,
      working,
    ],
  );

  const handleDeleteSession = useCallback(
    async (sessionId: string) => {
      if (working || workingTokenRef.current !== null) return;
      const currentRun = activeRunRef.current;
      if (
        activeSessionRef.current === sessionId &&
        currentRun &&
        !isTerminal(currentRun.status)
      ) {
        setErrorMessage("当前会话正在生成回复，请稍后再删除。");
        return;
      }
      if (!window.confirm("确定删除该会话吗？删除后无法恢复。")) return;
      const identity = identityRequestRef.current ?? undefined;
      setErrorMessage(null);
      const workingToken = acquireWorkingToken();
      try {
        try {
          await agentClient.deleteSession(
            sessionId,
            identity?.controller.signal,
          );
        } catch (error) {
          const alreadyDeleted =
            error instanceof ApiError &&
            error.status === 404 &&
            error.code === "not_found";
          if (!alreadyDeleted) {
            if (!identity || isCurrentIdentity(identity)) {
              setErrorMessage(
                error instanceof ApiError && error.status === 404
                  ? "删除会话失败，请刷新页面后重试。"
                  : safeErrorMessage(error),
              );
            }
            return;
          }
        }
        if (identity && !isCurrentIdentity(identity)) return;
        const nextSessions = await refreshSessions(identity);
        if (identity && !isCurrentIdentity(identity)) return;
        if (activeSessionRef.current !== sessionId) return;
        activeSessionRef.current = null;
        activeRunRef.current = null;
        setActiveSessionId(null);
        setAct2InlineChat(null);
        setOnboardingInstanceEpoch((n) => n + 1);
        clearSettingsCardState();
        setActiveRun(null);
        setMessages([]);
        if (nextSessions.length > 0) {
          await restoreSession(nextSessions[0].id, identity);
        }
      } catch (error) {
        if (!identity || isCurrentIdentity(identity))
          setErrorFeedback(safeErrorFeedback(error));
      } finally {
        releaseWorkingToken(workingToken);
      }
    },
    [
      acquireWorkingToken,
      clearSettingsCardState,
      isCurrentIdentity,
      refreshSessions,
      releaseWorkingToken,
      restoreSession,
      setErrorMessage,
      working,
    ],
  );

  useEffect(() => {
    registerNewChatAction(() => void handleCreateSession());
  return () => registerNewChatAction(null);
  }, [handleCreateSession, registerNewChatAction]);

  // A notification (or any other feature) can ask this page to open a Session.
  // The action is only registered while the Chat page is mounted, and it
  // validates the target against the Sessions this identity can see.
  useEffect(() => {
    registerOpenSession((sessionId: string) => {
      if (!identityRequestRef.current) return true;
      if (activeSessionRef.current === sessionId) return true;
      if (!sessions.some((session) => session.id === sessionId)) {
        setErrorMessage("该会话不存在或已被删除。");
        void refreshSessions().catch(() => undefined);
        return true;
      }
      void handleSwitchSession(sessionId);
      return true;
    });
  return () => registerOpenSession(null);
  }, [handleSwitchSession, refreshSessions, registerOpenSession, sessions, setErrorMessage]);

  // The Session being viewed became readable: reload it and acknowledge the
  // read position only after the Transcript load succeeds.
  useEffect(() => {
    const onResultReadable = (event: Event) => {
      const detail = (event as CustomEvent<{ sessionId?: string }>).detail;
      const sessionId = detail?.sessionId;
      if (!sessionId || activeSessionRef.current !== sessionId) return;
      const identity = identityRequestRef.current;
      if (!identity || !isCurrentIdentity(identity)) return;
      void loadTranscript(sessionId, identity).catch(() => undefined);
    };
    window.addEventListener(CHAT_RESULT_READABLE_EVENT, onResultReadable);
  return () =>
      window.removeEventListener(CHAT_RESULT_READABLE_EVENT, onResultReadable);
  }, [isCurrentIdentity, loadTranscript]);

  async function recoverUnknownRun(
    operation: SessionOperation,
    clientRequestId: string,
  ): Promise<string | null> {
    const { identity, sessionId } = operation;
    try {
      if (!isCurrentOperation(operation)) return null;
      const entries = await agentClient.getTranscript(
        sessionId,
        identity.controller.signal,
      );
      if (!isCurrentOperation(operation)) return null;
      const matches = entries.filter(
        (entry) =>
          entry.role === "user" && entry.client_request_id === clientRequestId,
      );
      if (matches.length !== 1) return null;
      const matchedEntry = matches[0];
      if (!isCurrentOperation(operation)) return null;
      const status = await agentClient.getRunStatus(
        sessionId,
        matchedEntry.run_id,
        identity.controller.signal,
      );
      if (!isCurrentOperation(operation)) return null;
      if (status.run_id !== matchedEntry.run_id) return null;
      updateActiveRun(status, sessionId);
      setMessages((current) =>
        isCurrentOperation(operation) &&
        activeRunRef.current?.run_id === status.run_id &&
        activeRunRef.current.state_version === status.state_version
          ? ensureTerminalAssistant(transcriptMessages(entries), {
              ...status,
              sessionId,
            })
          : current,
      );
      if (!isTerminal(status.status) && isCurrentOperation(operation)) {
        void watchRun(
          sessionId,
          matchedEntry.run_id,
          status.last_durable_sequence,
          identity,
        );
      }
      return matchedEntry.run_id;
    } catch {
      // The original POST outcome stays unknown; this recovery path performs GETs only.
      return null;
    }
  }

  async function handleSend(
    text: string,
    references: ComposerReference[] = [],
    options?: { skipDisclosureGate?: boolean },
  ) {
    const inputText = text.trim();
    if (
      !options?.skipDisclosureGate &&
      authStatus === "authenticated" &&
      inputText &&
      !chatDisclosure.gateSend()
    ) {
      pendingDisclosureSendRef.current = { text: inputText, references };
      setDraftRestore({
        token: newId(),
        text: inputText,
        references,
      });
      return;
    }
    // 发送用不可变快照：Composer 清空或失败回填都不影响在途请求的输入。
    const composerSnapshot = JSON.parse(
      JSON.stringify(references),
    ) as ComposerReference[];
    const referenceSnapshot = toAgentReferences(composerSnapshot);
    const referenceDisplay = composerSnapshot.map(referenceDisplayOf);
    if (
      (!inputText && referenceSnapshot.length === 0) ||
      loading ||
      working ||
      workingTokenRef.current !== null
    ) {
      return;
    }
    // 确定失败时把快照交还 Composer；只填充仍为空的部分，不覆盖较新编辑。
    const restoreComposerDraft = () => {
      setDraftRestore({
        token: newId(),
        text: inputText,
        references: composerSnapshot,
      });
    };
    const modelCommand = resolveModelCommandTarget();
    if ("error" in modelCommand) {
      restoreComposerDraft();
      setErrorMessage(modelCommand.error);
      return;
    }

    const identity = identityRequestRef.current;
    if (!identity || !isCurrentIdentity(identity)) return;

    // 第三幕（或非第二幕）发送消息时立即收起引导，切入全高度正常会话；
    // 第二幕发送问题时保持留在第二幕，并在 `.talk` 内联展示实时问答。
    const isInAct2Onboarding =
      showConversationalOnboarding && currentOnboardingAct === 2;
    if (showConversationalOnboarding && !isInAct2Onboarding) {
      useOnboardingStore.setState({ forcedOpen: false });
      setShowingFreshAct3(false);
      setAct2InlineChat(null);
    } else if (isInAct2Onboarding) {
      setAct2InlineChat((prev) =>
        prev && prev.sessionId === activeSessionRef.current
          ? prev
          : {
              sessionId: activeSessionRef.current,
              startIndex: messagesRef.current.length,
            },
      );
    }

    // 在首次 await 前取得发送操作锁并绑定发起时的会话；刷新检索配置
    // 期间切换会话或新建会话不能把这条消息改投到其他会话。
    const boundSessionId = activeSessionRef.current;
    let draftSessionId = boundSessionId;
    const workingToken = acquireWorkingToken();
    const restoreBoundDraft = () => {
      if (activeSessionRef.current === draftSessionId) restoreComposerDraft();
    };
    clearResolvedInteraction();
    const clientRequestId = newId();
    const requestedWebRetrievalChoice = webRetrievalChoice;
    let webRetrievalIntent: { enabled: true } | null = null;
    let operation: SessionOperation | null = null;
    try {
      // 发送前重读一次配置：避免用过期投影把付费检索意愿带进 Run，也处理
      // 打开页面期间配置被暂停、移除密钥或权限收回的情况。
      let effectiveWebRetrievalConfig = webRetrievalConfig;
      if (webRetrievalChoice === true || !webRetrievalConfig) {
        effectiveWebRetrievalConfig =
          (await refreshWebRetrievalConfig()) ?? webRetrievalConfig;
        if (!isCurrentIdentity(identity)) return;
        if (webRetrievalChoice === true && !effectiveWebRetrievalConfig) {
          restoreBoundDraft();
          setErrorMessage("无法读取网页检索配置，请稍后重试或前往设置检查。");
          return;
        }
      }
      if (
        webRetrievalChoice === true &&
        !effectiveWebRetrievalConfig?.deployment.available
      ) {
        restoreBoundDraft();
        setErrorMessage("网页检索当前不可用，请先在设置中检查配置。");
        return;
      }
      // 网页检索意愿在发送时冻结；运行中 Composer 的后续切换只影响下一次 Run。
      webRetrievalIntent =
        effectiveWebRetrievalConfig?.deployment.available &&
        webRetrievalChoice === true
          ? { enabled: true }
          : null;
      setErrorMessage(null);
      let sessionId = boundSessionId;
      if (!sessionId) {
        const created = await agentClient.createSession(
          newId(),
          identity.controller.signal,
        );
        if (!isCurrentIdentity(identity)) return;
        sessionId = created.session_id;
        activeSessionRef.current = sessionId;
        draftSessionId = sessionId;
        activeRunRef.current = null;
        setActiveSessionId(sessionId);
        if (isInAct2Onboarding) {
          setAct2InlineChat((prev) =>
            prev && prev.sessionId === null
              ? { sessionId, startIndex: 0 }
              : prev,
          );
        }
        clearSettingsCardState();
        setActiveRun(null);
        setMessages([]);
        runActivitiesRef.current.clear();
        setRunUsages(new Map());
        // Reconcile the sidebar in the background: a successful create already
        // gives us the authoritative session id, so waiting for a full list
        // refresh must not delay the first message's acceptance or typing.
        // refreshSessions checks identity/epoch before publishing results.
        void refreshSessions(identity).catch(() => undefined);
      }
      const resolvedOperation = operationForSession(sessionId);
      if (!resolvedOperation) {
        restoreBoundDraft();
        return;
      }
      operation = resolvedOperation;
      forceScrollRef.current = true;
      setMessages((current) =>
        isCurrentOperation(resolvedOperation)
          ? appendDraft(current, inputText, clientRequestId, {
              references: referenceSnapshot,
              referenceDisplay,
            })
          : current,
      );
      if (!isCurrentOperation(resolvedOperation)) return;
      // GENUI：只有能力端点协商出双方共有的最高 spec 版本后才发送顶层 genui；
      // 未确认时请求体与旧版完全一致（纯文本降级）。
      const genuiSupport = await resolveGenuiSupport(modelCommand.target.model);
      if (!isCurrentOperation(resolvedOperation)) return;
      setGenuiAvailable(genuiSupport.supported && genuiSupport.specVersion !== null);
      const genuiSpecVersion = genuiSupport.specVersion;
      const accepted: AgentRunAccepted = await agentClient.acceptRun(
        resolvedOperation.sessionId,
        inputText,
        clientRequestId,
        {
          ...modelCommand.target,
          reasoning: resolveReasoningSelection(),
          permissionMode,
          ...(webRetrievalIntent ? { webRetrieval: webRetrievalIntent } : {}),
          ...(genuiSpecVersion ? { genuiSpecVersion } : {}),
          // 纯文本消息不携带 references 键，保持与旧请求体一致。
          ...(referenceSnapshot.length > 0
            ? { references: referenceSnapshot }
            : {}),
          signal: resolvedOperation.identity.controller.signal,
        },
      );
      // 202 回显优先；未回显时以能力协商结果为准（后端仅在协商通过后接受）。
      const acceptedSpecVersion =
        accepted.genui?.spec_version ?? genuiSpecVersion ?? 0;
      const interactiveUiAccepted =
        genuiSpecVersion !== null && acceptedSpecVersion === genuiSpecVersion;
      const interactiveUi = interactiveUiAccepted
        ? interactiveUiFromSpecVersion(acceptedSpecVersion) ?? null
        : null;
      if (webRetrievalIntent) {
        webRetrievalRunsRef.current.add(accepted.run_id);
      }
      // 成功接纳后消费本次单次意愿；请求期间用户重新勾选则保留给下一次 Run。
      window.dispatchEvent(new Event(GUIDE_EVENTS.FIRST_MESSAGE));
      setWebRetrievalChoice((current) =>
        current === requestedWebRetrievalChoice ? null : current,
      );
      // 完全允许只作用于本次 Run；其余模式保留为用户为下一次 Run 选定的配置。
      setPermissionMode((mode) => (mode === "full_access" ? "manual" : mode));
      if (!isCurrentOperation(resolvedOperation)) return;
      setMessages((current) =>
        current.map((message) =>
          message.runId === clientRequestId
            ? {
                ...message,
                id: `${message.role}-${accepted.run_id}`,
                runId: accepted.run_id,
                turnId: accepted.run_id,
                attemptNo: 1,
                ...(interactiveUi !== null && message.role === "assistant"
                  ? { interactiveUi }
                  : {}),
              }
            : message,
        ),
      );
      // 发送成功：本次连同文本提交的卡片选择不再留在 Composer 引用区。
      if (interactiveUiAccepted) {
        clearGenuiSelectionsForReferences(composerSnapshot);
      }
      updateActiveRun(accepted, resolvedOperation.sessionId);
      releaseWorkingToken(workingToken);
      if (!isCurrentOperation(resolvedOperation)) return;
      await watchRun(
        resolvedOperation.sessionId,
        accepted.run_id,
        accepted.last_durable_sequence,
        resolvedOperation.identity,
      );
      if (!isCurrentOperation(resolvedOperation)) return;
      refreshTitleWhenReady(
        resolvedOperation.sessionId,
        resolvedOperation.identity,
      );
    } catch (error) {
      if (!isCurrentIdentity(identity)) return;
      if (isGenuiCapabilityChangeError(error)) {
        // Server-side capability changed while this tab stayed open: drop the
        // stale support cache immediately, degrade existing cards to readable
        // summaries, and keep the user's draft via restoreComposerDraft below.
        invalidateGenuiSupport(modelCommand.target.model);
        setGenuiAvailable(false);
      }
      if (!operation) {
        setMessages((current) =>
          current.filter((message) => message.runId !== clientRequestId),
        );
        restoreBoundDraft();
        setErrorFeedback(safeErrorFeedback(error));
        return;
      }
      if (!isCurrentOperation(operation)) return;
      if (
        error instanceof ApiError &&
        (error.status < 500 ||
          error.code === "agent_unavailable" ||
          error.code === "agent_model_unavailable")
      ) {
        setMessages((current) =>
          current.filter((message) => message.runId !== clientRequestId),
        );
        restoreComposerDraft();
        setErrorFeedback(safeErrorFeedback(error));
        return;
      }
      setErrorMessage(
        "Run 提交结果暂时无法确认，正在读取服务端状态。不会重复提交。 ",
      );
      if (!isCurrentOperation(operation)) return;
      const recoveredRunId = await recoverUnknownRun(
        operation,
        clientRequestId,
      );
      if (!isCurrentOperation(operation)) return;
      if (recoveredRunId) {
        if (webRetrievalIntent) {
          webRetrievalRunsRef.current.add(recoveredRunId);
        }
        // 服务端已确认接纳本次 Run：单次选择同样在恢复成功后被消费。
        setWebRetrievalChoice((current) =>
          current === requestedWebRetrievalChoice ? null : current,
        );
        setPermissionMode((mode) => (mode === "full_access" ? "manual" : mode));
        setErrorMessage(null);
      } else {
        setErrorMessage(
          "Run 状态未知；本次消息已保留，请刷新会话查看服务端记录。不会重复提交。 ",
        );
      }
    } finally {
      releaseWorkingToken(workingToken);
    }
  }

  /**
   * 欢迎区示例卡片入口：只把示例文本预填进 Composer 草稿，
   * 不发送、不创建 Run、不覆盖已有引用/附件。
   */
  const prefillComposerDraft = useCallback((text: string) => {
    setDraftRestore({
      token: newId(),
      text,
      references: [],
      replaceText: true,
    });
  }, []);

  /**
   * 「用交互卡片回答」空态入口：只把固定 prompt 预填进 Composer 草稿，
   * 不发送、不创建 Run、不覆盖已有引用/附件。
   */
  const composeGenuiDraft = useCallback(() => {
    prefillComposerDraft(GENUI_COMPOSE_PROMPT);
  }, [prefillComposerDraft]);

  /**
   * Read-only restricted navigation handler for settled v3 `Navigate` intents.
   * Never writes drafts, creates Runs, saves settings, or mutates business data.
   */
  const handleRestrictedNavigate = useCallback(
    (resolved: ResolvedRestrictedNavTarget) => {
      if (resolved.kind === "route") {
        router.push(resolved.href);
        return;
      }
      if (resolved.action === "addSchedule") {
        router.push("/Timetable");
        return;
      }
      router.push("/collections");
    },
    [router],
  );

  const handleCloseOnboarding = useCallback(() => {
    setShowingFreshAct3(false);
    setAct2InlineChat(null);
    useOnboardingStore.setState({ forcedOpen: false });
  }, []);

  /**
   * Retry the logical turn whose latest attempt failed. The retry is a new Run
   * bound to the same turn through `retry_of_run_id`, so the backend appends an
   * attempt while the chat keeps a single user message and only the latest
   * attempt's answer.
   */
  async function handleRetry() {
    const failedRun = activeRunRef.current;
    if (!failedRun || failedRun.status !== "failed") return;
    if (loading || working || workingTokenRef.current !== null) return;

    const failedAnswer = [...messages]
      .reverse()
      .find(
        (message) =>
          message.role === "assistant" && message.runId === failedRun.run_id,
      );
    const turnId = failedAnswer?.turnId ?? failedRun.run_id;
    const userMessage = [...messages]
      .reverse()
      .find(
        (message) =>
          message.role === "user" &&
          (message.turnId ?? message.runId) === turnId,
      );
    const originalText = userMessage?.content?.trim() ?? "";
    // Retry must resend the exact structured input of the original attempt,
    // otherwise the backend reports retry_conflict(input_mismatch).
    const originalReferences: AgentReferenceItem[] = Array.isArray(
      userMessage?.extra?.references,
    )
      ? (userMessage.extra.references as AgentReferenceItem[])
      : [];
    if (!originalText && originalReferences.length === 0) return;

    const modelCommand = resolveModelCommandTarget();
    if ("error" in modelCommand) {
      setErrorMessage(modelCommand.error);
      return;
    }
    const identity = identityRequestRef.current;
    if (!identity || !isCurrentIdentity(identity)) return;
    const operation = operationForSession(failedRun.sessionId);
    if (!operation) return;

    const clientRequestId = newId();
    // 重试会创建新 Run：与发送一致，先重读配置再冻结本次意愿。
    let effectiveWebRetrievalConfig = webRetrievalConfig;
    if (webRetrievalChoice === true || !webRetrievalConfig) {
      effectiveWebRetrievalConfig =
        (await refreshWebRetrievalConfig()) ?? webRetrievalConfig;
      if (!isCurrentIdentity(identity)) return;
      if (webRetrievalChoice === true && !effectiveWebRetrievalConfig) {
        setErrorMessage("无法读取网页检索配置，请稍后重试或前往设置检查。");
        return;
      }
    }
    if (
      webRetrievalChoice === true &&
      !effectiveWebRetrievalConfig?.deployment.available
    ) {
      setErrorMessage("网页检索当前不可用，请先在设置中检查配置。");
      return;
    }
    const requestedWebRetrievalChoice = webRetrievalChoice;
    // 单次网页检索意愿只属于被重试的那次提交；重试不复用历史勾选。
    const webRetrievalIntent: { enabled: true } | null = null;
    const workingToken = acquireWorkingToken();
    setRetrying(true);
    setErrorMessage(null);
    try {
      const genuiSupport = await resolveGenuiSupport(modelCommand.target.model);
      if (!isCurrentOperation(operation)) return;
      setGenuiAvailable(genuiSupport.supported && genuiSupport.specVersion !== null);
      const genuiSpecVersion = genuiSupport.specVersion;
      const accepted = await agentClient.acceptRun(
        operation.sessionId,
        originalText,
        clientRequestId,
        {
          ...modelCommand.target,
          reasoning: resolveReasoningSelection(),
          ...(webRetrievalIntent ? { webRetrieval: webRetrievalIntent } : {}),
          ...(genuiSpecVersion ? { genuiSpecVersion } : {}),
          ...(originalReferences.length > 0
            ? { references: originalReferences }
            : {}),
          retryOfRunId: failedRun.run_id,
          signal: operation.identity.controller.signal,
        },
      );
      if (!isCurrentOperation(operation)) return;
      const acceptedSpecVersion =
        accepted.genui?.spec_version ?? genuiSpecVersion ?? 0;
      const interactiveUiAccepted =
        genuiSpecVersion !== null && acceptedSpecVersion === genuiSpecVersion;
      const interactiveUi = interactiveUiAccepted
        ? interactiveUiFromSpecVersion(acceptedSpecVersion) ?? null
        : null;
      if (webRetrievalIntent) {
        webRetrievalRunsRef.current.add(accepted.run_id);
      }
      // 接纳后消费本次单次意愿；期间重新勾选保留给下一次 Run。
      setWebRetrievalChoice((current) =>
        current === requestedWebRetrievalChoice ? null : current,
      );
      // Replace the failed answer in place; the user message is shared by the turn.
      setMessages((current) => {
        let replaced = false;
        const next = current.map((message) => {
          if (
            message.role !== "assistant" ||
            message.runId !== failedRun.run_id
          ) {
            return message;
          }
          replaced = true;
          return {
            id: `assistant-${accepted.run_id}`,
            runId: accepted.run_id,
            turnId: message.turnId ?? turnId,
            attemptNo: (message.attemptNo ?? 1) + 1,
            role: "assistant" as const,
            content: "",
            createdAt: null,
            ...(interactiveUi !== null ? { interactiveUi } : {}),
          };
        });
        if (replaced) return next;
        return [
          ...next,
          {
            id: `assistant-${accepted.run_id}`,
            runId: accepted.run_id,
            turnId,
            attemptNo: 1,
            role: "assistant" as const,
            content: "",
            createdAt: null,
            ...(interactiveUi !== null ? { interactiveUi } : {}),
          },
        ];
      });
      updateActiveRun(accepted, operation.sessionId);
      releaseWorkingToken(workingToken);
      if (!isCurrentOperation(operation)) return;
      await watchRun(
        operation.sessionId,
        accepted.run_id,
        accepted.last_durable_sequence,
        operation.identity,
      );
      if (!isCurrentOperation(operation)) return;
      refreshTitleWhenReady(operation.sessionId, operation.identity);
    } catch (error) {
      if (!isCurrentIdentity(identity)) return;
      if (isGenuiCapabilityChangeError(error)) {
        invalidateGenuiSupport(modelCommand.target.model);
        setGenuiAvailable(false);
      }
      const conflicted =
        error instanceof ApiError &&
        (error.code === "retry_conflict" || error.status === 409);
      if (conflicted && activeSessionRef.current === operation.sessionId) {
        // A concurrent attempt changed the turn. Prefer adopting the newest Run
        // so its stream and approvals stay reachable; only fall back to a
        // transcript resync when there is no newer Run to bind to.
        const adopted = await adoptLatestRunAfterRetryConflict(operation);
        if (!isCurrentIdentity(identity)) return;
        if (adopted) {
          setErrorMessage("该回复的状态已变化，已重新同步到最新一次尝试。");
        } else {
          await loadTranscript(operation.sessionId, identity);
          setErrorMessage("该回复的状态已变化，已刷新为服务端最新状态。");
        }
      } else {
        setErrorFeedback(safeErrorFeedback(error));
      }
    } finally {
      releaseWorkingToken(workingToken);
      setRetrying(false);
    }
  }

  async function refreshRunAfterConflict(operation: SessionOperation) {
    const { identity, sessionId } = operation;
    try {
      if (!isCurrentOperation(operation)) return null;
      const status = await agentClient.getRunStatus(
        sessionId,
        operation.runId ?? "",
        identity.controller.signal,
      );
      if (!isCurrentOperation(operation)) return null;
      updateActiveRun(status, sessionId);
      if (isTerminal(status.status)) {
        if (!isCurrentOperation(operation)) return null;
        const entries = await loadTranscript(
          sessionId,
          identity,
          undefined,
          operation.runId,
        );
        if (!isCurrentOperation(operation)) return null;
        if (entries) {
          setMessages((current) =>
            isCurrentOperation(operation)
              ? ensureTerminalAssistant(current, { ...status, sessionId })
              : current,
          );
        }
      }
      return status;
    } catch (error) {
      if (isCurrentOperation(operation))
        setErrorFeedback(safeErrorFeedback(error));
      return null;
    }
  }

  /**
   * `retry_conflict` means another attempt already owns the turn. Rebind the
   * page to the newest Run of this Session so its stream and approvals stay
   * reachable instead of leaving the failed Run selected forever.
   */
  async function adoptLatestRunAfterRetryConflict(
    operation: SessionOperation,
  ): Promise<boolean> {
    const { identity, sessionId } = operation;
    try {
      if (!isCurrentOperation(operation)) return false;
      const sessions = await agentClient.listSessions(
        identity.controller.signal,
      );
      if (!isCurrentOperation(operation)) return false;
      const summary = sessions.find(
        (session) => session.session_id === sessionId,
      );
      let runId = summary?.last_run?.run_id;
      if (!runId) {
        const activeRuns = await agentClient.getActiveRuns({
          signal: identity.controller.signal,
        });
        if (!isCurrentOperation(operation)) return false;
        runId = activeRuns.find((run) => run.session_id === sessionId)?.run_id;
      }
      // No newer Run to adopt: fall back to the transcript resync.
      if (!runId || runId === activeRunRef.current?.run_id) return false;
      const status = await agentClient.getRunStatus(
        sessionId,
        runId,
        identity.controller.signal,
      );
      if (!isCurrentOperation(operation)) return false;
      updateActiveRun(status, sessionId);
      await loadTranscript(sessionId, identity, undefined, runId);
      if (!isCurrentOperation(operation)) return false;
      if (isTerminal(status.status)) {
        setMessages((current) =>
          isCurrentOperation(operation)
            ? ensureTerminalAssistant(
                applyActivityTerminalStatus(
                  current,
                  runId,
                  runTerminalStatus(status.status),
                ),
                { ...status, sessionId },
              )
            : current,
        );
      } else {
        await watchRun(
          sessionId,
          runId,
          status.last_durable_sequence,
          identity,
        );
      }
      return true;
    } catch {
      return false;
    }
  }

  async function handleCancel() {
    const run = activeRunRef.current;
    if (
      !run ||
      isTerminal(run.status) ||
      cancelling ||
      cancellationTokenRef.current !== null
    ) {
      return;
    }
    const operation = operationForSession(run.sessionId, run.run_id);
    if (!operation) return;
    const cancellationToken = acquireCancellationToken();
    setErrorMessage(null);
    try {
      if (!isCurrentOperation(operation)) return;
      const latest = await agentClient.getRunStatus(
        operation.sessionId,
        run.run_id,
        operation.identity.controller.signal,
      );
      if (!isCurrentOperation(operation)) return;
      updateActiveRun(latest, operation.sessionId);
      if (isTerminal(latest.status)) return;
      if (!isCurrentOperation(operation)) return;
      const status = await agentClient.cancelRun(
        operation.sessionId,
        run.run_id,
        newId(),
        latest.state_version,
        operation.identity.controller.signal,
      );
      if (!isCurrentOperation(operation)) return;
      updateActiveRun(status, operation.sessionId);
    } catch (error) {
      if (!isCurrentOperation(operation)) return;
      await refreshRunAfterConflict(operation);
      if (!isCurrentOperation(operation)) return;
      setErrorMessage(
        error &&
          typeof error === "object" &&
          "status" in error &&
          (error as { status?: unknown }).status === 409
          ? "Run 状态已变化，已刷新当前状态。"
          : "取消结果尚未确认，正在继续观察 Run 状态。",
      );
    } finally {
      releaseCancellationToken(cancellationToken);
    }
  }

  async function handleApproval(
    decision: "approve" | "reject",
    displayedRun: ActiveRun | null,
  ) {
    const run = displayedRun;
    const approvalId = run?.pending_approval_ref;
    if (
      !run ||
      run.status !== "waiting_approval" ||
      !approvalId ||
      working ||
      workingTokenRef.current !== null
    ) {
      return;
    }
    const expectedStateVersion = run.state_version;
    const operation = operationForSession(run.sessionId, run.run_id);
    if (!operation) return;
    const workingToken = acquireWorkingToken();
    setErrorMessage(null);
    setDecidingApproval(true);
    try {
      if (!isCurrentOperation(operation)) return;
      const latest = await agentClient.getRunStatus(
        operation.sessionId,
        run.run_id,
        operation.identity.controller.signal,
      );
      if (!isCurrentOperation(operation)) return;
      updateActiveRun(latest, operation.sessionId);
      if (
        latest.status !== "waiting_approval" ||
        latest.pending_approval_ref !== approvalId ||
        latest.state_version !== expectedStateVersion
      ) {
        setErrorMessage("审批状态已变化，已刷新当前状态。请重新确认后操作。");
        return;
      }
      if (!isCurrentOperation(operation)) return;
      const receipt = await agentClient.approveRun(
        operation.sessionId,
        run.run_id,
        approvalId,
        newId(),
        latest.state_version,
        decision,
        operation.identity.controller.signal,
      );
      // The receipt is the durable commit of the decision: whatever the cached Run
      // status still says, this approval must not present an actionable form again
      // while the resume command runs.
      setDecidedApprovalIds((current) => new Set(current).add(approvalId));
      if (!isCurrentOperation(operation)) return;
      let status = await agentClient.getRunStatus(
        operation.sessionId,
        run.run_id,
        operation.identity.controller.signal,
      );
      if (!isCurrentOperation(operation)) return;
      updateActiveRun(status, operation.sessionId);
      const decidedActivity = useRunExecutionStore
        .getState()
        .runs.get(run.run_id)
        ?.activities?.find(
          (activity) => activity.kind === "approval" && activity.id === approvalId,
        );
      const capabilityId = approvalDetail?.capability_id ?? decidedActivity?.capabilityId;
      // Only the collection import is labelled as an import; other approvals keep
      // the generic "executing" wording.
      const importApproval = capabilityId === "otakuneko.library_sync_apply";
      markResolvedInteractionShown();
      setResolvedInteraction({
        kind: "approval",
        toolName: toolSummary(capabilityId),
        decision: decision === "approve" ? "approved" : "rejected",
        approvalId,
      });
      setApprovalDetail(null);
      // The receipt is the durable commit of the decision: collapse the approval
      // card and free the composer now, before the authorized execution starts.
      setDecidingApproval(false);
      if (
        (receipt.status === "approved" || receipt.status === "rejected") &&
        status.status === "waiting_approval" &&
        status.pending_approval_ref === approvalId
      ) {
        const modelCommand = resolveModelCommandTarget();
        if ("error" in modelCommand) {
          setErrorMessage(modelCommand.error);
          return;
        }
        if (!isCurrentOperation(operation)) return;
        setAuthorizedExecution(
          decision === "approve"
            ? importApproval
              ? "已批准，正在导入..."
              : "已批准，正在执行..."
            : "已拒绝，正在继续...",
        );
        // The resume command commits durable model events before it returns its
        // final status, so watching from that returned cursor would skip them
        // (and the usage settlement with them). Remember where the projection
        // stood before the command and replay from there instead.
        const resumeAfterSequence = status.last_durable_sequence ?? 0;
        try {
          status = await agentClient.resumeRun(
            operation.sessionId,
            run.run_id,
            newId(),
            status.state_version,
            {
              ...modelCommand.target,
              signal: operation.identity.controller.signal,
            },
          );
          if (!isCurrentOperation(operation)) return;
          updateActiveRun(status, operation.sessionId);
        } catch {
          if (!isCurrentOperation(operation)) return;
          await refreshRunAfterConflict(operation);
          if (!isCurrentOperation(operation)) return;
          setErrorMessage(
            decision === "approve" && importApproval
              ? "审批已记录，但执行结果尚未确认；可稍后用「核对结果并继续」查询原导入回执。"
              : "审批已记录，但执行结果尚未确认；状态已刷新。",
          );
          return;
        } finally {
          setAuthorizedExecution(null);
        }
        releaseWorkingToken(workingToken);
        setDecidingApproval(false);
        await watchRun(
          operation.sessionId,
          run.run_id,
          resumeAfterSequence,
          operation.identity,
        );
      }
    } catch (error) {
      if (!isCurrentOperation(operation)) return;
      const modelMessage =
        error instanceof ApiError ? knownFailureMessage(error.code) : null;
      if (modelMessage) {
        setErrorMessage(modelMessage, {
          code: error instanceof ApiError ? error.code : null,
          detail: error instanceof ApiError ? `HTTP ${error.status}` : null,
        });
        return;
      }
      if (
        error &&
        typeof error === "object" &&
        "status" in error &&
        (error as { status?: unknown }).status === 409
      ) {
        await refreshRunAfterConflict(operation);
        if (!isCurrentOperation(operation)) return;
        setErrorMessage("审批状态已变化，已刷新当前状态。请确认后再操作。");
      } else {
        await refreshRunAfterConflict(operation);
        if (!isCurrentOperation(operation)) return;
        setErrorMessage("审批结果尚未确认，状态已刷新；不会自动重发审批命令。");
      }
    } finally {
      releaseWorkingToken(workingToken);
      setDecidingApproval(false);
    }
  }

  async function handleResume(options?: { allowStrandedApproval?: boolean }) {
    const run = activeRunRef.current;
    const allowStranded = Boolean(options?.allowStrandedApproval);
    if (
      !run ||
      (!RECOVERABLE_STATUSES.has(run.status) &&
        !(allowStranded && run.status === "waiting_approval")) ||
      working ||
      workingTokenRef.current !== null
    ) {
      return;
    }
    const operation = operationForSession(run.sessionId, run.run_id);
    if (!operation) return;
    const modelCommand = resolveModelCommandTarget();
    if ("error" in modelCommand) {
      setErrorMessage(modelCommand.error);
      return;
    }
    const workingToken = acquireWorkingToken();
    setErrorMessage(null);
    try {
      if (!isCurrentOperation(operation)) return;
      const latest = await agentClient.getRunStatus(
        operation.sessionId,
        run.run_id,
        operation.identity.controller.signal,
      );
      if (!isCurrentOperation(operation)) return;
      updateActiveRun(latest, operation.sessionId);
      if (
        !RECOVERABLE_STATUSES.has(latest.status) &&
        !(allowStranded && latest.status === "waiting_approval")
      ) {
        return;
      }
      if (!isCurrentOperation(operation)) return;
      // Resume commits durable events before it returns, so the live watch must
      // start from the cursor observed before the command, not the returned one.
      const resumeAfterSequence = latest.last_durable_sequence ?? 0;
      const status = await agentClient.resumeRun(
        operation.sessionId,
        run.run_id,
        newId(),
        latest.state_version,
        {
          ...modelCommand.target,
          signal: operation.identity.controller.signal,
        },
      );
      if (!isCurrentOperation(operation)) return;
      updateActiveRun(status, operation.sessionId);
      releaseWorkingToken(workingToken);
      await watchRun(
        operation.sessionId,
        run.run_id,
        resumeAfterSequence,
        operation.identity,
      );
    } catch (error) {
      if (!isCurrentOperation(operation)) return;
      const modelMessage =
        error instanceof ApiError ? knownFailureMessage(error.code) : null;
      if (modelMessage) {
        setErrorMessage(modelMessage, {
          code: error instanceof ApiError ? error.code : null,
          detail: error instanceof ApiError ? `HTTP ${error.status}` : null,
        });
        return;
      }
      await refreshRunAfterConflict(operation);
      if (!isCurrentOperation(operation)) return;
      setErrorMessage(
        error &&
          typeof error === "object" &&
          "status" in error &&
          (error as { status?: unknown }).status === 409
          ? "Run 状态已变化，已刷新当前状态。"
          : "恢复结果尚未确认，状态已刷新；不会自动重发恢复命令。",
      );
    } finally {
      releaseWorkingToken(workingToken);
    }
  }

  // A Run parked on WAITING_RECONCILIATION is alive but idle: the backend only
  // reconciles the unknown tool result when the Run is resumed. This reuses the
  // resume command; it never retries the tool call itself.
  async function handleReconcile() {
    const run = activeRunRef.current;
    if (
      !run ||
      run.status !== "waiting_reconciliation" ||
      reconciling ||
      working ||
      workingTokenRef.current !== null
    ) {
      return;
    }
    const operation = operationForSession(run.sessionId, run.run_id);
    if (!operation) return;
    const modelCommand = resolveModelCommandTarget();
    if ("error" in modelCommand) {
      setErrorMessage(modelCommand.error);
      return;
    }
    const workingToken = acquireWorkingToken();
    setErrorMessage(null);
    setReconciling(true);
    try {
      if (!isCurrentOperation(operation)) return;
      const latest = await agentClient.getRunStatus(
        operation.sessionId,
        run.run_id,
        operation.identity.controller.signal,
      );
      if (!isCurrentOperation(operation)) return;
      updateActiveRun(latest, operation.sessionId);
      if (latest.status !== "waiting_reconciliation") return;
      if (!isCurrentOperation(operation)) return;
      // Reconciliation resumes the Run synchronously, so replay from the cursor
      // captured before the command just like the approval path.
      const resumeAfterSequence = latest.last_durable_sequence ?? 0;
      const status = await agentClient.resumeRun(
        operation.sessionId,
        run.run_id,
        newId(),
        latest.state_version,
        {
          ...modelCommand.target,
          signal: operation.identity.controller.signal,
        },
      );
      if (!isCurrentOperation(operation)) return;
      updateActiveRun(status, operation.sessionId);
      if (status.status === "waiting_reconciliation") {
        // The receipt is still pending because the original execution has not
        // stopped: the Run stays parked so the retry cannot import twice.
        setErrorMessage("原执行仍在进行，未继续导入；请稍后再次核对。");
        releaseWorkingToken(workingToken);
        return;
      }
      releaseWorkingToken(workingToken);
      await watchRun(
        operation.sessionId,
        run.run_id,
        resumeAfterSequence,
        operation.identity,
      );
    } catch (error) {
      if (!isCurrentOperation(operation)) return;
      const modelMessage =
        error instanceof ApiError ? knownFailureMessage(error.code) : null;
      if (modelMessage) {
        setErrorMessage(modelMessage, {
          code: error instanceof ApiError ? error.code : null,
          detail: error instanceof ApiError ? `HTTP ${error.status}` : null,
        });
        return;
      }
      await refreshRunAfterConflict(operation);
      if (!isCurrentOperation(operation)) return;
      setErrorMessage(
        error &&
          typeof error === "object" &&
          "status" in error &&
          (error as { status?: unknown }).status === 409
          ? "Run 状态已变化，已刷新当前状态。"
          : "核对结果尚未确认，状态已刷新；不会自动重复核对。",
      );
    } finally {
      releaseWorkingToken(workingToken);
      setReconciling(false);
    }
  }

  async function handleAnswerQuestion(answers: PendingQuestionAnswer[]) {
    const run = activeRunRef.current;
    const question = run?.pending_question ?? null;
    if (
      !run ||
      run.status !== "waiting_input" ||
      !question ||
      working ||
      workingTokenRef.current !== null
    ) {
      return;
    }
    const operation = operationForSession(run.sessionId, run.run_id);
    if (!operation) return;
    const modelCommand = resolveModelCommandTarget();
    if ("error" in modelCommand) {
      setAnswerError(modelCommand.error);
      return;
    }
    const workingToken = acquireWorkingToken();
    setAnswerError(null);
    setAnsweringQuestion(true);
    try {
      const latest = await agentClient.getRunStatus(
        operation.sessionId,
        run.run_id,
        operation.identity.controller.signal,
      );
      if (!isCurrentOperation(operation)) return;
      updateActiveRun(latest, operation.sessionId);
      const latestQuestion =
        latest.status === "waiting_input" ? latest.pending_question : null;
      if (
        !latestQuestion ||
        latestQuestion.question_id !== question.question_id
      ) {
        setAnswerError("问题状态已变化，已刷新当前状态。请确认后再回答。");
        return;
      }
      // Answering resumes the Run synchronously on the server; capture the
      // pre-command cursor so the watch replays durable events (including
      // model usage) committed while the answer was being processed.
      const answerAfterSequence = latest.last_durable_sequence ?? 0;
      const answerResult = await agentClient.answerQuestion(
        operation.sessionId,
        run.run_id,
        latestQuestion,
        newId(),
        latest.state_version,
        answers,
        {
          ...modelCommand.target,
          signal: operation.identity.controller.signal,
        },
      );
      if (!isCurrentOperation(operation)) return;
      setAnsweredQuestionKey(`${run.run_id}:${latestQuestion.question_id}`);
      updateActiveRun(answerResult, operation.sessionId);
      const items = latestQuestion.questions ?? [];
      const describeAnswer = (answer: PendingQuestionAnswer): string => {
        const item = items.find((entry) => entry.question_id === answer.question_id);
        const parts = (answer.option_ids ?? []).map(
          (optionId) =>
            item?.options.find((option) => option.option_id === optionId)?.label ??
            optionId,
        );
        if (answer.option_id) {
          parts.push(
            item?.options.find((option) => option.option_id === answer.option_id)
              ?.label ?? answer.option_id,
          );
        }
        if (answer.text) parts.push(answer.text);
        return parts.join("、");
      };
      const answerText =
        items.length > 1
          ? items
              .map((item) => {
                const matched = answers.find(
                  (answer) => answer.question_id === item.question_id,
                );
                return `${item.question}：${matched ? describeAnswer(matched) : "未回答"}`;
              })
              .join("；")
          : answers.length > 0
            ? describeAnswer(answers[0])
            : "";
      markResolvedInteractionShown();
      setResolvedInteraction({
        kind: "question",
        question:
          items.length > 1
            ? items.map((item) => item.question).join(" / ")
            : (items[0]?.question ?? latestQuestion.question ?? ""),
        answer: answerText,
      });
      releaseWorkingToken(workingToken);
      void watchRun(
        operation.sessionId,
        run.run_id,
        answerAfterSequence,
        operation.identity,
      );
    } catch (error) {
      if (!isCurrentOperation(operation)) return;
      const modelMessage =
        error instanceof ApiError ? knownFailureMessage(error.code) : null;
      if (modelMessage) {
        setAnswerError(modelMessage);
        return;
      }
      if (
        error &&
        typeof error === "object" &&
        "status" in error &&
        (error as { status?: unknown }).status === 409
      ) {
        await refreshRunAfterConflict(operation);
        if (!isCurrentOperation(operation)) return;
        setAnswerError("问题状态已变化，已刷新当前状态。请确认后再回答。");
      } else {
        setAnswerError("回答提交失败，请重试。");
      }
    } finally {
      releaseWorkingToken(workingToken);
      setAnsweringQuestion(false);
    }
  }

  const currentRun =
    activeRun?.sessionId === activeSessionId ? activeRun : null;
  // A restored projection paints its cached Run state before the transcript
  // reload resolves; keep the streaming presentation during that window so the
  // rows of a still-executing Run are not settled as an unknown outcome.
  const loadingRun =
    loading && (currentRun === null || !isTerminal(currentRun.status));
  // 用量摘要只展示当前选中 Run 的公开结算：受理后未结算且未终态保持空态，
  // 终态但没有可用结算时提示「用量不可用」。
  const currentRunTerminal =
    currentRun !== null && isTerminal(currentRun.status);
  const currentRunUsage = currentRun
    ? (runUsages.get(currentRun.run_id) ?? emptyRunUsage(currentRun.run_id))
    : null;
  // 状态栏由 ChatInput 内的 RunUsageStatus 渲染：仅在仍在实时跟踪或处于
  // 明确等待态时显示「运行中」，避免流异常退出后与输入框状态分裂。
  const runUsageRunning =
    currentRun !== null &&
    !currentRunTerminal &&
    (loadingRun ||
      currentRun.status === "waiting_approval" ||
      currentRun.status === "waiting_input" ||
      currentRun.status === "waiting_reconciliation");
  // 权限模式始终表示「下一次发送时生效」的选择。Run 进行中仍可修改，但当前
  // Run 使用提交时的权限快照，修改只影响下一轮，界面不暴露「新 Run / 当前 Run」。
  const pendingQuestion =
    currentRun?.status === "waiting_input" &&
    currentRun.pending_question &&
    `${currentRun.run_id}:${currentRun.pending_question.question_id}` !==
      answeredQuestionKey
      ? currentRun.pending_question
      : null;

  const pendingQuestionId = pendingQuestion?.question_id;
  const pendingApprovalRef =
    currentRun?.status === "waiting_approval"
      ? (currentRun.pending_approval_ref ?? null)
      : null;
  const pendingApprovalActivity = pendingApprovalRef
    ? cachedRuns
        .get(currentRun!.run_id)
        ?.activities?.find(
          (activity) =>
            activity.kind === "approval" && activity.id === pendingApprovalRef,
        )
    : undefined;
  const pendingApprovalSettled =
    pendingApprovalActivity !== undefined &&
    pendingApprovalActivity.status !== "pending" &&
    pendingApprovalActivity.status !== "running";
  // The cached Run status can lag behind the durable decision while the resume
  // command runs; a decided approval is never offered for a second decision.
  const pendingApprovalId =
    pendingApprovalRef && !decidedApprovalIds.has(pendingApprovalRef)
      ? pendingApprovalRef
      : null;
  const currentRunView = currentRun
    ? runView(currentRun, {
        waitingApproval: Boolean(pendingApprovalId) && !pendingApprovalSettled,
        waitingInput: Boolean(pendingQuestion),
      })
    : undefined;
  const toolExecuting = Boolean(
    currentRun &&
      (cachedRuns.get(currentRun.run_id)?.activities ?? []).some(
        (activity) => activity.kind === "tool" && activity.status === "running",
      ),
  );
  // 网页检索：仅在能确认时展示本 Run 状态（发送时记录或已出现调用事件）；
  // 无法确认时不猜测，避免把历史 Run 误标为「已关闭」。
  const currentRunWebRetrievalCalls = currentRun
    ? (cachedRuns.get(currentRun.run_id)?.activities ?? []).filter(
        (activity) =>
          activity.kind === "tool" &&
          activity.capabilityId === "web-retrieval",
      ).length
    : 0;
  const currentRunWebRetrieval: WebRetrievalComposerState["currentRun"] =
    currentRun &&
    (webRetrievalRunsRef.current.has(currentRun.run_id) ||
      currentRunWebRetrievalCalls > 0)
      ? { allowed: true, calledCount: currentRunWebRetrievalCalls }
      : null;
  const webRetrievalDeployment = webRetrievalConfig?.deployment ?? null;
  const webRetrievalAvailable = webRetrievalDeployment?.available ?? false;
  // 未配置/已暂停：chat 里的网页检索 chip 可以跳到应用内可信设置页修复；
  // 部署禁用或未授权无法在设置里解决，保持禁用。跳转不会自动发送或付费。
  const webRetrievalNeedsSetup =
    webRetrievalDeployment !== null &&
    !webRetrievalAvailable &&
    (webRetrievalDeployment.unavailable_reason === "web_retrieval_unconfigured" ||
      webRetrievalDeployment.unavailable_reason === "web_retrieval_paused" ||
      !webRetrievalDeployment.configured);
  // Composer 开关只表示下一次发送的意愿：单次选择，默认不启用。
  const webRetrievalSelected =
    webRetrievalAvailable && webRetrievalChoice === true;
  const webRetrievalUnavailableReason = webRetrievalDeployment?.unavailable_reason
    ? WEB_RETRIEVAL_UNAVAILABLE_REASON_LABELS[
        webRetrievalDeployment.unavailable_reason
      ]
    : webRetrievalConfig
      ? "网页检索当前不可用"
      : webRetrievalConfigLoading
        ? "正在读取网页检索配置"
        : "网页检索配置不可用";
  const onboardingLegacySuppressed = isLegacyV1Suppressed(onboardingSettings);
  const onboardingStepsComplete = isV2StepsComplete(onboardingV2Steps);
  const derivedOnboardingAct: 1 | 2 | 3 =
    onboardingStepsComplete || onboardingV2Phase === "completed"
      ? 3
      : onboardingModelReadiness === "ready"
        ? 2
        : 1;
  const currentOnboardingAct: 1 | 2 | 3 =
    reportedOnboardingAct ?? derivedOnboardingAct;
  const derivedOnboardingStep: OnboardingV2StepId | null =
    currentOnboardingAct === 2
      ? onboardingV2CurrentStep &&
        !isTerminalV2StepStatus(
          onboardingV2Steps[onboardingV2CurrentStep]?.status,
        )
        ? onboardingV2CurrentStep
        : resolveNextV2Step(onboardingV2Steps)
      : null;
  const activeOnboardingStep: OnboardingV2StepId | null =
    currentOnboardingAct === 2
      ? (reportedOnboardingStep ?? derivedOnboardingStep)
      : null;
  const hasPriorChatHistory =
    sessions.length > 0 &&
    sessions.some((session) => {
      if (session.id !== activeSessionId) return true;
      const meta = cachedSessionMeta.get(session.id);
      if (
        meta &&
        (meta.maxPosition > 0 ||
          Boolean(meta.activeRunId) ||
          Boolean(meta.lastRunId) ||
          Boolean(meta.lastRunStatus))
      ) {
        return true;
      }
      return session.title !== "新对话";
    });
  const isAct2InlineChatActive =
    act2InlineChat !== null &&
    act2InlineChat.sessionId === activeSessionId &&
    currentOnboardingAct === 2 &&
    onboardingV2Phase !== "paused" &&
    onboardingV2Phase !== "completed";
  const canAutoOpenOnboarding =
    sessionsLoaded &&
    !onboardingLegacySuppressed &&
    (showingFreshAct3 ||
      isAct2InlineChatActive ||
      (!hasPriorChatHistory &&
        messages.length === 0 &&
        !currentRunView &&
        onboardingV2Phase !== "completed" &&
        onboardingV2Phase !== "paused"));
  const showConversationalOnboarding =
    authStatus === "authenticated" &&
    onboardingLoaded &&
    (onboardingForcedOpen || canAutoOpenOnboarding);
  const isAct2OnboardingVisible =
    showConversationalOnboarding && currentOnboardingAct === 2;
  const act2Placeholder =
    isAct2OnboardingVisible && activeOnboardingStep
      ? ONBOARDING_STEP_PLACEHOLDERS[activeOnboardingStep]
      : undefined;

  useEffect(() => {
    if (!showConversationalOnboarding) {
      setReportedOnboardingAct(null);
      setReportedOnboardingStep(null);
      setAct2InlineChat(null);
      prevOnboardingStepRef.current = null;
      return;
    }
    if (currentOnboardingAct !== 2) {
      setAct2InlineChat(null);
      prevOnboardingStepRef.current = null;
      return;
    }
    const prevStep = prevOnboardingStepRef.current;
    if (prevStep && activeOnboardingStep && prevStep !== activeOnboardingStep) {
      setAct2InlineChat((prev) =>
        prev ? { ...prev, startIndex: messagesRef.current.length } : null,
      );
    }
    prevOnboardingStepRef.current = activeOnboardingStep;
  }, [activeOnboardingStep, currentOnboardingAct, showConversationalOnboarding]);

  const act2LiveMessages = useMemo<OnboardingLiveMessage[]>(() => {
    if (
      !isAct2OnboardingVisible ||
      !act2InlineChat ||
      act2InlineChat.sessionId !== activeSessionId
    ) {
      return [];
    }
    return messages
      .slice(act2InlineChat.startIndex)
      .filter(
        (m): m is Message & { role: "user" | "assistant" } =>
          m.role === "user" || m.role === "assistant",
      )
      .map((m) => ({
        id: m.id,
        role: m.role,
        content: m.content,
      }));
  }, [act2InlineChat, activeSessionId, isAct2OnboardingVisible, messages]);

  const composerPlaceholder = authorizedExecution
    ? authorizedExecution
    : answeringQuestion || decidingApproval
      ? "正在提交..."
      : pendingQuestion
        ? "等待你回答上方问题..."
        : pendingApprovalId
          ? "等待你的授权..."
          : currentRun?.status === "waiting_reconciliation"
            ? "等待核对结果，请点击「核对结果并继续」..."
            : loadingRun
            ? toolExecuting
              ? "正在处理..."
              : "正在生成回复..."
            : act2Placeholder;

  useEffect(() => {
    setAnswerError(null);
  }, [activeSessionId, currentRun?.run_id, pendingQuestionId]);

  const lastPendingInteractionRef = useRef<string | null>(null);
  useEffect(() => {
    const pendingId = pendingQuestionId ?? pendingApprovalId;
    if (pendingId && lastPendingInteractionRef.current !== pendingId) {
      clearResolvedInteraction();
    }
    lastPendingInteractionRef.current = pendingId ?? null;
  }, [clearResolvedInteraction, pendingApprovalId, pendingQuestionId]);

  useEffect(() => {
    clearResolvedInteraction();
  }, [activeSessionId, clearResolvedInteraction]);

  // A resumed Run that settles without streaming any further activity (for
  // example a rejected approval that ends the turn) must not leave the
  // completed interaction summary on screen. The same holds for a question the
  // answer already resumed: the summary is feedback, not a permanent part of
  // the composer. The dismissal still honors the minimum readable time
  // measured from the decision.
  useEffect(() => {
    if (!resolvedInteraction || !currentRun) return;
    if (
      currentRun.status === "waiting_approval" ||
      currentRun.status === "waiting_input"
    ) {
      return;
    }
    requestResolvedInteractionDismiss();
  }, [currentRun, requestResolvedInteractionDismiss, resolvedInteraction]);

  // GlobalEventsProvider writes authoritative `run.state` updates (including
  // `waiting_approval` / `waiting_input` / terminal states) into the shared
  // execution store. Mirror advances back into ChatPage's local `activeRun` so
  // ApprovalPanel still appears even if the per-Run SSE stream lagged or dropped.
  const cachedCurrentRun = currentRun
    ? cachedRuns.get(currentRun.run_id)
    : undefined;
  const cachedCurrentRunStatus =
    cachedCurrentRun?.sessionId === currentRun?.sessionId
      ? (cachedCurrentRun?.status ?? null)
      : null;
  const cachedCurrentRunVersion =
    cachedCurrentRun?.sessionId === currentRun?.sessionId
      ? (cachedCurrentRun?.stateVersion ?? 0)
      : 0;
  const lastSyncedCacheKeyRef = useRef<string | null>(null);
  useEffect(() => {
    if (!currentRun || !cachedCurrentRunStatus) return;
    if (isTerminal(currentRun.status)) return;
    const localProjected = toRunExecutionStatus(currentRun.status);
    const statusAdvanced = cachedCurrentRunStatus !== localProjected;
    const versionAdvanced =
      cachedCurrentRunVersion > (currentRun.state_version ?? 0);
    if (!statusAdvanced && !versionAdvanced) return;
    if (
      cachedCurrentRunStatus !== "waiting_approval" &&
      cachedCurrentRunStatus !== "waiting_input" &&
      cachedCurrentRunStatus !== "waiting_reconciliation" &&
      !RUN_EXECUTION_TERMINAL_STATUSES.has(cachedCurrentRunStatus)
    ) {
      return;
    }
    const syncKey = `${currentRun.run_id}:${cachedCurrentRunStatus}:${cachedCurrentRunVersion}`;
    if (lastSyncedCacheKeyRef.current === syncKey) return;
    lastSyncedCacheKeyRef.current = syncKey;
    const identity = identityRequestRef.current;
    if (!identity || !isCurrentIdentity(identity)) return;
    const sessionId = currentRun.sessionId;
    const runId = currentRun.run_id;
    let cancelled = false;
    void agentClient
      .getRunStatus(sessionId, runId, identity.controller.signal)
      .then((latest) => {
        if (
          cancelled ||
          !isCurrentIdentity(identity) ||
          activeSessionRef.current !== sessionId ||
          activeRunRef.current?.run_id !== runId
        ) {
          return;
        }
        updateActiveRun(latest, sessionId);
        if (isTerminal(latest.status)) {
          void loadTranscript(sessionId, identity, undefined, runId);
        }
      })
      .catch(() => {
        if (lastSyncedCacheKeyRef.current === syncKey) {
          lastSyncedCacheKeyRef.current = null;
        }
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    cachedCurrentRunStatus,
    cachedCurrentRunVersion,
    currentRun?.run_id,
    currentRun?.sessionId,
    currentRun?.status,
    currentRun?.state_version,
  ]);

  useEffect(() => {
    setApprovalDetail(null);
    if (!pendingApprovalId || !currentRun) {
      setApprovalDetailLoading(false);
      return;
    }
    let cancelled = false;
    const sessionId = currentRun.sessionId;
    const runId = currentRun.run_id;
    setApprovalDetailLoading(true);
    void agentClient
      .approvalDetail(sessionId, runId, pendingApprovalId)
      .then((response) => {
        if (!cancelled) setApprovalDetail(response.approval);
      })
      .catch(() => {
        if (!cancelled) setApprovalDetail(null);
      })
      .finally(() => {
        if (!cancelled) setApprovalDetailLoading(false);
      });
  return () => {
      cancelled = true;
    };
    // currentRun is captured for its identity fields only; status updates must
    // not refetch the approval detail on every state bump.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pendingApprovalId, currentRun?.run_id, currentRun?.sessionId]);

  // A refreshed terminal approval is rendered as read-only history instead of
  // an actionable form; the panel never invites a decision the server rejects.
  const terminalApprovalSummary: ResolvedInteraction | null =
    !resolvedInteraction &&
    approvalDetail &&
    approvalDetail.status !== "pending"
      ? {
          kind: "approval",
          toolName: toolSummary(approvalDetail.capability_id),
          decision:
            approvalDetail.status === "approved" ||
            approvalDetail.status === "consumed"
              ? "approved"
              : approvalDetail.status === "rejected"
                ? "rejected"
                : approvalDetail.status === "expired"
                  ? "expired"
                  : "revoked",
          approvalId: approvalDetail.approval_id,
        }
      : null;

  const strandedApprovalResumable =
    currentRun?.status === "waiting_approval" &&
    (approvalDetail?.status === "approved" ||
      approvalDetail?.status === "rejected");

  if (authStatus === "unauthenticated") {
    return <GuestWelcomeScreen />;
  }

  const blockingTopPanel = chatDisclosure.promptVisible ? (
    <ChatDisclosureBanner
      capabilities={chatDisclosure.capabilities}
      selectedProvider={selection?.provider ?? ""}
      onAcknowledge={() => {
        void chatDisclosure.acknowledge().then(() => {
          const queued = pendingDisclosureSendRef.current;
          pendingDisclosureSendRef.current = null;
          if (queued) {
            void handleSend(queued.text, queued.references, {
              skipDisclosureGate: true,
            });
          }
        });
      }}
      onDismiss={() => {
        pendingDisclosureSendRef.current = null;
        chatDisclosure.dismissPrompt();
      }}
    />
  ) : pendingQuestion ? (
    <AskUserPanel
      key={pendingQuestion.question_id}
      question={pendingQuestion}
      submitting={answeringQuestion}
      error={answerError}
      onSubmit={(answers) => void handleAnswerQuestion(answers)}
    />
  ) : terminalApprovalSummary ? (
    <InteractionSummary summary={terminalApprovalSummary} />
  ) : resolvedInteraction ? (
    <InteractionSummary summary={resolvedInteraction} />
  ) : pendingApprovalId ? (
    <ApprovalPanel
      key={pendingApprovalId}
      approvalId={pendingApprovalId}
      invocationId={currentRun?.pending_invocation_ref ?? null}
      capabilityId={pendingApprovalActivity?.capabilityId ?? null}
      actionId={pendingApprovalActivity?.actionId ?? null}
      detail={approvalDetail}
      detailLoading={approvalDetailLoading}
      webRetrievalPricing={
        webRetrievalDeployment
          ? {
              estimatedUnitPrice:
                webRetrievalDeployment.estimated_unit_price,
              maxCallsPerModelCall:
                webRetrievalDeployment.parameters.max_calls_per_run,
            }
          : null
      }
      submitting={decidingApproval || working}
      onApprove={() => {
        if (currentRun) void handleApproval("approve", currentRun);
      }}
      onReject={() => {
        if (currentRun) void handleApproval("reject", currentRun);
      }}
    />
  ) : null;

  const visibleSettingsCard =
    activeSettingsCard && activeSettingsCard.sessionId === activeSessionId
      ? activeSettingsCard
      : null;

  const waitingForSessionsBeforeWelcome =
    authStatus === "authenticated" &&
    !sessionsLoaded &&
    messages.length === 0 &&
    !currentRunView &&
    !showConversationalOnboarding;
  const showFullStageOnboarding =
    showConversationalOnboarding &&
    !(currentRun && RECOVERABLE_STATUSES.has(currentRun.status));

  const composerTopSlot =
    blockingTopPanel || visibleSettingsCard ? (
      <>
        {blockingTopPanel}
        {visibleSettingsCard ? (
          <div
            data-testid="chat-settings-card-slot"
            data-target-id={visibleSettingsCard.targetId}
            hidden={Boolean(blockingTopPanel)}
            aria-hidden={Boolean(blockingTopPanel) || undefined}
          >
            <SettingsCardHost
              ref={settingsCardHostRef}
              sessionId={visibleSettingsCard.sessionId}
              cardId={visibleSettingsCard.cardId}
              targetId={visibleSettingsCard.targetId}
              mode="chat"
              onCancel={handleCloseSettingsCard}
            />
          </div>
        ) : null}
      </>
    ) : undefined;

  return (
    <div className="chat-page flex min-h-0 w-full flex-1 relative overflow-hidden">
      <div className="chat-sidebar-surface hidden h-full w-60 shrink-0 md:block">
        <SessionPanel
          sessions={sessions}
          activeSessionId={activeSessionId}
          sessionSearch={sessionSearch}
          isDarkMode={isDarkMode}
          runStatuses={sessionRunStatuses}
          sessionMeta={cachedSessionMeta}
          onSearchChange={setSessionSearch}
          onCreateSession={() => void handleCreateSession()}
          onSwitchSession={(id) => void handleSwitchSession(id)}
          onDeleteSession={(id) => void handleDeleteSession(id)}
          embedded
        />
      </div>

      <div className="chat-canvas relative flex min-h-0 flex-1 flex-col overflow-hidden">
        <div
          ref={scrollContainerRef}
          className={
            showFullStageOnboarding
              ? "flex-1 min-h-0 overflow-hidden px-3 py-2 sm:px-4"
              : "flex-1 overflow-y-auto px-3 pt-4 pb-8 sm:px-4"
          }
          onScroll={(event) => {
            const element = event.currentTarget;
            const previousTop = lastScrollTopRef.current;
            lastScrollTopRef.current = element.scrollTop;
            const distance =
              element.scrollHeight - element.scrollTop - element.clientHeight;
            // A deliberate upward drag wins even inside the near-bottom band:
            // content growth must not pull the reader back down. Returning to
            // the band (or scrolling further down) resumes following.
            const next = resolveFollowAfterScroll(
              previousTop,
              element.scrollTop,
              distance,
            );
            if (next !== null) nearBottomRef.current = next;
          }}
        >
          <div
            className={`chat-reading-column flex flex-col ${
              showFullStageOnboarding
                ? "h-full min-h-0"
                : `gap-4 ${
                    messages.length === 0 && !showConversationalOnboarding
                      ? "min-h-full justify-center"
                      : messages.length === 0
                        ? "min-h-full"
                        : ""
                  }`
            }`}
          >
            {currentRun &&
              (RECOVERABLE_STATUSES.has(currentRun.status) ||
                strandedApprovalResumable) && (
                <button
                  type="button"
                  className="shrink-0"
                  disabled={working}
                  onClick={() =>
                    void handleResume({
                      allowStrandedApproval: strandedApprovalResumable,
                    })
                  }
                >
                  继续执行
                </button>
              )}
            {showConversationalOnboarding && (
              <div
                className={
                  showFullStageOnboarding
                    ? "flex min-h-0 flex-1 flex-col"
                    : "flex flex-col gap-2"
                }
              >
                {onboardingForcedOpen &&
                  (messages.length > 0 || currentOnboardingAct === 3) && (
                    <div className="flex shrink-0 justify-end">
                      <button
                        type="button"
                        data-testid="onboarding-close-reopened"
                        className="cursor-pointer rounded-md border border-[var(--ds-border-subtle)] bg-[var(--ds-surface-raised)] px-2.5 py-1 text-xs text-[var(--ds-text-secondary)] hover:text-[var(--ds-text-primary)]"
                        onClick={handleCloseOnboarding}
                      >
                        收起引导
                      </button>
                    </div>
                  )}
                <ConversationalOnboarding
                  sessionId={activeSessionId ?? "onboarding-new"}
                  instanceKey={`onboarding-${onboardingInstanceEpoch}`}
                  currentDraft={currentComposerDraft}
                  onPrefillPrompt={prefillComposerDraft}
                  onActChange={setReportedOnboardingAct}
                  onActiveStepChange={setReportedOnboardingStep}
                  liveMessages={act2LiveMessages}
                  liveThinking={Boolean(loadingRun) && act2InlineChat !== null}
                  onPause={handleCloseOnboarding}
                  onOpenMemorySettings={() => router.push("/settings/personal")}
                  initialWebRetrievalConfig={webRetrievalConfig ?? undefined}
                  forceOpen={onboardingForcedOpen}
                />
              </div>
            )}
            {messages.length === 0 &&
              !currentRunView &&
              !showConversationalOnboarding &&
              authStatus === "authenticated" &&
              chatDisclosure.needsAck && (
                <ChatDisclosureInlineCard
                  capabilities={chatDisclosure.capabilities}
                  selectedProvider={selection?.provider ?? ""}
                  onAcknowledge={() => void chatDisclosure.acknowledge()}
                />
              )}
            {!showConversationalOnboarding &&
              !waitingForSessionsBeforeWelcome && (
              <MessageList
                messages={messages}
                loading={Boolean(loadingRun)}
                activeRun={currentRunView}
                onRetry={() => void handleRetry()}
                retryPending={retrying}
                onReconcile={() => void handleReconcile()}
                reconcilePending={reconciling || working}
                reconcileBlockedReason={reconcileBlockedReason}
                onQuoteReference={queueComposerReference}
                onComposeGenuiDraft={composeGenuiDraft}
                onPrefillDraft={prefillComposerDraft}
                genuiAvailable={genuiAvailable}
                onNavigate={handleRestrictedNavigate}
                sessionId={activeSessionId}
              />
            )}
          </div>
        </div>

        {errorFeedback && (
          <div className="shrink-0 px-3 pb-2 sm:px-4">
            <ChatErrorNotice
              className="chat-reading-column"
              message={errorFeedback.message}
              code={errorFeedback.code}
              detail={errorFeedback.detail}
              role="alert"
              onDismiss={() => setErrorFeedback(null)}
            />
          </div>
        )}

        <ChatInput
          key={`${composerIdentityEpoch}:${activeSessionId ?? "new"}`}
          draftScope={draftScope}
          initialText={firstComposer && !activeSessionId && composerIdentityEpoch === 0 ? openingText : undefined}
          restoreDraft={draftRestore}
          onDraftChange={setCurrentComposerDraft}
          agentMode
          ready={selectionUsable && !working}
          onSend={handleSend}
          onStop={() => void handleCancel()}
          loading={Boolean(loadingRun)}
          cancelling={cancelling}
          selectedModel={selection?.modelId ?? ""}
          selectedProvider={selection?.provider ?? ""}
          onModelChange={handleModelChange}
          onOpenSettings={() => router.push("/console/models")}
          selectedRole="agent"
          onRoleChange={() => {}}
          permissionMode={permissionMode}
          onPermissionModeChange={setPermissionMode}
          webRetrieval={
            webOff ? {available:false, checked:false, loading:false, onCheckedChange:()=>{}} : webRetrievalConfig || webRetrievalConfigLoading
              ? {
                  available: webRetrievalAvailable,
                  unavailableReason: webRetrievalUnavailableReason,
                  loading: webRetrievalConfigLoading,
                  checked: webRetrievalSelected,
                  onCheckedChange: (checked) => setWebRetrievalChoice(checked),
                  unconfigured: webRetrievalNeedsSetup,
                  onConfigure: () =>
                    router.push("/console/settings/web-retrieval"),
                  currentRun: currentRunWebRetrieval,
                }
              : undefined
          }
          placeholder={composerPlaceholder}
          topSlot={composerTopSlot}
          runUsage={currentRunUsage}
          runUsageRunning={runUsageRunning}
          runUsageTerminal={currentRunTerminal}
          trialQuota={trialQuota}
          sendPaused={Boolean(pendingQuestion)}
        />

        <Drawer
          aria-label="会话历史"
          placement="left"
          open={isHistoryOpen}
          onClose={closeHistory}
          size={340}
          styles={{
            body: { padding: 0 },
            header: {
              background: "var(--surface-navigation)",
              borderBottom: "none",
            },
          }}
        >
          <SessionPanel
            sessions={sessions}
            activeSessionId={activeSessionId}
            sessionSearch={sessionSearch}
            isDarkMode={isDarkMode}
            runStatuses={sessionRunStatuses}
            sessionMeta={cachedSessionMeta}
            onSearchChange={setSessionSearch}
            onCreateSession={() => {
              void handleCreateSession();
              closeHistory();
            }}
            onSwitchSession={(id) => {
              void handleSwitchSession(id);
              closeHistory();
            }}
            onDeleteSession={(id) => {
              closeHistory();
              void handleDeleteSession(id);
            }}
            embedded
          />
        </Drawer>
      </div>
    </div>
  );
}
