#!/usr/bin/env bash
# OtakuNeko Cloud daily consistent backup (RFC-06 4.2).
#
# One "pg_dump -Fc" custom-format archive from the running compose postgres
# service captures business tables, the managed trial ledger, Harness journal,
# transcript and host schemas in one consistent database snapshot.  The dump
# is restored immediately into an ephemeral, port-less postgres:16-alpine
# container to derive authoritative row counts and schema-migration evidence
# for manifest.json.  Attachments are synced incrementally with rsync into a
# hardlink pool: unchanged files in the new snapshot share inodes with the
# previous complete snapshot, so local retention can prune old directories
# without duplicating data.
#
# Layout under OTAKUNEKO_BACKUP_ROOT (default /srv/otakuneko/backups):
#   snapshots/<YYYYMMDDTHHMMSSZ>/
#       database.dump     pg_dump -Fc snapshot (local plaintext, mode 0600)
#       attachments/      rsync -aH --link-dest=<previous>/attachments copy
#       manifest.json     checksums, table counts, migrations, trial facts
#
# Environment contract (all optional; see also --help):
#   OTAKUNEKO_BACKUP_ROOT                   default /srv/otakuneko/backups
#   OTAKUNEKO_BACKUP_ATTACHMENTS_SOURCE     default /srv/otakuneko/attachments
#   OTAKUNEKO_BACKUP_LOCAL_RETENTION_DAYS   default 7
#   OTAKUNEKO_BACKUP_REMOTE_RETENTION_DAYS  default 30
#   OTAKUNEKO_BACKUP_REMOTE_DIR             optional mounted offsite directory;
#                                           snapshots are mirrored there and
#                                           pruned with remote retention (30d)
#   OTAKUNEKO_BACKUP_ENCRYPT_CMD            optional encryption hook command
#   OTAKUNEKO_BACKUP_UPLOAD_CMD             optional upload hook command
#   OTAKUNEKO_ALERT_WEBHOOK_URL             webhook alerted on any failure
#   PYTHON_BIN                              python3 interpreter override
#
# Hook contract: commands run through "bash -c" with cwd set to an empty
# per-run staging directory and these exported variables:
#   OTAKUNEKO_BACKUP_DIR, OTAKUNEKO_BACKUP_TIMESTAMP,
#   OTAKUNEKO_BACKUP_DUMP_FILE, OTAKUNEKO_BACKUP_ATTACHMENTS_DIR,
#   OTAKUNEKO_BACKUP_MANIFEST_FILE, OTAKUNEKO_BACKUP_STAGING_DIR,
#   OTAKUNEKO_BACKUP_REMOTE_DIR (may be empty),
#   OTAKUNEKO_BACKUP_REMOTE_RETENTION_DAYS, OTAKUNEKO_BACKUP_REMOTE_CUTOFF_ISO
# The encryption hook MUST NOT modify files under OTAKUNEKO_BACKUP_DIR (they
# are hardlinked to older snapshots); it writes encrypted artifacts into
# OTAKUNEKO_BACKUP_STAGING_DIR.  When an encryption hook is configured and
# OTAKUNEKO_BACKUP_REMOTE_DIR is set, only the staged encrypted artifacts are
# mirrored offsite.  The upload hook may package/encrypt/upload from either
# directory and is responsible for pruning object-storage snapshots older than
# OTAKUNEKO_BACKUP_REMOTE_CUTOFF_ISO (a mounted OTAKUNEKO_BACKUP_REMOTE_DIR is
# pruned by this script itself).
#
# Exit codes: 0 = backup complete (local snapshot + hooks/mirror + pruning),
# non-zero = failure; a failure alert is POSTed to OTAKUNEKO_ALERT_WEBHOOK_URL
# when configured.  Raw command output is never placed in the webhook payload.
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
# shellcheck source=lib/backup_common.sh
. "$SCRIPT_DIR/lib/backup_common.sh"

PYTHON_BIN="${PYTHON_BIN:-python3}"

