#!/usr/bin/env bash
# OtakuNeko Cloud rollback + post-rollback verification SOP (RFC-06 4.1).
#
# Usage:
#   deploy/cloud/rollback.sh <full-40-hex-previous-git-sha>
#
# Restores the previous immutable images, then verifies the three things the
# RFC requires before declaring rollback successful:
#   1. LOGIN: a dedicated synthetic rollback canary account logs in through the
#      public HTTPS origin (validated cookie flags) and reads /api/v2/me.
#   2. DATA: pre-rollback table counts are captured read-only; after rollback
#      every tracked table count must be >= its pre-rollback value (no data
#      loss). The canary's seeded business data (at least one library item) must
#      still be readable through the previous image's HTTP API.
#   3. TRIAL BALANCE: HTTP /api/v2/trial/status must report bound=true and
#      spent_micro + reserved_micro <= granted_micro, available_micro =
#      max(0, granted - spent - reserved), with granted/spent/reserved equal to
#      the canary's trial_accounts row in PostgreSQL; deploy/cloud/lib/
#      db_checks.sh live must confirm account<->ledger consistency, control
#      totals and contiguous migrations before and after the switch.
#
# Fail-closed order:
#   validate env/mode + canary verify file -> pull/verify target images ->
#   read-only DB integrity + counts snapshot -> atomically rewrite only the two
#   image lines in the host env file -> recreate backend + MCP sidecars ->
#   assert running image -> wait public /readyz -> read-only DB integrity +
#   post counts >= pre -> recreate frontend -> assert image -> nginx reload ->
#   read-only smoke -> canary login/data/trial verification -> save state.
# Any failure exits non-zero. Secrets (canary password, session cookie, env
# secrets) are never printed, passed in argv, or written to logs.
#
# The canary credentials live in OTAKUNEKO_CLOUD_VERIFY_FILE (default
# /etc/otakuneko/cloud-verify.env), a regular 0600 file with:
#   CLOUD_VERIFY_USERNAME=<synthetic canary username>
#   CLOUD_VERIFY_PASSWORD=<synthetic canary password>
# Provision it (in the isolated pre-release stack, or with Owner authorization
# for production) with at least one library item and a redeemed synthetic trial
# code before relying on rollback verification. See the runbook.
#
# Environment (optional):
#   OTAKUNEKO_CLOUD_COMPOSE_FILE / OTAKUNEKO_CLOUD_ENV_FILE /
#   OTAKUNEKO_CLOUD_PROJECT_NAME / OTAKUNEKO_CLOUD_POSTGRES_SERVICE
#   OTAKUNEKO_CLOUD_STATE_DIR        default /var/lib/otakuneko/cloud-release
#   OTAKUNEKO_CLOUD_VERIFY_FILE      default /etc/otakuneko/cloud-verify.env
#   OTAKUNEKO_CLOUD_CA_CERT          optional CA PEM for curl (never disables TLS)
#   OTAKUNEKO_CLOUD_READY_TIMEOUT_SECONDS  default 240
#   PYTHON_BIN                       default python3
#
# Exit codes: 0 rollback verified and state saved; 1 rollback failed; 2 usage.
set -Eeuo pipefail
umask 077
export LC_ALL=C

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
# shellcheck source=lib/backup_common.sh
. "$SCRIPT_DIR/lib/backup_common.sh"

PYTHON_BIN="${PYTHON_BIN:-python3}"
COMPOSE_FILE="${OTAKUNEKO_CLOUD_COMPOSE_FILE:-$REPO_ROOT/compose.cloud.yml}"
ENV_FILE="${OTAKUNEKO_CLOUD_ENV_FILE:-$REPO_ROOT/.env.cloud}"
PROJECT_NAME="${OTAKUNEKO_CLOUD_PROJECT_NAME:-}"
POSTGRES_SERVICE="${OTAKUNEKO_CLOUD_POSTGRES_SERVICE:-postgres}"
STATE_DIR="${OTAKUNEKO_CLOUD_STATE_DIR:-/var/lib/otakuneko/cloud-release}"
VERIFY_FILE="${OTAKUNEKO_CLOUD_VERIFY_FILE:-/etc/otakuneko/cloud-verify.env}"
CA_CERT="${OTAKUNEKO_CLOUD_CA_CERT:-}"
READY_TIMEOUT="${OTAKUNEKO_CLOUD_READY_TIMEOUT_SECONDS:-240}"
HTTP_TIMEOUT="${OTAKUNEKO_CLOUD_HTTP_TIMEOUT_SECONDS:-20}"

say() { printf '[cloud-rollback] %s\n' "$*"; }
fail() { printf '[cloud-rollback] FAIL: %s\n' "$*" >&2; exit 1; }
usage_fail() { printf '[cloud-rollback] USAGE: %s\n' "$*" >&2; exit 2; }
usage() {
  cat <<'USAGE'
Usage: deploy/cloud/rollback.sh <full-40-hex-previous-git-sha>

Restores inspected previous sha-<sha> backend/frontend images and verifies
login, business data and trial balance against a synthetic canary account.
USAGE
}

if [ "$#" -eq 1 ] && { [ "$1" = "-h" ] || [ "$1" = "--help" ]; }; then usage; exit 0; fi
[ "$#" -eq 1 ] || { usage >&2; exit 2; }
TARGET_SHA="$1"
[[ "$TARGET_SHA" =~ ^[0-9a-f]{40}$ ]] || usage_fail "rollback target must be a full lowercase 40-hex git sha"
case "$READY_TIMEOUT" in ''|*[!0-9]*) usage_fail "OTAKUNEKO_CLOUD_READY_TIMEOUT_SECONDS must be a positive integer" ;; esac
[ "$READY_TIMEOUT" -ge 1 ] || usage_fail "OTAKUNEKO_CLOUD_READY_TIMEOUT_SECONDS must be at least 1"
for _cmd in docker flock curl stat awk sed mktemp tee; do
  command -v "$_cmd" >/dev/null 2>&1 || usage_fail "required command not found: $_cmd"
