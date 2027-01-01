import { request } from "./http";

export type TrialReasoningPolicy = "off" | "low" | "high" | "max";

export interface TrialStatusResponse {
  service_enabled: boolean;
  paused: boolean;
  bound: boolean;
  profile: string | null;
  display_name: string | null;
  model_name: string | null;
  reasoning_policy?: TrialReasoningPolicy | null;
  granted_micro: number;
  spent_micro: number;
  reserved_micro: number;
  available_micro: number;
  status: "unbound" | "active" | "exhausted" | "suspended";
  redeemed_at: string | null;
  updated_at: string | null;
}

export const trialService = {
  status(signal?: AbortSignal): Promise<TrialStatusResponse> {
    return request<TrialStatusResponse>("/trial/status", { signal });
  },

  redeem(code: string): Promise<TrialStatusResponse> {
    return request<TrialStatusResponse>("/trial/redeem", {
      method: "POST",
      body: { code },
    });
  },
};
