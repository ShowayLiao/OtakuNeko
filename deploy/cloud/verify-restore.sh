#!/usr/bin/env bash
# OtakuNeko Cloud weekly restore verification (RFC-06 4.2).
#
# Restores the newest complete backup snapshot (or --snapshot DIR) into a
# throw-away, port-less postgres:16-alpine container and validates:
#   * the snapshot dump matches manifest.json size + SHA-256 and the attachment
#     tree matches the manifest file count/bytes;
#   * pg_restore completes with --exit-on-error;
#   * schema_migrations rows (version/name/checksum) match the manifest and
#     each migration table is contiguous from version 1;
#   * every tracked table row count equals the manifest;
#   * zero NOT VALID (unvalidated) foreign key constraints remain;
#   * trial_accounts satisfies spent_micro + reserved_micro <= total_granted_micro;
#   * account reserved/spent balances reconcile with trial_ledger_entries and
#     trial_global_control totals/daily counters.
#
# Exit codes: 0 = PASS, 1 = FAIL (restore/checksum/invariant), 2 = usage.
# If OTAKUNEKO_ALERT_WEBHOOK_URL is set, both PASS and FAIL summaries are
# POSTed through deploy/cloud/alerts.py --notify-always; delivery problems
# are logged as warnings and never alter the verification verdict.  The JSON
# report is written under $OTAKUNEKO_BACKUP_ROOT/reports/.
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=lib/backup_common.sh
. "$SCRIPT_DIR/lib/backup_common.sh"

PYTHON_BIN="${PYTHON_BIN:-python3}"
BACKUP_ROOT="${OTAKUNEKO_BACKUP_ROOT:-/srv/otakuneko/backups}"
SNAPSHOT_ARG=""

usage() {
    cat <<'USAGE'
Usage: deploy/cloud/verify-restore.sh [options]

Restore the latest complete backup snapshot into an isolated temporary
postgres:16-alpine container, verify integrity, and send the result to
OTAKUNEKO_ALERT_WEBHOOK_URL when configured.

Options:
  --snapshot DIR      verify this snapshot directory instead of the latest
                      complete snapshot under $OTAKUNEKO_BACKUP_ROOT/snapshots
  --backup-root DIR   backup root (default: $OTAKUNEKO_BACKUP_ROOT or /srv/otakuneko/backups)
  -h, --help          show this help

Environment: OTAKUNEKO_BACKUP_ROOT, OTAKUNEKO_ALERT_WEBHOOK_URL,
OTAKUNEKO_VERIFY_PG_IMAGE (default postgres:16-alpine), PYTHON_BIN.
USAGE
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --snapshot)
            [ "$#" -ge 2 ] || { log_error "--snapshot requires a value"; exit 2; }
            SNAPSHOT_ARG="$2"; shift 2 ;;
        --backup-root)
            [ "$#" -ge 2 ] || { log_error "--backup-root requires a value"; exit 2; }
            BACKUP_ROOT="$2"; shift 2 ;;
        -h|--help)
            usage; exit 0 ;;
        *)
            log_error "unknown argument: $1"
            usage >&2
            exit 2 ;;
    esac
done

BACKUP_ROOT="$(abspath_portable "$BACKUP_ROOT")"
REPORT_DIR="${OTAKUNEKO_VERIFY_REPORT_DIR:-$BACKUP_ROOT/reports}"
RUN_TS="$(utc_timestamp)"
REPORT_FILE="$REPORT_DIR/restore-verify-$RUN_TS.json"
TMP_DIR=""
VERIFY_PASSED=0
SUCCESS_MESSAGE=""
FAILURE_MESSAGE=""
CURRENT_STAGE="init"
SNAPSHOT_DIR=""
SNAPSHOT_TS="(none)"

