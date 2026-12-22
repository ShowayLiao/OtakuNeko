/**
 * OtakuNeko Cloud single-host load-test plan (RFC-06 section 5.2).
 *
 * STATUS: configuration asset only. This script was NOT executed as part of
 * the RFC-06 delivery change (no isolated load-test environment or offline
 * model fixture was started). Thresholds below are initial proposed baselines;
 * they are NOT measured results. Run it only on the isolated pre-release
 * instance, then record CPU / memory / PG pool / P50-P95-P99 / error rate in
 * the load-test report before treating any number as the production baseline.
 *
 * Safety boundary:
 *   - NEVER run against the production origin. Use dedicated synthetic
 *     accounts, dedicated trial invite codes, an offline mock model as the
 *     managed-trial upstream and a synthetic fixture endpoint for SSE.
 *   - No BYOK key, real user credential, production invite code or paid
 *     provider endpoint belongs in these variables.
 *
 * Workloads (k6 built-in modules only; no extension build required):
 *   stream_<N>   N concurrent bounded SSE streams for N in K6_LEVELS
 *                (default 10, 25, 50), executed sequentially at each level.
 *   reads_<N>    Concurrent authenticated business reads at the same levels.
 *   trial_redeem Concurrent redemption of unique synthetic invite codes by
 *                fresh synthetic accounts (one redeem per VU) via the real
 *                POST /api/v2/trial/redeem endpoint.
 *   trial_deduct Concurrent simulated trial deductions. Two modes:
 *                  K6_TRIAL_DEDUCT_MODE=fixture (default): POST to
 *                  K6_TRIAL_DEDUCT_FIXTURE_URL, a synthetic fixture endpoint
 *                  on the isolated stack that performs reserve+settle against
 *                  synthetic trial accounts. Expected: HTTP 200/202 JSON.
 *                  K6_TRIAL_DEDUCT_MODE=app: real backend managed_trial Runs
 *                  against the offline mock model; the stream is the real Run
 *                  events SSE and the ledger is really reserved/settled.
 *   SSE modes:
 *                  K6_SSE_MODE=fixture (default): GET K6_SSE_FIXTURE_URL, a
 *                  bounded synthetic SSE fixture that emits at least
 *                  K6_SSE_MIN_EVENTS "data:" frames (default 1) and closes.
 *                  K6_SSE_MODE=app: create session -> accept managed_trial Run
 *                  -> GET the real Run events SSE -> check terminal status.
 *                Standard k6 http.get buffers a response until it closes, so
 *                SSE targets must be bounded. timings.waiting is recorded as
 *                TTFB and timings.duration as full-stream latency.
 *
 * Metrics:
 *   http_req_duration / http_req_failed (built-in, per request)
 *   sse_ttfb_ms, sse_stream_ms, sse_stream_errors
 *   business_read_ms, business_read_errors
 *   trial_op_ms, trial_errors
 *   cloud_errors (any failed validation across all workloads)
 *   checks (k6 built-in)
 * P50 is printed by k6 as "med"; p(95)/p(99) are configured below.
 *
 * Environment (all endpoints default to the isolated K6_BASE_URL; override
 * only with synthetic fixture endpoints on the same isolated stack):
 *   K6_BASE_URL                      required, https origin of isolated stack
 *   K6_FIXTURE_USERS_JSON            JSON array [{"username","password"}]
 *                                    synthetic accounts; used by reads and app
 *                                    mode (pre-redeemed trial balance needed
 *                                    for app mode).
 *   K6_LEVELS                        default "10,25,50"
 *   K6_LEVEL_SECONDS                 default 60 (each level duration)
 *   K6_LEVEL_PAUSE_SECONDS           default 15 (pause between levels)
 *   K6_SSE_MODE                      fixture (default) | app
 *   K6_SSE_FIXTURE_URL               fixture mode: bounded synthetic SSE URL
 *   K6_SSE_MIN_EVENTS                fixture mode: minimum data: frames, def 1
 *   K6_SSE_TIMEOUT_SECONDS           default 120
 *   K6_PROMPT                        app mode prompt, default synthetic text
 *   K6_BUSINESS_READ_PATHS_JSON      JSON array of /api/v2 paths; defaults to
 *                                    me, library, plans, trial status,
 *                                    settings, agent sessions
 *   K6_READ_SLEEP_SECONDS            default 0.2
 *   K6_ENABLE_TRIAL                  default 1; set 0 for stream/read only
 *   K6_REDEEM_USERS_JSON             fresh synthetic accounts (one per VU)
 *   K6_TRIAL_CODES_JSON              synthetic invite tokens paired by index
 *   K6_REDEEM_VUS                    default 25
 *   K6_TRIAL_REDEEM_PATH             default /api/v2/trial/redeem
 *   K6_TRIAL_DEDUCT_MODE             fixture (default) | app
 *   K6_TRIAL_DEDUCT_FIXTURE_URL      fixture deduct endpoint URL
 *   K6_TRIAL_DEDUCT_AMOUNT_MICRO     default 1000, sent to fixture mode
 *   K6_TRIAL_DEDUCT_VUS              default 25
 *   K6_TRIAL_DEDUCT_SECONDS          default total stream/read window
 *   K6_DEDUCT_USERS_JSON             app deduct mode only; defaults to
 *                                    K6_FIXTURE_USERS_JSON
 *   K6_INSECURE_SKIP_TLS_VERIFY      "true" only for loopback preview mkcert;
 *                                    never for a public domain
 *   Threshold env vars: K6_MAX_ERROR_RATE (default 0.01),
 *     K6_SSE_TTFB_P95_MS (1500), K6_SSE_TTFB_P99_MS (3000),
 *     K6_SSE_STREAM_P95_MS (30000), K6_BUSINESS_P95_MS (500),
 *     K6_BUSINESS_P99_MS (1000), K6_TRIAL_P95_MS (500)
 *
 * Example (once the isolated fixtures exist):
 *   k6 run --summary-export .artifacts/cloud/load-summary.json \
 *     -e K6_BASE_URL=https://load-preview.example.test \
 *     -e K6_FIXTURE_USERS_JSON="$(cat /secure/synthetic-users.json)" \
 *     -e K6_SSE_FIXTURE_URL=https://load-preview.example.test/__loadfix/sse \
 *     -e K6_TRIAL_DEDUCT_FIXTURE_URL=https://load-preview.example.test/__loadfix/trial-deduct \
 *     -e K6_TRIAL_CODES_JSON="$(cat /secure/synthetic-codes.json)" \
 *     -e K6_REDEEM_USERS_JSON="$(cat /secure/redeem-users.json)" \
 *     deploy/cloud/loadtest.js
 */
