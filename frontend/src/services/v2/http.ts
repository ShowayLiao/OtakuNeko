/**
 * Same-origin transport for the `/api/v2` HTTP API.
 *
 * Security invariants enforced here:
 * - requests are relative to the current origin, so the browser session cookie
 *   (`otakuneko_session`, HttpOnly, SameSite=Lax) is sent automatically;
 * - no `Authorization` header is ever set and no token is read from storage;
 * - unsafe methods always carry an `Idempotency-Key` header (the backend rejects
 *   writes without it).
 */

export const API_BASE = "/api/v2";

/**
 * Dispatched on `window` when a request could not reach the backend (network
 * layer failure).  Business failures — including 4xx/5xx responses — never
 * dispatch it, so subscribers must confirm connectivity through the
 * connection manager instead of treating one failed request as "offline".
 */
export const NETWORK_FAILURE_EVENT = "otakuneko:network-failure";

/**
 * Dispatched on `window` when a *business* API answers 401.  Auth endpoints are
 * excluded: a 401 from the login endpoint is a failed login, not an expired
 * application session.
 */
export const UNAUTHORIZED_EVENT = "otakuneko:unauthorized";

function emitWindowEvent(name: string): void {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(name));
}


export type HttpMethod = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

export type QueryValue = string | number | boolean | readonly string[] | null | undefined;
export type QueryParams = Record<string, QueryValue>;

export interface RequestOptions {
  method?: HttpMethod;
  body?: unknown;
  query?: QueryParams;
  /** Extra headers, e.g. `x-provider-credential` or `x-merge-confirmation`. */
  headers?: Record<string, string>;
  /**
   * Reused by retries and by flows where the key is part of the protocol
   * (merge confirmation returns it as the operation key). Defaults to a fresh
   * `crypto.randomUUID()` for every unsafe request.
   */
  idempotencyKey?: string;
  redirect?: RequestRedirect;
  signal?: AbortSignal;
}

/** Allows a caller to reuse the same key when retrying one logical write. */
export type IdempotencyOptions = Pick<RequestOptions, 'idempotencyKey'>;

/** Normalized failure from the API: `{"error":{"code","current_revision"?}}`. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly currentRevision: number | null;
  /** Parsed Retry-After delay in seconds, when the server supplied one. */
  readonly retryAfterSeconds: number | null;
  /**
   * Extra safe fields from the `error` object, e.g. `invocation_id` on
   * `idempotency_in_progress`. Never contains credentials or provider payloads.
   */
  readonly details: Readonly<Record<string, unknown>> | null;

  constructor(
    status: number,
    code: string,
    requestLabel: string,
    currentRevision: number | null = null,
    details: Readonly<Record<string, unknown>> | null = null,
    retryAfterSeconds: number | null = null,
  ) {
    super(`${requestLabel} failed with ${status} ${code}`);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.currentRevision = currentRevision;
    this.details = details;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

function parseRetryAfter(value: string | null | undefined): number | null {
  if (!value) return null;
  const trimmed = value.trim();
  if (/^\d+$/.test(trimmed)) {
    const seconds = Number(trimmed);
    return Number.isSafeInteger(seconds) ? seconds : null;
  }
  const retryAt = Date.parse(trimmed);
  if (Number.isNaN(retryAt)) return null;
  return Math.max(0, Math.ceil((retryAt - Date.now()) / 1000));
}

export function newIdempotencyKey(): string {
  return globalThis.crypto.randomUUID();
}

/** Keep one key for an unresolved user intent; remove it only after success. */
export function idempotencyKeyFor(
  keys: Map<string, string>,
  operation: string,
): string {
  const existing = keys.get(operation);
  if (existing) return existing;
  const created = newIdempotencyKey();
  keys.set(operation, created);
  return created;
}

function buildQuery(query: QueryParams | undefined): string {
  if (!query) {
    return "";
  }
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === null || value === undefined) {
      continue;
    }
    if (Array.isArray(value)) {
      if (value.length > 0) {
        params.set(key, value.join(","));
      }
      continue;
    }
    params.set(key, String(value));
  }
  const encoded = params.toString();
  return encoded ? `?${encoded}` : "";
}

async function parseError(
  status: number,
  requestLabel: string,
  response: Response,
): Promise<ApiError> {
  let code = "http_error";
  let currentRevision: number | null = null;
  let details: Readonly<Record<string, unknown>> | null = null;
  try {
    const data: unknown = await response.json();
    if (data !== null && typeof data === "object" && "error" in data) {
      const error: unknown = (data as { error: unknown }).error;
      if (typeof error === "string" && error.length > 0) {
        // Compatibility for edges that still answer ``{"error": "<code>"}``
        // (older proxies and mixed backends); the canonical envelope remains
        // ``{"error": {"code": ...}}``.
        code = error;
      } else if (error !== null && typeof error === "object") {
        const record = error as { code?: unknown; current_revision?: unknown };
        if (typeof record.code === "string" && record.code.length > 0) {
          code = record.code;
        }
        if (typeof record.current_revision === "number") {
          currentRevision = record.current_revision;
        }
        details = record as Readonly<Record<string, unknown>>;
      }
    }
  } catch {
    // Non-JSON error body (proxy/gateway): keep the generic code.
  }
  const retryAfter = parseRetryAfter(response.headers?.get?.("Retry-After"));
  return new ApiError(status, code, requestLabel, currentRevision, details, retryAfter);
}

/**
 * JSON request against `/api/v2`. Resolves with the endpoint DTO itself, or
 * `undefined` for a `204 No Content` response.
 */
export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const {
    method = "GET",
    body,
    query,
    headers = {},
    idempotencyKey,
    redirect,
    signal,
  } = options;
  const requestLabel = `${method} ${API_BASE}${path}`;
  const requestHeaders: Record<string, string> = {
    Accept: "application/json",
    ...headers,
  };
  const init: RequestInit = {
    method,
    credentials: "same-origin",
    cache: "no-store",
    headers: requestHeaders,
    redirect,
    signal,
  };
  if (body !== undefined) {
    requestHeaders["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  if (method !== "GET") {
    requestHeaders["Idempotency-Key"] = idempotencyKey ?? newIdempotencyKey();
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}${buildQuery(query)}`, init);
  } catch (error) {
    // A caller-initiated abort (backend switch, unmounted page) is not a
    // connectivity signal; only genuine transport failures are.
    const aborted =
      signal?.aborted ||
      (error instanceof DOMException && error.name === "AbortError");
    if (!aborted) emitWindowEvent(NETWORK_FAILURE_EVENT);
    throw error;
  }
  if (!response.ok) {
    const apiError = await parseError(response.status, requestLabel, response);
    if (apiError.status === 401 && !path.startsWith("/auth/")) {
      emitWindowEvent(UNAUTHORIZED_EVENT);
    }
    throw apiError;
  }
  const text = await response.text();
  if (text.length === 0) {
    return undefined as T;
  }
  return JSON.parse(text) as T;
}
