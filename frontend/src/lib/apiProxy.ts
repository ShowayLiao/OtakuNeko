/**
 * Same-origin `/api/v2` reverse-proxy helpers.
 *
 * The proxy route must forward the browser's exact Host/Origin pair so the
 * business backend's CSRF check (`Origin` netloc == `Host`) keeps working.
 * The trusted client address is injected by `server.mjs` from the TCP socket;
 * browser-supplied forwarding headers are never trusted.
 */

export const TRUSTED_CLIENT_ADDRESS_HEADER = 'x-otakuneko-client-address';
const MODEL_CREDENTIAL_HEADER = 'x-model-credential';

export const LOCAL_ONLY_AUTH_PATHS: readonly string[] = [
  'v2/auth/setup',
  'v2/auth/sessions/local',
];

const HOP_BY_HOP_REQUEST_HEADERS = new Set([
  'connection',
  'keep-alive',
  'proxy-authenticate',
  'proxy-authorization',
  'te',
  'trailer',
  'transfer-encoding',
  'upgrade',
]);

const UNTRUSTED_REQUEST_HEADERS = new Set([
  'host',
  'content-length',
  'accept-encoding',
  'x-forwarded-for',
  'x-forwarded-host',
  'x-forwarded-port',
  'x-forwarded-proto',
  'forwarded',
  'x-real-ip',
  'x-client-ip',
]);

const HOP_BY_HOP_RESPONSE_HEADERS = new Set([
  'connection',
  'keep-alive',
  'proxy-authenticate',
  'proxy-authorization',
  'te',
  'trailer',
  'transfer-encoding',
  'upgrade',
  'content-encoding',
  'content-length',
  'set-cookie',
]);

/** Normalize an IPv4-mapped IPv6 address (`::ffff:127.0.0.1`) to its IPv4 form. */
export function normalizeClientAddress(value: string | null | undefined): string | null {
  if (!value) return null;
  const trimmed = value.trim();
  if (!trimmed) return null;
  if (trimmed.toLowerCase() === 'localhost') return '127.0.0.1';
  const mapped = /^::ffff:(\d{1,3}(?:\.\d{1,3}){3})$/i.exec(trimmed);
  return mapped ? mapped[1] : trimmed;
}

/** True only for IPv4 127.0.0.0/8 and IPv6 ::1. */
export function isLoopbackAddress(value: string | null | undefined): boolean {
  const address = normalizeClientAddress(value);
  if (!address) return false;
  if (address.toLowerCase() === 'localhost') return true;
  if (address === '::1') return true;
  const ipv4 = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(address);
  if (!ipv4) return false;
  const parts = ipv4.slice(1, 5).map(Number);
  return parts.every((part) => part >= 0 && part <= 255) && parts[0] === 127;
}

export function pathKey(segments: readonly string[]): string {
  return segments.join('/');
}

export function isLocalOnlyAuthPath(segments: readonly string[]): boolean {
  return LOCAL_ONLY_AUTH_PATHS.includes(pathKey(segments));
}

/** Remote credential sessions are intentionally unavailable in the browser. */
export function shouldBlockExternalAuth(segments: readonly string[]): boolean {
  return pathKey(segments) === 'v2/auth/sessions';
}

/**
 * Local setup/login must only be reachable by a browser on this machine.
 * A missing trusted address is treated as remote (fail closed).
 */
export function shouldBlockLocalAuth(
  segments: readonly string[],
  trustedClientAddress: string | null | undefined,
  browserHost: string | null | undefined,
  browserOrigin: string | null | undefined,
  localOnlyMode = false,
): boolean {
  if (!isLocalOnlyAuthPath(segments)) return false;
  if ((!localOnlyMode && !isLoopbackAddress(trustedClientAddress)) || !browserHost || !browserOrigin) {
    return true;
  }

  try {
    const origin = new URL(browserOrigin);
    const host = new URL(`http://${browserHost}`);
    const originHostname = origin.hostname.replace(/^\[|\]$/g, '');
    const hostHostname = host.hostname.replace(/^\[|\]$/g, '');
    return (
      origin.origin !== browserOrigin ||
      origin.host.toLowerCase() !== browserHost.toLowerCase() ||
      !isLoopbackAddress(originHostname) ||
      !isLoopbackAddress(hostHostname)
    );
  } catch {
    return true;
  }
}