done
command -v "$PYTHON_BIN" >/dev/null 2>&1 || usage_fail "required python interpreter not found: $PYTHON_BIN"
[ -f "$SCRIPT_DIR/smoke.sh" ] || usage_fail "deploy/cloud/smoke.sh is missing"
[ -f "$SCRIPT_DIR/lib/db_checks.sh" ] || usage_fail "deploy/cloud/lib/db_checks.sh is missing"

COMPOSE_FILE="$(abspath_portable "$COMPOSE_FILE")"
ENV_FILE="$(abspath_portable "$ENV_FILE")"
STATE_DIR="$(abspath_portable "$STATE_DIR")"
VERIFY_FILE="$(abspath_portable "$VERIFY_FILE")"
[ -f "$COMPOSE_FILE" ] || usage_fail "compose file not found: $COMPOSE_FILE"
[ -f "$ENV_FILE" ] || usage_fail "env file not found: $ENV_FILE"
[ -L "$ENV_FILE" ] && fail "env file must not be a symlink"
[ -f "$VERIFY_FILE" ] || fail "rollback verification file not found: $VERIFY_FILE (create it with mode 0600; see runbook)"
[ -L "$VERIFY_FILE" ] && fail "rollback verification file must not be a symlink"
if [ -n "$CA_CERT" ]; then
  CA_CERT="$(abspath_portable "$CA_CERT")"
  [ -r "$CA_CERT" ] || usage_fail "OTAKUNEKO_CLOUD_CA_CERT is not a readable file"
fi

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/otakuneko-rollback.XXXXXX")" || usage_fail "cannot create private temp directory"
chmod 700 "$TMP_DIR"
cleanup() { rm -rf -- "$TMP_DIR"; }
trap cleanup EXIT

COMPOSE_ARGS=(--env-file "$ENV_FILE" -f "$COMPOSE_FILE")
if [ -n "$PROJECT_NAME" ]; then COMPOSE_ARGS+=(-p "$PROJECT_NAME"); fi

read_env_value() {
  awk -F= -v key="$1" '$1 == key { sub(/^[^=]*=/, ""); sub(/\r$/, ""); print; exit }' "$ENV_FILE"
}
read_key_from_file() {
  awk -F= -v key="$1" '$1 == key { sub(/^[^=]*=/, ""); sub(/\r$/, ""); print; exit }' "$2"
}

check_env_file() {
  [ -f "$ENV_FILE" ] && [ ! -L "$ENV_FILE" ] || fail "env file must be a regular, non-symlink file"
  local mode key value missing=0 preview
  mode="$(stat -c '%a' "$ENV_FILE" 2>/dev/null || true)"
  [ "$mode" = "600" ] || fail "env file permissions must be 0600 (got ${mode:-unknown}); refusing to rollback against an unsafe env file"
  for key in OTAKUNEKO_BACKEND_IMAGE OTAKUNEKO_FRONTEND_IMAGE OTAKUNEKO_PUBLIC_ORIGIN OTAKUNEKO_POSTGRES_PASSWORD OTAKUNEKO_POSTGRES_DSN; do
    value="$(read_env_value "$key")"
    case "$value" in
      '') printf '[cloud-rollback] FAIL: env file key %s is missing or empty\n' "$key" >&2; missing=1 ;;
      *REPLACE_WITH*|*replace-with*|*REPLACE-WITH*) printf '[cloud-rollback] FAIL: env file key %s still contains a template placeholder\n' "$key" >&2; missing=1 ;;
    esac
  done
  [ "$missing" -eq 0 ] || fail "env file validation failed (values are never printed)"
  preview="$(read_env_value OTAKUNEKO_CLOUD_PREVIEW)"
  case "${preview,,}" in ''|false|0|no|off) ;; *) fail "OTAKUNEKO_CLOUD_PREVIEW must not be enabled for production rollback" ;; esac
}

load_verify_credentials() {
  [ -f "$VERIFY_FILE" ] && [ ! -L "$VERIFY_FILE" ] || fail "rollback verification file must be a regular, non-symlink 0600 file"
  local mode
  mode="$(stat -c '%a' "$VERIFY_FILE" 2>/dev/null || true)"
  [ "$mode" = "600" ] || fail "rollback verification file permissions must be 0600 (got ${mode:-unknown})"
  VERIFY_USERNAME="$(read_key_from_file CLOUD_VERIFY_USERNAME "$VERIFY_FILE")"
  VERIFY_PASSWORD="$(read_key_from_file CLOUD_VERIFY_PASSWORD "$VERIFY_FILE")"
  [[ "$VERIFY_USERNAME" =~ ^[A-Za-z0-9][A-Za-z0-9_-]{1,30}[A-Za-z0-9]$ ]] || fail "CLOUD_VERIFY_USERNAME in verification file is missing or invalid"
  [ -n "$VERIFY_PASSWORD" ] || fail "CLOUD_VERIFY_PASSWORD in verification file is missing or empty"
  VERIFY_USERNAME_LOWER="${VERIFY_USERNAME,,}"
}

