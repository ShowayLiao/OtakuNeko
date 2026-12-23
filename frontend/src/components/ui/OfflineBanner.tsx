"use client";

import { useEffect, useState } from "react";
import { Button } from "antd";
import { NekoMascot } from "@/components/brand";
import { useConnectionStore } from "@/stores/useConnectionStore";

function readDisconnected(): boolean {
  const store = useConnectionStore as unknown as {
    getState?: () => { snapshot?: { state?: string } };
  };
  return store.getState?.()?.snapshot?.state === "disconnected";
}

/**
 * 全局断线提示横幅（24-Offline，静态）。
 * 仅在 backend connection store 明确判定 disconnected 时展示；
 * 不伪造重连进度，点击重试直接触发真实健康检查。
 */
export function OfflineBanner({ flush = false }: { flush?: boolean }) {
  const [disconnected, setDisconnected] = useState<boolean>(readDisconnected);

  useEffect(() => {
    const unsubscribe = useConnectionStore.subscribe((state) => {
      setDisconnected(state.snapshot?.state === "disconnected");
    });
    return () => unsubscribe();
  }, []);

  if (!disconnected) return null;

  const handleRetry = () => {
    const store = useConnectionStore as unknown as {
      getState?: () => { check?: () => Promise<unknown> };
    };
    void store.getState?.().check?.();
  };

  return (
    <div
      role="status"
      aria-live="polite"
      data-testid="offline-banner"
      className={`flex shrink-0 flex-wrap items-center justify-center gap-3 px-4 text-[13px] ${
        flush ? "w-full border-b py-1.5" : "mx-3 mt-2 rounded-[var(--ds-radius-lg)] border py-2.5"
      }`}
      style={{
        background: "var(--ds-surface-track)",
        borderColor: "var(--ds-border-subtle)",
        color: "var(--ds-text-primary)",
      }}
    >
      <NekoMascot action="offline" play="still" size={32} decorative />
      <span>暂时无法连接本地服务</span>
      <Button size="small" onClick={handleRetry}>
        重试连接
      </Button>
    </div>
  );
}