# Send a PASS/FAIL summary to alerts.py; never prints or logs the webhook URL.
send_verify_alert() {
    local status="$1" message="$2" webhook="${OTAKUNEKO_ALERT_WEBHOOK_URL:-}" now payload output
    if [ -z "$webhook" ]; then
        if [ "$status" = "failed" ]; then
            log_warn "OTAKUNEKO_ALERT_WEBHOOK_URL is not configured; restore verification failure alert was not sent"
        else
            log_info "OTAKUNEKO_ALERT_WEBHOOK_URL is not configured; skipping success notification"
        fi
        return 0
    fi
    if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
        log_warn "python3 not available; restore verification alert was not sent"
        return 0
    fi
    now="$(utc_now_iso)"
    if ! payload="$("$PYTHON_BIN" - "$now" "$status" "$message" <<'PY'
import json
import sys

now, status, message = sys.argv[1:4]
job = {"status": status, "message": " ".join(message.split())[:600]}
if status == "passed":
    job["last_success_at"] = now
print(json.dumps({"generated_at": now, "jobs": {"restore_verify": job}}, ensure_ascii=True, separators=(",", ":")))
PY
)"; then
        log_warn "cannot build restore verification notification payload"
        return 0
    fi
    if output="$(printf '%s' "$payload" | "$PYTHON_BIN" "$SCRIPT_DIR/alerts.py" --notify-always 2>&1 >/dev/null)"; then
        log_info "restore verification result ($status) delivered to the configured webhook"
    else
        log_warn "restore verification notification ($status) failed: $(printf '%s' "$output" | tr '\n' ' ' | cut -c1-300)"
    fi
    return 0
}

on_exit() {
    local rc=$?
    trap - EXIT
    if [ -n "$TMP_DIR" ] && [ -d "$TMP_DIR" ]; then
        rm -rf -- "$TMP_DIR" || true
    fi
    if [ "$VERIFY_PASSED" -eq 1 ]; then
        log_info "RESULT: PASS - $SUCCESS_MESSAGE"
        send_verify_alert "passed" "$SUCCESS_MESSAGE" || true
        exit 0
    fi
    if [ "$rc" -eq 0 ]; then
        rc=1
    fi
    if [ -z "$FAILURE_MESSAGE" ]; then
        FAILURE_MESSAGE="restore verification failed during stage '$CURRENT_STAGE' (exit $rc)"
    fi
    log_error "RESULT: FAIL - $FAILURE_MESSAGE"
    send_verify_alert "failed" "$FAILURE_MESSAGE" || true
    exit "$rc"
}
trap on_exit EXIT

fail_verify() {
    FAILURE_MESSAGE="$1"
    exit 1
}

# ---------------------------------------------------------------------------
# Preflight
# ---------------------------------------------------------------------------
CURRENT_STAGE="preflight"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
    fail_verify "python3 is required (set PYTHON_BIN to override)"
fi
require_command docker || fail_verify "docker command is required"
docker info >/dev/null 2>&1 || fail_verify "Docker Engine is not running"

if ! TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/otakuneko-verify.XXXXXX" 2>/dev/null)"; then
    TMP_DIR=""
    fail_verify "cannot create a temporary working directory"
fi
FACTS_FILE="$TMP_DIR/facts.json"
VALIDATION_OUT="$TMP_DIR/validation.json"
RUN_STDERR="$TMP_DIR/stderr.log"

if [ -n "$SNAPSHOT_ARG" ]; then
    SNAPSHOT_DIR="$(abspath_portable "$SNAPSHOT_ARG")"
    [ -d "$SNAPSHOT_DIR" ] || fail_verify "snapshot directory not found: $SNAPSHOT_DIR"
else
    SNAPSHOT_DIR="$(latest_complete_snapshot "$BACKUP_ROOT/snapshots")" || SNAPSHOT_DIR=""
    [ -n "$SNAPSHOT_DIR" ] || fail_verify "no complete backup snapshot found under $BACKUP_ROOT/snapshots"
fi
SNAPSHOT_DIR="$(cd "$SNAPSHOT_DIR" && pwd -P)"
SNAPSHOT_TS="$(basename -- "$SNAPSHOT_DIR")"
MANIFEST_FILE="$SNAPSHOT_DIR/manifest.json"
DUMP_FILE="$SNAPSHOT_DIR/database.dump"
ATTACHMENTS_DIR="$SNAPSHOT_DIR/attachments"

[ -f "$MANIFEST_FILE" ] || fail_verify "manifest.json is missing from snapshot $SNAPSHOT_DIR"
[ -f "$DUMP_FILE" ] || fail_verify "database.dump is missing from snapshot $SNAPSHOT_DIR"