COMPOSE_FILE="${OTAKUNEKO_CLOUD_COMPOSE_FILE:-$REPO_ROOT/compose.cloud.yml}"
ENV_FILE="${OTAKUNEKO_CLOUD_ENV_FILE:-$REPO_ROOT/.env.cloud}"
PROJECT_NAME="${OTAKUNEKO_CLOUD_PROJECT_NAME:-}"
POSTGRES_SERVICE="${OTAKUNEKO_CLOUD_POSTGRES_SERVICE:-postgres}"

BACKUP_ROOT="${OTAKUNEKO_BACKUP_ROOT:-/srv/otakuneko/backups}"
ATTACHMENTS_SOURCE="${OTAKUNEKO_BACKUP_ATTACHMENTS_SOURCE:-/srv/otakuneko/attachments}"
LOCAL_RETENTION_DAYS="${OTAKUNEKO_BACKUP_LOCAL_RETENTION_DAYS:-7}"
REMOTE_RETENTION_DAYS="${OTAKUNEKO_BACKUP_REMOTE_RETENTION_DAYS:-30}"
REMOTE_DIR="${OTAKUNEKO_BACKUP_REMOTE_DIR:-}"
ENCRYPT_CMD="${OTAKUNEKO_BACKUP_ENCRYPT_CMD:-}"
UPLOAD_CMD="${OTAKUNEKO_BACKUP_UPLOAD_CMD:-}"

CURRENT_STAGE="init"
STAGING_DIR=""
HOOK_STAGING_DIR=""
REMOTE_PARTIAL_DIR=""
RUN_STDERR=""
FACTS_FILE=""
SNAPSHOT_DIR=""
STARTED_AT="$(utc_now_iso)"
TS=""

usage() {
    cat <<'USAGE'
Usage: deploy/cloud/backup.sh [options]

Options:
  --compose-file FILE    Compose file (default: $OTAKUNEKO_CLOUD_COMPOSE_FILE or <repo>/compose.cloud.yml)
  --env-file FILE        Compose env file (default: $OTAKUNEKO_CLOUD_ENV_FILE or <repo>/.env.cloud)
  --project-name NAME    Compose project name (default: $OTAKUNEKO_CLOUD_PROJECT_NAME or compose's name)
  --postgres-service S   Compose PostgreSQL service (default: $OTAKUNEKO_CLOUD_POSTGRES_SERVICE or postgres)
  -h, --help             Show this help

Environment: see the header of deploy/cloud/backup.sh (backup root, attachments
source, retention, encryption/upload hooks, alert webhook, PYTHON_BIN).
USAGE
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --compose-file)
            [ "$#" -ge 2 ] || { log_error "--compose-file requires a value"; exit 2; }
            COMPOSE_FILE="$2"; shift 2 ;;
        --env-file)
            [ "$#" -ge 2 ] || { log_error "--env-file requires a value"; exit 2; }
            ENV_FILE="$2"; shift 2 ;;
        --project-name)
            [ "$#" -ge 2 ] || { log_error "--project-name requires a value"; exit 2; }
            PROJECT_NAME="$2"; shift 2 ;;
        --postgres-service)
            [ "$#" -ge 2 ] || { log_error "--postgres-service requires a value"; exit 2; }
            POSTGRES_SERVICE="$2"; shift 2 ;;
        -h|--help)
            usage; exit 0 ;;
        *)
            log_error "unknown argument: $1"
            usage >&2
            exit 2 ;;
    esac
done

BACKUP_ROOT="$(abspath_portable "$BACKUP_ROOT")"
ATTACHMENTS_SOURCE="$(abspath_portable "$ATTACHMENTS_SOURCE")"
SNAPSHOTS_DIR="$BACKUP_ROOT/snapshots"

