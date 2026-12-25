import { request } from "./http";

/**
 * Coarse page-level access reported by capability discovery.
 *
 * `available` means the current verified identity may enter the feature page;
 * fine-grained operations inside the feature are still checked by the real
 * business APIs.
 */
export type FeatureAccess = "available" | "authentication_required" | "forbidden";

/** 后端注册的一项业务能力；前端只依赖 id，version 保留扩展位。 */
export interface FeatureDescriptor {
  id: string;
  version: number;
  access: FeatureAccess;
}

export type DeploymentMode = "local_single_user" | "server_multi_user";

export interface TrialModelCapability {
  available: boolean;
  paused: boolean;
}

export interface SimpleToggleCapability {
  available: boolean;
}

export interface WebRetrievalCapability {
  available: boolean;
  billing_mode: "deployment_owner" | "user_self_billed";
}

export interface DeploymentCapabilities {
  personal_tmdb?: boolean;
  personal_bangumi?: boolean;
  deployment_mode: DeploymentMode;
  trial_model: TrialModelCapability;
  bangumi_sync: SimpleToggleCapability;
  personal_background_learning: SimpleToggleCapability;
  mcp_dynamic_registration: SimpleToggleCapability;
  web_retrieval: WebRetrievalCapability;
  conversation_retention_days: number;
}

export interface FeatureListResponse extends Partial<DeploymentCapabilities> {
  features: FeatureDescriptor[];
}

export const featureService = {
  async list(signal?: AbortSignal): Promise<FeatureListResponse> {
    return request<FeatureListResponse>("/features", { signal });
  },
};