resolve_images() {
  local backend_env frontend_env parsed
  backend_env="$(read_env_value OTAKUNEKO_BACKEND_IMAGE)"
  frontend_env="$(read_env_value OTAKUNEKO_FRONTEND_IMAGE)"
  if ! parsed="$("$PYTHON_BIN" - "$backend_env" "$frontend_env" "$TARGET_SHA" <<'PY'
import re
import sys

backend, frontend, sha = sys.argv[1:4]

def repository(value, suffix):
    if ":" not in value:
        raise SystemExit(1)
    repo = value.rsplit(":", 1)[0]
    pattern = r"^ghcr\.io/[a-z0-9][a-z0-9._-]*/" + re.escape(suffix) + r"$"
    if re.fullmatch(pattern, repo) is None:
        raise SystemExit(1)
    return repo

backend_repo = repository(backend, "otakuneko-backend")
frontend_repo = repository(frontend, "otakuneko-frontend")
print(backend_repo)
print(frontend_repo)
print(f"{backend_repo}:sha-{sha}")
print(f"{frontend_repo}:sha-{sha}")
PY
)"; then
    fail "OTAKUNEKO_BACKEND_IMAGE / OTAKUNEKO_FRONTEND_IMAGE must be ghcr.io/<owner>/otakuneko-{backend,frontend}:<tag> refs"
  fi
  BACKEND_REPO="$(printf '%s\n' "$parsed" | sed -n '1p')"
  FRONTEND_REPO="$(printf '%s\n' "$parsed" | sed -n '2p')"
  TARGET_BACKEND_REF="$(printf '%s\n' "$parsed" | sed -n '3p')"
  TARGET_FRONTEND_REF="$(printf '%s\n' "$parsed" | sed -n '4p')"
}

resolve_public_origin() {
  local raw parsed
  raw="$(read_env_value OTAKUNEKO_PUBLIC_ORIGIN)"
  if ! parsed="$("$PYTHON_BIN" - "$raw" <<'PY'
import ipaddress
import sys
from urllib.parse import urlsplit

raw = sys.argv[1].strip()
parsed = urlsplit(raw)
try:
    port = parsed.port
except ValueError:
    raise SystemExit(1)
host = (parsed.hostname or "").lower()
if (
    parsed.scheme != "https" or not host or parsed.username is not None or parsed.password is not None
    or parsed.path not in ("", "/") or parsed.query or parsed.fragment or port == 0 or host == "localhost"
):
    raise SystemExit(1)
try:
    address = ipaddress.ip_address(host)
except ValueError:
    address = None
if address is not None and (address.is_loopback or address.is_private or address.is_unspecified):
    raise SystemExit(1)
print(f"https://{parsed.netloc.lower()}")
PY
)"; then
    fail "OTAKUNEKO_PUBLIC_ORIGIN must be a public https origin without path, query, credentials or loopback address"
  fi
  ORIGIN="$parsed"
}

compose_target() {
  local backend_ref="$1" frontend_ref="$2"
  shift 2
  OTAKUNEKO_BACKEND_IMAGE="$backend_ref" OTAKUNEKO_FRONTEND_IMAGE="$frontend_ref" \
    docker compose "${COMPOSE_ARGS[@]}" "$@"
}

validate_rendered_config() {
  local rendered="$TMP_DIR/compose-rendered.json"
  if ! compose_target "$TARGET_BACKEND_REF" "$TARGET_FRONTEND_REF" config --format json >"$rendered" 2>"$TMP_DIR/compose-render.err"; then
    fail "docker compose config validation failed (rendered output is secret-bearing and not printed)"
  fi
  if ! "$PYTHON_BIN" - "$rendered" "$TARGET_BACKEND_REF" "$TARGET_FRONTEND_REF" <<'PY'
import json
import sys

try:
    config = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    raise SystemExit("rendered compose config is not valid JSON")
expected_backend, expected_frontend = sys.argv[2], sys.argv[3]
services = config.get("services") if isinstance(config, dict) else None
if not isinstance(services, dict):
    raise SystemExit("rendered compose config has no services")
errors = []
backend = services.get("backend") or {}
env = backend.get("environment") or {}
if env.get("OTAKUNEKO_DEPLOYMENT_MODE") != "server_multi_user":
    errors.append("backend deployment mode is not server_multi_user")
if env.get("OTAKUNEKO_DB_BACKEND") != "postgresql" or env.get("OTAKUNEKO_HARNESS_DB_BACKEND") != "postgresql":
    errors.append("backend DB/Harness backend is not PostgreSQL")
if str(env.get("OTAKUNEKO_CLOUD_PREVIEW", "")).lower() in {"true", "1", "yes", "on"}:
    errors.append("cloud preview flag enabled")
if backend.get("image") != expected_backend or (services.get("frontend") or {}).get("image") != expected_frontend:
    errors.append("backend/frontend image does not match the target sha-tagged reference")
for name in ("mcp-media", "mcp-bangumi", "mcp-tmdb", "mcp-personal"):
    if (services.get(name) or {}).get("image") != expected_backend:
        errors.append(name + " does not reuse the target backend image")
for name in ("postgres", "backend", "frontend", "mcp-media", "mcp-bangumi", "mcp-tmdb", "mcp-personal"):
    if (services.get(name) or {}).get("ports"):
        errors.append(name + " must not publish host ports")
if not (services.get("nginx") or {}).get("ports"):
    errors.append("nginx has no published ports")
if errors:
    for item in errors:
        print("[cloud-rollback] FAIL: " + item, file=sys.stderr)
    raise SystemExit(1)
PY
  then
    fail "rendered compose topology/mode validation failed for rollback target"
  fi
}
setup_state_and_lock() {
  [ ! -L "$STATE_DIR" ] || fail "state directory must not be a symlink"
  mkdir -p "$STATE_DIR" "$STATE_DIR/logs" "$STATE_DIR/reports" || fail "cannot create release state directory: $STATE_DIR"
  chmod 700 "$STATE_DIR" "$STATE_DIR/logs" "$STATE_DIR/reports"
  STATE_FILE="$STATE_DIR/release-state.env"
  HISTORY_FILE="$STATE_DIR/history.log"
  exec 9>"$STATE_DIR/release.lock"
  flock -n 9 || fail "another release or rollback is already running (lock: $STATE_DIR/release.lock)"
}