# Alerting never leaks the webhook URL: alerts.py only prints a sanitized error.
send_backup_failure_alert() {
    local stage="$1" code="$2" webhook="${OTAKUNEKO_ALERT_WEBHOOK_URL:-}" now payload output
    if [ -z "$webhook" ]; then
        log_warn "OTAKUNEKO_ALERT_WEBHOOK_URL is not configured; backup failure alert was not sent"
        return 0
    fi
    if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
        log_warn "python3 not available; backup failure alert was not sent"
        return 0
    fi
    now="$(utc_now_iso)"
    payload="$(printf '{"generated_at":"%s","jobs":{"backup":{"status":"failed","message":"backup failed during %s (exit %s)"}}}' "$now" "$stage" "$code")"
    if output="$(printf '%s' "$payload" | "$PYTHON_BIN" "$SCRIPT_DIR/alerts.py" --notify 2>&1 >/dev/null)"; then
        log_info "failure alert delivered to the configured webhook"
    else
        log_warn "failure alert delivery failed: $(printf '%s' "$output" | tr '\n' ' ' | cut -c1-300)"
    fi
    return 0
}

on_exit() {
    local rc=$?
    trap - EXIT
    if [ -n "$STAGING_DIR" ] && [ -d "$STAGING_DIR" ]; then
        rm -rf -- "$STAGING_DIR" || true
    fi
    if [ -n "$HOOK_STAGING_DIR" ] && [ -d "$HOOK_STAGING_DIR" ]; then
        rm -rf -- "$HOOK_STAGING_DIR" || true
    fi
    if [ -n "$REMOTE_PARTIAL_DIR" ] && [ -d "$REMOTE_PARTIAL_DIR" ]; then
        rm -rf -- "$REMOTE_PARTIAL_DIR" || true
    fi
    if [ -n "$RUN_STDERR" ] && [ -f "$RUN_STDERR" ]; then
        rm -f -- "$RUN_STDERR" || true
    fi
    if [ -n "$FACTS_FILE" ] && [ -f "$FACTS_FILE" ]; then
        rm -f -- "$FACTS_FILE" || true
    fi
    if [ "$rc" -ne 0 ]; then
        log_error "backup FAILED during stage '$CURRENT_STAGE' (exit $rc)"
        send_backup_failure_alert "$CURRENT_STAGE" "$rc" || true
    fi
    exit "$rc"
}
trap on_exit EXIT

fail() {
    log_error "$*"
    exit 1
}

# ---------------------------------------------------------------------------
# Preflight
# ---------------------------------------------------------------------------
CURRENT_STAGE="preflight"
require_command docker || exit 1
require_command rsync || exit 1
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
    fail "python3 is required (set PYTHON_BIN to override)"
fi
if ! is_positive_int "$LOCAL_RETENTION_DAYS"; then
    fail "OTAKUNEKO_BACKUP_LOCAL_RETENTION_DAYS must be a positive integer"
fi
if ! is_positive_int "$REMOTE_RETENTION_DAYS"; then
    fail "OTAKUNEKO_BACKUP_REMOTE_RETENTION_DAYS must be a positive integer"
fi
[ -f "$COMPOSE_FILE" ] || fail "compose file not found: $COMPOSE_FILE"
[ -f "$ENV_FILE" ] || fail "compose env file not found: $ENV_FILE (copy .env.cloud.example and fill secrets)"
[ -d "$ATTACHMENTS_SOURCE" ] || fail "attachments source directory not found: $ATTACHMENTS_SOURCE"
if [ -n "$REMOTE_DIR" ]; then
    REMOTE_DIR="$(abspath_portable "$REMOTE_DIR")"
    [ "$REMOTE_DIR" != "$BACKUP_ROOT" ] || fail "remote backup directory must differ from the local backup root"
fi

mkdir -p "$SNAPSHOTS_DIR" || fail "cannot create backup root: $BACKUP_ROOT"
# Serialize concurrent runs (flock is available on Linux; absent in Git Bash).
if command -v flock >/dev/null 2>&1; then
    exec 9>"$BACKUP_ROOT/.backup.lock"
    flock -n 9 || fail "another backup is already running (lock: $BACKUP_ROOT/.backup.lock)"
fi

docker info >/dev/null 2>&1 || fail "Docker Engine is not running"
docker compose version >/dev/null 2>&1 || fail "Docker Compose v2 is required"

