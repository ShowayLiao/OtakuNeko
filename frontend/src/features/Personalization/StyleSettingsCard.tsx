"use client";

import { Button, Checkbox } from "antd";
import { Check, Info, Sparkles } from "lucide-react";
import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  ChatSettingsCard,
  type ChatSettingsCardStatus,
} from "@/components/chat/ChatSettingsCard";
import { SETTINGS_TARGET_IDS } from "@/features/Settings/registry";
import { SettingsHelpButton } from "@/features/Settings/components/SettingsPrimitives";
import { IDENTITY_CHANGED_EVENT } from "@/services/agent/identity";
import { settingsService } from "@/services/v2/settings";
import type { SettingsEditGrant } from "@/services/v2/types";
import { useAuthStore } from "@/stores/useAuthStore";
import { saveStylePreferences } from "./storage";
import {
  BUILTIN_STYLE_PROFILES,
  DEFAULT_STYLE_PROFILE_ID,
  getBuiltinStyleProfile,
  type StylePreferences,
} from "./types";
import { useStylePreferences } from "./useStylePreferences";

export const STYLE_ALLOWED_FIELDS = ["preset_id"] as const;

export type StyleEditableField = (typeof STYLE_ALLOWED_FIELDS)[number];

export const STYLE_FIELD_LABELS: Readonly<Record<StyleEditableField, string>> = {
  preset_id: "内置预设风格",
};

export type StyleCardMode = "chat" | "onboarding";

export type StyleOnboardingOutcome =
  | "saved"
  | "kept_current"
  | "skipped"
  | "failed"
  | "unverified"
  | "dismissed";

export interface StyleAiPatchRequest {
  grantId: string;
  draftId: string;
  draftVersion: number;
  patch: Record<string, unknown>;
}

export interface StyleAiPatchResult {
  accepted: boolean;
  reason?:
    | "read_only"
    | "no_active_grant"
    | "grant_mismatch"
    | "draft_mismatch"
    | "stale_version"
    | "invalid_patch"
    | "step_finalized";
  draftVersion: number;
}

export interface StyleSettingsCardHandle {
  /**
   * 仅当 grantId、draftId 完全匹配且 draftVersion 严格大于当前版本时接受 AI 草稿补丁；
   * 仅允许内置预设 `preset_id`（default / natural / professional / direct），0 localStorage 写入。
   */
  applyAiPatch: (request: StyleAiPatchRequest) => StyleAiPatchResult;
  getDraftState: () => {
    draftId: string;
    draftVersion: number;
    grantId: string | null;
    presetId: string;
    savedPresetId: string;
    outcome: StyleOnboardingOutcome | null;
  };
}

export interface StyleSettingsCardProps {
  sessionId: string;
  cardId: string;
  draftId?: string;
  targetId?: string;
  title?: string;
  mode?: StyleCardMode;
  readOnly?: boolean;
  readOnlySummary?: string;
  /** 是否允许发起 AI 草稿授权（chat 默认 true；onboarding 默认 false，按 RFC-67 §3.1）。 */
  allowAiEdit?: boolean;
  initialPresetId?: string;
  grantTtlSeconds?: number;
  defaultCollapsed?: boolean;
  collapsed?: boolean;
  onCollapsedChange?: (collapsed: boolean) => void;
  onGrantIssued?: (grant: SettingsEditGrant) => void;
  onGrantRevoked?: (grantId: string) => void;
  onApplied?: (presetId: string, preferences: StylePreferences) => void;
  onCancel?: () => void;
  onStepOutcome?: (outcome: StyleOnboardingOutcome, presetId: string) => void;
}

const VALID_PRESET_IDS = new Set<string>(
  BUILTIN_STYLE_PROFILES.map((item) => item.id),
);

function makeFallbackDraftId(cardId: string): string {
  return `draft-styles-${cardId}`;
}

function formatPresetName(presetId: string): string {
  return getBuiltinStyleProfile(presetId)?.name ?? presetId;
}

