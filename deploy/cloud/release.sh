#!/usr/bin/env bash
# OtakuNeko Cloud release SOP (RFC-06 4.1).
#
# Usage:
#   deploy/cloud/release.sh deploy <full-40-hex-git-sha>
#
# "deploy <sha>" runs fail-closed steps in this order:
#   1. Validate host env file: regular non-symlink file, mode 0600, no template
#      placeholders, required external secret keys present, public https origin,
#      rendered compose = server_multi_user + PostgreSQL + immutable ghcr image
#      refs + internal-only backend/postgres/frontend/MCP services. The rendered
#      config contains secrets, is written to a 0600 temp file and never printed.
#   2. Mandatory pre-upgrade backup: deploy/cloud/backup.sh must exit 0 and
#      report a complete snapshot. Any failure aborts BEFORE images/env change.
#   3. Pull ghcr repo:sha-<sha> backend/frontend images; confirm the previous
#      backend image exists locally (pull if missing) as the rollback baseline.
#   4. Expand-only migration guard: read PostgreSQL migrations bundled inside
#      the previous and new backend images. Previous migrations must remain
#      byte-identical; newly added migrations must contain no DROP / TRUNCATE /
#      DELETE FROM / RENAME / column-type change / SET NOT NULL. Violations
#      abort before switching images.
#   5. Atomically rewrite ONLY the two image lines in the host env file, recreate
#      backend + MCP sidecars, verify the running image, wait for public /readyz
#      (reachable only after startup migrations and DB query succeed), validate
#      live DB integrity with deploy/cloud/lib/db_checks.sh, recreate frontend,
#      verify its image and reload nginx.
#   6. Run deploy/cloud/smoke.sh (default read-only health mode; synthetic mode is
#      opt-in for the isolated pre-release instance only).
#   7. Only after all checks pass, atomically save current/previous sha state
#      under OTAKUNEKO_CLOUD_STATE_DIR (default /var/lib/otakuneko/cloud-release)
#      and append a secret-free history line.
#
# A failure after images were switched exits non-zero and leaves release state
# on the previous verified sha; operate deploy/cloud/rollback.sh <previous-sha>.
# Secrets never enter argv, stdout/stderr or logs. Do not run with bash -x.
#
# Optional environment:
#   OTAKUNEKO_CLOUD_COMPOSE_FILE   default <repo>/compose.cloud.yml
#   OTAKUNEKO_CLOUD_ENV_FILE       default <repo>/.env.cloud (must be 0600)
#   OTAKUNEKO_CLOUD_PROJECT_NAME   compose project override (default compose name)
#   OTAKUNEKO_CLOUD_POSTGRES_SERVICE  default postgres
#   OTAKUNEKO_CLOUD_STATE_DIR      default /var/lib/otakuneko/cloud-release
#   OTAKUNEKO_CLOUD_CA_CERT        optional CA PEM for curl (loopback preview only;
#                                  TLS verification is never disabled)
#   OTAKUNEKO_CLOUD_READY_TIMEOUT_SECONDS  default 240
#   OTAKUNEKO_CLOUD_SMOKE_MODE     default health (synthetic only for prerelease)
#   OTAKUNEKO_BACKUP_* / OTAKUNEKO_ALERT_WEBHOOK_URL pass through to backup.sh
#   PYTHON_BIN                     default python3
#
# Exit codes: 0 release verified and state saved; 1 release failed; 2 usage.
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
CA_CERT="${OTAKUNEKO_CLOUD_CA_CERT:-}"
READY_TIMEOUT="${OTAKUNEKO_CLOUD_READY_TIMEOUT_SECONDS:-240}"
SMOKE_MODE="${OTAKUNEKO_CLOUD_SMOKE_MODE:-health}"

say() { printf '[cloud-release] %s\n' "$*"; }
fail() { printf '[cloud-release] FAIL: %s\n' "$*" >&2; exit 1; }
usage_fail() { printf '[cloud-release] USAGE: %s\n' "$*" >&2; exit 2; }
usage() {
  cat <<'USAGE'
Usage: deploy/cloud/release.sh deploy <full-40-hex-git-sha>

Validates env/mode, requires a successful pre-upgrade backup, pulls immutable
ghcr images, guards Expand-only migrations, rolls backend/MCP then frontend,
waits for /readyz, checks live DB integrity, runs smoke, and saves state.
USAGE
}