COMPOSE_ARGS=(--env-file "$ENV_FILE" -f "$COMPOSE_FILE")
if [ -n "$PROJECT_NAME" ]; then
    COMPOSE_ARGS+=(-p "$PROJECT_NAME")
fi

TS="$(utc_timestamp)"
while [ -e "$SNAPSHOTS_DIR/$TS" ] || [ -e "$SNAPSHOTS_DIR/.$TS.incomplete.$$" ]; do
    sleep 1
    TS="$(utc_timestamp)"
done
STARTED_AT="$(utc_now_iso)"
STAGING_DIR="$SNAPSHOTS_DIR/.$TS.incomplete.$$"
FACTS_FILE="$BACKUP_ROOT/.facts.$TS.$$.json"
RUN_STDERR="$BACKUP_ROOT/.stderr.$TS.$$.log"
mkdir -p "$STAGING_DIR" || fail "cannot create snapshot staging directory"
SNAPSHOT_FINAL="$SNAPSHOTS_DIR/$TS"
DUMP_FILE="$STAGING_DIR/database.dump"

log_info "backup started: timestamp=$TS root=$BACKUP_ROOT"
log_info "compose file=$COMPOSE_FILE env file=$ENV_FILE postgres service=$POSTGRES_SERVICE"

# ---------------------------------------------------------------------------
# 1. Consistent PostgreSQL custom-format dump through the compose service
# ---------------------------------------------------------------------------
CURRENT_STAGE="pg_dump"
log_info "stage=pg_dump: streaming pg_dump -Fc from compose service '$POSTGRES_SERVICE'"
if ! docker compose "${COMPOSE_ARGS[@]}" exec -T "$POSTGRES_SERVICE" sh -c 'exec pg_dump -Fc -U "${POSTGRES_USER:-postgres}" -d "${POSTGRES_DB:-${POSTGRES_USER:-postgres}}"' > "$DUMP_FILE" 2> "$RUN_STDERR"; then
    log_error "pg_dump failed: $(tail -n 20 "$RUN_STDERR" 2>/dev/null | tr '\n' ' ' | cut -c1-700)"
    rm -f -- "$DUMP_FILE" || true
    fail "pg_dump did not complete successfully"
fi
if ! is_pg_dump_file "$DUMP_FILE"; then
    log_error "pg_dump output is not a custom-format archive: $(tail -n 10 "$RUN_STDERR" 2>/dev/null | tr '\n' ' ' | cut -c1-500)"
    fail "pg_dump produced an invalid archive"
fi
chmod 600 "$DUMP_FILE" || fail "cannot restrict permissions on database.dump"
DUMP_BYTES="$(file_size_bytes "$DUMP_FILE")"
DUMP_SHA="$(sha256_file "$DUMP_FILE")" || fail "cannot compute dump checksum"
if ! is_positive_int "$DUMP_BYTES"; then
    fail "database.dump is empty"
fi
log_info "pg_dump complete: bytes=$DUMP_BYTES sha256=$DUMP_SHA"

# ---------------------------------------------------------------------------
# 2. Incremental attachment sync with hardlink pool
# ---------------------------------------------------------------------------
CURRENT_STAGE="attachments"
log_info "stage=attachments: rsync -aH from $ATTACHMENTS_SOURCE"
PREV_SNAPSHOT="$(latest_complete_snapshot "$SNAPSHOTS_DIR")"
LINK_DEST_TS=""
INCREMENTAL="false"
mkdir -p "$STAGING_DIR/attachments" || fail "cannot create attachments staging directory"
RSYNC_ARGS=(-aH --numeric-ids)
if [ -n "$PREV_SNAPSHOT" ] && [ -d "$PREV_SNAPSHOT/attachments" ]; then
    LINK_DEST_TS="$(basename -- "$PREV_SNAPSHOT")"
    INCREMENTAL="true"
    log_info "attachments link-dest: previous snapshot $LINK_DEST_TS"
    if ! rsync "${RSYNC_ARGS[@]}" --link-dest="$PREV_SNAPSHOT/attachments" "$ATTACHMENTS_SOURCE/" "$STAGING_DIR/attachments/" >/dev/null 2> "$RUN_STDERR"; then
        log_error "rsync failed: $(tail -n 20 "$RUN_STDERR" 2>/dev/null | tr '\n' ' ' | cut -c1-700)"
        fail "incremental attachment sync failed"
    fi