import http from 'k6/http';
import { check, sleep } from 'k6';
import { Rate, Trend } from 'k6/metrics';

// ---------------------------------------------------------------------------
// Init-context helpers (no secrets are ever logged).
// ---------------------------------------------------------------------------
function configError(message) {
  throw new Error('loadtest config: ' + message);
}

function envString(name, fallback) {
  const raw = __ENV[name];
  if (raw === undefined || raw === null || String(raw).trim() === '') {
    return fallback;
  }
  return String(raw).trim();
}

function envNumber(name, fallback, min, max) {
  const raw = envString(name, '');
  if (raw === '') {
    return fallback;
  }
  const value = Number(raw);
  if (!isFinite(value) || value < min || (max !== undefined && value > max)) {
    configError(name + ' must be a number between ' + min + ' and ' + (max === undefined ? 'infinity' : max));
  }
  return value;
}

function envInteger(name, fallback, min, max) {
  const value = envNumber(name, fallback, min, max);
  if (Math.floor(value) !== value) {
    configError(name + ' must be an integer');
  }
  return value;
}

function normalizeHttpsOrigin(raw, name) {
  if (typeof raw !== 'string' || !/^https:\/\/[A-Za-z0-9.-]+(?::[0-9]{1,5})?\/?$/.test(raw.trim())) {
    configError(name + ' must be an https origin without path, query, credentials or fragment');
  }
  const trimmed = raw.trim().replace(/\/+$/, '');
  const portMatch = /:([0-9]+)$/.exec(trimmed);
  if (portMatch) {
    const port = Number(portMatch[1]);
    if (port < 1 || port > 65535) {
      configError(name + ' has an invalid port');
    }
  }
  return trimmed;
}

