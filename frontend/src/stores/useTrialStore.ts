"use client";

import { create } from "zustand";

import {
  trialService,
  type TrialReasoningPolicy,
  type TrialStatusResponse,
} from "@/services/v2/trial";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";

export const MANAGED_TRIAL_PROVIDER = "managed_trial";

export type TrialLoadStatus = "idle" | "loading" | "ready" | "error";

export interface TrialState {
  status: TrialLoadStatus;
  data: TrialStatusResponse | null;
  identityEpoch: number | null;
  error: string | null;
  load: () => Promise<TrialStatusResponse | null>;
  refresh: () => Promise<TrialStatusResponse | null>;
  redeem: (code: string) => Promise<TrialStatusResponse>;
  reset: () => void;
}

/** 1 元人民币 = 1,000,000 微元；始终以两位小数展示（向下取整展示余额，避免虚高）。 */
export function formatMicroCny(micro: number): string {
  const safe = Number.isFinite(micro) ? Math.max(0, Math.floor(micro)) : 0;
  const fen = Math.floor(safe / 10_000);
  const yuan = Math.floor(fen / 100);
  const rem = fen % 100;
  return `¥${yuan}.${String(rem).padStart(2, "0")}`;
}

export function formatTrialReasoningLabel(
  policy?: TrialReasoningPolicy | null,
): string | null {
  switch (policy) {
    case "off":
      return "无思考";
    case "low":
      return "低思考";
    case "high":
      return "高思考";
    case "max":
      return "最高思考";
    default:
      return null;
  }
}

export function trialRemainingPercent(
  data: Pick<TrialStatusResponse, "granted_micro" | "available_micro"> | null,
): number {
  if (!data || data.granted_micro <= 0) return 0;
  const ratio = Math.max(0, Math.min(1, data.available_micro / data.granted_micro));
  return Math.round(ratio * 100);
}

let requestSeq = 0;
let inFlight: Promise<TrialStatusResponse | null> | null = null;

export const useTrialStore = create<TrialState>((set, get) => {
  const runFetch = (): Promise<TrialStatusResponse | null> => {
    const auth = useAuthStore.getState();
    const caps = useFeatureStore.getState().getCapabilities();
    if (auth.status !== "authenticated" || !caps?.trial_model.available) {
      set({
        status: "idle",
        data: null,
        identityEpoch: auth.identityEpoch,
        error: null,
      });
      return Promise.resolve(null);
    }

    const epoch = auth.identityEpoch;
    const seq = ++requestSeq;
    const previous = get().identityEpoch === epoch ? get().data : null;
    set({ status: "loading", data: previous, identityEpoch: epoch, error: null });

    const pending = trialService
      .status()
      .then((response) => {
        if (seq !== requestSeq) return response;
        set({
          status: "ready",
          data: response,
          identityEpoch: epoch,
          error: null,
        });
        return response;
      })
      .catch((error: unknown) => {
        if (seq !== requestSeq) return null;
        set({
          status: "error",
          data: get().identityEpoch === epoch ? get().data : null,
          identityEpoch: epoch,
          error: error instanceof Error ? error.message : "体验额度加载失败",
        });
        return null;
      })
      .finally(() => {
        if (seq === requestSeq) inFlight = null;
      });

    inFlight = pending;
    return pending;
  };

  return {
    status: "idle",
    data: null,
    identityEpoch: null,
    error: null,
    load: () => {
      const auth = useAuthStore.getState();
      if (get().status === "ready" && get().identityEpoch === auth.identityEpoch) {
        return Promise.resolve(get().data);
      }
      return inFlight ?? runFetch();
    },
    refresh: () => {
      inFlight = null;
      return runFetch();
    },
    redeem: async (code: string) => {
      const epoch = useAuthStore.getState().identityEpoch;
      const response = await trialService.redeem(code);
      if (useAuthStore.getState().identityEpoch === epoch) {
        set({
          status: "ready",
          data: response,
          identityEpoch: epoch,
          error: null,
        });
      }
      return response;
    },
    reset: () => {
      requestSeq += 1;
      inFlight = null;
      set({ status: "idle", data: null, identityEpoch: null, error: null });
    },
  };
});
