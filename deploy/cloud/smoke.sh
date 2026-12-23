#!/usr/bin/env bash
# OtakuNeko Cloud smoke checks (RFC-06 delivery slice).
#
# Default mode "health" is read-only and safe for production:
#   GET /healthz, GET /readyz, GET /api/v2/auth/bootstrap and an
#   unauthenticated GET /api/v2/me that must be rejected with 401.
#
# Mode "synthetic" additionally writes data and is ONLY for the isolated
# pre-release instance (dedicated domain / database / synthetic model keys):
#   register -> /me -> local media + library item + progress + watch plan ->
#   read them back -> trial status -> optional synthetic trial redeem ->
#   local managed_trial binding check -> SSE header probe -> logout isolation
#   -> login round-trip -> logout.
# It never sends a BYOK credential, never accepts an Agent Run and never calls
# a paid model provider. The only model-related request is
# POST /api/v2/agent/models/check with {"mode":"managed_trial"}, which the
# backend answers from the local binding without probing upstream.
# Synthetic mode requires SMOKE_ALLOW_SYNTHETIC=1 as an explicit acknowledgement
# and refuses to run against local_single_user or a closed registration.
#
# Secrets (synthetic password, trial code, session cookies) are kept in 0600
# temp files / environment only and are never printed. Response bodies are
# never dumped; failures print only HTTP status and a bounded error code.
#
# Environment:
#   SMOKE_BASE_URL (or CLOUD_PUBLIC_ORIGIN)  https origin, required
#   SMOKE_MODE                               health (default) | synthetic
#   SMOKE_TIMEOUT_SECONDS                    per-request timeout, default 15
#   SMOKE_CA_CERT                            optional CA/cert PEM for curl --cacert
#                                            (or set CURL_CA_BUNDLE); TLS
#                                            verification is never disabled
#   SMOKE_ALLOW_SYNTHETIC=1                  required for synthetic mode
#   SMOKE_TRIAL_CODE                         optional synthetic invite token
#                                            (minted offline; never logged)
#   SMOKE_CHECK_SSE                          default 1 in synthetic mode; sets
#                                            whether the SSE header probe runs
#
# Exit codes: 0 all checks passed; 1 check failed; 2 invalid invocation/config.
set -Eeuo pipefail
umask 077
export LC_ALL=C

SCRIPT_NAME="$(basename "$0")"
log() { printf '%s: %s\n' "$SCRIPT_NAME" "$*"; }
skip() { printf '%s: SKIP: %s\n' "$SCRIPT_NAME" "$*"; }
fail() { printf '%s: FAIL: %s\n' "$SCRIPT_NAME" "$*" >&2; exit 1; }
usage_fail() { printf '%s: CONFIG: %s\n' "$SCRIPT_NAME" "$*" >&2; exit 2; }

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || usage_fail "required command not found: $1"
}
require_cmd curl
require_cmd python3

SMOKE_MODE="${SMOKE_MODE:-health}"
case "$SMOKE_MODE" in
  health|synthetic) ;;
  *) usage_fail "SMOKE_MODE must be health or synthetic (got: $SMOKE_MODE)" ;;
esac

SMOKE_TIMEOUT="${SMOKE_TIMEOUT_SECONDS:-15}"
case "$SMOKE_TIMEOUT" in
  ''|*[!0-9]*) usage_fail "SMOKE_TIMEOUT_SECONDS must be a positive integer" ;;
esac
[ "$SMOKE_TIMEOUT" -ge 1 ] || usage_fail "SMOKE_TIMEOUT_SECONDS must be at least 1"
SMOKE_CHECK_SSE="${SMOKE_CHECK_SSE:-1}"

RAW_BASE_URL="${SMOKE_BASE_URL:-${CLOUD_PUBLIC_ORIGIN:-}}"
[ -n "$RAW_BASE_URL" ] || usage_fail "SMOKE_BASE_URL (or CLOUD_PUBLIC_ORIGIN) is required"

if ! BASE_URL="$(python3 - "$RAW_BASE_URL" <<'PY'
import sys
from urllib.parse import urlsplit

raw = sys.argv[1].strip()
parsed = urlsplit(raw)
try:
    port = parsed.port
except ValueError:
    raise SystemExit("invalid port")