if [ "$#" -eq 1 ] && { [ "$1" = "-h" ] || [ "$1" = "--help" ]; }; then usage; exit 0; fi
[ "$#" -eq 2 ] || { usage >&2; exit 2; }
[ "$1" = "deploy" ] || usage_fail "only the 'deploy' command is supported"
NEW_SHA="$2"
[[ "$NEW_SHA" =~ ^[0-9a-f]{40}$ ]] || usage_fail "deploy target must be a full lowercase 40-hex git sha"
case "$READY_TIMEOUT" in ''|*[!0-9]*) usage_fail "OTAKUNEKO_CLOUD_READY_TIMEOUT_SECONDS must be a positive integer" ;; esac
[ "$READY_TIMEOUT" -ge 1 ] || usage_fail "OTAKUNEKO_CLOUD_READY_TIMEOUT_SECONDS must be at least 1"
for _cmd in docker flock curl stat awk sed mktemp tee; do
  command -v "$_cmd" >/dev/null 2>&1 || usage_fail "required command not found: $_cmd"
done
command -v "$PYTHON_BIN" >/dev/null 2>&1 || usage_fail "required python interpreter not found: $PYTHON_BIN"
[ -f "$SCRIPT_DIR/backup.sh" ] || usage_fail "deploy/cloud/backup.sh is missing"
[ -f "$SCRIPT_DIR/smoke.sh" ] || usage_fail "deploy/cloud/smoke.sh is missing"
[ -f "$SCRIPT_DIR/lib/db_checks.sh" ] || usage_fail "deploy/cloud/lib/db_checks.sh is missing"

COMPOSE_FILE="$(abspath_portable "$COMPOSE_FILE")"
ENV_FILE="$(abspath_portable "$ENV_FILE")"
STATE_DIR="$(abspath_portable "$STATE_DIR")"
[ -f "$COMPOSE_FILE" ] || usage_fail "compose file not found: $COMPOSE_FILE"
[ -f "$ENV_FILE" ] || usage_fail "env file not found: $ENV_FILE (create from .env.cloud.example with mode 0600)"
[ -L "$ENV_FILE" ] && fail "env file must not be a symlink"
if [ -n "$CA_CERT" ]; then
  CA_CERT="$(abspath_portable "$CA_CERT")"
  [ -r "$CA_CERT" ] || usage_fail "OTAKUNEKO_CLOUD_CA_CERT is not a readable file"
fi

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/otakuneko-release.XXXXXX")" || usage_fail "cannot create private temp directory"
chmod 700 "$TMP_DIR"
cleanup() { rm -rf -- "$TMP_DIR"; }
trap cleanup EXIT

COMPOSE_ARGS=(--env-file "$ENV_FILE" -f "$COMPOSE_FILE")
if [ -n "$PROJECT_NAME" ]; then COMPOSE_ARGS+=(-p "$PROJECT_NAME"); fi

read_env_value() {
  awk -F= -v key="$1" '$1 == key { sub(/^[^=]*=/, ""); sub(/\r$/, ""); print; exit }' "$ENV_FILE"
}