# Validate manifest metadata, dump checksum/size and attachment counts before
# spending time on a restore.
CURRENT_STAGE="preflight"
if ! PREFLIGHT_SUMMARY="$("$PYTHON_BIN" - "$SNAPSHOT_DIR" <<'PY'
import hashlib
import json
import os
import stat
import sys

snapshot = sys.argv[1]
manifest_path = os.path.join(snapshot, "manifest.json")
dump_path = os.path.join(snapshot, "database.dump")
try:
    with open(manifest_path, "r", encoding="utf-8") as handle:
        manifest = json.load(handle)
except Exception as exc:
    print("cannot read manifest.json (%s)" % type(exc).__name__, file=sys.stderr)
    sys.exit(1)
if not isinstance(manifest, dict):
    print("manifest.json is not a JSON object", file=sys.stderr)
    sys.exit(1)
if manifest.get("schema") != "otakuneko.cloud.backup/v1":
    print("manifest schema is not otakuneko.cloud.backup/v1", file=sys.stderr)
    sys.exit(1)
if manifest.get("status") != "complete":
    print("manifest status is not complete", file=sys.stderr)
    sys.exit(1)
if manifest.get("timestamp") != os.path.basename(os.path.normpath(snapshot)):
    print("manifest timestamp does not match snapshot directory name", file=sys.stderr)
    sys.exit(1)
database = manifest.get("database")
if not isinstance(database, dict):
    print("manifest database section is missing", file=sys.stderr)
    sys.exit(1)
expected_sha = database.get("sha256")
expected_bytes = database.get("bytes")
if not isinstance(expected_sha, str) or len(expected_sha) != 64 or not isinstance(expected_bytes, int) or expected_bytes <= 0:
    print("manifest dump checksum/size is malformed", file=sys.stderr)
    sys.exit(1)
if database.get("format") != "pg_dump -Fc":
    print("manifest dump format is not pg_dump -Fc", file=sys.stderr)
    sys.exit(1)
try:
    actual_bytes = os.path.getsize(dump_path)
    digest = hashlib.sha256()
    with open(dump_path, "rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
except OSError as exc:
    print("cannot read database.dump (%s)" % type(exc).__name__, file=sys.stderr)
    sys.exit(1)
if actual_bytes != expected_bytes:
    print("database.dump size %d differs from manifest %d" % (actual_bytes, expected_bytes), file=sys.stderr)
    sys.exit(1)
if digest.hexdigest() != expected_sha:
    print("database.dump sha256 differs from manifest", file=sys.stderr)
    sys.exit(1)

attachments = manifest.get("attachments")
if not isinstance(attachments, dict):
    print("manifest attachments section is missing", file=sys.stderr)
    sys.exit(1)
expected_files = attachments.get("file_count")
expected_att_bytes = attachments.get("total_bytes")
if not isinstance(expected_files, int) or expected_files < 0 or not isinstance(expected_att_bytes, int) or expected_att_bytes < 0:
    print("manifest attachments counts are malformed", file=sys.stderr)
    sys.exit(1)
att_dir = os.path.join(snapshot, str(attachments.get("path") or "attachments"))
actual_files = 0
actual_att_bytes = 0
if os.path.isdir(att_dir):
    for root, _dirs, files in os.walk(att_dir, followlinks=False):
        for name in files:
            full = os.path.join(root, name)
            try:
                info = os.lstat(full)
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):
                actual_files += 1
                actual_att_bytes += info.st_size
elif expected_files or expected_att_bytes:
    print("attachments directory is missing from snapshot", file=sys.stderr)
    sys.exit(1)
if actual_files != expected_files or actual_att_bytes != expected_att_bytes:
    print(
        "attachments tree (%d files, %d bytes) differs from manifest (%d files, %d bytes)"
        % (actual_files, actual_att_bytes, expected_files, expected_att_bytes),
        file=sys.stderr,
    )
    sys.exit(1)
tables = database.get("tables")
migrations = database.get("schema_migrations")
if not isinstance(tables, dict) or not tables or not isinstance(migrations, dict):
    print("manifest lacks table counts or migration evidence", file=sys.stderr)
    sys.exit(1)
