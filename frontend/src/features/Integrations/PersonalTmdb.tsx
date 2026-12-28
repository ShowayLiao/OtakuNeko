"use client";
import { useEffect, useState } from "react";
import { Button, Input, Tag } from "antd";
import { useFeatureStore } from "@/stores/useFeatureStore";
import { useAuthStore } from "@/stores/useAuthStore";
import { ApiError, request } from "@/services/v2/http";
import { OnboardingContextBanner } from "@/features/Onboarding/OnboardingContextBanner";
import { TmdbSetupTutorial } from "@/features/Onboarding/TmdbSetupTutorial";
import { GUIDE_EVENTS } from "@/features/Onboarding/useOnboardingStore";
import type { PersonalSourceFormPhase } from "./PersonalBangumiAccount";

const TMDB_CREDENTIAL_PATH = "/tmdb/credential";

/** Strictly sanitized status snapshot; never carries tokens or secrets. */
export interface PersonalTmdbStatusReport {
  readonly phase: PersonalSourceFormPhase;
  readonly configured: boolean;
  readonly savedInSession: boolean;
}

export interface PersonalTmdbProps {
  onStatusChange?: (status: PersonalTmdbStatusReport) => void;
  compact?: boolean;
}

function saveErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.code) {
      case "invalid_arguments":
        return "Token 格式无效，请粘贴完整的 API Read Access Token。";
      case "feature_disabled":
        return "当前部署未开启 TMDB 检索，无法保存凭据。";
      case "permission_denied":
        return "当前账号无权修改 TMDB 凭据。";
      default:
        break;
    }
  }
  return "无法更新 TMDB 凭据，请检查网络后重试。";
}

/** 个人 TMDB 凭据仅在云端多账号能力可用时出现，由「数据源」页面及对话卡片承载。 */
export function PersonalTmdb({
  onStatusChange,
  compact = false,
}: PersonalTmdbProps = {}) {
  const available = useFeatureStore(
    (s) =>
      s.snapshot !== null &&
      !s.snapshot.stale &&
      s.snapshot.capabilities?.personal_tmdb === true,
  );
  const epoch = useAuthStore((s) => s.identityEpoch);

  useEffect(() => {
    if (!onStatusChange) return;
    if (!available) {
      onStatusChange({ phase: "unavailable", configured: false, savedInSession: false });
    }
  }, [available, onStatusChange]);

  return available ? (
    <TokenForm key={epoch} onStatusChange={onStatusChange} compact={compact} />
  ) : null;
}

function TokenForm({
  onStatusChange,
  compact = false,
}: {
  onStatusChange?: (status: PersonalTmdbStatusReport) => void;
  compact?: boolean;
}) {
  const [value, setValue] = useState("");
  const [configured, setConfigured] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [savedInSession, setSavedInSession] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    setConfigured(null);
    setError(null);
    request<{ configured: boolean }>(TMDB_CREDENTIAL_PATH, {
      signal: controller.signal,
    })
      .then((r) => setConfigured(Boolean(r.configured)))
      .catch(() => {
        if (!controller.signal.aborted) {
          setError("无法读取 TMDB 凭据状态，请稍后重试。");
        }
      });
    return () => controller.abort();
  }, [loadAttempt]);
  useEffect(() => {
    if (!onStatusChange) return;
    if (configured === null) {
      onStatusChange({
        phase: error ? "load_failed" : "loading",
        configured: false,
        savedInSession: false,
      });
      return;
    }
    onStatusChange({
      phase: "ready",
      configured,
      savedInSession: configured && savedInSession,
    });
  }, [configured, error, onStatusChange, savedInSession]);
  async function save(remove: boolean) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const result = await request<{ configured: boolean }>(
        TMDB_CREDENTIAL_PATH,
        remove
          ? { method: "DELETE" }
          : { method: "PUT", body: { ["token"]: value.trim() } },
      );
      const nextConfigured = Boolean(result.configured);
      setConfigured(nextConfigured);
      setSavedInSession(!remove && nextConfigured);
      setValue("");
      setNotice(remove ? "凭据已移除。" : "凭据已保存，仅当前账号使用。");
      window.dispatchEvent(
        new CustomEvent(GUIDE_EVENTS.TMDB, {
          detail: { configured: nextConfigured },
        }),
      );
    } catch (caught) {
      setError(saveErrorMessage(caught));
    } finally {
      setBusy(false);
    }
  }
  const loading = configured === null && error === null;
  return (
    <section
      className={
        compact ? "" : "mb-6 rounded-2xl border border-[var(--border-subtle)] p-5"
      }
      aria-label="个人 TMDB 检索凭据"
      data-testid="tmdb-personal-credential"
    >
      {!compact ? <OnboardingContextBanner slot="tmdb" /> : null}
      <div className="flex flex-wrap items-center justify-between gap-2">
        {compact ? (
          <p className="m-0 text-[13px] text-[var(--text-secondary)]">
            {configured === true
              ? "已保存，仅当前账号使用；可在「添加作品」切换 TMDB 搜索电影与剧集。"
              : configured === false
                ? "粘贴你的 TMDB API Read Access Token 以搜索电影和剧集。"
                : loading
                  ? "正在读取当前账号的 TMDB 凭据状态…"
                  : "暂时无法确认当前账号是否已保存 TMDB 凭据。"}
          </p>
        ) : (
          <h2 className="m-0 text-base font-semibold">TMDB · 个人检索凭据</h2>
        )}
        <Tag
          color={configured ? "green" : "default"}
          className="m-0"
          data-testid="tmdb-credential-state"
        >
          {configured === null ? (loading ? "读取中…" : "状态未知") : configured ? "已配置" : "未配置"}
        </Tag>
      </div>
      {!compact ? (
        <p className="my-2 text-sm text-[var(--text-secondary)]">
          {configured === true
            ? "已保存，仅当前账号使用；可在「添加作品」切换 TMDB 搜索电影与剧集。"
            : configured === false
              ? "使用自己的 TMDB API Read Access Token 搜索电影和剧集。"
              : loading
                ? "正在读取当前账号的 TMDB 凭据状态…"
                : "暂时无法确认当前账号是否已保存 TMDB 凭据。"}
        </p>
      ) : null}
      <div className={compact ? "my-3" : "mb-3"}>
        <TmdbSetupTutorial
          defaultExpanded={!compact && configured === false}
          configured={configured === true}
        />
      </div>
      <div className="flex flex-wrap gap-2">
        <Input.Password
          className="min-w-0 flex-1"
          autoComplete="off"
          aria-label="TMDB Token"
          disabled={configured === null || busy}
          placeholder={
            configured === true ? "输入新 Token 替换" : "API Read Access Token"
          }
          value={value}
          onChange={(e) => {
            setValue(e.target.value);
            setNotice(null);
          }}
        />
        <Button
          type="primary"
          disabled={configured === null || !value.trim() || busy}
          onClick={() => void save(false)}
        >
          保存
        </Button>
        {configured === true && (
          <Button disabled={busy} onClick={() => void save(true)}>
            移除
          </Button>
        )}
      </div>
      {error && (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <p role="alert" className="m-0">
            {error}
          </p>
          {configured === null && (
            <Button
              size="small"
              onClick={() => {
                setError(null);
                setLoadAttempt((attempt) => attempt + 1);
              }}
            >
              重试读取
            </Button>
          )}
        </div>
      )}
      {notice && (
        <p role="status" className="mt-3">
          {notice}
        </p>
      )}
    </section>
  );
}
