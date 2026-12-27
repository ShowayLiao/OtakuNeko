/**
 * Controls whether Run Inspector entry links and debug hooks are exposed.
 *
 * Deployment builds (`NODE_ENV === "production"`) hide Run Inspector links by
 * default so end users only see clean thinking/tool activity rows. Developers
 * and explicit diagnostic deployments can opt in via
 * `NEXT_PUBLIC_ENABLE_RUN_INSPECTOR=true`.
 */
export function isRunInspectorEnabled(): boolean {
  if (process.env.NEXT_PUBLIC_ENABLE_RUN_INSPECTOR === "true") {
    return true;
  }
  return process.env.NODE_ENV !== "production";
}