else
    log_info "attachments link-dest: none (initial snapshot uses a full copy)"
    if ! rsync "${RSYNC_ARGS[@]}" "$ATTACHMENTS_SOURCE/" "$STAGING_DIR/attachments/" >/dev/null 2> "$RUN_STDERR"; then
        log_error "rsync failed: $(tail -n 20 "$RUN_STDERR" 2>/dev/null | tr '\n' ' ' | cut -c1-700)"
        fail "attachment sync failed"
    fi
fi
ATT_COUNT="$(find "$STAGING_DIR/attachments" -type f -print | wc -l | tr -d '[:space:]')"
ATT_BYTES="$(find "$STAGING_DIR/attachments" -type f -printf '%s\n' 2>/dev/null | awk '{total += $1} END {printf "%.0f", total + 0}')"
is_nonnegative_int "$ATT_COUNT" || fail "cannot count attachments"
is_nonnegative_int "$ATT_BYTES" || fail "cannot size attachments"
log_info "attachments complete: files=$ATT_COUNT logical_bytes=$ATT_BYTES incremental=$INCREMENTAL"

# ---------------------------------------------------------------------------
# 3. Authoritative DB facts from restoring the dump into temporary PostgreSQL
# ---------------------------------------------------------------------------
CURRENT_STAGE="collect_facts"
log_info "stage=collect_facts: restoring dump into isolated temporary postgres:16-alpine for manifest evidence"
if ! bash "$SCRIPT_DIR/lib/db_checks.sh" collect-facts --dump "$DUMP_FILE" > "$FACTS_FILE" 2> "$RUN_STDERR"; then
    log_error "temporary restore for manifest facts failed: $(tail -n 20 "$RUN_STDERR" 2>/dev/null | tr '\n' ' ' | cut -c1-800)"
    fail "cannot derive manifest database facts from dump"
fi

# ---------------------------------------------------------------------------
# 4. Write manifest and atomically publish the snapshot directory
# ---------------------------------------------------------------------------
CURRENT_STAGE="manifest"
MANIFEST_FILE="$STAGING_DIR/manifest.json"
HOST_NAME="$(hostname 2>/dev/null || uname -n 2>/dev/null || printf 'unknown')"
ENCRYPT_CONFIGURED="false"; [ -n "$ENCRYPT_CMD" ] && ENCRYPT_CONFIGURED="true"
UPLOAD_CONFIGURED="false"; [ -n "$UPLOAD_CMD" ] && UPLOAD_CONFIGURED="true"
REMOTE_CONFIGURED="false"; [ -n "$REMOTE_DIR" ] && REMOTE_CONFIGURED="true"
if ! "$PYTHON_BIN" - "$MANIFEST_FILE" "$TS" "$STARTED_AT" "$HOST_NAME" "$LOCAL_RETENTION_DAYS" "$REMOTE_RETENTION_DAYS" "$DUMP_SHA" "$DUMP_BYTES" "$ATT_COUNT" "$ATT_BYTES" "$INCREMENTAL" "$LINK_DEST_TS" "$FACTS_FILE" "$ENCRYPT_CONFIGURED" "$UPLOAD_CONFIGURED" "$REMOTE_CONFIGURED" <<'PY'
import json
import os
import sys
from datetime import datetime, timezone

(
    manifest_path,
    timestamp,
    started_at,
    host_name,
    local_days,
    remote_days,
    dump_sha,
    dump_bytes,
    att_count,
    att_bytes,
    incremental,
    link_dest,
    facts_path,
    encrypt_configured,
    upload_configured,
    remote_configured,
) = sys.argv[1:17]

with open(facts_path, "r", encoding="utf-8") as handle:
    facts = json.load(handle)

if facts.get("schema") != "otakuneko.cloud.db-facts/v1":
    raise SystemExit("unexpected database facts schema")
