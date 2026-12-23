"use client";
import { useEffect, useState } from "react";
import { Button, Input, Tag } from "antd";
import { useFeatureStore } from "@/stores/useFeatureStore";
import { useAuthStore } from "@/stores/useAuthStore";
import { request } from "@/services/v2/http";
import { OnboardingContextBanner } from "@/features/Onboarding/OnboardingContextBanner";
import { TmdbSetupTutorial } from "@/features/Onboarding/TmdbSetupTutorial";
import { GUIDE_EVENTS } from "@/features/Onboarding/useOnboardingStore";

export function PersonalTmdb() {
  const available = useFeatureStore(
    (s) => s.snapshot?.capabilities?.personal_tmdb,
  );
  const epoch = useAuthStore((s) => s.identityEpoch);
  return available ? <TokenForm key={epoch} /> : null;
}

function TokenForm() {
  const [value, setValue] = useState("");
  const [configured, setConfigured] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const path = "/tmdb/credential";
  useEffect(() => {
    const controller = new AbortController();
    request<{ configured: boolean }>(path, { signal: controller.signal })
      .then((r) => setConfigured(r.configured))
      .catch(() => {
        if (!controller.signal.aborted) setError(true);
      });
    return () => controller.abort();
  }, []);
  async function save(remove: boolean) {
    setBusy(true);
    setError(false);
    try {
      const result = await request<{ configured: boolean }>(
        path,
        remove
          ? { method: "DELETE" }
          : { method: "PUT", body: { token: value.trim() } },
      );
      setConfigured(result.configured);
      setValue("");
      window.dispatchEvent(
        new CustomEvent(GUIDE_EVENTS.TMDB, {
          detail: { configured: Boolean(result.configured) },
        }),
      );
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="mb-6 rounded-2xl border border-[var(--border-subtle)] p-5">
      <OnboardingContextBanner slot="tmdb" />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="m-0 text-base font-semibold">TMDB · 个人检索凭据</h2>
        <Tag color={configured ? "green" : "default"} className="m-0">
          {configured ? "已配置" : "未配置"}
        </Tag>
      </div>
      <p className="my-2 text-sm text-[var(--text-secondary)]">
        {configured
          ? "已保存，仅当前账号使用；可在「添加作品」切换 TMDB 搜索电影与剧集。"
          : "使用自己的 TMDB API Read Access Token 搜索电影和剧集。"}
      </p>
      <div className="mb-3">
        <TmdbSetupTutorial
          defaultExpanded={!configured}
          configured={configured}
        />
      </div>
      <div className="flex flex-wrap gap-2">
        <Input.Password
          className="min-w-0 flex-1"
          autoComplete="off"
          aria-label="TMDB Token"
          placeholder={
            configured ? "输入新 Token 替换" : "API Read Access Token"
          }
          value={value}
          onChange={(e) => setValue(e.target.value)}
        />
        <Button
          type="primary"
          disabled={!value.trim() || busy}
          onClick={() => void save(false)}
        >
          保存
        </Button>
        {configured && (
          <Button disabled={busy} onClick={() => void save(true)}>
            移除
          </Button>
        )}
      </div>
      {error && <p role="alert">无法更新 TMDB 凭据，请稍后重试。</p>}
    </section>
  );
}