print(
    "manifest ok: dump_bytes=%d dump_sha256=%s tables=%d attachment_files=%d attachment_bytes=%d"
    % (actual_bytes, expected_sha[:12], len(tables), actual_files, actual_att_bytes)
)
PY
)"; then
    fail_verify "snapshot preflight failed for $SNAPSHOT_TS (manifest/checksum/attachments mismatch)"
fi

log_info "restore verification started: snapshot=$SNAPSHOT_TS snapshot_dir=$SNAPSHOT_DIR"
log_info "$PREFLIGHT_SUMMARY"

# ---------------------------------------------------------------------------
# Restore dump into an isolated temporary postgres:16-alpine and collect facts
# ---------------------------------------------------------------------------
CURRENT_STAGE="restore"
log_info "stage=restore: restoring dump into isolated temporary postgres:16-alpine (no host port)"
if ! bash "$SCRIPT_DIR/lib/db_checks.sh" collect-facts --dump "$DUMP_FILE" > "$FACTS_FILE" 2> "$RUN_STDERR"; then
    detail="$(tail -n 15 "$RUN_STDERR" 2>/dev/null | tr '\n' ' ' | cut -c1-500)"
    fail_verify "pg_restore into isolated temporary postgres:16-alpine failed: $detail"
fi

# ---------------------------------------------------------------------------
# Validate restored database against manifest and ledger invariants
# ---------------------------------------------------------------------------
CURRENT_STAGE="validate"
log_info "stage=validate: comparing restored schema, counts, foreign keys and trial ledger against manifest"
set +e
bash "$SCRIPT_DIR/lib/db_checks.sh" validate-facts --facts "$FACTS_FILE" --manifest "$MANIFEST_FILE" --mode restore --dump "$DUMP_FILE" > "$VALIDATION_OUT" 2> "$RUN_STDERR"
VALIDATE_RC=$?
set -e

if [ "$VALIDATE_RC" -eq 0 ] && [ -s "$VALIDATION_OUT" ]; then
    if ! mkdir -p "$REPORT_DIR" || ! cp "$VALIDATION_OUT" "$REPORT_FILE"; then
        fail_verify "cannot write verification report under $REPORT_DIR"
    fi
    CHECK_COUNT="$("$PYTHON_BIN" - "$REPORT_FILE" <<'PY'
import json
import sys

with open(sys.argv[1], "r", encoding="utf-8") as handle:
    report = json.load(handle)
print(len(report.get("checks") or []))
PY
)" || CHECK_COUNT="unknown"
    VERIFY_PASSED=1
    SUCCESS_MESSAGE="snapshot $SNAPSHOT_TS restored and verified: $CHECK_COUNT checks passed; report=$REPORT_FILE"
    exit 0
fi

# Failure path: keep the machine-readable report when available and print it.
if [ -s "$VALIDATION_OUT" ]; then
    mkdir -p "$REPORT_DIR" 2>/dev/null || true
    cp "$VALIDATION_OUT" "$REPORT_FILE" 2>/dev/null || true
    cat "$VALIDATION_OUT" >&2 || true
    FAILED_LIST="$("$PYTHON_BIN" - "$VALIDATION_OUT" <<'PY'
import json
import sys

try:
    with open(sys.argv[1], "r", encoding="utf-8") as handle:
        report = json.load(handle)
    failed = report.get("failed_checks") or []
    print(", ".join(str(item) for item in failed) if failed else "unknown")
except Exception:
    print("unknown")
PY
)" || FAILED_LIST="unknown"
    if [ "$VALIDATE_RC" -eq 1 ]; then
        fail_verify "integrity checks failed for snapshot $SNAPSHOT_TS: $FAILED_LIST; report=$REPORT_FILE"
    fi
    detail="$(tail -n 10 "$RUN_STDERR" 2>/dev/null | tr '\n' ' ' | cut -c1-500)"
    fail_verify "validation error for snapshot $SNAPSHOT_TS (exit $VALIDATE_RC): $detail"
fi
detail="$(tail -n 10 "$RUN_STDERR" 2>/dev/null | tr '\n' ' ' | cut -c1-500)"
fail_verify "validation error for snapshot $SNAPSHOT_TS (exit $VALIDATE_RC): $detail"
