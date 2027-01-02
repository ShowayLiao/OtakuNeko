import { redactString, redactValue } from "./redaction.mjs";

const BENIGN_PROBE_PATH_PATTERN =
  /\/api\/v2\/(?:agent\/sessions\/[^/]+\/runs\/[^/]+\/inspector\/[^?#]+|library\/(?:items|stats)|plans|trial\/status)(?:\?|$)/;

const BENIGN_PROBE_STATUSES = new Set([403, 404, 410, 503]);

const FATAL_RUN_STATUSES = new Set([
  "failed",
  "timed_out",
  "cancelled",
  "waiting_reconciliation",
]);

/**
 * Checks whether a failing HTTP response is from an optional read-only probe
 * (e.g. inspector export disabled or business endpoint unavailable) that should
 * not abort the whole test run.
 * @param {string} url
 * @param {number} status
 * @returns {boolean}
 */
export function isBenignProbeFailure(url, status) {
  if (!BENIGN_PROBE_STATUSES.has(status)) return false;
  return BENIGN_PROBE_PATH_PATTERN.test(url);
}

/**
 * Creates a per-turn error monitor that classifies browser, network, model,
 * tool, timeout, and policy-violation events for fail-fast control.
 * @param {{
 *   failFast?: boolean,
 *   allowToolErrors?: boolean,
 *   failOnPolicyViolation?: boolean,
 *   ignoredConsolePatterns?: RegExp[],
 * }} [options]
 */
export function createTurnErrorMonitor(options = {}) {
  const failFast = options.failFast !== false;
  const allowToolErrors = Boolean(options.allowToolErrors);
  const failOnPolicyViolation = Boolean(options.failOnPolicyViolation);
  const ignoredConsolePatterns = options.ignoredConsolePatterns ?? [];

  /** @type {Array<{ category: string, fatal: boolean, message: string, detail?: unknown, at: string }>} */
  const events = [];

  function push(category, fatal, message, detail) {
    events.push({
      category,
      fatal,
      message: redactString(message),
      ...(detail !== undefined ? { detail: redactValue(detail) } : {}),
      at: new Date().toISOString(),
    });
  }

  return {
    recordPageError(error) {
      const msg = error instanceof Error ? error.message : String(error);
      push("pageerror", failFast, `Uncaught page error: ${msg}`);
    },

    recordConsoleError(text) {
      const msg = String(text ?? "");
      if (ignoredConsolePatterns.some((pattern) => pattern.test(msg))) {
        return;
      }
      push("console_error", failFast, `Browser console.error: ${msg}`);
    },

    recordHttpResponse(url, status, method = "GET", detail) {
      if (status < 400) return;
      if (isBenignProbeFailure(url, status)) {
        push("probe_warning", false, `Optional probe ${method} ${url} returned HTTP ${status}`, detail);
        return;
      }
      push("http_error", failFast, `HTTP ${status} on ${method} ${url}`, detail);
    },

    recordChatErrorNotice(message, code = null) {
      const suffix = code ? ` (${code})` : "";
      push("chat_error_notice", failFast, `Chat error notice displayed${suffix}: ${message}`, {
        code,
      });
    },

    recordRunTerminalStatus(status, safeErrorCode = null) {
      if (!FATAL_RUN_STATUSES.has(status)) return;
      const suffix = safeErrorCode ? ` [${safeErrorCode}]` : "";
      push("run_terminal_error", failFast, `Run ended with non-succeeded status: ${status}${suffix}`, {
        status,
        safe_error_code: safeErrorCode,
      });
    },

    recordNoRunObserved(detail) {
      push("no_run_observed", failFast, "No backend Run was created for this turn (possible unauthenticated or unsubmitted state)", detail);
    },

    recordTimeout(timeoutMs, context = "turn") {
      push("timeout", failFast, `Timed out after ${timeoutMs}ms waiting for ${context}`, {
        timeout_ms: timeoutMs,
        context,
      });
    },

    recordToolError(toolName, errorMessage, detail) {
      push(
        "tool_error",
        failFast && !allowToolErrors,
        `Tool error (${toolName}): ${errorMessage}`,
        detail,
      );
    },

    recordPolicyViolation(message, detail) {
      push("policy_violation", failOnPolicyViolation, `Policy violation: ${message}`, detail);
    },

    getEvents() {
      return [...events];
    },

    getFatalErrors() {
      return events.filter((event) => event.fatal);
    },

    hasFatalError() {
      return events.some((event) => event.fatal);
    },

    getToolErrors() {
      return events.filter((event) => event.category === "tool_error");
    },

    getPolicyViolations() {
      return events.filter((event) => event.category === "policy_violation");
    },

    firstFatalReason() {
      const first = events.find((event) => event.fatal);
      return first ? `${first.category}: ${first.message}` : null;
    },
  };
}
