"use client";

import { forwardRef, useCallback, useImperativeHandle, useRef } from "react";
import {
  DataSourceSettingsCard,
  type DataSourceSettingsTargetId,
} from "@/features/Integrations/DataSourceSettingsCard";
import { ModelSettingsCard } from "@/features/Models/ModelSettingsCard";
import {
  MemorySettingsCard,
  type MemorySettingsCardHandle,
} from "@/features/Personal/MemorySettingsCard";
import {
  StyleSettingsCard,
  type StyleSettingsCardHandle,
} from "@/features/Personalization/StyleSettingsCard";
import {
  AppearanceSettingsCard,
  type AppearanceSettingsCardHandle,
} from "@/features/Settings/AppearanceSettingsCard";
import { SETTINGS_TARGET_IDS } from "@/features/Settings/registry";
import {
  WebRetrievalSettingsCard,
  type WebRetrievalSettingsCardHandle,
} from "@/features/Settings/WebRetrievalSettingsCard";

/**
 * 主聊天允许挂载的设置卡片 target_id 白名单（RFC-67 §1.2 / §5 & ADR-0051）。
 * 未知或未接入的 target_id 一律返回 null 安全忽略。
 */
export const SUPPORTED_SETTINGS_CARD_TARGET_IDS = [
  SETTINGS_TARGET_IDS.GENERAL_APPEARANCE,
  SETTINGS_TARGET_IDS.AI_MODELS,
  SETTINGS_TARGET_IDS.AI_MODELS_TRIAL,
  SETTINGS_TARGET_IDS.DATA_SOURCES_BANGUMI_ACCOUNT,
  SETTINGS_TARGET_IDS.DATA_SOURCES_TMDB,
  SETTINGS_TARGET_IDS.AI_WEB_RETRIEVAL,
  SETTINGS_TARGET_IDS.AI_MEMORY,
  SETTINGS_TARGET_IDS.AI_STYLES,
] as const;

export type SupportedSettingsCardTargetId =
  (typeof SUPPORTED_SETTINGS_CARD_TARGET_IDS)[number];

/**
 * 仅允许转发非敏感草稿补丁（`applyAiPatch`）的 target_id 白名单。
 * 凭据类目标（`ai.models`、`ai.models.trial`、`data.sources.*`）严格排除在外。
 */
export const AI_PATCH_ALLOWED_SETTINGS_TARGETS = [
  SETTINGS_TARGET_IDS.GENERAL_APPEARANCE,
  SETTINGS_TARGET_IDS.AI_WEB_RETRIEVAL,
  SETTINGS_TARGET_IDS.AI_MEMORY,
  SETTINGS_TARGET_IDS.AI_STYLES,
] as const;

export type AiPatchAllowedSettingsTargetId =
  (typeof AI_PATCH_ALLOWED_SETTINGS_TARGETS)[number];

const SUPPORTED_TARGET_SET = new Set<string>(SUPPORTED_SETTINGS_CARD_TARGET_IDS);
const AI_PATCH_ALLOWED_SET = new Set<string>(AI_PATCH_ALLOWED_SETTINGS_TARGETS);

export function isSupportedSettingsCardTarget(
  targetId: string | null | undefined,
): targetId is SupportedSettingsCardTargetId {
  return Boolean(targetId && SUPPORTED_TARGET_SET.has(targetId));
}

export function canForwardSettingsAiPatch(
  targetId: string | null | undefined,
): targetId is AiPatchAllowedSettingsTargetId {
  return Boolean(targetId && AI_PATCH_ALLOWED_SET.has(targetId));
}

export interface SettingsAiPatchRequest {
  grantId: string;
  draftId: string;
  draftVersion: number;
  patch: Record<string, unknown>;
}

export type SettingsAiPatchRejectReason =
  | "read_only"
  | "no_active_grant"
  | "grant_mismatch"
  | "draft_mismatch"
  | "stale_version"
  | "invalid_patch"
  | "step_finalized"
  | "target_not_editable"
  | "target_mismatch"
  | "not_mounted";

export interface SettingsAiPatchResult {
  accepted: boolean;
  reason?: SettingsAiPatchRejectReason;
  draftVersion: number;
}

export interface SettingsCardHostHandle {
  /**
   * 仅当 targetId 处于可编辑非敏感白名单且与当前挂载卡片一致时，
   * 才将 AI 草稿补丁转发给对应卡片；纯本人凭据卡片永远拒绝转发。
   */
  applyAiPatch: (
    targetId: string,
    request: SettingsAiPatchRequest,
  ) => SettingsAiPatchResult;
}

export interface SettingsCardHostProps {
  sessionId: string;
  cardId: string;
  targetId: string;
  mode?: "chat" | "onboarding";
  readOnly?: boolean;
  readOnlySummary?: string;
  onCancel?: () => void;
}

type EditableSettingsCardHandle =
  | AppearanceSettingsCardHandle
  | WebRetrievalSettingsCardHandle
  | MemorySettingsCardHandle
  | StyleSettingsCardHandle;