export function sanitizeStylePresetPatch(
  patch: unknown,
  allowedFields: readonly string[],
): { preset_id: string } | null {
  if (!patch || typeof patch !== "object" || Array.isArray(patch)) return null;
  const entries = Object.entries(patch as Record<string, unknown>);
  if (entries.length !== 1) return null;
  const [key, raw] = entries[0];
  if (key !== "preset_id" || !allowedFields.includes("preset_id")) return null;
  if (typeof raw !== "string" || !VALID_PRESET_IDS.has(raw)) return null;
  return { preset_id: raw };
}

/**
 * 语气与风格对话设置卡片（RFC-67 §1.2/§2/§3/§4 & ADR-0051）。
 *
 * - 复用 `ChatSettingsCard`（绝不阻塞输入框）；
 * - 打开与草稿预览阶段 0 `localStorage` 写入、0 网络写入；
 * - 仅在用户显式点击「确认应用」后写入本机浏览器本地存储，并明确标注仅本地保存、尚未影响对话。
 */
export const StyleSettingsCard = forwardRef<
  StyleSettingsCardHandle,
  StyleSettingsCardProps
>(function StyleSettingsCard(props, ref) {
  return (
    <StyleSettingsCardInner
      key={`${props.sessionId}:${props.cardId}`}
      ref={ref}
      {...props}
    />
  );
});

const StyleSettingsCardInner = forwardRef<
  StyleSettingsCardHandle,
  StyleSettingsCardProps
