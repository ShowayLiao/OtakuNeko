export const SENSITIVE_KEY_PATTERN =
  /(api[_-]?key|token|secret|password|passwd|credential|authorization|cookie|bearer|private[_-]?key)/i;

// Numeric usage counters (e.g. input_tokens, output_tokens, cache_read_tokens)
// are metrics, never secrets.
export const USAGE_METRIC_KEY_PATTERN =
  /(?:^|_)(?:tokens|token_count|max_tokens)$/i;

export const SENSITIVE_HEADER_NAMES = new Set([
  "authorization",
  "proxy-authorization",
  "cookie",
  "set-cookie",
  "x-model-credential",
  "x-local-setup-secret",
  "x-api-key",
  "x-csrf-token",
]);

const INLINE_REDACTION_PATTERNS = [
  /sk-[A-Za-z0-9_-]{16,}/g,
  /Bearer\s+[A-Za-z0-9._~+/=-]{12,}/gi,
  /gh[pousr]_[A-Za-z0-9]{20,}/g,
  /AIza[0-9A-Za-z_-]{30,}/g,
];

export const REDACTED_MARKER = "[REDACTED]";

/**
 * Redacts inline tokens/keys inside arbitrary strings.
 * @param {string} text
 * @returns {string}
 */
export function redactString(text) {
  let result = String(text);
  for (const pattern of INLINE_REDACTION_PATTERNS) {
    result = result.replace(pattern, (match) => {
      if (/^bearer\s+/i.test(match)) {
        return `Bearer ${REDACTED_MARKER}`;
      }
      return REDACTED_MARKER;
    });
  }
  return result;
}

/**
 * Redacts sensitive HTTP headers without mutating input.
 * @param {Record<string, unknown> | null | undefined} headers
 * @returns {Record<string, string>}
 */
export function redactHeaders(headers) {
  if (!headers || typeof headers !== "object") return {};
  /** @type {Record<string, string>} */
  const out = {};
  for (const [key, value] of Object.entries(headers)) {
    const lower = key.toLowerCase();
    if (SENSITIVE_HEADER_NAMES.has(lower) || SENSITIVE_KEY_PATTERN.test(lower)) {
      out[key] = REDACTED_MARKER;
    } else {
      out[key] = redactString(value == null ? "" : String(value));
    }
  }
  return out;
}

/**
 * Truncates long strings safely while keeping context readable.
 * @param {string} text
 * @param {number} [maxLen]
 * @returns {string}
 */
export function truncateString(text, maxLen = 4000) {
  const s = String(text ?? "");
  if (s.length <= maxLen) return s;
  const omitted = s.length - maxLen;
  return `${s.slice(0, maxLen)}\n...[truncated ${omitted} chars]`;
}

/**
 * Recursively redacts sensitive keys and inline secrets from any JSON-like value.
 * Handles circular references and depth limits safely.
 * @param {unknown} value
 * @param {WeakSet<object>} [seen]
 * @param {number} [depth]
 * @returns {unknown}
 */
export function redactValue(value, seen = new WeakSet(), depth = 0) {
  if (value === null || value === undefined) return value;
  if (typeof value === "string") return redactString(value);
  if (typeof value === "number" || typeof value === "boolean") return value;
  if (typeof value !== "object") return redactString(String(value));
  if (depth > 12) return "[MAX_DEPTH]";
  if (value instanceof Date) return value.toISOString();
  if (value instanceof Error) {
    return {
      name: value.name,
      message: redactString(value.message),
      stack: value.stack ? truncateString(redactString(value.stack), 2000) : undefined,
    };
  }
  if (seen.has(value)) return "[CIRCULAR]";
  seen.add(value);
  try {
    if (Array.isArray(value)) {
      return value.map((item) => redactValue(item, seen, depth + 1));
    }
    /** @type {Record<string, unknown>} */
    const out = {};
    for (const [key, item] of Object.entries(value)) {
      const isTokenMetric =
        USAGE_METRIC_KEY_PATTERN.test(key) &&
        (typeof item === "number" || item === null);
      if (!isTokenMetric && SENSITIVE_KEY_PATTERN.test(key)) {
        out[key] = REDACTED_MARKER;
      } else {
        out[key] = redactValue(item, seen, depth + 1);
      }
    }
    return out;
  } finally {
    seen.delete(value);
  }
}