/**
 * 主聊天统一设置卡片分发宿主（RFC-67 §1.2 / §5 & ADR-0051）。
 *
 * - 集中维护支持的 `target_id` 白名单分发与 `applyAiPatch` 安全转发边界；
 * - 凭据类卡片（`ai.models`、`ai.models.trial`、`data.sources.*`）纯本人操作，绝不挂 ref 或转发补丁；
 * - 未知或未接入的 `target_id` 返回 `null`，不抛出异常也不渲染任意组件。
 */
export const SettingsCardHost = forwardRef<
  SettingsCardHostHandle,
  SettingsCardHostProps
>(function SettingsCardHost(
  {
    sessionId,
    cardId,
    targetId,
    mode = "chat",
    readOnly = false,
    readOnlySummary,
    onCancel,
  },
  ref,
) {
  const editableCardRef = useRef<EditableSettingsCardHandle | null>(null);
  const setEditableCardRef = useCallback(
    (instance: EditableSettingsCardHandle | null) => {
      editableCardRef.current = instance;
    },
    [],
  );

  useImperativeHandle(
    ref,
    () => ({
      applyAiPatch(
        requestedTargetId: string,
        request: SettingsAiPatchRequest,
      ): SettingsAiPatchResult {
        if (readOnly) {
          return {
            accepted: false,
            reason: "read_only",
            draftVersion: 0,
          };
        }
        if (!canForwardSettingsAiPatch(requestedTargetId)) {
          return {
            accepted: false,
            reason: "target_not_editable",
            draftVersion: 0,
          };
        }
        if (requestedTargetId !== targetId) {
          return {
            accepted: false,
            reason: "target_mismatch",
            draftVersion: 0,
          };
        }
        const handle = editableCardRef.current;
        if (!handle) {
          return {
            accepted: false,
            reason: "not_mounted",
            draftVersion: 0,
          };
        }
        return handle.applyAiPatch(request);
      },
    }),
    [readOnly, targetId],
  );

  if (!isSupportedSettingsCardTarget(targetId)) {
    return null;
  }

  const cardKey = `${sessionId}:${cardId}:${targetId}`;

  switch (targetId) {
    case SETTINGS_TARGET_IDS.GENERAL_APPEARANCE:
      return (
        <AppearanceSettingsCard
          key={cardKey}
          ref={setEditableCardRef}
          sessionId={sessionId}
          cardId={cardId}
          targetId={targetId}
          mode={mode}
          readOnly={readOnly}
          readOnlySummary={readOnlySummary}
          onCancel={onCancel}
        />
      );
    case SETTINGS_TARGET_IDS.AI_MODELS:
      return (
        <ModelSettingsCard
          key={cardKey}
          sessionId={sessionId}
          cardId={cardId}
          targetId={targetId}
          mode={mode}
          readOnly={readOnly}
          readOnlySummary={readOnlySummary}
        />
      );
    case SETTINGS_TARGET_IDS.AI_MODELS_TRIAL:
      return (
        <ModelSettingsCard
          key={cardKey}
          sessionId={sessionId}
          cardId={cardId}
          targetId={targetId}
          mode={mode}
          readOnly={readOnly}
          readOnlySummary={readOnlySummary}
          defaultTab="trial"
        />
      );
    case SETTINGS_TARGET_IDS.DATA_SOURCES_BANGUMI_ACCOUNT:
    case SETTINGS_TARGET_IDS.DATA_SOURCES_TMDB:
      return (
        <DataSourceSettingsCard
          key={cardKey}
          sessionId={sessionId}
          cardId={cardId}
          targetId={targetId as DataSourceSettingsTargetId}
          mode={mode}
          readOnly={readOnly}
          readOnlySummary={readOnlySummary}
        />
      );
    case SETTINGS_TARGET_IDS.AI_WEB_RETRIEVAL:
      return (
        <WebRetrievalSettingsCard
          key={cardKey}
          ref={setEditableCardRef}
          sessionId={sessionId}
          cardId={cardId}
          targetId={targetId}
          mode={mode}
          readOnly={readOnly}
          readOnlySummary={readOnlySummary}
          onCancel={onCancel}
        />
      );
    case SETTINGS_TARGET_IDS.AI_MEMORY:
      return (
        <MemorySettingsCard
          key={cardKey}
          ref={setEditableCardRef}
          sessionId={sessionId}
          cardId={cardId}
          targetId={targetId}
          mode={mode}
          readOnly={readOnly}
          readOnlySummary={readOnlySummary}
          onCancel={onCancel}
        />
      );
    case SETTINGS_TARGET_IDS.AI_STYLES:
      return (
        <StyleSettingsCard
          key={cardKey}
          ref={setEditableCardRef}
          sessionId={sessionId}
          cardId={cardId}
          targetId={targetId}
          mode={mode}
          readOnly={readOnly}
          readOnlySummary={readOnlySummary}
          onCancel={onCancel}
        />
      );
    default:
      return null;
  }
});
