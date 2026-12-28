"use client";

import { useCallback, useEffect, useState } from "react";
import { Alert, Button } from "antd";

import { useFeatureStore } from "@/stores/useFeatureStore";
import { useAuthStore } from "@/stores/useAuthStore";
import {
  bangumiAccountService,
  type PersonalBangumiAccount as PersonalBangumiAccountView,
} from "@/services/v2/bangumiAccount";
import type { ProviderAuthStatus } from "@/services/v2/providers";

import { BangumiAccountSourceDetail } from "./BangumiAccountSourceDetail";
import { providerErrorMessage } from "./dataSourceData";

export type PersonalSourceFormPhase =
  | "unavailable"
  | "loading"
  | "load_failed"
  | "ready";

/** Strictly sanitized status snapshot; never carries tokens or secrets. */
export interface PersonalBangumiStatusReport {
  readonly phase: PersonalSourceFormPhase;
  readonly connected: boolean;
  readonly authStatus?: ProviderAuthStatus;
  readonly savedInSession: boolean;
}

export interface PersonalBangumiAccountProps {
  onStatusChange?: (status: PersonalBangumiStatusReport) => void;
  compact?: boolean;
}

/**
 * Embedded account configuration for the built-in Bangumi MCP tool.
 * Only present when the deployment advertises per-user cloud credentials.
 */
export function PersonalBangumiAccount({
  onStatusChange,
  compact = false,
}: PersonalBangumiAccountProps = {}) {
  const available = useFeatureStore(
    (state) =>
      state.snapshot !== null &&
      !state.snapshot.stale &&
      state.snapshot.capabilities?.personal_bangumi === true,
  );
  const authStatus = useAuthStore((state) => state.status);
  const epoch = useAuthStore((state) => state.identityEpoch);

  useEffect(() => {
    if (!onStatusChange) return;
    if (!available) {
      onStatusChange({ phase: "unavailable", connected: false, savedInSession: false });
      return;
    }
    if (authStatus === "idle" || authStatus === "checking") {
      onStatusChange({ phase: "loading", connected: false, savedInSession: false });
      return;
    }
    if (authStatus !== "authenticated") {
      onStatusChange({ phase: "unavailable", connected: false, savedInSession: false });
    }
  }, [authStatus, available, onStatusChange]);

  if (!available) return null;
  if (authStatus === "idle" || authStatus === "checking") {
    return (
      <section
        className={
          compact
            ? "py-2 text-[13px]"
            : "mb-6 rounded-2xl border border-[var(--border-subtle)] p-5"
        }
        aria-label="Bangumi 账户配置"
        data-testid="personal-bangumi-loading"
        role="status"
      >
        正在读取当前账号的 Bangumi 账户状态…
      </section>
    );
  }
  if (authStatus !== "authenticated") return null;
  return <Panel key={epoch} onStatusChange={onStatusChange} compact={compact} />;
}

function Panel({
  onStatusChange,
  compact = false,
}: {
  onStatusChange?: (status: PersonalBangumiStatusReport) => void;
  compact?: boolean;
}) {
  const [account, setAccount] = useState<PersonalBangumiAccountView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [savedInSession, setSavedInSession] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    bangumiAccountService
      .get(controller.signal)
      .then((next) => setAccount(next))
      .catch((caught: unknown) => {
        if (!controller.signal.aborted) setError(providerErrorMessage(caught));
      });
    return () => controller.abort();
  }, [attempt]);

  useEffect(() => {
    if (!onStatusChange) return;
    if (error) {
      onStatusChange({ phase: "load_failed", connected: false, savedInSession: false });
      return;
    }
    if (!account) {
      onStatusChange({ phase: "loading", connected: false, savedInSession: false });
      return;
    }
    const connected = account.auth.status === "connected";
    onStatusChange({
      phase: "ready",
      connected,
      authStatus: account.auth.status,
      savedInSession: connected && savedInSession,
    });
  }, [account, error, onStatusChange, savedInSession]);

  const reload = useCallback(() => {
    setError(null);
    setAttempt((value) => value + 1);
  }, []);

  const handleMutationSuccess = useCallback(
    (action: "connect" | "disconnect" | "check") => {
      if (action === "connect") setSavedInSession(true);
      else if (action === "disconnect") setSavedInSession(false);
    },
    [],
  );

  if (error) {
    return (
      <section
        className={
          compact ? "" : "mb-6 rounded-2xl border border-[var(--border-subtle)] p-5"
        }
        aria-label="Bangumi 账户配置"
        data-testid="personal-bangumi-error"
      >
        <Alert
          type="error"
          showIcon
          message="无法读取 Bangumi 账户状态"
          description={error}
          action={
            <Button size="small" onClick={reload}>
              重试
            </Button>
          }
        />
      </section>
    );
  }

  if (!account) {
    return (
      <section
        className={
          compact
            ? "py-2 text-[13px]"
            : "mb-6 rounded-2xl border border-[var(--border-subtle)] p-5"
        }
        aria-label="Bangumi 账户配置"
        data-testid="personal-bangumi-loading"
        role="status"
      >
        正在读取当前账号的 Bangumi 账户状态…
      </section>
    );
  }

  return (
    <BangumiAccountSourceDetail
      embedded
      compact={compact}
      personalAccount={account}
      onPersonalAccountChange={setAccount}
      onReload={reload}
      onMutationSuccess={handleMutationSuccess}
    />
  );
}