check_env_file() {
  [ -f "$ENV_FILE" ] && [ ! -L "$ENV_FILE" ] || fail "env file must be a regular, non-symlink file"
  local mode key value missing=0 preview mode_value
  mode="$(stat -c '%a' "$ENV_FILE" 2>/dev/null || true)"
  [ "$mode" = "600" ] || fail "env file permissions must be 0600 (got ${mode:-unknown}); refusing to release"
  local trial_enabled
  trial_enabled="$(read_env_value OTAKUNEKO_TRIAL_ENABLED)"
  case "${trial_enabled,,}" in
    false|0|off|no) trial_enabled=false ;;
    ''|true|1|on|yes) trial_enabled=true ;;
    *) fail "invalid OTAKUNEKO_TRIAL_ENABLED" ;;
  esac
  for key in \
    OTAKUNEKO_BACKEND_IMAGE OTAKUNEKO_FRONTEND_IMAGE \
    OTAKUNEKO_PUBLIC_ORIGIN OTAKUNEKO_CERTBOT_EMAIL OTAKUNEKO_CERT_NAME \
    OTAKUNEKO_POSTGRES_USER OTAKUNEKO_POSTGRES_DB OTAKUNEKO_POSTGRES_PASSWORD OTAKUNEKO_POSTGRES_DSN \
    OTAKUNEKO_REVERSE_PROXY_SECRET OTAKUNEKO_HTTP_CURSOR_SECRET OTAKUNEKO_MCP_INTERNAL_SECRET \
    OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY OTAKUNEKO_SOURCE_CREDENTIAL_KEY OTAKUNEKO_WEB_RETRIEVAL_KEY \
    OTAKUNEKO_INVITE_TOKEN_SECRET OTAKUNEKO_TRIAL_MODEL_API_KEY OTAKUNEKO_TRIAL_PROFILES_JSON; do
    case "$trial_enabled:$key" in
      false:OTAKUNEKO_INVITE_TOKEN_SECRET|false:OTAKUNEKO_TRIAL_MODEL_API_KEY|false:OTAKUNEKO_TRIAL_PROFILES_JSON) continue ;;
    esac
    value="$(read_env_value "$key")"
    if [ "$key" = OTAKUNEKO_WEB_RETRIEVAL_KEY ] && [ -z "$value" ]; then continue; fi
    case "$value" in
      '') printf '[cloud-release] FAIL: env file key %s is missing or empty\n' "$key" >&2; missing=1 ;;
      *REPLACE_WITH*|*replace-with*|*REPLACE-WITH*) printf '[cloud-release] FAIL: env file key %s still contains a template placeholder\n' "$key" >&2; missing=1 ;;
    esac
  done
  [ "$missing" -eq 0 ] || fail "env file validation failed (values are never printed)"
  preview="$(read_env_value OTAKUNEKO_CLOUD_PREVIEW)"
  case "${preview,,}" in ''|false|0|no|off) ;; *) fail "OTAKUNEKO_CLOUD_PREVIEW must not be enabled for production release" ;; esac
  mode_value="$(read_env_value OTAKUNEKO_DEPLOYMENT_MODE)"
  if [ -n "$mode_value" ] && [ "$mode_value" != "server_multi_user" ]; then
    fail "OTAKUNEKO_DEPLOYMENT_MODE in env file must be server_multi_user for Cloud release"
  fi
}

resolve_images() {
  local backend_env frontend_env parsed
  backend_env="$(read_env_value OTAKUNEKO_BACKEND_IMAGE)"
  frontend_env="$(read_env_value OTAKUNEKO_FRONTEND_IMAGE)"
  if ! parsed="$("$PYTHON_BIN" - "$backend_env" "$frontend_env" "$NEW_SHA" <<'PY'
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
  NEW_BACKEND_REF="$(printf '%s\n' "$parsed" | sed -n '3p')"
  NEW_FRONTEND_REF="$(printf '%s\n' "$parsed" | sed -n '4p')"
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
    parsed.scheme != "https"
    or not host
    or parsed.username is not None
    or parsed.password is not None
    or parsed.path not in ("", "/")
    or parsed.query
    or parsed.fragment
    or port == 0
):
    raise SystemExit(1)
if host == "localhost":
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
  local backend_ref="$1" frontend_ref="$2" rendered="$TMP_DIR/compose-rendered.json"
  if ! compose_target "$backend_ref" "$frontend_ref" config --format json >"$rendered" 2>"$TMP_DIR/compose-render.err"; then
    fail "docker compose config validation failed (rendered output is secret-bearing and not printed)"
  fi
  if ! "$PYTHON_BIN" - "$rendered" "$backend_ref" "$frontend_ref" <<'PY'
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
if env.get("OTAKUNEKO_DB_BACKEND") != "postgresql":
    errors.append("backend DB backend is not postgresql")
if env.get("OTAKUNEKO_HARNESS_DB_BACKEND") != "postgresql":
    errors.append("backend Harness DB backend is not postgresql")
