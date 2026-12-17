"use client";

import { useSyncExternalStore } from "react";
import {
  getServerStylePreferencesSnapshot,
  getStylePreferencesSnapshot,
  subscribeStylePreferences,
  type StylePreferencesSnapshot,
} from "./storage";

/** 订阅本地风格配置；同标签页保存与其他标签页修改都会触发更新。 */
export function useStylePreferences(): StylePreferencesSnapshot {
  return useSyncExternalStore(
    subscribeStylePreferences,
    getStylePreferencesSnapshot,
    getServerStylePreferencesSnapshot,
  );
}

const subscribeNoop = () => () => {};
const getClientHydrated = () => true;
const getServerHydrated = () => false;

/** 水合完成后为 true；用于避免在水合完成前依据本地数据做跳转。 */
export function useIsClientHydrated(): boolean {
  return useSyncExternalStore(
    subscribeNoop,
    getClientHydrated,
    getServerHydrated,
  );
}
