import { create } from "zustand";

import {
  featureService,
  type DeploymentCapabilities,
  type FeatureAccess,
  type FeatureDescriptor,
  type FeatureListResponse,
} from "@/services/v2/features";
import { useAuthStore } from "@/stores/useAuthStore";
import { useConnectionStore } from "@/stores/useConnectionStore";

export type FeatureStatus = "idle" | "loading" | "ready" | "error";

export interface FeatureSnapshot {
  entries: FeatureDescriptor[];
  byId: ReadonlyMap<string, FeatureDescriptor>;
  capabilities: DeploymentCapabilities | null;
  /** 快照所属后端（同源地址）。 */
  backendKey: string;
  /** 快照所属后端运行实例；后端重启后旧快照作废。 */
  instanceId: string | null;
  /** 快照所属应用身份世代；不同身份之间不共享。 */
  identityEpoch: number;
  /** 后端暂时不可达但快照仍可信；stale 不能作为授权依据。 */
  stale: boolean;
}

export interface FeatureState {
  status: FeatureStatus;
  snapshot: FeatureSnapshot | null;
  error: string | null;
  load: () => Promise<void>;
  refresh: () => Promise<void>;
  reset: () => void;
  markStale: () => void;
  hasFeature: (featureId: string) => boolean;
  getFeatureAccess: (featureId: string) => FeatureAccess | null;
  canAccessFeature: (featureId: string) => boolean;
  getCapabilities: () => DeploymentCapabilities | null;
}

function parseCapabilities(response: FeatureListResponse): DeploymentCapabilities | null {
  if (
    response.deployment_mode !== "local_single_user" &&
    response.deployment_mode !== "server_multi_user"
  ) {
    return null;
  }
  return {
    deployment_mode: response.deployment_mode,
    personal_tmdb: response.personal_tmdb,
    personal_bangumi: response.personal_bangumi === true ? true : undefined,
    trial_model: response.trial_model ?? { available: false, paused: false },
    bangumi_sync: response.bangumi_sync ?? { available: false },
    personal_background_learning: response.personal_background_learning ?? {
      available: response.deployment_mode === "local_single_user",
    },
    mcp_dynamic_registration: response.mcp_dynamic_registration ?? {
      available: response.deployment_mode === "local_single_user",
    },
    web_retrieval: response.web_retrieval ?? {
      available: false,
      billing_mode: "user_self_billed",
    },
    conversation_retention_days:
      typeof response.conversation_retention_days === "number"
        ? response.conversation_retention_days
        : 0,
  };
}

const currentBackendKey = () =>
  typeof window === "undefined" ? "" : window.location.origin;

let generation = 0;
let inFlight: Promise<void> | null = null;

/**
 * 全局业务能力状态：后端注册了哪些功能、当前身份能看到/进入哪些功能。
 *
 * 职责边界：
 * - 只消费能力发现结果，不探测后端可达性（连接生命周期属于 Connection Manager）；
 * - 不保存第三方 Provider 授权或运行状态（属于数据源业务层）；
 * - 快照以「后端 origin + 实例 + 身份世代」为键，跨后端/跨身份不继承；
 * - 请求失败不会被当成「没有任何功能」。
 */
export const useFeatureStore = create<FeatureState>((set, get) => {
  const runLoad = (): Promise<void> => {
    const backendKey = currentBackendKey();
    const instanceId = useConnectionStore.getState().snapshot.instanceId;
    const identityEpoch = useAuthStore.getState().identityEpoch;
    const requestGeneration = ++generation;
    const previous = get().snapshot;
    const trusted =
      previous &&
      previous.backendKey === backendKey &&
      previous.instanceId === instanceId &&
      previous.identityEpoch === identityEpoch
        ? previous
        : null;

    set({ status: "loading", snapshot: trusted, error: null });

    const pending = featureService
      .list()
      .then((response) => {
        if (requestGeneration !== generation) return;
        set({
          status: "ready",
          error: null,
          snapshot: {
            entries: response.features,
            byId: new Map(response.features.map((feature) => [feature.id, feature])),
            capabilities: parseCapabilities(response),
            backendKey,
            instanceId,
            identityEpoch,
            stale: false,
          },
        });
      })
      .catch((error: unknown) => {
        if (requestGeneration !== generation) return;
        const current = get().snapshot;
        set({
          status: "error",
          error: error instanceof Error ? error.message : "功能能力加载失败",
          // 临时失败不等于功能不存在：只保留同一后端/实例/身份的可信快照。
          snapshot:
            current &&
            current.backendKey === backendKey &&
            current.instanceId === instanceId &&
            current.identityEpoch === identityEpoch
              ? current
              : null,
        });
      })
      .finally(() => {
        if (requestGeneration === generation) inFlight = null;
      });

    inFlight = pending;
    return pending;
  };

  return {
    status: "idle",
    snapshot: null,
    error: null,
    load: () => inFlight ?? runLoad(),
    refresh: () => {
      inFlight = null;
      return runLoad();
    },
    reset: () => {
      generation += 1;
      inFlight = null;
      set({ status: "idle", snapshot: null, error: null });
    },
    markStale: () => {
      const snapshot = get().snapshot;
      if (snapshot && !snapshot.stale) set({ snapshot: { ...snapshot, stale: true } });
    },
    hasFeature: (featureId) => get().snapshot?.byId.has(featureId) ?? false,
    getFeatureAccess: (featureId) => get().snapshot?.byId.get(featureId)?.access ?? null,
    canAccessFeature: (featureId) => {
      const snapshot = get().snapshot;
      return (
        snapshot !== null &&
        !snapshot.stale &&
        snapshot.byId.get(featureId)?.access === "available"
      );
    },
    getCapabilities: () => get().snapshot?.capabilities ?? null,
  };
});