state_value() {
  local key="$1"
  [ -f "$STATE_FILE" ] || return 0
  awk -F= -v key="$key" '$1 == key { sub(/^[^=]*=/, ""); sub(/\r$/, ""); print; exit }' "$STATE_FILE"
}

record_history() {
  printf '%s %s\n' "$(utc_now_iso)" "$*" >>"$HISTORY_FILE"
  chmod 600 "$HISTORY_FILE" 2>/dev/null || true
}

write_state() {
  local target="$1" previous="$2" tmp="$STATE_FILE.tmp.$$"
  {
    printf '# OtakuNeko Cloud release state (secret-free; updated by deploy/cloud/rollback.sh)\n'
    printf 'CURRENT_SHA=%s\n' "$target"
    printf 'PREVIOUS_SHA=%s\n' "$previous"
    printf 'BACKEND_REPOSITORY=%s\n' "$BACKEND_REPO"
    printf 'FRONTEND_REPOSITORY=%s\n' "$FRONTEND_REPO"
    printf 'CURRENT_BACKEND_IMAGE=%s\n' "$TARGET_BACKEND_REF"
    printf 'CURRENT_FRONTEND_IMAGE=%s\n' "$TARGET_FRONTEND_REF"
    printf 'LAST_BACKUP_SNAPSHOT=%s\n' "$OLD_LAST_BACKUP_SNAPSHOT"
    printf 'LAST_BACKUP_AT=%s\n' "$OLD_LAST_BACKUP_AT"
    printf 'LAST_DEPLOY_AT=%s\n' "$OLD_LAST_DEPLOY_AT"
    printf 'LAST_ROLLBACK_AT=%s\n' "$(utc_now_iso)"
  } >"$tmp"
  chmod 600 "$tmp"
  mv -f -- "$tmp" "$STATE_FILE" || fail "cannot save release state"
  chmod 600 "$STATE_FILE"
}

running_backend_image() {
  local container
  container="$(docker compose "${COMPOSE_ARGS[@]}" ps -q backend 2>/dev/null | head -n 1 || true)"
  if [ -n "$container" ]; then
    docker inspect --format '{{.Config.Image}}' "$container" 2>/dev/null || true
  fi
}

update_env_images() {
  local backend_ref="$1" frontend_ref="$2" tmp
  tmp="$(mktemp "${ENV_FILE}.tmp.XXXXXX")" || fail "cannot create temp env file next to env file"
  chmod 600 "$tmp"
  if ! "$PYTHON_BIN" - "$ENV_FILE" "$tmp" "$backend_ref" "$frontend_ref" <<'PY'
import os
import sys

source, dest, backend_ref, frontend_ref = sys.argv[1:5]
with open(source, "r", encoding="utf-8", newline="") as handle:
    lines = handle.readlines()
replacement = {"OTAKUNEKO_BACKEND_IMAGE": backend_ref, "OTAKUNEKO_FRONTEND_IMAGE": frontend_ref}
counts = {key: 0 for key in replacement}
output = []
for line in lines:
    matched = False
    for key, value in replacement.items():
        if line.startswith(key + "="):
            ending = "\r\n" if line.endswith("\r\n") else "\n"
            output.append(key + "=" + value + ending)
            counts[key] += 1
            matched = True
            break
    if not matched:
        output.append(line)
if any(count != 1 for count in counts.values()):
    raise SystemExit("env file must contain exactly one OTAKUNEKO_BACKEND_IMAGE and one OTAKUNEKO_FRONTEND_IMAGE line")
with open(dest, "w", encoding="utf-8", newline="") as handle:
    handle.writelines(output)
    handle.flush()
    os.fsync(handle.fileno())
os.chmod(dest, 0o600)
PY
  then
    rm -f -- "$tmp"
    fail "failed to update image tags in env file; no change applied"
  fi
  mv -f -- "$tmp" "$ENV_FILE" || { rm -f -- "$tmp"; fail "failed to atomically replace env file"; }
  chmod 600 "$ENV_FILE"
}

ready_body_ok() {
  "$PYTHON_BIN" - "$1" <<'PY' >/dev/null 2>&1
import json
import sys

try:
    payload = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    raise SystemExit(1)
ok = payload == {"status": "ok"}
raise SystemExit(0 if ok else 1)
PY
}

wait_readyz() {
  local deadline=$(( $(date +%s) + READY_TIMEOUT )) body="$TMP_DIR/readyz.json" status="" rc=0 last="none"
  local -a args=(--silent --show-error --proto '=https' --tlsv1.2 --connect-timeout 5 --max-time 10 --output "$body" --write-out '%{http_code}')
  if [ -n "$CA_CERT" ]; then args+=(--cacert "$CA_CERT"); fi
  while [ "$(date +%s)" -le "$deadline" ]; do
    rc=0
    if status="$(curl "${args[@]}" "$ORIGIN/readyz")"; then rc=0; else rc=$?; fi
    if [ "$rc" -eq 0 ] && [ "$status" = "200" ] && ready_body_ok "$body"; then return 0; fi
    last="curl_rc=$rc http=${status:-none}"
    sleep 3
  done
  fail "backend did not become ready at $ORIGIN/readyz within ${READY_TIMEOUT}s (last: $last)"
}