function normalizeHttpsUrl(raw, name) {
  if (typeof raw !== 'string' || !/^https:\/\/[^\s"'<>]+$/.test(raw.trim())) {
    configError(name + ' must be an absolute https URL without whitespace or quotes');
  }
  return raw.trim();
}

function parseJsonEnv(name, options, fallback) {
  const raw = envString(name, '');
  if (raw === '') {
    if (options.required) {
      configError(name + ' is required');
    }
    return fallback;
  }
  let parsed;
  try {
    parsed = JSON.parse(raw);
  } catch (error) {
    configError(name + ' must be valid JSON');
  }
  if (!Array.isArray(parsed)) {
    configError(name + ' must be a JSON array');
  }
  if (options.nonEmpty && parsed.length === 0) {
    configError(name + ' must contain at least one entry');
  }
  return parsed;
}

function parseSyntheticUsers(name, options, fallback) {
  const parsed = parseJsonEnv(name, options, fallback);
  if (parsed === fallback) {
    return fallback;
  }
  const users = [];
  for (let index = 0; index < parsed.length; index += 1) {
    const entry = parsed[index];
    if (
      entry === null || typeof entry !== 'object' ||
      typeof entry.username !== 'string' || entry.username.length === 0 ||
      typeof entry.password !== 'string' || entry.password.length === 0
    ) {
      configError(name + ' entry ' + index + ' must be {"username":"...","password":"..."}');
    }
    users.push({ username: entry.username, password: entry.password });
  }
  return users;
}

function parseStringArrayEnv(name, options, fallback) {
  const parsed = parseJsonEnv(name, options, fallback);
  if (parsed === fallback) {
    return fallback;
  }
  const values = [];
  for (let index = 0; index < parsed.length; index += 1) {
    if (typeof parsed[index] !== 'string' || parsed[index].trim() === '') {
      configError(name + ' entry ' + index + ' must be a non-empty string');
    }
    values.push(parsed[index]);
  }
  return values;
}

// ---------------------------------------------------------------------------
// Static configuration.
// ---------------------------------------------------------------------------
const BASE_URL = normalizeHttpsOrigin(envString('K6_BASE_URL', ''), 'K6_BASE_URL');
const ORIGIN = BASE_URL;

const LEVELS = envString('K6_LEVELS', '10,25,50').split(',').map(function (part) {
  const value = Number(part.trim());
  if (!isFinite(value) || Math.floor(value) !== value || value < 1 || value > 500) {
    configError('K6_LEVELS must be comma-separated integers between 1 and 500');
  }
  return value;
});
if (LEVELS.length === 0) {
  configError('K6_LEVELS must not be empty');
}
const LEVEL_SECONDS = envInteger('K6_LEVEL_SECONDS', 60, 1, 3600);
const LEVEL_PAUSE_SECONDS = envInteger('K6_LEVEL_PAUSE_SECONDS', 15, 0, 3600);
const TOTAL_WINDOW_SECONDS = LEVELS.length * (LEVEL_SECONDS + LEVEL_PAUSE_SECONDS) - LEVEL_PAUSE_SECONDS;

const SSE_MODE = envString('K6_SSE_MODE', 'fixture').toLowerCase();
if (SSE_MODE !== 'fixture' && SSE_MODE !== 'app') {
  configError('K6_SSE_MODE must be fixture or app');
}
const SSE_TIMEOUT_SECONDS = envInteger('K6_SSE_TIMEOUT_SECONDS', 120, 1, 3600);
const SSE_MIN_EVENTS = envInteger('K6_SSE_MIN_EVENTS', 1, 1, 100000);
const SSE_FIXTURE_URL = SSE_MODE === 'fixture'
  ? normalizeHttpsUrl(envString('K6_SSE_FIXTURE_URL', ''), 'K6_SSE_FIXTURE_URL')
  : '';
const PROMPT = envString('K6_PROMPT', 'Synthetic load probe: reply with one short word.');
const READ_SLEEP_SECONDS = envNumber('K6_READ_SLEEP_SECONDS', 0.2, 0, 60);

const ENABLE_TRIAL = envString('K6_ENABLE_TRIAL', '1') !== '0';
const TRIAL_REDEEM_PATH = envString('K6_TRIAL_REDEEM_PATH', '/api/v2/trial/redeem');
if (!/^\/api\/v2\/[A-Za-z0-9_./?=&%-]+$/.test(TRIAL_REDEEM_PATH)) {
  configError('K6_TRIAL_REDEEM_PATH must be an /api/v2 path');
}
const REDEEM_VUS = envInteger('K6_REDEEM_VUS', 25, 1, 1000);
const DEDUCT_MODE = envString('K6_TRIAL_DEDUCT_MODE', 'fixture').toLowerCase();
if (DEDUCT_MODE !== 'fixture' && DEDUCT_MODE !== 'app') {
  configError('K6_TRIAL_DEDUCT_MODE must be fixture or app');
}
const DEDUCT_FIXTURE_URL = DEDUCT_MODE === 'fixture'
  ? normalizeHttpsUrl(envString('K6_TRIAL_DEDUCT_FIXTURE_URL', ''), 'K6_TRIAL_DEDUCT_FIXTURE_URL')
  : '';
const DEDUCT_AMOUNT_MICRO = envInteger('K6_TRIAL_DEDUCT_AMOUNT_MICRO', 1000, 1, 1000000000000);
const DEDUCT_VUS = envInteger('K6_TRIAL_DEDUCT_VUS', 25, 1, 1000);
const TRIAL_DEDUCT_SECONDS = envInteger('K6_TRIAL_DEDUCT_SECONDS', TOTAL_WINDOW_SECONDS, 1, 86400);

const MAX_LEVEL = Math.max.apply(null, LEVELS);
const FIXTURE_USERS = parseSyntheticUsers('K6_FIXTURE_USERS_JSON', { required: true, nonEmpty: true }, []);
if (SSE_MODE === 'app' && FIXTURE_USERS.length < MAX_LEVEL) {
  configError('app SSE mode needs at least ' + MAX_LEVEL + ' synthetic fixture accounts (one per concurrent VU)');
}
if (FIXTURE_USERS.length < 1) {
  configError('K6_FIXTURE_USERS_JSON must contain at least one synthetic account');
}

let REDEEM_USERS = [];
let TRIAL_CODES = [];
if (ENABLE_TRIAL) {
  REDEEM_USERS = parseSyntheticUsers('K6_REDEEM_USERS_JSON', { nonEmpty: true }, []);
  TRIAL_CODES = parseStringArrayEnv('K6_TRIAL_CODES_JSON', { nonEmpty: true }, []);
  if (REDEEM_USERS.length < REDEEM_VUS || TRIAL_CODES.length < REDEEM_VUS) {
    configError('K6_REDEEM_VUS requires REDEEM_USERS_JSON and TRIAL_CODES_JSON to each have at least ' + REDEEM_VUS + ' entries');
  }
}
let DEDUCT_USERS = FIXTURE_USERS;
if (ENABLE_TRIAL && DEDUCT_MODE === 'app') {
  DEDUCT_USERS = parseSyntheticUsers('K6_DEDUCT_USERS_JSON', {}, FIXTURE_USERS);
  if (DEDUCT_USERS.length < DEDUCT_VUS) {
    configError('app deduct mode needs at least ' + DEDUCT_VUS + ' synthetic accounts in K6_DEDUCT_USERS_JSON / K6_FIXTURE_USERS_JSON');
  }
}

const BUSINESS_READ_PATHS = parseStringArrayEnv('K6_BUSINESS_READ_PATHS_JSON', { nonEmpty: true }, [
  '/api/v2/me',
  '/api/v2/library/items?limit=20',
  '/api/v2/plans?limit=20',
  '/api/v2/trial/status',
  '/api/v2/settings',
  '/api/v2/agent/sessions?limit=20',
]);
for (let index = 0; index < BUSINESS_READ_PATHS.length; index += 1) {
  if (!/^\/api\/v2\/[A-Za-z0-9_./?=&%-]+$/.test(BUSINESS_READ_PATHS[index])) {
    configError('K6_BUSINESS_READ_PATHS_JSON entry ' + index + ' must be an /api/v2 path');
  }
}

const MAX_ERROR_RATE = envNumber('K6_MAX_ERROR_RATE', 0.01, 0, 1);
const THRESHOLDS = {};
THRESHOLDS.cloud_errors = ['rate<' + MAX_ERROR_RATE];
THRESHOLDS.sse_stream_errors = ['rate<' + MAX_ERROR_RATE];
THRESHOLDS.business_read_errors = ['rate<' + MAX_ERROR_RATE];
THRESHOLDS.http_req_failed = ['rate<' + MAX_ERROR_RATE];
THRESHOLDS.sse_ttfb_ms = [
  'p(95)<' + envNumber('K6_SSE_TTFB_P95_MS', 1500, 1),
  'p(99)<' + envNumber('K6_SSE_TTFB_P99_MS', 3000, 1),
];
THRESHOLDS.sse_stream_ms = ['p(95)<' + envNumber('K6_SSE_STREAM_P95_MS', 30000, 1)];
THRESHOLDS.business_read_ms = [
  'p(95)<' + envNumber('K6_BUSINESS_P95_MS', 500, 1),
  'p(99)<' + envNumber('K6_BUSINESS_P99_MS', 1000, 1),
];
if (ENABLE_TRIAL) {
  THRESHOLDS.trial_errors = ['rate<' + MAX_ERROR_RATE];
  THRESHOLDS.trial_op_ms = ['p(95)<' + envNumber('K6_TRIAL_P95_MS', 500, 1)];
}

function buildScenarios() {
  const scenarios = {};
  let offset = 0;
  for (let index = 0; index < LEVELS.length; index += 1) {
    const level = LEVELS[index];
    const duration = LEVEL_SECONDS + 's';
    scenarios['stream_' + level] = {
      executor: 'constant-vus',
      exec: 'streamingSse',
      vus: level,
      duration: duration,
      startTime: offset + 's',
      gracefulStop: '30s',
      tags: { workload: 'streaming_sse', level: String(level), sse_mode: SSE_MODE },
    };
    scenarios['reads_' + level] = {
      executor: 'constant-vus',
      exec: 'businessReads',
      vus: level,
      duration: duration,
      startTime: offset + 's',
      gracefulStop: '15s',
      tags: { workload: 'business_reads', level: String(level) },
    };
    offset += LEVEL_SECONDS + LEVEL_PAUSE_SECONDS;
  }
  if (ENABLE_TRIAL) {
    scenarios.trial_redeem = {
      executor: 'per-vu-iterations',
      exec: 'trialRedeem',
      vus: REDEEM_VUS,
      iterations: 1,
      maxDuration: '120s',
      startTime: '0s',
      gracefulStop: '10s',
      tags: { workload: 'trial_redeem' },
    };
    scenarios.trial_deduct = {
      executor: 'constant-vus',
      exec: 'trialDeduct',
      vus: DEDUCT_VUS,
      duration: TRIAL_DEDUCT_SECONDS + 's',
      startTime: '0s',
      gracefulStop: '30s',
      tags: { workload: 'trial_deduct', deduct_mode: DEDUCT_MODE },
    };
  }
  return scenarios;
}

export const options = {
  scenarios: buildScenarios(),
  thresholds: THRESHOLDS,
  summaryTrendStats: ['avg', 'min', 'med', 'p(90)', 'p(95)', 'p(99)', 'max'],
  insecureSkipTLSVerify: envString('K6_INSECURE_SKIP_TLS_VERIFY', 'false') === 'true',
  maxRedirects: 0,
};

// ---------------------------------------------------------------------------
// VU-context metrics and helpers.
// ---------------------------------------------------------------------------
const cloudErrors = new Rate('cloud_errors');
const sseErrors = new Rate('sse_stream_errors');
const businessErrors = new Rate('business_read_errors');
const trialErrors = new Rate('trial_errors');
const sseTtfb = new Trend('sse_ttfb_ms');
const sseStream = new Trend('sse_stream_ms');
const businessRead = new Trend('business_read_ms');
const trialOp = new Trend('trial_op_ms');

const SAFE_ID = /^[A-Za-z0-9_-]{1,128}$/;
const SAFE_RUN_ID = /^[A-Za-z0-9_.:-]{1,256}$/;

function jsonHeaders(extra) {
  const headers = { Accept: 'application/json', 'Content-Type': 'application/json', Origin: ORIGIN };
  if (extra) {
    for (const key in extra) {
      if (Object.prototype.hasOwnProperty.call(extra, key)) {
        headers[key] = extra[key];
      }
    }
  }
  return headers;
}

function parseBody(response) {
  if (!response || typeof response.body !== 'string' || response.body.length === 0) {
    return null;
  }
  try {
    return JSON.parse(response.body);
  } catch (error) {
    return null;
  }
}

function noteCheck(name, condition) {
  const sets = {};
  sets[name] = function () { return Boolean(condition); };
  return check(null, sets);
}

function recordCloud(ok) {
  cloudErrors.add(!ok);
  return ok;
}

// Per-VU cookie jar identity. VUs are reused across scenarios, so the cached
// username is compared instead of a VU-local index.
let activeUsername = null;

function login(user, tags) {
  const jar = http.cookieJar();
  if (jar && typeof jar.clear === 'function') {
    jar.clear(BASE_URL);
  }
  activeUsername = null;
  const response = http.post(
    BASE_URL + '/api/v2/auth/login',
    JSON.stringify({ username: user.username, password: user.password }),
    { headers: jsonHeaders(), tags: Object.assign({ op: 'login' }, tags || {}), responseType: 'text' }
  );
  const ok = Boolean(response && response.status === 200 && parseBody(response) !== null);
  if (ok) {
    activeUsername = user.username;
  }
  return ok;
}

function currentUser(users, tags) {
  const user = users[(__VU - 1) % users.length];
  if (activeUsername !== user.username) {
    if (!login(user, tags)) {
      return null;
    }
  }
  return user;
}

function recordSseResponse(response, tags) {
  if (!response || !response.timings || typeof response.timings.waiting !== 'number') {
    recordCloud(false);
    sseErrors.add(true);
    console.warn('sse stream failed: no response timings (op=' + tags.op + ')');
    return false;
  }
  sseTtfb.add(response.timings.waiting, { op: tags.op });
  sseStream.add(response.timings.duration, { op: tags.op });
  let ok = response.status === 200;
  const contentType = String(response.headers['Content-Type'] || response.headers['content-type'] || '').toLowerCase();
  ok = ok && contentType.indexOf('text/event-stream') !== -1;
  const body = typeof response.body === 'string' ? response.body : '';
  if (SSE_MODE === 'fixture' && tags.op === 'sse_fixture') {
    const dataFrames = (body.match(/(^|\n)data:/g) || []).length;
    ok = ok && dataFrames >= SSE_MIN_EVENTS;
  }
  if (SSE_MODE === 'app' && tags.op === 'sse_run_events') {
    ok = ok && body.indexOf('event: run.event') !== -1;
  }
  ok = noteCheck('sse_stream_ok', ok) && ok;
  recordCloud(ok);
  sseErrors.add(!ok);
  if (!ok) {
    console.warn('sse stream validation failed: status=' + response.status + ' op=' + tags.op);
  }
  return ok;
}

function managedTrialRun(tags) {
  // Real backend path against the offline mock model: create session, accept a
  // managed_trial Run, consume its bounded Run events SSE, then confirm the Run
  // reached a successful terminal state. No paid provider or BYOK key is used.
  const start = Date.now();
  const user = currentUser(FIXTURE_USERS, tags);
  if (!user) {
    recordCloud(false);
    sseErrors.add(true);
    console.warn('app SSE failed: fixture login rejected (HTTP status only)');
    return;
  }
  const sessionResponse = http.post(
    BASE_URL + '/api/v2/agent/sessions',
    '{}',
    {
      headers: jsonHeaders({ 'Idempotency-Key': 'load-session-' + __VU + '-' + __ITER + '-' + Date.now() }),
      tags: Object.assign({ op: 'create_session' }, tags),
    }
  );
  const sessionBody = parseBody(sessionResponse);
  if (sessionResponse.status !== 201 || !sessionBody || typeof sessionBody.session_id !== 'string' || !SAFE_ID.test(sessionBody.session_id)) {
    recordCloud(false);
    sseErrors.add(true);
    console.warn('app SSE failed: create session HTTP ' + sessionResponse.status);
    return;
  }
  const sessionId = sessionBody.session_id;
  const clientRequestId = 'load-' + __VU + '-' + __ITER + '-' + Date.now() + '-' + Math.floor(Math.random() * 1000000);
  const runPayload = {
    schema_version: '1.0',
    client_request_id: clientRequestId,
    input: { text: PROMPT },
    model: { mode: 'managed_trial' },
  };
  const acceptResponse = http.post(
    BASE_URL + '/api/v2/agent/sessions/' + sessionId + '/runs',
    JSON.stringify(runPayload),
    {
      headers: jsonHeaders({ 'Idempotency-Key': clientRequestId }),
      tags: Object.assign({ op: 'accept_run' }, tags),
    }
  );
  const acceptBody = parseBody(acceptResponse);
  if (acceptResponse.status !== 202 || !acceptBody || typeof acceptBody.run_id !== 'string' || !SAFE_RUN_ID.test(acceptBody.run_id)) {
    recordCloud(false);
    sseErrors.add(true);
    console.warn('app SSE failed: accept managed_trial run HTTP ' + acceptResponse.status);
    return;
  }
  const runId = acceptBody.run_id;
  const sseResponse = http.get(
    BASE_URL + '/api/v2/agent/sessions/' + encodeURIComponent(sessionId) + '/runs/' + encodeURIComponent(runId) + '/events',
    {
      headers: { Accept: 'text/event-stream', 'Cache-Control': 'no-cache', Origin: ORIGIN },
      timeout: SSE_TIMEOUT_SECONDS + 's',
      tags: Object.assign({ op: 'sse_run_events' }, tags),
      responseType: 'text',
    }
  );
  const sseOk = recordSseResponse(sseResponse, Object.assign({ op: 'sse_run_events' }, tags));
  const statusResponse = http.get(
    BASE_URL + '/api/v2/agent/sessions/' + encodeURIComponent(sessionId) + '/runs/' + encodeURIComponent(runId),
    { headers: { Accept: 'application/json', Origin: ORIGIN }, tags: Object.assign({ op: 'run_status' }, tags) }
  );
  const statusBody = parseBody(statusResponse);
  const succeeded = statusResponse.status === 200 && statusBody !== null && statusBody.status === 'succeeded';
  const ok = sseOk && succeeded;
  const elapsed = Date.now() - start;
  recordCloud(ok);
  if (!ok) {
    console.warn('app SSE validation failed: sse=' + (sseOk ? 'ok' : 'bad') + ' status_http=' + statusResponse.status + ' run_status=' + (statusBody && typeof statusBody.status === 'string' ? statusBody.status : 'unknown') + ' total_ms=' + elapsed);
  }
}

export function streamingSse() {
  const tags = { op: 'sse_fixture' };
  try {
    if (SSE_MODE === 'fixture') {
      const response = http.get(SSE_FIXTURE_URL, {
        headers: { Accept: 'text/event-stream', 'Cache-Control': 'no-cache', Origin: ORIGIN },
        timeout: SSE_TIMEOUT_SECONDS + 's',
        tags: tags,
        responseType: 'text',
      });
      recordSseResponse(response, tags);
    } else {
      managedTrialRun(tags);
    }
  } catch (error) {
    recordCloud(false);
    sseErrors.add(true);
    console.warn('streamingSse iteration failed: ' + String(error && error.message ? error.message : error).slice(0, 160));
  }
  sleep(0.1);
}

export function businessReads() {
  try {
    const user = currentUser(FIXTURE_USERS, { op: 'business_login' });
    if (!user) {
      businessErrors.add(true);
      recordCloud(false);
      console.warn('business reads failed: fixture login rejected (HTTP status only)');
      sleep(READ_SLEEP_SECONDS);
      return;
    }
    for (let index = 0; index < BUSINESS_READ_PATHS.length; index += 1) {
      const path = BUSINESS_READ_PATHS[index];
      const response = http.get(BASE_URL + path, {
        headers: { Accept: 'application/json', Origin: ORIGIN },
        tags: { op: 'business_read', path: path },
      });
      businessRead.add(response.timings.duration, { path: path });
      const ok = response.status === 200 && parseBody(response) !== null;
      businessErrors.add(!ok);
      recordCloud(ok);
      if (!ok) {
        console.warn('business read failed: status=' + response.status + ' path=' + path);
      }
    }
  } catch (error) {
    businessErrors.add(true);
    recordCloud(false);
    console.warn('businessReads iteration failed: ' + String(error && error.message ? error.message : error).slice(0, 160));
  }
  sleep(READ_SLEEP_SECONDS);
}

export function trialRedeem() {
  // per-vu-iterations: each VU has a unique fresh synthetic account and code.
  const index = __VU - 1;
  try {
    if (index >= REDEEM_USERS.length || index >= TRIAL_CODES.length) {
      trialErrors.add(true);
      recordCloud(false);
      console.warn('trial redeem failed: no synthetic fixture pair for VU index ' + index);
      return;
    }
    const user = REDEEM_USERS[index];
    if (!login(user, { op: 'trial_redeem_login' })) {
      trialErrors.add(true);
      recordCloud(false);
      console.warn('trial redeem failed: synthetic login rejected (HTTP status only)');
      return;
    }
    const response = http.post(
      BASE_URL + TRIAL_REDEEM_PATH,
      JSON.stringify({ code: TRIAL_CODES[index] }),
      { headers: jsonHeaders(), tags: { op: 'trial_redeem', workload: 'trial_redeem' } }
    );
    trialOp.add(response.timings.duration, { op: 'trial_redeem' });
    const body = parseBody(response);
    const granted = body && body.granted_micro;
    const spent = body && body.spent_micro;
    const reserved = body && body.reserved_micro;
    const available = body && body.available_micro;
    const invariant = typeof granted === 'number' && typeof spent === 'number' && typeof reserved === 'number' &&
      typeof available === 'number' && spent >= 0 && reserved >= 0 && granted >= 0 &&
      spent + reserved <= granted && available === Math.max(0, granted - spent - reserved);
    const ok = response.status === 200 && body !== null && body.bound === true && invariant;
    trialErrors.add(!ok);
    recordCloud(ok);
    if (!ok) {
      // Never log the invite code or response body.
      console.warn('trial redeem failed: status=' + response.status + ' bound=' + Boolean(body && body.bound) + ' invariant=' + invariant);
    }
  } catch (error) {
    trialErrors.add(true);
    recordCloud(false);
    console.warn('trialRedeem iteration failed: ' + String(error && error.message ? error.message : error).slice(0, 160));
  }
}

export function trialDeduct() {
  try {
    if (DEDUCT_MODE === 'fixture') {
      const fixtureRunId = 'deduct-' + __VU + '-' + __ITER + '-' + Date.now() + '-' + Math.floor(Math.random() * 1000000);
      const response = http.post(
        DEDUCT_FIXTURE_URL,
        JSON.stringify({
          schema_version: '1.0',
          fixture: 'trial_deduct',
          client_request_id: fixtureRunId,
          amount_micro: DEDUCT_AMOUNT_MICRO,
        }),
        {
          headers: jsonHeaders({ 'Idempotency-Key': fixtureRunId }),
          tags: { op: 'trial_deduct_fixture', workload: 'trial_deduct' },
        }
      );
      trialOp.add(response.timings.duration, { op: 'trial_deduct_fixture' });
      const body = parseBody(response);
      const ok = (response.status === 200 || response.status === 202) && body !== null && body.status !== 'error';
      trialErrors.add(!ok);
      recordCloud(ok);
      if (!ok) {
        console.warn('trial deduct fixture failed: status=' + response.status);
      }
      return;
    }
    // Real backend managed_trial path against the offline mock model: the
    // reserve/settle ledger deduction happens inside the application.
    const user = DEDUCT_USERS[(__VU - 1) % DEDUCT_USERS.length];
    if (!login(user, { op: 'trial_deduct_login' })) {
      trialErrors.add(true);
      recordCloud(false);
      console.warn('app trial deduct failed: synthetic login rejected (HTTP status only)');
      return;
    }
    managedTrialRunWithUser(user, { op: 'trial_deduct_run' });
  } catch (error) {
    trialErrors.add(true);
    recordCloud(false);
    console.warn('trialDeduct iteration failed: ' + String(error && error.message ? error.message : error).slice(0, 160));
  }
}

function managedTrialRunWithUser(user, tags) {
  // Same real flow as managedTrialRun but for the explicit DEDUCT_USERS account.
  // The caller has already authenticated this VU's cookie jar as that user.
  const start = Date.now();
  const sessionResponse = http.post(
    BASE_URL + '/api/v2/agent/sessions',
    '{}',
    {
      headers: jsonHeaders({ 'Idempotency-Key': 'load-deduct-session-' + __VU + '-' + __ITER + '-' + Date.now() }),
      tags: Object.assign({ op: 'create_session' }, tags),
    }
  );
  const sessionBody = parseBody(sessionResponse);
  if (sessionResponse.status !== 201 || !sessionBody || typeof sessionBody.session_id !== 'string' || !SAFE_ID.test(sessionBody.session_id)) {
    trialErrors.add(true);
    recordCloud(false);
    console.warn('app trial deduct failed: create session HTTP ' + sessionResponse.status);
    return;
  }
  const sessionId = sessionBody.session_id;
  const clientRequestId = 'load-deduct-' + __VU + '-' + __ITER + '-' + Date.now() + '-' + Math.floor(Math.random() * 1000000);
  const acceptResponse = http.post(
    BASE_URL + '/api/v2/agent/sessions/' + sessionId + '/runs',
    JSON.stringify({ schema_version: '1.0', client_request_id: clientRequestId, input: { text: PROMPT }, model: { mode: 'managed_trial' } }),
    { headers: jsonHeaders({ 'Idempotency-Key': clientRequestId }), tags: Object.assign({ op: 'accept_run' }, tags) }
  );
  const acceptBody = parseBody(acceptResponse);
  if (acceptResponse.status !== 202 || !acceptBody || typeof acceptBody.run_id !== 'string' || !SAFE_RUN_ID.test(acceptBody.run_id)) {
    trialErrors.add(true);
    recordCloud(false);
    console.warn('app trial deduct failed: accept managed_trial run HTTP ' + acceptResponse.status);
    return;
  }
  const runId = acceptBody.run_id;
  const sseResponse = http.get(
    BASE_URL + '/api/v2/agent/sessions/' + encodeURIComponent(sessionId) + '/runs/' + encodeURIComponent(runId) + '/events',
    {
      headers: { Accept: 'text/event-stream', 'Cache-Control': 'no-cache', Origin: ORIGIN },
      timeout: SSE_TIMEOUT_SECONDS + 's',
      tags: Object.assign({ op: 'sse_run_events' }, tags),
      responseType: 'text',
    }
  );
  const statusResponse = http.get(
    BASE_URL + '/api/v2/agent/sessions/' + encodeURIComponent(sessionId) + '/runs/' + encodeURIComponent(runId),
    { headers: { Accept: 'application/json', Origin: ORIGIN }, tags: Object.assign({ op: 'run_status' }, tags) }
  );
  const statusBody = parseBody(statusResponse);
  const ok = sseResponse.status === 200 && statusResponse.status === 200 && statusBody !== null && statusBody.status === 'succeeded';
  trialErrors.add(!ok);
  recordCloud(ok);
  if (!ok) {
    console.warn('app trial deduct failed: sse_http=' + sseResponse.status + ' status_http=' + statusResponse.status + ' total_ms=' + (Date.now() - start));
  }
}
