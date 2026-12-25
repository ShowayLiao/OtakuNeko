"use client";

import { useCallback, useEffect, useState } from "react";
import { Alert, Button } from "antd";

import { useFeatureStore } from "@/stores/useFeatureStore";
import { useAuthStore } from "@/stores/useAuthStore";
import {
  bangumiAccountService,
  type PersonalBangumiAccount as PersonalBangumiAccountView,
} from "@/services/v2/bangumiAccount";

import { BangumiAccountSourceDetail } from "./BangumiAccountSourceDetail";
import { providerErrorMessage } from "./dataSourceData";

/**
 * Embedded account configuration for the built-in Bangumi MCP tool.
 * Only present when the deployment advertises per-user cloud credentials.
 */
export function PersonalBangumiAccount() {
  const available = useFeatureStore(
    (state) => state.snapshot?.capabilities?.personal_bangumi === true,
  );
  const authStatus = useAuthStore((state) => state.status);
  const epoch = useAuthStore((state) => state.identityEpoch);
  if (!available) return null;
  if (authStatus === "idle" || authStatus === "checking") {
    return (
      <section
        className="mb-6 rounded-2xl border border-[var(--border-subtle)] p-5"
        aria-label="Bangumi 账户配置"
        data-testid="personal-bangumi-loading"
        role="status"
      >
        正在读取当前账号的 Bangumi 账户状态…
      </section>
    );
  }
  if (authStatus !== "authenticated") return null;
  return <Panel key={epoch} />;
}

function Panel() {
  const [account, setAccount] = useState<PersonalBangumiAccountView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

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

  const reload = useCallback(() => {
    setError(null);
    setAttempt((value) => value + 1);
  }, []);

  if (error) {
    return (
      <section
        className="mb-6 rounded-2xl border border-[var(--border-subtle)] p-5"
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
        className="mb-6 rounded-2xl border border-[var(--border-subtle)] p-5"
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
      personalAccount={account}
      onPersonalAccountChange={setAccount}
      onReload={reload}
    />
  );
}