>(function StyleSettingsCardInner(
  {
    sessionId,
    cardId,
    draftId: draftIdProp,
    targetId = SETTINGS_TARGET_IDS.AI_STYLES,
    title = "语气与风格设置",
    mode = "chat",
    readOnly = false,
    readOnlySummary,
    allowAiEdit,
    initialPresetId,
    grantTtlSeconds,
    defaultCollapsed = false,
    collapsed,
    onCollapsedChange,
    onGrantIssued,
    onGrantRevoked,
    onApplied,
    onCancel,
    onStepOutcome,
  },
  ref,
) {
  const { preferences } = useStylePreferences();
  const identityEpoch = useAuthStore((state) => state.identityEpoch);
  const canRequestAiEdit = !readOnly && (allowAiEdit ?? mode === "chat");

  const resolvedInitialSaved =
    initialPresetId ?? preferences.activeProfileId ?? DEFAULT_STYLE_PROFILE_ID;

  const draftIdRef = useRef<string>(draftIdProp ?? makeFallbackDraftId(cardId));
  const draftVersionRef = useRef<number>(0);
  const activeGrantRef = useRef<SettingsEditGrant | null>(null);
  const revokedGrantIdsRef = useRef<Set<string>>(new Set());
  const stepFinalizedRef = useRef<boolean>(false);

  const [savedPresetId, setSavedPresetId] =
    useState<string>(resolvedInitialSaved);
  const [draftPresetId, setDraftPresetId] =
    useState<string>(resolvedInitialSaved);
  const [history, setHistory] = useState<string[]>([]);
  const [activeGrant, setActiveGrant] = useState<SettingsEditGrant | null>(null);
  const [scopeConfirmOpen, setScopeConfirmOpen] = useState(false);
  const [selectedFields, setSelectedFields] = useState<StyleEditableField[]>([
    ...STYLE_ALLOWED_FIELDS,
  ]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [onboardingOutcome, setOnboardingOutcome] =
    useState<StyleOnboardingOutcome | null>(null);

  const savedPresetRef = useRef<string>(savedPresetId);
  const draftPresetRef = useRef<string>(draftPresetId);
  const historyRef = useRef<string[]>(history);

  useEffect(() => {
    savedPresetRef.current = savedPresetId;
  }, [savedPresetId]);

  useEffect(() => {
    draftPresetRef.current = draftPresetId;
  }, [draftPresetId]);

  useEffect(() => {
    historyRef.current = history;
  }, [history]);

  useEffect(() => {
    draftIdRef.current = draftIdProp ?? makeFallbackDraftId(cardId);
  }, [cardId, draftIdProp]);

  const revokeActiveGrant = useCallback(() => {
    const grant = activeGrantRef.current;
    activeGrantRef.current = null;
    setActiveGrant(null);
    if (!grant || grant.revoked_at || grant.consumed_at) return;
    if (revokedGrantIdsRef.current.has(grant.grant_id)) return;
    revokedGrantIdsRef.current.add(grant.grant_id);
    onGrantRevoked?.(grant.grant_id);
    void settingsService.revokeGrant(grant.grant_id).catch(() => {});
  }, [onGrantRevoked]);

  const resetLocalDraftToSaved = useCallback(() => {
    draftVersionRef.current += 1;
    const base = savedPresetRef.current;
    draftPresetRef.current = base;
    historyRef.current = [];
    setDraftPresetId(base);
    setHistory([]);
    setScopeConfirmOpen(false);
    setError(null);
  }, []);

  useEffect(() => {
    return () => {
      revokeActiveGrant();
    };
  }, [sessionId, identityEpoch, revokeActiveGrant]);

  useEffect(() => {
    const handleIdentityChanged = () => {
      revokeActiveGrant();
      resetLocalDraftToSaved();
      stepFinalizedRef.current = false;
      setOnboardingOutcome(null);
    };
    window.addEventListener(IDENTITY_CHANGED_EVENT, handleIdentityChanged);
    return () => {
      window.removeEventListener(IDENTITY_CHANGED_EVENT, handleIdentityChanged);
    };
  }, [resetLocalDraftToSaved, revokeActiveGrant]);

  const hasDiff = draftPresetId !== savedPresetId;

  const selectPresetDraft = useCallback(
    (nextPresetId: string) => {
      if (readOnly || busy) return;
      if (mode === "onboarding" && stepFinalizedRef.current) return;
      if (!VALID_PRESET_IDS.has(nextPresetId)) return;
      const previous = draftPresetRef.current;
      if (previous === nextPresetId) return;
      draftVersionRef.current += 1;
      draftPresetRef.current = nextPresetId;
      const nextHistory = [...historyRef.current, previous];
      historyRef.current = nextHistory;
      setHistory(nextHistory);
      setDraftPresetId(nextPresetId);
      setError(null);
    },
    [busy, mode, readOnly],
  );

  const handleUndo = useCallback(() => {
    if (readOnly || busy) return;
    const stack = historyRef.current;
    if (stack.length === 0) return;
    const previous = stack[stack.length - 1];
    const nextHistory = stack.slice(0, -1);
    draftVersionRef.current += 1;
    draftPresetRef.current = previous;
    historyRef.current = nextHistory;
    setHistory(nextHistory);
    setDraftPresetId(previous);
    setError(null);
  }, [busy, readOnly]);

  const handleOpenScopeConfirm = useCallback(() => {
    if (!canRequestAiEdit || busy) return;
    if (mode === "onboarding" && stepFinalizedRef.current) return;
    setError(null);
    setScopeConfirmOpen(true);
  }, [busy, canRequestAiEdit, mode]);

  const handleIssueGrant = useCallback(async () => {
    if (!canRequestAiEdit || busy) return;
    if (selectedFields.length === 0) {
      setError("请至少选择一个允许 AI 调整的字段。");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      if (activeGrantRef.current) {
        revokeActiveGrant();
      }
      const envelope = await settingsService.issueGrant({
        session_id: sessionId,
        card_id: cardId,
        draft_id: draftIdRef.current,
        target_id: targetId,
        allowed_fields: [...selectedFields],
        ...(grantTtlSeconds !== undefined
          ? { ttl_seconds: grantTtlSeconds }
          : {}),
      });
      activeGrantRef.current = envelope.grant;
      setActiveGrant(envelope.grant);
      setScopeConfirmOpen(false);
      onGrantIssued?.(envelope.grant);
    } catch {
      setError("授权发起失败，未开放 AI 草稿编辑。请稍后重试。");
    } finally {
      setBusy(false);
    }
  }, [
    busy,
    canRequestAiEdit,
    cardId,
    grantTtlSeconds,
    onGrantIssued,
    revokeActiveGrant,
    selectedFields,
    sessionId,
    targetId,
  ]);

  const handleCancel = useCallback(() => {
    if (readOnly || busy) return;
    revokeActiveGrant();
    resetLocalDraftToSaved();
    onCancel?.();
  }, [busy, onCancel, readOnly, resetLocalDraftToSaved, revokeActiveGrant]);

  const handleConfirmApply = useCallback(() => {
    if (readOnly || busy) return;
    if (mode === "onboarding" && stepFinalizedRef.current) return;
    if (!hasDiff) return;

    const targetPreset = draftPresetRef.current;
    const nextPrefs: StylePreferences = {
      ...preferences,
      activeProfileId: targetPreset,
    };
    const write = saveStylePreferences(nextPrefs);
    // ADR-0051 §3：确认提交结束后即结束本次授权。
    revokeActiveGrant();

    if (!write.ok) {
      setError(write.error ?? "本地保存失败，当前选择未生效。");
      return;
    }

    draftVersionRef.current += 1;
    savedPresetRef.current = targetPreset;
    draftPresetRef.current = targetPreset;
    historyRef.current = [];
    setSavedPresetId(targetPreset);
    setDraftPresetId(targetPreset);
    setHistory([]);
    setScopeConfirmOpen(false);
    setError(null);

    if (mode === "onboarding") {
      stepFinalizedRef.current = true;
      setOnboardingOutcome("saved");
      onStepOutcome?.("saved", targetPreset);
    }
    onApplied?.(targetPreset, nextPrefs);
  }, [
    busy,
    hasDiff,
    mode,
    onApplied,
    onStepOutcome,
    preferences,
    readOnly,
    revokeActiveGrant,
  ]);

  const handleOnboardingDecision = useCallback(
    (decision: "kept_current" | "skipped") => {
      if (readOnly || busy || mode !== "onboarding") return;
      revokeActiveGrant();
      resetLocalDraftToSaved();
      stepFinalizedRef.current = true;
      setOnboardingOutcome(decision);
      onStepOutcome?.(decision, savedPresetRef.current);
    },
    [
      busy,
      mode,
      onStepOutcome,
      readOnly,
      resetLocalDraftToSaved,
      revokeActiveGrant,
    ],
  );

  useImperativeHandle(
    ref,
    () => ({
      applyAiPatch(request: StyleAiPatchRequest): StyleAiPatchResult {
        if (readOnly) {
          return {
            accepted: false,
            reason: "read_only",
            draftVersion: draftVersionRef.current,
          };
        }
        if (mode === "onboarding" && stepFinalizedRef.current) {
          return {
            accepted: false,
            reason: "step_finalized",
            draftVersion: draftVersionRef.current,
          };
        }
        const grant = activeGrantRef.current;
        if (!grant || grant.revoked_at || grant.consumed_at) {
          return {
            accepted: false,
            reason: "no_active_grant",
            draftVersion: draftVersionRef.current,
          };
        }
        if (request.grantId !== grant.grant_id) {
          return {
            accepted: false,
            reason: "grant_mismatch",
            draftVersion: draftVersionRef.current,
          };
        }
        if (request.draftId !== draftIdRef.current) {
          return {
            accepted: false,
            reason: "draft_mismatch",
            draftVersion: draftVersionRef.current,
          };
        }
        if (
          !Number.isInteger(request.draftVersion) ||
          request.draftVersion <= draftVersionRef.current
        ) {
          return {
            accepted: false,
            reason: "stale_version",
            draftVersion: draftVersionRef.current,
          };
        }
        const sanitized = sanitizeStylePresetPatch(
          request.patch,
          grant.allowed_fields,
        );
        if (!sanitized) {
          return {
            accepted: false,
            reason: "invalid_patch",
            draftVersion: draftVersionRef.current,
          };
        }

        const previous = draftPresetRef.current;
        const nextHistory = [...historyRef.current, previous];
        draftVersionRef.current = request.draftVersion;
        draftPresetRef.current = sanitized.preset_id;
        historyRef.current = nextHistory;
        setHistory(nextHistory);
        setDraftPresetId(sanitized.preset_id);
        setError(null);

        return {
          accepted: true,
          draftVersion: request.draftVersion,
        };
      },

      getDraftState() {
        return {
          draftId: draftIdRef.current,
          draftVersion: draftVersionRef.current,
          grantId: activeGrantRef.current?.grant_id ?? null,
          presetId: draftPresetRef.current,
          savedPresetId: savedPresetRef.current,
          outcome: onboardingOutcome,
        };
      },
    }),
    [mode, onboardingOutcome, readOnly],
  );

  const cardStatus: ChatSettingsCardStatus = readOnly
    ? "read_only"
    : activeGrant || hasDiff
      ? "ai_editing"
      : "manual";

  const diffSummary = useMemo(() => {
    if (!hasDiff) return undefined;
    return (
      <div className="flex flex-col gap-1 text-[12px] leading-5">
        <div data-testid="style-diff-preset">
          预设风格：{formatPresetName(savedPresetId)} →{" "}
          {formatPresetName(draftPresetId)}
        </div>
        <span style={{ color: "var(--ds-text-tertiary, #7f899c)" }}>
          仅草稿预览，尚未保存。确认应用后仅保存在本机浏览器本地，当前版本尚未应用于对话回复。
        </span>
      </div>
    );
  }, [draftPresetId, hasDiff, savedPresetId]);

  const isStepFinalized = mode === "onboarding" && onboardingOutcome !== null;

  const onboardingActions =
    mode === "onboarding" && !readOnly ? (
      <div className="flex flex-wrap items-center gap-2">
        {history.length > 0 ? (
          <Button
            disabled={busy || isStepFinalized}
            data-testid="chat-settings-undo"
            onClick={handleUndo}
          >
            撤销
          </Button>
        ) : null}
        <Button
          disabled={busy || isStepFinalized}
          data-testid="style-onboarding-keep-current"
          onClick={() => handleOnboardingDecision("kept_current")}
        >
          保持现状
        </Button>
        <Button
          disabled={busy || isStepFinalized}
          data-testid="style-onboarding-skip"
          onClick={() => handleOnboardingDecision("skipped")}
        >
          跳过
        </Button>
        <Button
          type="primary"
          loading={busy}
          disabled={busy || !hasDiff || isStepFinalized}
          data-testid="chat-settings-confirm-apply"
          onClick={handleConfirmApply}
        >
          确认应用
        </Button>
      </div>
    ) : undefined;

  return (
    <ChatSettingsCard
      cardId={cardId}
      targetId={targetId}
      title={title}
      status={cardStatus}
      readOnly={readOnly}
      icon={<Sparkles size={18} strokeWidth={2} />}
      helpSlot={
        <SettingsHelpButton
          topicId="help.styles"
          title="语气与风格本地保存说明"
          content="草稿预览不会写入浏览器存储；点击「确认应用」后仅保存在本机浏览器本地，当前版本尚未应用于对话回复。"
          ariaLabel="查看语气与风格卡片帮助"
        />
      }
      diffSummary={diffSummary}
      readOnlySummary={
        readOnlySummary ? (
          <p className="m-0 text-[13px]">{readOnlySummary}</p>
        ) : undefined
      }
      error={error}
      busy={busy}
      defaultCollapsed={defaultCollapsed}
      collapsed={collapsed}
      onCollapsedChange={onCollapsedChange}
      actions={onboardingActions}
      onRequestAiEdit={
        canRequestAiEdit && !isStepFinalized
          ? handleOpenScopeConfirm
          : undefined
      }
      onUndo={mode === "chat" ? handleUndo : undefined}
      canUndo={history.length > 0}
      onCancel={mode === "chat" ? handleCancel : undefined}
      onConfirmApply={mode === "chat" ? handleConfirmApply : undefined}
      canConfirmApply={hasDiff}
      testId="style-settings-card"
    >
      {scopeConfirmOpen && canRequestAiEdit && !isStepFinalized ? (
        <div
          data-testid="style-grant-scope-confirm"
          className="mb-3 flex flex-col gap-2 rounded-xl border p-3 text-[12.5px]"
          style={{
            borderColor: "var(--ds-accent-border, #a3c7fa)",
            background: "var(--ds-accent-bg, #eaf1ff)",
          }}
        >
          <span className="font-medium" style={{ color: "var(--text-primary)" }}>
            确认允许 AI 临时调整的草稿字段（不会自动保存）：
          </span>
          <Checkbox.Group
            value={selectedFields}
            onChange={(values) =>
              setSelectedFields(values as StyleEditableField[])
            }
          >
            <div className="flex flex-wrap gap-3">
              {STYLE_ALLOWED_FIELDS.map((field) => (
                <Checkbox key={field} value={field}>
                  {STYLE_FIELD_LABELS[field]}
                </Checkbox>
              ))}
            </div>
          </Checkbox.Group>
          <div className="flex items-center gap-2 pt-1">
            <Button
              type="primary"
              size="small"
              loading={busy}
              data-testid="style-grant-confirm-button"
              onClick={() => void handleIssueGrant()}
            >
              确认授权调整
            </Button>
            <Button
              size="small"
              disabled={busy}
              onClick={() => setScopeConfirmOpen(false)}
            >
              暂不授权
            </Button>
          </div>
        </div>
      ) : null}

      <div className="space-y-3">
        <div
          data-testid="style-card-local-only-notice"
          className="flex items-start gap-2 rounded-xl border px-3 py-2 text-[12px] leading-5"
          style={{
            borderColor: "var(--border-subtle)",
            background: "var(--ds-surface-sunken)",
            color: "var(--text-secondary)",
          }}
        >
          <Info size={14} aria-hidden="true" className="mt-0.5 shrink-0" />
          <span>
            仅本地保存 · 确认应用后只保存在当前浏览器，尚未应用于对话回复。
          </span>
        </div>

        <div className="grid gap-2.5 sm:grid-cols-2">
          {BUILTIN_STYLE_PROFILES.map((preset) => {
            const selected = draftPresetId === preset.id;
            const isSaved = savedPresetId === preset.id;
            return (
              <button
                key={preset.id}
                type="button"
                data-testid={`style-card-option-${preset.id}`}
                data-selected={selected ? "true" : "false"}
                aria-pressed={selected}
                disabled={readOnly || busy || isStepFinalized}
                onClick={() => selectPresetDraft(preset.id)}
                className="flex cursor-pointer items-start justify-between gap-2.5 rounded-xl border p-3 text-left transition-colors hover:bg-[var(--surface-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 disabled:cursor-not-allowed disabled:opacity-60"
                style={{
                  borderColor: selected
                    ? "var(--ant-color-primary, #0072f5)"
                    : "var(--border-subtle)",
                  background: selected
                    ? "var(--ds-accent-bg, rgba(0, 114, 245, 0.06))"
                    : "var(--ds-surface-raised)",
                }}
              >
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-[13px] font-semibold text-[var(--text-primary)]">
                      {preset.name}
                    </span>
                    {isSaved ? (
                      <span
                        className="rounded-full px-1.5 py-0.5 text-[11px]"
                        style={{
                          background: "var(--ds-surface-sunken)",
                          color: "var(--text-tertiary)",
                        }}
                      >
                        已保存（仅本地）
                      </span>
                    ) : null}
                  </div>
                  <p className="m-0 mt-0.5 text-[12px] leading-4 text-[var(--text-secondary)]">
                    {preset.description}
                  </p>
                </div>
                <span
                  aria-hidden="true"
                  className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full border"
                  style={
                    selected
                      ? {
                          borderColor: "var(--ant-color-primary, #0072f5)",
                          background: "var(--ant-color-primary, #0072f5)",
                          color: "#ffffff",
                        }
                      : {
                          borderColor: "var(--border-subtle)",
                          background: "transparent",
                        }
                  }
                >
                  {selected ? <Check size={12} strokeWidth={2.5} /> : null}
                </span>
              </button>
            );
          })}
        </div>
      </div>
    </ChatSettingsCard>
  );
});