if str(env.get("OTAKUNEKO_CLOUD_PREVIEW", "")).lower() in {"true", "1", "yes", "on"}:
    errors.append("backend cloud preview flag is enabled in production release")
if str(env.get("OTAKUNEKO_ALLOW_LOCAL_AUTH_VIA_PROXY", "")).lower() in {"true", "1", "yes", "on"}:
    errors.append("local auth via proxy is enabled in production release")
if backend.get("image") != expected_backend:
    errors.append("backend image does not match the pinned sha-tagged reference")
if (services.get("frontend") or {}).get("image") != expected_frontend:
    errors.append("frontend image does not match the pinned sha-tagged reference")
for name in ("mcp-media", "mcp-bangumi", "mcp-tmdb", "mcp-personal"):
    if (services.get(name) or {}).get("image") != expected_backend:
        errors.append(name + " does not reuse the pinned backend image")
for name in ("postgres", "backend", "frontend", "mcp-media", "mcp-bangumi", "mcp-tmdb", "mcp-personal"):
    if (services.get(name) or {}).get("ports"):
        errors.append(name + " must not publish host ports")
if not (services.get("nginx") or {}).get("ports"):
    errors.append("nginx has no published ports")
if errors:
    for item in errors:
        print("[cloud-release] FAIL: " + item, file=sys.stderr)
    raise SystemExit(1)