export function buildUpstreamUrl(
  baseUrl: string,
  segments: readonly string[],
  search: string,
): string {
  const base = baseUrl.replace(/\/+$/, '');
  const path = segments.map((segment) => encodeURIComponent(segment)).join('/');
  return `${base}/api/${path}${search}`;
}

interface ProxyRequestTarget {
  method: string;
  protocol: string;
  segments: readonly string[];
}

function isOpaquePathSegment(segment: string | undefined): boolean {
  return Boolean(segment && !['.', '..'].includes(segment) && !/[/\\]/.test(segment));
}

function isAgentSessionModelPath(segments: readonly string[]): boolean {
  const [version, agent, sessions, sessionId, action, runId, command, questionId, verb] = segments;
  if (
    version !== 'v2' ||
    agent !== 'agent' ||
    sessions !== 'sessions' ||
    !isOpaquePathSegment(sessionId)
  ) {
    return false;
  }
  if (segments.length === 5) {
    return action === 'runs' || action === 'title';
  }
  if (segments.length === 7) {
    return action === 'runs' && isOpaquePathSegment(runId) && command === 'resume';
  }
  return (
    segments.length === 9 &&
    action === 'runs' &&
    isOpaquePathSegment(runId) &&
    command === 'questions' &&
    isOpaquePathSegment(questionId) &&
    verb === 'answer'
  );
}

/**
 * The two standalone assist entrypoints: one-shot inference and background
 * tool-task submission. Only these exact POST paths may carry a credential.
 */
function isAgentAssistModelPath(segments: readonly string[]): boolean {
  const [version, agent, resource] = segments;
  return (
    segments.length === 3 &&
    version === 'v2' &&
    agent === 'agent' &&
    (resource === 'infer' || resource === 'tasks')
  );
}

function allowsModelCredential(source: Headers, target?: ProxyRequestTarget): boolean {
  const host = source.get('host');
  if (
    !target ||
    target.protocol !== 'https:' ||
    target.method !== 'POST' ||
    !host ||
    source.get('origin') !== `https://${host.toLowerCase()}`
  ) {
    return false;
  }

  const { segments } = target;
  const [version, agent, resource, action] = segments;
  if (
    segments.length === 4 &&
    version === 'v2' &&
    agent === 'agent' &&
    ((resource === 'models' && action === 'check') ||
      (resource === 'background-model' && action === 'authorization'))
  ) {
    return true;
  }
  return isAgentSessionModelPath(segments) || isAgentAssistModelPath(segments);
}

/** Copy browser headers while dropping hop-by-hop, length and spoofable values. */
export function filterForwardRequestHeaders(source: Headers, target?: ProxyRequestTarget): Headers {
  const headers = new Headers();
  source.forEach((value, name) => {
    const lower = name.toLowerCase();
    if (
      lower.startsWith('x-otakuneko-') ||
      HOP_BY_HOP_REQUEST_HEADERS.has(lower) ||
      UNTRUSTED_REQUEST_HEADERS.has(lower) ||
      (lower === MODEL_CREDENTIAL_HEADER && !allowsModelCredential(source, target))
    ) {
      return;
    }
    headers.append(name, value);
  });
  return headers;
}

/** Copy upstream response headers sans hop-by-hop/length boilerplate. */
export function filterForwardResponseHeaders(source: Headers): Headers {
  const headers = new Headers();
  source.forEach((value, name) => {
    const lower = name.toLowerCase();
    if (lower === MODEL_CREDENTIAL_HEADER || HOP_BY_HOP_RESPONSE_HEADERS.has(lower)) return;
    headers.append(name, value);
  });
  return headers;
}
