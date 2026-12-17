/** Absolute URLs longer than this are rejected before rendering a link. */
export const MAX_SAFE_EXTERNAL_URL_LENGTH = 2048;

const ALLOWED_PROTOCOLS = new Set(["http:", "https:"]);

/**
 * Query parameters that commonly carry credentials or signed access tokens.
 * They are removed before an untrusted URL is rendered or copied anywhere.
 */
const SENSITIVE_QUERY_PARAMS = new Set([
  "access_token",
  "api_key",
  "apikey",
  "auth",
  "authorization",
  "code",
  "credential",
  "key",
  "otp",
  "passwd",
  "password",
  "secret",
  "session",
  "session_id",
  "sessionid",
  "sig",
  "signature",
  "token",
]);

function isSensitiveQueryParam(name: string): boolean {
  return SENSITIVE_QUERY_PARAMS.has(name.trim().toLowerCase());
}

/**
 * Sanitize untrusted external display data (server-projected citations or
 * Markdown links from model output) before it becomes a href or visible text.
 *
 * Only absolute http(s) URLs are accepted. Embedded `user:password@` userinfo
 * is dropped, as are query parameters that look like credentials/tokens. The
 * original string is never returned verbatim: anything that cannot be safely
 * normalized becomes plain text (`null`).
 */
export function toSafeExternalHref(
  raw: string | null | undefined,
): string | null {
  if (typeof raw !== "string") {
    return null;
  }
  const value = raw.trim();
  if (value.length === 0 || value.length > MAX_SAFE_EXTERNAL_URL_LENGTH) {
    return null;
  }

  let parsed: URL;
  try {
    parsed = new URL(value);
  } catch {
    return null;
  }
  if (!ALLOWED_PROTOCOLS.has(parsed.protocol)) {
    return null;
  }
  if (parsed.host.length === 0) {
    return null;
  }
  let needsSanitize =
    parsed.username.length > 0 || parsed.password.length > 0;
  for (const name of [...parsed.searchParams.keys()]) {
    if (isSensitiveQueryParam(name)) {
      parsed.searchParams.delete(name);
      needsSanitize = true;
    }
  }
  if (!needsSanitize) {
    // Validation only, no rewriting: keep the already-safe URL verbatim.
    return value;
  }
  parsed.username = "";
  parsed.password = "";
  const sanitized = parsed.toString();
  if (sanitized.length > MAX_SAFE_EXTERNAL_URL_LENGTH) {
    return null;
  }
  return sanitized;
}

/**
 * Human-readable host for a display-only URL. Never used to resolve or fetch
 * anything; invalid or oversized URLs are rejected.
 */
export function safeExternalHost(raw: string | null | undefined): string | null {
  const href = toSafeExternalHref(raw);
  if (!href) return null;
  try {
    const host = new URL(href).host;
    return host.length > 0 ? host : null;
  } catch {
    return null;
  }
}