PY
  then
    fail "rendered compose topology/mode validation failed"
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
  local current="$1" previous="$2" backup_snapshot="$3" backup_at="$4" tmp="$STATE_FILE.tmp.$$"
  {
    printf '# OtakuNeko Cloud release state (secret-free; written by deploy/cloud/release.sh)\n'
    printf 'CURRENT_SHA=%s\n' "$current"
    printf 'PREVIOUS_SHA=%s\n' "$previous"
    printf 'BACKEND_REPOSITORY=%s\n' "$BACKEND_REPO"
    printf 'FRONTEND_REPOSITORY=%s\n' "$FRONTEND_REPO"
    printf 'CURRENT_BACKEND_IMAGE=%s\n' "$NEW_BACKEND_REF"
    printf 'CURRENT_FRONTEND_IMAGE=%s\n' "$NEW_FRONTEND_REF"
    printf 'LAST_BACKUP_SNAPSHOT=%s\n' "$backup_snapshot"
    printf 'LAST_BACKUP_AT=%s\n' "$backup_at"
    printf 'LAST_DEPLOY_AT=%s\n' "$(utc_now_iso)"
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

extract_migrations() {
  local ref="$1" out="$2" err="$out.err" rc=0
  if docker run --rm --network none -i --entrypoint /app/business/.venv/bin/python "$ref" - >"$out" 2>"$err" <<'PY'
import hashlib
import json
from importlib.resources import files

root = files("otakuneko_infrastructure").joinpath("migrations/postgresql")
entries = {}
for entry in sorted(root.iterdir(), key=lambda item: item.name):
    if not entry.name.endswith(".sql"):
        continue
    raw = entry.read_bytes()
    entries[entry.name] = {"sha256": hashlib.sha256(raw).hexdigest(), "sql": raw.decode("utf-8-sig")}
print(json.dumps({"files": entries}, sort_keys=True))
PY
  then
    rc=0
  else
    rc=$?
  fi
  if [ "$rc" -ne 0 ] || [ ! -s "$out" ]; then
    log_error "migration introspection failed for backend image (docker run exit $rc)"
    return 1
  fi
}

validate_migrations_expand_only() {
  local prev_ref="$1" new_ref="$2" prev_json="$TMP_DIR/migrations-prev.json" new_json="$TMP_DIR/migrations-new.json"
  extract_migrations "$new_ref" "$new_json" || fail "cannot read bundled PostgreSQL migrations from the new backend image; refusing to proceed"
  if [ -z "$prev_ref" ]; then
    say "first deployment: no previous backend image, Expand-only guard has no baseline yet"
    return 0
  fi
  extract_migrations "$prev_ref" "$prev_json" || fail "cannot read bundled PostgreSQL migrations from the previous backend image; refusing to proceed without rollback-compatibility evidence"
  if ! "$PYTHON_BIN" - "$prev_json" "$new_json" <<'PY'
import json
import re
import sys

previous = json.load(open(sys.argv[1], encoding="utf-8"))["files"]
current = json.load(open(sys.argv[2], encoding="utf-8"))["files"]
problems = []
for name, meta in sorted(previous.items()):
    if name not in current:
        problems.append("previously applied migration " + name + " is missing from the new image")
    elif current[name]["sha256"] != meta["sha256"]:
        problems.append("previously applied migration " + name + " was modified (checksum mismatch)")
destructive = [
    ("DROP object", re.compile(r"\bDROP\s+(TABLE|SCHEMA|TYPE|COLUMN|INDEX|CONSTRAINT|VIEW|FUNCTION|SEQUENCE)\b", re.I)),
    ("TRUNCATE", re.compile(r"\bTRUNCATE\b", re.I)),
    ("DELETE FROM", re.compile(r"\bDELETE\s+FROM\b", re.I)),
    ("ALTER TABLE DROP", re.compile(r"\bALTER\s+TABLE\b[^;]*\bDROP\b", re.I)),
    ("ALTER TABLE RENAME", re.compile(r"\bALTER\s+TABLE\b[^;]*\bRENAME\b", re.I)),
    ("ALTER COLUMN TYPE", re.compile(r"\bALTER\s+(TABLE\b[^;]*\b)?COLUMN\b[^;]*\b(TYPE|SET\s+DATA\s+TYPE)\b", re.I)),
    ("SET NOT NULL", re.compile(r"\bALTER\s+(TABLE\b[^;]*\b)?COLUMN\b[^;]*\bSET\s+NOT\s+NULL\b", re.I)),
    ("RENAME", re.compile(r"\bRENAME\s+(TO|COLUMN|CONSTRAINT)\b", re.I)),
]
added = sorted(name for name in current if name not in previous)
for name in added:
    sql = re.sub(r"/\*.*?\*/", " ", current[name]["sql"], flags=re.S)
    sql = re.sub(r"--[^\n]*", " ", sql)
    for label, pattern in destructive:
        if pattern.search(sql):
            problems.append("new migration " + name + " contains non-Expand statement (" + label + "); ship schema changes in Expand/Contract phases")
if problems:
    for item in problems[:20]:
        print("[cloud-release] FAIL: " + item, file=sys.stderr)
    raise SystemExit(1)
print("[cloud-release] migration guard OK: " + str(len(previous)) + " previous migration(s) unchanged, " + str(len(added)) + " new Expand-only migration(s)")
PY
  then
    fail "PostgreSQL migration rollback-compatibility check failed; release aborted before switching images"
  fi
}

run_backup() {
  local log="$STATE_DIR/logs/backup-$(utc_timestamp)-$$.log" rc=0 snapshot
  local -a args=(--compose-file "$COMPOSE_FILE" --env-file "$ENV_FILE" --postgres-service "$POSTGRES_SERVICE")
  if [ -n "$PROJECT_NAME" ]; then args+=(--project-name "$PROJECT_NAME"); fi
  BACKUP_STARTED_AT="$(utc_now_iso)"
  say "step 1/7: mandatory pre-upgrade backup via deploy/cloud/backup.sh"
  set +e
  bash "$SCRIPT_DIR/backup.sh" "${args[@]}" 2>&1 | tee "$log"
  rc="${PIPESTATUS[0]}"
  set -e
  if [ "$rc" -ne 0 ]; then
    fail "pre-upgrade backup failed (exit $rc); release aborted BEFORE changing images or env tags; backup log: $log"
  fi
  snapshot="$(sed -n 's/.*backup complete: snapshot=\([^ ]*\).*/\1/p' "$log" | tail -n 1)"
  [ -n "$snapshot" ] || fail "backup exited 0 but no complete snapshot was reported; release aborted; log: $log"
  [ -d "$snapshot" ] || fail "backup snapshot directory is missing: $snapshot"
  if ! "$PYTHON_BIN" - "$snapshot" <<'PY'
import json
import os
import sys

snapshot = sys.argv[1]
try:
    manifest = json.load(open(os.path.join(snapshot, "manifest.json"), encoding="utf-8"))
except Exception:
    raise SystemExit("manifest.json missing or unreadable")
if manifest.get("status") != "complete":
    raise SystemExit("manifest status is not complete")
if not os.path.isfile(os.path.join(snapshot, "database.dump")):
    raise SystemExit("database.dump missing")
PY
  then
    fail "pre-upgrade backup snapshot is incomplete: $snapshot"
  fi
  BACKUP_SNAPSHOT="$snapshot"
  BACKUP_AT="$(utc_now_iso)"
  say "backup snapshot complete: $BACKUP_SNAPSHOT"
}

pull_images() {
  say "step 2/7: pulling immutable images"
  if ! compose_target "$NEW_BACKEND_REF" "$NEW_FRONTEND_REF" pull backend frontend; then
    fail "docker compose pull failed; release aborted before changing images"
  fi
  docker image inspect "$NEW_BACKEND_REF" >/dev/null 2>&1 || fail "pulled backend image not found locally"
  docker image inspect "$NEW_FRONTEND_REF" >/dev/null 2>&1 || fail "pulled frontend image not found locally"
}

ensure_previous_image() {
  local ref="$1"
  [ -n "$ref" ] || return 0
  if ! docker image inspect "$ref" >/dev/null 2>&1; then
    say "previous image not present locally; pulling it for rollback evidence"
    docker pull "$ref" >/dev/null 2>&1 || fail "previous backend image is not available locally and could not be pulled; refusing to release without a rollback image"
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
replacement = {
    "OTAKUNEKO_BACKEND_IMAGE": backend_ref,
    "OTAKUNEKO_FRONTEND_IMAGE": frontend_ref,
}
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
    if [ "$rc" -eq 0 ] && [ "$status" = "200" ] && ready_body_ok "$body"; then
      return 0
    fi
    last="curl_rc=$rc http=${status:-none}"
    sleep 3
  done
  fail "backend did not become ready at $ORIGIN/readyz within ${READY_TIMEOUT}s (last: $last)"
}

run_live_db_checks() {
  local phase="$1" report="$STATE_DIR/reports/db-$1-$(utc_timestamp)-$$.json" err="$TMP_DIR/db-checks.err"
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
  [ -n "$container" ] || fail "$service container is not present after rollout"
  actual="$(docker inspect --format '{{.Config.Image}}' "$container" 2>/dev/null || true)"
  [ "$actual" = "$expected" ] || fail "running $service image does not match the pinned immutable reference"
}

run_smoke() {
  local -a env_args=(SMOKE_BASE_URL="$ORIGIN" SMOKE_MODE="$SMOKE_MODE")
  if [ -n "$CA_CERT" ]; then env_args+=(SMOKE_CA_CERT="$CA_CERT"); fi
  say "step 6/7: smoke checks (mode=$SMOKE_MODE; health mode makes no writes and calls no paid provider)"
  if ! env "${env_args[@]}" bash "$SCRIPT_DIR/smoke.sh"; then
    fail "smoke checks failed after rollout; previous verified sha is ${PREV_SHA:-none}; do not treat this release as successful (use rollback.sh when applicable)"
  fi
}

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
say "release request: sha=$NEW_SHA"
check_env_file
resolve_images
resolve_public_origin
say "target origin $ORIGIN; image tag sha-$NEW_SHA"

docker info >/dev/null 2>&1 || fail "Docker Engine is not running"
docker compose version >/dev/null 2>&1 || fail "Docker Compose v2 is required"
setup_state_and_lock

STATE_CURRENT_SHA="$(state_value CURRENT_SHA)"
STATE_PREVIOUS_SHA="$(state_value PREVIOUS_SHA)"
STATE_CURRENT_BACKEND_IMAGE="$(state_value CURRENT_BACKEND_IMAGE)"
RUNNING_IMAGE="$(running_backend_image)"
RUNNING_SHA=""
if [ -n "$RUNNING_IMAGE" ]; then
  if [[ "$RUNNING_IMAGE" =~ :sha-([0-9a-f]{40})$ ]]; then
    RUNNING_SHA="${BASH_REMATCH[1]}"
  else
    fail "running backend image is not an immutable sha-<40-hex> reference; cannot record a rollback baseline"
  fi
fi
if [ -n "$STATE_CURRENT_SHA" ] && [ -n "$RUNNING_SHA" ] && [ "$STATE_CURRENT_SHA" != "$RUNNING_SHA" ]; then
  fail "release state differs from the running backend sha; reconcile drift before deploying"
fi
PREV_SHA="${STATE_CURRENT_SHA:-$RUNNING_SHA}"
if [ -n "$RUNNING_IMAGE" ]; then
  PREV_BACKEND_REF="$RUNNING_IMAGE"
elif [ -n "$STATE_CURRENT_BACKEND_IMAGE" ]; then
  PREV_BACKEND_REF="$STATE_CURRENT_BACKEND_IMAGE"
elif [ -n "$PREV_SHA" ]; then
  PREV_BACKEND_REF="${BACKEND_REPO}:sha-$PREV_SHA"
else
  PREV_BACKEND_REF=""
fi
say "current/previous verified sha: ${PREV_SHA:-none (first deployment)}"

validate_rendered_config "$NEW_BACKEND_REF" "$NEW_FRONTEND_REF"
say "env/mode preflight passed (server_multi_user, PostgreSQL, immutable images, internal-only services)"

# Mandatory backup before any image/env mutation.
run_backup

# Pull new images and make sure the rollback image exists locally.
pull_images
if [ -n "$PREV_BACKEND_REF" ]; then ensure_previous_image "$PREV_BACKEND_REF"; fi

say "step 3/7: checking migration rollback compatibility (Expand-only new PostgreSQL migrations)"
validate_migrations_expand_only "$PREV_BACKEND_REF" "$NEW_BACKEND_REF"

say "step 4/7: pinning image tags in the host env file (only the two image lines are rewritten atomically)"
update_env_images "$NEW_BACKEND_REF" "$NEW_FRONTEND_REF"

say "step 5/7: recreating backend and MCP sidecars on sha-$NEW_SHA"
if ! compose_target "$NEW_BACKEND_REF" "$NEW_FRONTEND_REF" up -d --no-deps backend mcp-media mcp-bangumi mcp-tmdb mcp-personal; then
  fail "docker compose up failed for backend/MCP; previous verified sha is ${PREV_SHA:-none}"
fi
assert_running_image backend "$NEW_BACKEND_REF"
if ! wait_readyz; then
  fail "new backend did not pass /readyz; previous verified sha is ${PREV_SHA:-none}"
fi
# /readyz only answers after startup migrations and the DB query succeeded.
if ! run_live_db_checks "post-migration"; then
  fail "post-migration DB integrity checks failed; new backend is running but release is NOT verified; previous verified sha is ${PREV_SHA:-none}"
fi
say "backend ready and DB integrity verified (report: $(basename "$LAST_DB_REPORT"))"

if ! compose_target "$NEW_BACKEND_REF" "$NEW_FRONTEND_REF" up -d --no-deps frontend; then
  fail "docker compose up failed for frontend; previous verified sha is ${PREV_SHA:-none}"
fi
assert_running_image frontend "$NEW_FRONTEND_REF"
if ! compose_target "$NEW_BACKEND_REF" "$NEW_FRONTEND_REF" exec -T nginx nginx -s reload; then
  fail "nginx reload failed after frontend rollout; previous verified sha is ${PREV_SHA:-none}"
fi

run_smoke

say "step 7/7: saving release state"
if [ "$NEW_SHA" = "$STATE_CURRENT_SHA" ]; then
  NEXT_PREVIOUS="$STATE_PREVIOUS_SHA"
else
  NEXT_PREVIOUS="${STATE_CURRENT_SHA:-$RUNNING_SHA}"
fi
write_state "$NEW_SHA" "$NEXT_PREVIOUS" "$BACKUP_SNAPSHOT" "$BACKUP_AT"
record_history "release ok sha=$NEW_SHA previous=${NEXT_PREVIOUS:-none} backup=$(basename "$BACKUP_SNAPSHOT") db_report=$(basename "$LAST_DB_REPORT")"
say "PASS release sha=$NEW_SHA verified; previous=${NEXT_PREVIOUS:-none}; backup_snapshot=$(basename "$BACKUP_SNAPSHOT"); state=$STATE_FILE"