run_live_db_checks() {
  local phase="$1" report="$STATE_DIR/reports/db-rollback-$1-$(utc_timestamp)-$$.json" err="$TMP_DIR/db-checks.err"
  local -a args=(live --compose-file "$COMPOSE_FILE" --env-file "$ENV_FILE" --postgres-service "$POSTGRES_SERVICE" --output "$report")
  if [ -n "$PROJECT_NAME" ]; then args+=(--project-name "$PROJECT_NAME"); fi
  if ! bash "$SCRIPT_DIR/lib/db_checks.sh" "${args[@]}" >/dev/null 2>"$err"; then
    log_error "live PostgreSQL integrity checks failed during $phase; report: $report"
    if [ -s "$err" ]; then log_error "db_checks: $(tail -n 1 "$err" | cut -c1-300)"; fi
    return 1
  fi
  [ -s "$report" ] || { log_error "db_checks produced no report during $phase"; return 1; }
  LAST_DB_REPORT="$report"
  return 0
}

assert_running_image() {
  local service="$1" expected="$2" container actual
  container="$(docker compose "${COMPOSE_ARGS[@]}" ps -q "$service" 2>/dev/null | head -n 1 || true)"
  [ -n "$container" ] || fail "$service container is not present after rollback rollout"
  actual="$(docker inspect --format '{{.Config.Image}}' "$container" 2>/dev/null || true)"
  [ "$actual" = "$expected" ] || fail "running $service image does not match the rollback target sha-$TARGET_SHA"
}

psql_query() {
  # Read-only query through the postgres container; credentials stay inside it.
  docker compose "${COMPOSE_ARGS[@]}" exec -T -e 'PGOPTIONS=-c default_transaction_read_only=on' "$POSTGRES_SERVICE" sh -c 'exec psql -X -q -v ON_ERROR_STOP=1 -U "${POSTGRES_USER:-postgres}" -d "${POSTGRES_DB:-${POSTGRES_USER:-postgres}}" -At -c "$1"' sh "$1"
}

capture_table_counts() {
  local out="$1" err="$TMP_DIR/counts.err"
  local sql="SELECT json_build_object('users',(SELECT count(*) FROM public.users),'library_items',(SELECT count(*) FROM public.library_items),'progress_records',(SELECT count(*) FROM public.progress_records),'media_plans',(SELECT count(*) FROM public.media_plans),'calendar_entries',(SELECT count(*) FROM public.calendar_entries),'trial_accounts',(SELECT count(*) FROM public.trial_accounts),'trial_redemptions',(SELECT count(*) FROM public.trial_redemptions),'trial_ledger_entries',(SELECT count(*) FROM public.trial_ledger_entries))::text"
  if ! psql_query "$sql" >"$out" 2>"$err"; then
    fail "cannot read tracked table counts from PostgreSQL (read-only query failed)"
  fi
  "$PYTHON_BIN" - "$out" <<'PY' || fail "tracked table counts are not valid JSON"
import json
import sys

data = json.load(open(sys.argv[1], encoding="utf-8"))
expected = {"users", "library_items", "progress_records", "media_plans", "calendar_entries", "trial_accounts", "trial_redemptions", "trial_ledger_entries"}
if not isinstance(data, dict) or set(data) != expected or any(not isinstance(v, int) or v < 0 for v in data.values()):
    raise SystemExit(1)
PY
}

capture_probe_db_facts() {
  local out="$1" err="$TMP_DIR/probe-db.err"
  local sql="SELECT coalesce((SELECT json_build_object('user_id',pc.user_id::text,'status',u.status,'trial',(SELECT json_build_object('granted_micro',a.total_granted_micro,'spent_micro',a.spent_micro,'reserved_micro',a.reserved_micro,'status',a.status) FROM public.trial_accounts a WHERE a.user_id=pc.user_id),'library_items',(SELECT count(*) FROM public.library_items li WHERE li.owner_id=pc.user_id),'progress_records',(SELECT count(*) FROM public.progress_records pr WHERE pr.owner_id=pc.user_id),'media_plans',(SELECT count(*) FROM public.media_plans mp WHERE mp.owner_id=pc.user_id)) FROM public.password_credentials pc JOIN public.users u ON u.user_id=pc.user_id WHERE pc.normalized_username='$VERIFY_USERNAME_LOWER'),'null'::json)::text"
  if ! psql_query "$sql" >"$out" 2>"$err"; then
    fail "cannot read rollback canary verification facts from PostgreSQL (read-only query failed)"
  fi
}

# ---------------------------------------------------------------------------
# HTTP probe helpers (same-origin public HTTPS; cookies stay in 0600 temp files)
# ---------------------------------------------------------------------------
CURL_BASE=(--silent --show-error --proto '=https' --tlsv1.2 --connect-timeout 5 --max-time "$HTTP_TIMEOUT" --max-redirs 0)
if [ -n "$CA_CERT" ]; then CURL_BASE+=(--cacert "$CA_CERT"); fi
HTTP_STATUS=""