if (
    parsed.scheme != "https"
    or not parsed.hostname
    or parsed.username is not None
    or parsed.password is not None
    or parsed.path not in ("", "/")
    or parsed.query
    or parsed.fragment
    or port == 0
):
    raise SystemExit("not an https origin")
print(f"https://{parsed.netloc.lower()}")
PY
)"; then
  usage_fail "SMOKE_BASE_URL must be an https origin without credentials, path, query or fragment"
fi

CURL_COMMON=(
  --silent --show-error
  --proto '=https'
  --tlsv1.2
  --connect-timeout 5
  --max-time "$SMOKE_TIMEOUT"
  --max-redirs 0
)
if [ -n "${SMOKE_CA_CERT:-}" ]; then
  [ -r "$SMOKE_CA_CERT" ] || usage_fail "SMOKE_CA_CERT is not a readable file"
  CURL_COMMON+=(--cacert "$SMOKE_CA_CERT")
fi

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/otakuneko-smoke.XXXXXX")" || usage_fail "cannot create a private temp directory"
chmod 700 "$TMP_DIR"
cleanup() { rm -rf -- "$TMP_DIR"; }
trap cleanup EXIT

HTTP_STATUS=""
HTTP_EXTRA_HEADERS=()

# http_request <method> <path> <name> [cookie-jar] [json-body-file]
# Stores response body, headers and status in $TMP_DIR/<name>.*.
http_request() {
  local method="$1" path="$2" name="$3" cookie_jar="${4:-}" json_file="${5:-}"
  local -a args=("${CURL_COMMON[@]}" --request "$method"
    --header 'Accept: application/json'
    --output "$TMP_DIR/$name.body"
    --dump-header "$TMP_DIR/$name.headers"
    --write-out '%{http_code}')
  if [ "${#HTTP_EXTRA_HEADERS[@]}" -gt 0 ]; then
    args+=("${HTTP_EXTRA_HEADERS[@]}")
    HTTP_EXTRA_HEADERS=()
  fi
  if [ -n "$cookie_jar" ]; then
    args+=(--cookie "$cookie_jar" --cookie-jar "$cookie_jar")
  fi
  case "$method" in
    POST|PUT|PATCH|DELETE) args+=(--header "Origin: $BASE_URL") ;;
  esac
  if [ -n "$json_file" ]; then
    args+=(--header 'Content-Type: application/json' --data-binary "@$json_file")
  fi
  local rc=0 status=""
  if status="$(curl "${args[@]}" "$BASE_URL$path")"; then
    rc=0
  else
    rc=$?
  fi
  if [ "$rc" -ne 0 ]; then
    HTTP_STATUS=""
    fail "$name: transport error (curl exit $rc)"
  fi
  HTTP_STATUS="$status"
}

# error_code <name>: bounded, payload-free error summary for diagnostics.
error_code() {
  python3 - "$TMP_DIR/$1.body" <<'PY' 2>/dev/null || printf 'non_json_or_empty'
import json
import sys

try:
    payload = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    print("non_json_or_empty")
    raise SystemExit(0)
error = payload.get("error") if isinstance(payload, dict) else None
code = error.get("code") if isinstance(error, dict) else None
if isinstance(code, str) and 0 < len(code) <= 64 and all(ch.isalnum() or ch in "_-" for ch in code):
    print(code)
else:
    print("unknown_error")
PY
}

expect_status() {
  local name="$1" expected="$2"
  if [ "$HTTP_STATUS" != "$expected" ]; then
    fail "$name: unexpected HTTP ${HTTP_STATUS:-none} (expected $expected; error=$(error_code "$name"))"
  fi
}

# expect_header <name> <header-name> <case-insensitive substring>
expect_header() {
  local name="$1" header="$2" needle="$3"
  if ! python3 - "$TMP_DIR/$name.headers" "$header" "$needle" <<'PY'
import sys

raw = open(sys.argv[1], "rb").read().decode("latin-1")
header = sys.argv[2].lower()
needle = sys.argv[3].lower()
values = []
for line in raw.splitlines():
    if line.lower().startswith(":") or line.startswith((" ", "\t")):
        continue
    if ":" not in line:
        continue
    key, value = line.split(":", 1)
    if key.strip().lower() == header:
        values.append(value.strip().lower())
if not any(needle in value for value in values):
    raise SystemExit(1)
PY
  then
    fail "$name: response header $header does not contain the required value"
  fi
}

