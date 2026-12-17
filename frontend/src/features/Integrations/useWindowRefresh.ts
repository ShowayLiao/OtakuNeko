"use client";

import { useEffect, useRef } from "react";

/**
 * 页面重新获得焦点或从后台恢复可见时触发一次刷新。
 *
 * 目录由后端按 TTL 缓存，这里不做定时轮询：只在用户回到页面时确认一次
 * 状态是否已经变化（例如服务断线），短时间内多次触发会被合并。
 */
export function useWindowRefresh(
  refresh: () => void,
  minIntervalMs = 2000,
): void {
  const refreshRef = useRef(refresh);

  useEffect(() => {
    refreshRef.current = refresh;
  });

  useEffect(() => {
    let lastRun = 0;
    const run = () => {
      if (document.visibilityState === "hidden") return;
      const now = Date.now();
      if (now - lastRun < minIntervalMs) return;
      lastRun = now;
      refreshRef.current();
    };
    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") run();
    };

    window.addEventListener("focus", run);
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      window.removeEventListener("focus", run);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [minIntervalMs]);
}

/**
 * 页面可见时按固定间隔轮询只读的后端状态，页面隐藏或卸载时立即停止。
 *
 * 只用于 GET 列表/详情这类不会触发上游探测的请求；回调内部自行吞掉错误，
 * 避免一次轮询失败把已经渲染的页面切换到错误态。默认 15 秒。
 */
export function useVisiblePolling(poll: () => void, intervalMs = 15000): void {
  const pollRef = useRef(poll);

  useEffect(() => {
    pollRef.current = poll;
  });

  useEffect(() => {
    let timer: ReturnType<typeof setInterval> | null = null;

    const stop = () => {
      if (timer !== null) {
        clearInterval(timer);
        timer = null;
      }
    };
    const start = () => {
      stop();
      timer = setInterval(() => {
        if (document.visibilityState !== "hidden") pollRef.current();
      }, intervalMs);
    };
    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") {
        pollRef.current();
        start();
      } else {
        stop();
      }
    };

    if (document.visibilityState !== "hidden") start();
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      stop();
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [intervalMs]);
}