migrations = facts.get("schema_migrations")
if not isinstance(migrations, dict) or not migrations.get("public.schema_migrations"):
    raise SystemExit("database has no applied public schema_migrations; refusing to publish an uninitialized backup")
if not isinstance(facts.get("tables"), dict) or not facts["tables"]:
    raise SystemExit("database has no tables to record in manifest")
trial = facts.get("trial")
if not isinstance(trial, dict) or trial.get("present") is not True:
    raise SystemExit("managed trial ledger tables are missing from the dump")

completed_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
manifest = {
    "schema": "otakuneko.cloud.backup/v1",
    "manifest_version": 1,
    "status": "complete",
    "timestamp": timestamp,
    "created_at": started_at,
    "completed_at": completed_at,
    "hostname": host_name,
    "retention": {"local_days": int(local_days), "remote_days": int(remote_days)},
    "hooks": {
        "encrypt_configured": encrypt_configured == "true",
        "upload_configured": upload_configured == "true",
        "remote_dir_configured": remote_configured == "true",
    },
    "database": {
        "dump_file": "database.dump",
        "format": "pg_dump -Fc",
        "sha256": dump_sha,
        "bytes": int(dump_bytes),
        "postgres_version": facts.get("postgres_version"),
        "unvalidated_foreign_keys": facts.get("unvalidated_foreign_keys"),
        "schema_migrations": migrations,
        "tables": facts["tables"],
        "trial": trial,
    },
    "attachments": {
        "path": "attachments",
        "file_count": int(att_count),
        "total_bytes": int(att_bytes),
        "incremental": incremental == "true",
        "link_dest": link_dest or None,
    },
}
tmp_path = manifest_path + ".tmp"
with open(tmp_path, "w", encoding="utf-8") as handle:
    json.dump(manifest, handle, ensure_ascii=True, indent=2, sort_keys=True)
    handle.write("\n")
os.replace(tmp_path, manifest_path)
PY
then
    fail "failed to write backup manifest"
fi
chmod 600 "$MANIFEST_FILE" || fail "cannot restrict permissions on manifest.json"
mv -- "$STAGING_DIR" "$SNAPSHOT_FINAL" || fail "cannot publish snapshot directory"
STAGING_DIR=""
SNAPSHOT_DIR="$SNAPSHOT_FINAL"
log_info "snapshot committed: $SNAPSHOT_DIR"

# ---------------------------------------------------------------------------
# 5. Local retention (7 days by default)
# ---------------------------------------------------------------------------
CURRENT_STAGE="local_retention"
REMOVED_LOCAL="$(prune_snapshots "$SNAPSHOTS_DIR" "$LOCAL_RETENTION_DAYS")" || fail "local retention pruning failed"
if [ -n "$REMOVED_LOCAL" ]; then
    log_info "local retention removed expired snapshot(s): $(printf '%s' "$REMOVED_LOCAL" | tr '\n' ' ')"
fi

# ---------------------------------------------------------------------------
# 6. Optional encryption hook, offsite mirror, upload hook, remote retention
# ---------------------------------------------------------------------------
HOOK_STAGING_DIR="$BACKUP_ROOT/.hook-staging.$TS.$$"
mkdir -p "$HOOK_STAGING_DIR" || fail "cannot create hook staging directory"
export OTAKUNEKO_BACKUP_DIR="$SNAPSHOT_DIR"
export OTAKUNEKO_BACKUP_TIMESTAMP="$TS"
export OTAKUNEKO_BACKUP_DUMP_FILE="$SNAPSHOT_DIR/database.dump"
export OTAKUNEKO_BACKUP_ATTACHMENTS_DIR="$SNAPSHOT_DIR/attachments"
export OTAKUNEKO_BACKUP_MANIFEST_FILE="$SNAPSHOT_DIR/manifest.json"
export OTAKUNEKO_BACKUP_STAGING_DIR="$HOOK_STAGING_DIR"
export OTAKUNEKO_BACKUP_REMOTE_DIR="$REMOTE_DIR"
export OTAKUNEKO_BACKUP_REMOTE_RETENTION_DAYS="$REMOTE_RETENTION_DAYS"
export OTAKUNEKO_BACKUP_REMOTE_CUTOFF_ISO="$(retention_cutoff_iso "$REMOTE_RETENTION_DAYS")"