# json_expect <name> <python-expression using d>
# The expression is a hard-coded literal from this script; values are never
# printed, so response bodies / recovery codes / balances cannot leak.
json_expect() {
  local name="$1" expression="$2"
  if ! python3 - "$TMP_DIR/$name.body" "$expression" <<'PY'
import json
import sys

try:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    print("smoke: response is not valid JSON", file=sys.stderr)
    raise SystemExit(1)
scope = {
    "__builtins__": {},
    "all": all, "any": any, "bool": bool, "dict": dict, "int": int, "isinstance": isinstance,
    "len": len, "list": list, "max": max, "min": min, "set": set, "sorted": sorted,
    "str": str, "sum": sum, "d": data,
}
expression = sys.argv[2]
try:
    ok = bool(eval(expression, scope, scope))
except Exception:
    ok = False
if not ok:
    print(f"smoke: JSON assertion failed: {expression[:180]}", file=sys.stderr)
    raise SystemExit(1)
PY
  then
    fail "$name: response assertion failed"
  fi
}

# json_get <name> <python-expression using d>: prints a scalar.
json_get() {
  python3 - "$TMP_DIR/$1.body" "$2" <<'PY'
import json
import sys

data = json.load(open(sys.argv[1], encoding="utf-8"))
scope = {"__builtins__": {}, "len": len, "int": int, "str": str, "d": data}
value = eval(sys.argv[2], scope, scope)
if value is None or isinstance(value, (dict, list)):
    raise SystemExit("value is not a scalar")
print(value)
PY
}

safe_id() {
  local value="$1" label="$2"
  [[ "$value" =~ ^[A-Za-z0-9_-]{1,128}$ ]] || fail "$label: response id has an unexpected shape"
}

write_json() {
  # write_json <dest> <python-dict-literal> [VAR ...]
  # Values come from environment variables, never from argv, so secrets do not
  # appear in the process list. Output file is created 0600 by umask 077.
  local dest="$1" literal="$2"
  shift 2
  python3 - "$dest" "$literal" "$@" <<'PY'
import json
import os
import sys

dest, literal = sys.argv[1], sys.argv[2]
names = sys.argv[3:]
value = eval(literal, {"__builtins__": {}}, {name: os.environ.get(name, "") for name in names})
with open(dest, "w", encoding="utf-8") as handle:
    json.dump(value, handle, ensure_ascii=False, separators=(",", ":"))
os.chmod(dest, 0o600)
PY
}

check_health() {
  http_request GET /healthz healthz
  expect_status healthz 200
  expect_header healthz cache-control no-store
  json_expect healthz "d.get('status') == 'ok' and isinstance(d.get('instance_id'), str) and len(d['instance_id']) > 0"
  log "PASS healthz (live process, status ok)"

  http_request GET /readyz readyz
  expect_status readyz 200
  json_expect readyz "d == {'status': 'ok'}"
  log "PASS readyz (PostgreSQL ready)"

  http_request GET /api/v2/auth/bootstrap bootstrap
  expect_status bootstrap 200
  expect_header bootstrap cache-control no-store
  json_expect bootstrap "d.get('mode') == 'server_multi_user' and isinstance(d.get('registration_open'), bool)"
  BOOTSTRAP_REGISTRATION_OPEN="$(json_get bootstrap "d['registration_open']")"
  log "PASS bootstrap (mode=server_multi_user, no-store)"

  http_request GET /api/v2/me unauth_me
  expect_status unauth_me 401
  json_expect unauth_me "d.get('error', {}).get('code') == 'authentication_required'"
  log "PASS unauthenticated /api/v2/me rejected (401)"
}

probe_sse() {
  local jar="$1" rc=0
  if curl "${CURL_COMMON[@]}" --no-buffer --max-time 3 \
      --header 'Accept: text/event-stream' \
      --cookie "$jar" --cookie-jar "$jar" \
      --output "$TMP_DIR/sse_probe.body" \
      --dump-header "$TMP_DIR/sse_probe.headers" \
      --write-out '%{http_code}' \
      "$BASE_URL/api/v2/agent/events?after=0" >"$TMP_DIR/sse_probe.status" 2>"$TMP_DIR/sse_probe.err"; then
    rc=0
  else
    rc=$?
  fi
  # curl exits 28 when the bounded probe window ends the otherwise open stream.
  if [ "$rc" -ne 0 ] && [ "$rc" -ne 28 ]; then
    fail "sse_probe: transport error (curl exit $rc)"
  fi
  HTTP_STATUS="$(cat "$TMP_DIR/sse_probe.status")"
  expect_status sse_probe 200
  expect_header sse_probe content-type text/event-stream
  expect_header sse_probe x-accel-buffering no
  expect_header sse_probe cache-control no-store
  skip "sse_probe: body may be empty within the probe window; only headers were asserted"
  log "PASS SSE headers (/api/v2/agent/events: text/event-stream, X-Accel-Buffering no)"
}

