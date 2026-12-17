"use client";

/**
 * AI 控制台各模块共用的本地存储访问层。
 *
 * 统一负责 JSON 读写、异常捕获与唯一 ID 生成，避免各模块各自处理
 * localStorage 异常导致「看起来保存成功、实际没有写入」。
 * 只保存非敏感的界面配置，不得保存 API Key、OAuth Token 等凭据。
 */

export interface ConsoleStorageRead<T> {
  value: T | null;
  /** 读取失败或数据损坏时的可展示提示；无数据时为 null。 */
  error: string | null;
}

export interface ConsoleStorageWrite {
  ok: boolean;
  /** 写入失败时的可展示提示。 */
  error: string | null;
}

function storageUnavailable(): boolean {
  return typeof window === "undefined" || !window.localStorage;
}

export function readConsoleJson<T>(key: string): ConsoleStorageRead<T> {
  if (storageUnavailable()) return { value: null, error: null };

  let raw: string | null;
  try {
    raw = window.localStorage.getItem(key);
  } catch {
    return {
      value: null,
      error: "无法读取本地存储，浏览器可能禁用了本地数据。",
    };
  }

  if (raw === null) return { value: null, error: null };

  try {
    return { value: JSON.parse(raw) as T, error: null };
  } catch {
    return {
      value: null,
      error: "本地数据格式异常，已回退到默认配置。",
    };
  }
}

export function writeConsoleJson(
  key: string,
  value: unknown,
): ConsoleStorageWrite {
  if (storageUnavailable()) {
    return { ok: false, error: "当前浏览器不支持本地存储，配置未能保存。" };
  }

  try {
    window.localStorage.setItem(key, JSON.stringify(value));
    return { ok: true, error: null };
  } catch (error) {
    const quotaExceeded =
      error instanceof DOMException &&
      (error.name === "QuotaExceededError" ||
        error.name === "NS_ERROR_DOM_QUOTA_REACHED");
    return {
      ok: false,
      error: quotaExceeded
        ? "浏览器本地存储空间不足，配置未能保存。"
        : "本地存储写入失败，配置未能保存。",
    };
  }
}

/** 生成本地唯一 ID；不依赖后端，同名条目也可以共存。 */
export function createConsoleId(prefix: string): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${prefix}_${crypto.randomUUID()}`;
  }
  return `${prefix}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 10)}`;
}