if [ -n "$ENCRYPT_CMD" ]; then
    CURRENT_STAGE="encrypt_hook"
    log_info "stage=encrypt_hook: running OTAKUNEKO_BACKUP_ENCRYPT_CMD (command text not logged)"
    if ! ( cd "$HOOK_STAGING_DIR" && bash -c "$ENCRYPT_CMD" ) >/dev/null 2> "$RUN_STDERR"; then
        log_error "encryption hook failed: $(tail -n 20 "$RUN_STDERR" 2>/dev/null | tr '\n' ' ' | cut -c1-700)"
        fail "encryption hook failed"
    fi
    log_info "encryption hook completed"
fi

if [ -n "$REMOTE_DIR" ]; then
    CURRENT_STAGE="remote_mirror"
    mkdir -p "$REMOTE_DIR" || fail "cannot create remote backup directory"
    if [ -n "$ENCRYPT_CMD" ]; then
        if ! find "$HOOK_STAGING_DIR" -mindepth 1 -maxdepth 1 -print -quit | grep -q .; then
            fail "encryption hook produced no artifacts to mirror offsite"
        fi
        MIRROR_SRC="$HOOK_STAGING_DIR"
        log_info "stage=remote_mirror: mirroring staged encrypted artifacts to $REMOTE_DIR/$TS"
    else
        MIRROR_SRC="$SNAPSHOT_DIR"
        log_warn "OTAKUNEKO_BACKUP_ENCRYPT_CMD is not configured; mirroring plaintext snapshot to $REMOTE_DIR/$TS"
    fi
    REMOTE_PARTIAL_DIR="$REMOTE_DIR/.$TS.incomplete.$$"
    if ! rsync -a "$MIRROR_SRC/" "$REMOTE_PARTIAL_DIR/" >/dev/null 2> "$RUN_STDERR"; then
        log_error "remote mirror rsync failed: $(tail -n 20 "$RUN_STDERR" 2>/dev/null | tr '\n' ' ' | cut -c1-700)"
        fail "offsite mirror failed"
    fi
    mv -- "$REMOTE_PARTIAL_DIR" "$REMOTE_DIR/$TS" || fail "cannot publish offsite snapshot directory"
    REMOTE_PARTIAL_DIR=""
    log_info "offsite mirror committed: $REMOTE_DIR/$TS"
fi

if [ -n "$UPLOAD_CMD" ]; then
    CURRENT_STAGE="upload_hook"
    log_info "stage=upload_hook: running OTAKUNEKO_BACKUP_UPLOAD_CMD (command text not logged)"
    if ! ( cd "$HOOK_STAGING_DIR" && bash -c "$UPLOAD_CMD" ) >/dev/null 2> "$RUN_STDERR"; then
        log_error "upload hook failed: $(tail -n 20 "$RUN_STDERR" 2>/dev/null | tr '\n' ' ' | cut -c1-700)"
        fail "upload hook failed"
    fi
    log_info "upload hook completed"
fi

if [ -n "$REMOTE_DIR" ]; then
    CURRENT_STAGE="remote_retention"
    REMOVED_REMOTE="$(prune_snapshots "$REMOTE_DIR" "$REMOTE_RETENTION_DAYS")" || fail "remote retention pruning failed"
    if [ -n "$REMOVED_REMOTE" ]; then
        log_info "remote retention removed expired snapshot(s): $(printf '%s' "$REMOVED_REMOTE" | tr '\n' ' ')"
    fi
fi

CURRENT_STAGE="complete"
log_info "backup complete: snapshot=$SNAPSHOT_DIR dump_bytes=$DUMP_BYTES attachments_files=$ATT_COUNT attachments_bytes=$ATT_BYTES incremental=$INCREMENTAL local_retention_days=$LOCAL_RETENTION_DAYS remote_retention_days=$REMOTE_RETENTION_DAYS"
exit 0
