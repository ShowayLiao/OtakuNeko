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

export interface FeatureListResponse {
  features: FeatureDescriptor[];
}

export const featureService = {
  async list(signal?: AbortSignal): Promise<FeatureListResponse> {
    return request<FeatureListResponse>("/features", { signal });
  },
};
