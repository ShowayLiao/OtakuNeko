/**
 * Payload capture-state vocabulary (V2-6).
 *
 * A descriptor answers whether a body *could* be read; the body response
 * answers whether it *was* read. Absence is never evidence: an empty or
 * unavailable payload must render as an explicit state, never as "no output".
 */

import type { PayloadDescriptor, PayloadQuality } from "../api/contract";

export type PayloadAvailability = "available" | "empty" | "not_recorded" | "unavailable" | "loading";

export type PayloadBlockReason =
  | "expired"
  | "revoked"
  | "restricted"
  | "failed"
  | "disabled"
  | "forbidden"
  | "unknown";

export interface PayloadState {
  availability: PayloadAvailability;
  reason: PayloadBlockReason | null;
  quality: PayloadQuality;
}

function qualityOf(descriptor: PayloadDescriptor | null): PayloadQuality {
  const quality = descriptor?.quality;
  if (quality && typeof quality === "object") {
    return { redacted: Boolean(quality.redacted), truncated: Boolean(quality.truncated) };
  }
  return { redacted: false, truncated: false };
}

/** Maps a capture state to the user-visible block reason, if any. */
export function payloadBlockReason(
  captureState: PayloadDescriptor["capture_state"] | undefined,
): PayloadBlockReason | null {
  switch (captureState) {
    case "expired":
      return "expired";
    case "revoked":
      return "revoked";
    case "restricted":
      return "restricted";
    case "failed":
      return "failed";
    case "disabled":
      return "disabled";
    case "unavailable":
    case "unknown":
    case "not_captured":
      return null;
    case "available":
    default:
      return null;
  }
}

/**
 * Resolves the visible payload state. `hasBody` is the result of the body
 * request: `undefined` while it is still loading.
 */
export function payloadState(
  descriptor: PayloadDescriptor | null,
  hasBody: boolean | undefined,
): PayloadState {
  const quality = qualityOf(descriptor);
  if (!descriptor) {
    return {
      availability: hasBody === undefined ? "loading" : hasBody ? "available" : "not_recorded",
      reason: null,
      quality,
    };
  }
  const captureState = descriptor.capture_state;
  const reason = payloadBlockReason(captureState);
  if (captureState === "available") {
    if (hasBody === undefined) return { availability: "loading", reason: null, quality };
    return {
      availability: hasBody ? "available" : "empty",
      reason: null,
      quality,
    };
  }
  if (captureState === "not_captured" || captureState === "disabled") {
    return { availability: "not_recorded", reason: reason ?? "disabled", quality };
  }
  return { availability: "unavailable", reason: reason ?? "unknown", quality };
}

export function isPayloadReadable(descriptor: PayloadDescriptor | null): boolean {
  return descriptor?.capture_state === "available";
}

export const PAYLOAD_STATE_LABELS: Record<PayloadAvailability, string> = {
  available: "Available",
  empty: "Empty",
  not_recorded: "Not recorded",
  unavailable: "Unavailable",
  loading: "Loading…",
};

export const PAYLOAD_REASON_LABELS: Record<PayloadBlockReason, string> = {
  expired: "Capture expired",
  revoked: "Capture revoked",
  restricted: "Restricted by policy",
  failed: "Capture failed",
  disabled: "Capture disabled",
  forbidden: "Not authorized",
  unknown: "State unknown",
};

export function describePayloadState(state: PayloadState): string {
  const base = PAYLOAD_STATE_LABELS[state.availability];
  if (state.reason) return `${base} — ${PAYLOAD_REASON_LABELS[state.reason]}`;
  if (state.quality.redacted && state.quality.truncated) return `${base} — redacted, truncated`;
  if (state.quality.redacted) return `${base} — redacted`;
  if (state.quality.truncated) return `${base} — truncated`;
  return base;
}
