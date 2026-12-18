/**
 * Liveness probe for the target OtakuNeko backend.
 *
 * The probe answers one question only: "is this origin a reachable OtakuNeko
 * backend, and which run instance is it?".  It is anonymous, side-effect free
 * and deliberately strict about the response shape so a proxy/gateway error
 * page or an unrelated service is never accepted as our backend.
 */

export const HEALTH_PATH = "/healthz";

export interface HealthSnapshot {
  /** Opaque identifier of the running backend instance (changes on restart). */
  instanceId: string;
}

/** Raised when the endpoint is reachable but the response is not our contract. */
export class HealthCheckError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "HealthCheckError";
  }
}

export interface HealthCheckOptions {
  timeoutMs?: number;
  signal?: AbortSignal;
}

function isValidHealthPayload(value: unknown): value is { status: string; instance_id: string } {
  if (value === null || typeof value !== "object") return false;
  const record = value as Record<string, unknown>;
  return (
    record.status === "ok" &&
    typeof record.instance_id === "string" &&
    record.instance_id.trim().length > 0
  );
}

export async function checkHealth(
  options: HealthCheckOptions = {},
): Promise<HealthSnapshot> {
  const { timeoutMs = 4_000, signal } = options;
  const controller = new AbortController();
  const abort = () => controller.abort();
  const timer = setTimeout(abort, timeoutMs);
  signal?.addEventListener("abort", abort, { once: true });

  try {
    const response = await fetch(HEALTH_PATH, {
      method: "GET",
      cache: "no-store",
      credentials: "same-origin",
      headers: { Accept: "application/json" },
      signal: controller.signal,
    });
    if (!response.ok) {
      throw new HealthCheckError(`health check failed with HTTP ${response.status}`);
    }
    let payload: unknown;
    try {
      payload = await response.json();
    } catch {
      throw new HealthCheckError("health check returned a non-JSON body");
    }
    if (!isValidHealthPayload(payload)) {
      throw new HealthCheckError("health check returned an unexpected payload");
    }
    return { instanceId: payload.instance_id };
  } catch (error) {
    // Timeout/abort is a reachability result, not an unexpected exception.
    if (controller.signal.aborted) {
      throw new HealthCheckError("health check timed out");
    }
    throw error;
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", abort);
  }
}