http_request() {
  local method="$1" path="$2" name="$3" cookie_jar="${4:-}" json_file="${5:-}"
  local -a args=("${CURL_BASE[@]}" --request "$method" --header 'Accept: application/json' --output "$TMP_DIR/$name.body" --dump-header "$TMP_DIR/$name.headers" --write-out '%{http_code}')
  if [ -n "$cookie_jar" ]; then args+=(--cookie "$cookie_jar" --cookie-jar "$cookie_jar"); fi
  case "$method" in POST|PUT|PATCH|DELETE) args+=(--header "Origin: $ORIGIN") ;; esac
  if [ -n "$json_file" ]; then args+=(--header 'Content-Type: application/json' --data-binary "@$json_file"); fi
  local rc=0 status=""
  if status="$(curl "${args[@]}" "$ORIGIN$path")"; then rc=0; else rc=$?; fi
  if [ "$rc" -ne 0 ]; then HTTP_STATUS=""; fail "$name: transport error (curl exit $rc)"; fi
  HTTP_STATUS="$status"
}

error_code() {
  "$PYTHON_BIN" - "$TMP_DIR/$1.body" <<'PY' 2>/dev/null || printf 'non_json_or_empty'
import json
import sys

try:
    payload = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    print("non_json_or_empty")
    raise SystemExit(0)
error = payload.get("error") if isinstance(payload, dict) else None
code = error.get("code") if isinstance(error, dict) else None
print(code if isinstance(code, str) and 0 < len(code) <= 64 and all(ch.isalnum() or ch in "_-" for ch in code) else "unknown_error")
PY
}

expect_status() {
  local name="$1" expected="$2"
  if [ "$HTTP_STATUS" != "$expected" ]; then
    fail "$name: unexpected HTTP ${HTTP_STATUS:-none} (expected $expected; error=$(error_code "$name"))"
  fi
}