check_trial_invariants() {
  local name="$1"
  json_expect "$name" "isinstance(d.get('granted_micro'), int) and isinstance(d.get('spent_micro'), int) and isinstance(d.get('reserved_micro'), int) and isinstance(d.get('available_micro'), int)"
  json_expect "$name" "d['granted_micro'] >= 0 and d['spent_micro'] >= 0 and d['reserved_micro'] >= 0"
  json_expect "$name" "d['spent_micro'] + d['reserved_micro'] <= d['granted_micro']"
  json_expect "$name" "d['available_micro'] == max(0, d['granted_micro'] - d['spent_micro'] - d['reserved_micro'])"
}

run_synthetic() {
  [ "${SMOKE_ALLOW_SYNTHETIC:-}" = "1" ] || usage_fail "synthetic mode requires SMOKE_ALLOW_SYNTHETIC=1 and an isolated pre-release target"
  [ "$BOOTSTRAP_REGISTRATION_OPEN" = "True" ] || fail "synthetic mode requires open registration on the isolated target"
  log "WARNING synthetic mode writes data; target must be the isolated pre-release instance"

  local run_id username password
  run_id="$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')"
  [ "${#run_id}" -eq 16 ] || fail "cannot generate synthetic run id"
  username="smoke_${run_id}"
  password="Sm0ke!A9${run_id}x"
  export SMOKE_RUN_ID="$run_id" SMOKE_USERNAME="$username" SMOKE_PASSWORD="$password"
  local jar="$TMP_DIR/cookies.txt"
  : >"$jar"
  chmod 600 "$jar"

  # 1. Register a fresh synthetic account. The response carries a recovery code;
  #    it is never printed and the temp body is removed on exit.
  write_json "$TMP_DIR/register.json" "{'username': SMOKE_USERNAME, 'password': SMOKE_PASSWORD, 'display_name': 'Synthetic Smoke'}" SMOKE_USERNAME SMOKE_PASSWORD
  http_request POST /api/v2/auth/register register "$jar" "$TMP_DIR/register.json"
  expect_status register 201
  expect_header register cache-control no-store
  expect_header register set-cookie httponly
  expect_header register set-cookie secure
  expect_header register set-cookie samesite=lax
  json_expect register "isinstance(d.get('recovery_code'), str) and len(d['recovery_code']) >= 16"
  json_expect register "isinstance((d.get('user') or {}).get('user_id'), str) and d['user'].get('status') == 'active'"
  local registered_user_id
  registered_user_id="$(json_get register "d['user']['user_id']")"
  safe_id "$registered_user_id" "register.user_id"
  log "PASS register synthetic account (201, HttpOnly Secure SameSite=Lax, recovery code not logged)"

  http_request GET /api/v2/me me "$jar"
  expect_status me 200
  json_expect me "d.get('user_id') == '$registered_user_id' and d.get('status') == 'active' and isinstance(d.get('display_name'), str)"
  log "PASS authenticated /api/v2/me"

  # 2. Synthetic business writes: local media -> library item -> progress -> watch plan.
  export SMOKE_TODAY="$(date -u +%F)"
  write_json "$TMP_DIR/media.json" "{'title': 'Synthetic smoke ' + SMOKE_RUN_ID, 'media_type': 'anime', 'entity_kind': 'work'}" SMOKE_RUN_ID
  HTTP_EXTRA_HEADERS=(--header "Idempotency-Key: smoke-media-${run_id}")
  http_request POST /api/v2/library/media media "$jar" "$TMP_DIR/media.json"
  expect_status media 201
  json_expect media "d.get('media_type') == 'anime' and d.get('entity_kind') == 'work' and d.get('title') == 'Synthetic smoke $run_id'"
  local media_id
  media_id="$(json_get media "d['media_id']")"
  safe_id "$media_id" "media.media_id"
  export SMOKE_MEDIA_ID="$media_id"

  write_json "$TMP_DIR/item.json" "{'media_id': SMOKE_MEDIA_ID, 'status': 'planned'}" SMOKE_MEDIA_ID
  HTTP_EXTRA_HEADERS=(--header "Idempotency-Key: smoke-item-${run_id}")
  http_request POST /api/v2/library/items item "$jar" "$TMP_DIR/item.json"
  expect_status item 201
  json_expect item "d.get('media_id') == '$media_id' and d.get('status') == 'planned' and d.get('source') == 'local'"
  local library_item_id
  library_item_id="$(json_get item "d['library_item_id']")"
  safe_id "$library_item_id" "item.library_item_id"

  write_json "$TMP_DIR/progress.json" "{'kind': 'episodic', 'unit_kind': 'episode', 'payload': {'watched_count': 1, 'total_units': 12}, 'expected_revision': 0}"
  HTTP_EXTRA_HEADERS=(--header "Idempotency-Key: smoke-progress-${run_id}")
  http_request PUT "/api/v2/progress/$media_id" progress "$jar" "$TMP_DIR/progress.json"
  expect_status progress 200
  json_expect progress "d.get('media_id') == '$media_id' and d.get('kind') == 'episodic' and d.get('unit_kind') == 'episode' and (d.get('payload') or {}).get('watched_count') == 1 and (d.get('payload') or {}).get('total_units') == 12"
  local progress_id
  progress_id="$(json_get progress "d['progress_id']")"
  safe_id "$progress_id" "progress.progress_id"

  write_json "$TMP_DIR/plan.json" "{'media_id': SMOKE_MEDIA_ID, 'plan_kind': 'watch', 'payload': {'scheduled_date': SMOKE_TODAY}}" SMOKE_MEDIA_ID SMOKE_TODAY
  HTTP_EXTRA_HEADERS=(--header "Idempotency-Key: smoke-plan-${run_id}")
  http_request POST /api/v2/plans plan "$jar" "$TMP_DIR/plan.json"
  expect_status plan 201
  json_expect plan "d.get('media_id') == '$media_id' and d.get('plan_kind') == 'watch' and d.get('status') == 'planned' and (d.get('payload') or {}).get('scheduled_date') == '$SMOKE_TODAY'"
  local plan_id
  plan_id="$(json_get plan "d['plan_id']")"
  safe_id "$plan_id" "plan.plan_id"

  # 3. Read everything back through the same public API.
  http_request GET '/api/v2/library/items?limit=100' library_list "$jar"
  expect_status library_list 200
  json_expect library_list "any(isinstance(item, dict) and item.get('library_item_id') == '$library_item_id' and item.get('media_id') == '$media_id' and item.get('status') == 'planned' for item in d.get('items', []))"

  http_request GET "/api/v2/plans?media_id=$media_id" plans_list "$jar"
  expect_status plans_list 200
  json_expect plans_list "any(isinstance(item, dict) and item.get('plan_id') == '$plan_id' and item.get('media_id') == '$media_id' for item in d)"

  http_request GET "/api/v2/progress/$media_id" progress_get "$jar"
  expect_status progress_get 200
  json_expect progress_get "d.get('media_id') == '$media_id' and d.get('episodic_episode_watched') == 1 and any(isinstance(item, dict) and item.get('progress_id') == '$progress_id' and item.get('kind') == 'episodic' for item in d.get('records', []))"
  log "PASS synthetic business path (local media -> library item -> progress -> watch plan -> read back)"

  # 4. Managed trial status and optional synthetic redemption (no model call).
  http_request GET /api/v2/trial/status trial_before "$jar"
  expect_status trial_before 200
  check_trial_invariants trial_before
  local trial_bound
  trial_bound="$(json_get trial_before "d['bound']")"
  log "PASS trial status readable (bound=$trial_bound, invariants hold)"

  if [ -n "${SMOKE_TRIAL_CODE:-}" ]; then
    [ "$trial_bound" = "False" ] || skip "trial redeem: account already bound, only verifying status/model binding"
    if [ "$trial_bound" = "False" ]; then
      write_json "$TMP_DIR/redeem.json" "{'code': SMOKE_TRIAL_CODE}" SMOKE_TRIAL_CODE
      http_request POST /api/v2/trial/redeem trial_redeem "$jar" "$TMP_DIR/redeem.json"
      expect_status trial_redeem 200
      expect_header trial_redeem cache-control no-store
      json_expect trial_redeem "d.get('bound') is True and isinstance(d.get('profile'), str) and len(d['profile']) > 0 and isinstance(d.get('model_name'), str)"
      check_trial_invariants trial_redeem
      json_expect trial_redeem "d['available_micro'] == d['granted_micro'] - d['spent_micro'] - d['reserved_micro']"

      http_request GET /api/v2/trial/status trial_after "$jar"
      expect_status trial_after 200
      json_expect trial_after "d.get('bound') is True"
      check_trial_invariants trial_after
      json_expect trial_after "d['granted_micro'] == $(json_get trial_redeem "d['granted_micro']") and d['spent_micro'] == $(json_get trial_redeem "d['spent_micro']") and d['reserved_micro'] == $(json_get trial_redeem "d['reserved_micro']")"
      log "PASS synthetic trial redeem (ledger invariants hold; code not logged)"
    fi

    # Local binding check only: the backend verifies the bound profile without
    # contacting the model endpoint and without consuming trial credit.
    write_json "$TMP_DIR/model_check.json" "{'schema_version': '1.0', 'model': {'mode': 'managed_trial'}}"
    http_request POST /api/v2/agent/models/check model_check "$jar" "$TMP_DIR/model_check.json"
    expect_status model_check 200
    json_expect model_check "d.get('schema_version') == '1.0' and d.get('status') == 'ok'"
    log "PASS managed_trial local binding check (no upstream provider call)"
  else
    skip "trial redeem/model binding check (SMOKE_TRIAL_CODE not provided)"
  fi

  # 5. SSE path through the public proxy: headers only, no model/run invoked.
  if [ "$SMOKE_CHECK_SSE" = "1" ]; then
    probe_sse "$jar"
  else
    skip "SSE header probe (SMOKE_CHECK_SSE != 1)"
  fi

  # 6. Logout isolation: the revoked session must no longer authenticate.
  local old_jar="$TMP_DIR/cookies-before-logout.txt"
  cp "$jar" "$old_jar"
  chmod 600 "$old_jar"
  http_request DELETE /api/v2/auth/session logout "$jar"
  expect_status logout 204

  http_request GET /api/v2/me me_after_logout_old "$old_jar"
  expect_status me_after_logout_old 401
  http_request GET /api/v2/me me_after_logout_jar "$jar"
  expect_status me_after_logout_jar 401
  log "PASS logout isolation (old session rejected with 401)"

  # 7. Login round-trip with the synthetic credentials, then revoke again.
  local login_jar="$TMP_DIR/cookies-login.txt"
  : >"$login_jar"
  chmod 600 "$login_jar"
  write_json "$TMP_DIR/login.json" "{'username': SMOKE_USERNAME, 'password': SMOKE_PASSWORD}" SMOKE_USERNAME SMOKE_PASSWORD
  http_request POST /api/v2/auth/login login "$login_jar" "$TMP_DIR/login.json"
  expect_status login 200
  expect_header login cache-control no-store
  expect_header login set-cookie httponly
  expect_header login set-cookie secure
  expect_header login set-cookie samesite=lax
  json_expect login "d.get('authenticated') is True and (d.get('user') or {}).get('user_id') == '$registered_user_id'"

  http_request GET /api/v2/me login_me "$login_jar"
  expect_status login_me 200
  json_expect login_me "d.get('user_id') == '$registered_user_id'"
  log "PASS login round-trip (200, secure cookie, /me bound to synthetic user)"

  local login_old_jar="$TMP_DIR/cookies-login-before-logout.txt"
  cp "$login_jar" "$login_old_jar"
  chmod 600 "$login_old_jar"
  http_request DELETE /api/v2/auth/session logout_login "$login_jar"
  expect_status logout_login 204
  http_request GET /api/v2/me me_after_login_logout "$login_old_jar"
  expect_status me_after_login_logout 401
  log "PASS final logout invalidates login session"
}

log "target origin $BASE_URL, mode $SMOKE_MODE"
check_health
if [ "$SMOKE_MODE" = "synthetic" ]; then
  run_synthetic
fi
log "PASS ($SMOKE_MODE smoke checks completed; no paid provider calls were made)"