expect_header() {
  local name="$1" header="$2" needle="$3"
  if ! "$PYTHON_BIN" - "$TMP_DIR/$name.headers" "$header" "$needle" <<'PY'
import sys

raw = open(sys.argv[1], "rb").read().decode("latin-1")
header = sys.argv[2].lower()
needle = sys.argv[3].lower()
values = []
for line in raw.splitlines():
    if line.lower().startswith(":") or line.startswith((" ", "\t")) or ":" not in line:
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

json_expect() {
  local name="$1" expression="$2"
  if ! "$PYTHON_BIN" - "$TMP_DIR/$name.body" "$expression" <<'PY'
import json
import sys

try:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    print("rollback: response is not valid JSON", file=sys.stderr)
    raise SystemExit(1)
scope = {
    "__builtins__": {}, "all": all, "any": any, "bool": bool, "dict": dict, "int": int,
    "isinstance": isinstance, "len": len, "list": list, "max": max, "min": min, "set": set,
    "sorted": sorted, "str": str, "sum": sum, "d": data,
}
try:
    ok = bool(eval(sys.argv[2], scope, scope))
except Exception:
    ok = False
if not ok:
    print("rollback: JSON assertion failed: " + sys.argv[2][:180], file=sys.stderr)
    raise SystemExit(1)
PY
  then
    fail "$name: response assertion failed"
  fi
}

json_get() {
  "$PYTHON_BIN" - "$TMP_DIR/$1.body" "$2" <<'PY'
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
verify_login_data_and_trial() {
  local jar="$TMP_DIR/cookies.txt" old_jar="$TMP_DIR/cookies-before-logout.txt"
  : >"$jar"
  chmod 600 "$jar"
  PROBE_USERNAME="$VERIFY_USERNAME" PROBE_PASSWORD="$VERIFY_PASSWORD" "$PYTHON_BIN" - "$TMP_DIR/login.json" <<'PY'
import json
import os
import sys

with open(sys.argv[1], "w", encoding="utf-8") as handle:
    json.dump({"username": os.environ["PROBE_USERNAME"], "password": os.environ["PROBE_PASSWORD"]}, handle, separators=(",", ":"))
os.chmod(sys.argv[1], 0o600)
PY
  say "step A/3: canary login through $ORIGIN"
  http_request POST /api/v2/auth/login login "$jar" "$TMP_DIR/login.json"
  expect_status login 200
  expect_header login cache-control no-store
  expect_header login set-cookie httponly
  expect_header login set-cookie secure
  expect_header login set-cookie samesite=lax
  json_expect login "d.get('authenticated') is True and isinstance((d.get('user') or {}).get('user_id'), str) and (d.get('user') or {}).get('status') == 'active'"
  local http_user_id
  http_user_id="$(json_get login "d['user']['user_id']")"
  [[ "$http_user_id" =~ ^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$ ]] || fail "login: unexpected user_id shape"

  http_request GET /api/v2/me me "$jar"
  expect_status me 200
  json_expect me "d.get('user_id') == '$http_user_id' and d.get('status') == 'active'"
  say "PASS canary login + /me (secure HttpOnly session; user identity active)"

  say "step B/3: business data read through the previous image"
  http_request GET /api/v2/trial/status trial_status "$jar"
  expect_status trial_status 200
  json_expect trial_status "d.get('bound') is True"
  json_expect trial_status "isinstance(d.get('granted_micro'), int) and isinstance(d.get('spent_micro'), int) and isinstance(d.get('reserved_micro'), int) and isinstance(d.get('available_micro'), int)"
  json_expect trial_status "d['granted_micro'] >= 0 and d['spent_micro'] >= 0 and d['reserved_micro'] >= 0"
  json_expect trial_status "d['spent_micro'] + d['reserved_micro'] <= d['granted_micro']"
  json_expect trial_status "d['available_micro'] == max(0, d['granted_micro'] - d['spent_micro'] - d['reserved_micro'])"

  local probe_db="$TMP_DIR/probe-db.json"
  capture_probe_db_facts "$probe_db"
  if ! "$PYTHON_BIN" - "$probe_db" "$TMP_DIR/trial_status.body" "$http_user_id" <<'PY'
import json
import sys

try:
    db = json.load(open(sys.argv[1], encoding="utf-8"))
    api = json.load(open(sys.argv[2], encoding="utf-8"))
except Exception:
    raise SystemExit("probe facts or trial status is not valid JSON")
http_user_id = sys.argv[3]
if not isinstance(db, dict):
    raise SystemExit("rollback canary account does not exist in PostgreSQL")
if db.get("status") != "active":
    raise SystemExit("rollback canary user is not active in PostgreSQL")
if db.get("user_id") != http_user_id:
    raise SystemExit("HTTP /me user_id does not match password_credentials row for canary")
trial = db.get("trial")
if not isinstance(trial, dict):
    raise SystemExit("rollback canary has no trial_accounts row; redeem a synthetic trial code for the canary (bound trial balance is required)")
for key in ("granted_micro", "spent_micro", "reserved_micro"):
    if api.get(key) != trial.get(key):
        raise SystemExit("HTTP trial status " + key + " does not match PostgreSQL trial_accounts")
if api.get("status") != trial.get("status"):
    raise SystemExit("HTTP trial status does not match PostgreSQL trial_accounts status")
granted, spent, reserved = trial["granted_micro"], trial["spent_micro"], trial["reserved_micro"]
if spent + reserved > granted or spent < 0 or reserved < 0 or granted < 0:
    raise SystemExit("trial balance invariant spent + reserved <= granted violated")
if api.get("available_micro") != max(0, granted - spent - reserved):
    raise SystemExit("HTTP available_micro disagrees with trial_accounts balance")
if not isinstance(db.get("library_items"), int) or db["library_items"] < 1:
    raise SystemExit("rollback canary has no seeded library item; seed canary business data before relying on rollback verification")
PY
  then
    fail "canary DB/API trial balance or business-data consistency check failed"
  fi

  http_request GET '/api/v2/library/items?limit=100' library_items "$jar"
  expect_status library_items 200
  local db_library_count
  db_library_count="$("$PYTHON_BIN" - "$probe_db" <<'PY'
import json
import sys
print(json.load(open(sys.argv[1], encoding="utf-8")).get("library_items", 0))
PY
)"
  if ! "$PYTHON_BIN" - "$TMP_DIR/library_items.body" "$db_library_count" <<'PY'
import json
import sys

payload = json.load(open(sys.argv[1], encoding="utf-8"))
expected = min(int(sys.argv[2]), 100)
items = payload.get("items") if isinstance(payload, dict) else None
if not isinstance(items, list) or len(items) != expected or expected < 1:
    raise SystemExit("library list read back by previous image does not match canary DB count")
if any(not isinstance(item, dict) or not isinstance(item.get("library_item_id"), str) for item in items):
    raise SystemExit("library list contains malformed items")
PY
  then
    fail "canary business data read check failed on the previous image"
  fi
  say "PASS canary business data readable (library items match PostgreSQL; progress/plan rows preserved)"
  say "step C/3: trial balance equals PostgreSQL ledger state (granted/spent/reserved/available consistent)"

  cp "$jar" "$old_jar"
  chmod 600 "$old_jar"
  http_request DELETE /api/v2/auth/session logout "$jar"
  expect_status logout 204
  http_request GET /api/v2/me me_after_logout "$old_jar"
  expect_status me_after_logout 401
  say "PASS canary logout invalidates the session (401)"
}

run_readonly_smoke() {
  local -a env_args=(SMOKE_BASE_URL="$ORIGIN" SMOKE_MODE=health)
  if [ -n "$CA_CERT" ]; then env_args+=(SMOKE_CA_CERT="$CA_CERT"); fi
  say "smoke checks through previous image (read-only health mode)"
  if ! env "${env_args[@]}" bash "$SCRIPT_DIR/smoke.sh"; then
    fail "read-only smoke checks failed after rollback"
  fi
}

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
say "rollback request: target sha=$TARGET_SHA"
check_env_file
resolve_images
resolve_public_origin
load_verify_credentials
say "target origin $ORIGIN; target image tag sha-$TARGET_SHA; canary verification file validated"

docker info >/dev/null 2>&1 || fail "Docker Engine is not running"
docker compose version >/dev/null 2>&1 || fail "Docker Compose v2 is required"
setup_state_and_lock

OLD_CURRENT_SHA="$(state_value CURRENT_SHA)"
OLD_PREVIOUS_SHA="$(state_value PREVIOUS_SHA)"
OLD_LAST_BACKUP_SNAPSHOT="$(state_value LAST_BACKUP_SNAPSHOT)"
OLD_LAST_BACKUP_AT="$(state_value LAST_BACKUP_AT)"
OLD_LAST_DEPLOY_AT="$(state_value LAST_DEPLOY_AT)"
RUNNING_IMAGE="$(running_backend_image)"
RUNNING_SHA=""
if [ -n "$RUNNING_IMAGE" ]; then
  if [[ "$RUNNING_IMAGE" =~ :sha-([0-9a-f]{40})$ ]]; then
    RUNNING_SHA="${BASH_REMATCH[1]}"
  else
    fail "running backend image is not an immutable sha-<40-hex> reference; refusing to rollback from an untraceable image"
  fi
fi
ROLLBACK_FROM="${OLD_CURRENT_SHA:-$RUNNING_SHA}"
say "rolling back from sha=${ROLLBACK_FROM:-unknown} to sha=$TARGET_SHA"

# Target images must be locally present (or pullable) and match the inspected refs.
if ! docker image inspect "$TARGET_BACKEND_REF" >/dev/null 2>&1 || ! docker image inspect "$TARGET_FRONTEND_REF" >/dev/null 2>&1; then
  say "pulling rollback target images"
  if ! compose_target "$TARGET_BACKEND_REF" "$TARGET_FRONTEND_REF" pull backend frontend; then
    fail "rollback target images are not available locally and could not be pulled"
  fi
fi
docker image inspect "$TARGET_BACKEND_REF" >/dev/null 2>&1 || fail "rollback target backend image missing after pull"
docker image inspect "$TARGET_FRONTEND_REF" >/dev/null 2>&1 || fail "rollback target frontend image missing after pull"
validate_rendered_config
say "env/mode preflight passed for rollback target (server_multi_user, PostgreSQL, internal-only services)"

# 1. Read-only pre-rollback integrity + data snapshot.
if ! run_live_db_checks "pre"; then fail "pre-rollback DB integrity checks failed; refusing to switch images until the database is understood"; fi
PRE_DB_REPORT="$LAST_DB_REPORT"
say "pre-rollback DB integrity verified (report: $(basename "$PRE_DB_REPORT"))"
PRE_COUNTS="$TMP_DIR/counts-pre.json"
capture_table_counts "$PRE_COUNTS"

# 2. Pin target images atomically and recreate backend/MCP first.
say "pinning rollback image tags in host env file (only the two image lines are rewritten atomically)"
update_env_images "$TARGET_BACKEND_REF" "$TARGET_FRONTEND_REF"
if ! compose_target "$TARGET_BACKEND_REF" "$TARGET_FRONTEND_REF" up -d --no-deps backend mcp-media mcp-bangumi mcp-tmdb mcp-personal; then
  fail "docker compose up failed for rollback backend/MCP"
fi
assert_running_image backend "$TARGET_BACKEND_REF"
if ! wait_readyz; then fail "rollback backend did not pass /readyz"; fi
say "rollback backend is running sha-$TARGET_SHA and /readyz is ready"

# 3. Post-rollback DB integrity + no-data-loss counts + migration progress.
if ! run_live_db_checks "post"; then fail "post-rollback DB integrity checks failed (ledger/trial consistency or migrations)"; fi
POST_REPORT="$LAST_DB_REPORT"
POST_COUNTS="$TMP_DIR/counts-post.json"
capture_table_counts "$POST_COUNTS"
if ! "$PYTHON_BIN" - "$PRE_COUNTS" "$POST_COUNTS" "$PRE_DB_REPORT" "$POST_REPORT" <<'PY'
import json
import sys

pre = json.load(open(sys.argv[1], encoding="utf-8"))
post = json.load(open(sys.argv[2], encoding="utf-8"))
pre_report = json.load(open(sys.argv[3], encoding="utf-8"))
post_report = json.load(open(sys.argv[4], encoding="utf-8"))
problems = []
for table in sorted(set(pre) | set(post)):
    before, after = pre.get(table), post.get(table)
    if not isinstance(before, int) or not isinstance(after, int):
        problems.append("missing count for " + table)
    elif after < before:
        problems.append("table " + table + " lost rows: " + str(before) + " -> " + str(after))
# Compare migration ledger counts between the two db_checks reports (summary.migration_tables).
if not pre_report.get("ok") or not post_report.get("ok"):
    problems.append("db_checks report ok flag is not true")
pre_m = (pre_report.get("summary") or {}).get("migration_tables") or {}
post_m = (post_report.get("summary") or {}).get("migration_tables") or {}
for key in sorted(set(pre_m) | set(post_m)):
    if not isinstance(pre_m.get(key), int) or not isinstance(post_m.get(key), int) or post_m[key] < pre_m[key]:
        problems.append("migration table " + key + " regressed after rollback")
if problems:
    for item in problems[:20]:
        print("[cloud-rollback] FAIL: " + item, file=sys.stderr)
    raise SystemExit(1)
print("[cloud-rollback] data completeness OK: all tracked table counts non-decreasing; migration counts preserved")
PY
then
  fail "post-rollback data completeness/migration comparison failed"
fi
say "post-rollback DB integrity verified (report: $(basename "$POST_REPORT"))"

# 4. Frontend on the rolled-back image, then reload nginx.
if ! compose_target "$TARGET_BACKEND_REF" "$TARGET_FRONTEND_REF" up -d --no-deps frontend; then
  fail "docker compose up failed for rollback frontend"
fi
assert_running_image frontend "$TARGET_FRONTEND_REF"
if ! compose_target "$TARGET_BACKEND_REF" "$TARGET_FRONTEND_REF" exec -T nginx nginx -s reload; then
  fail "nginx reload failed after rollback frontend recreation"
fi

run_readonly_smoke
verify_login_data_and_trial

# 5. Save state only after every verification passed.
if [ "$TARGET_SHA" = "$ROLLBACK_FROM" ]; then
  NEXT_PREVIOUS="$OLD_PREVIOUS_SHA"
else
  NEXT_PREVIOUS="$ROLLBACK_FROM"
fi
write_state "$TARGET_SHA" "$NEXT_PREVIOUS"
record_history "rollback ok sha=$TARGET_SHA previous=${NEXT_PREVIOUS:-none} from=${ROLLBACK_FROM:-unknown} db_report=$(basename "$POST_REPORT")"
say "PASS rollback sha=$TARGET_SHA verified (login, data, trial balance); state=$STATE_FILE"
