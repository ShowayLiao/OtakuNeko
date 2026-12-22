#!/usr/bin/env bash
# Shared shell helpers for deploy/cloud/backup.sh and deploy/cloud/verify-restore.sh.
# Source this file; do not execute it directly.  Requires GNU coreutils date
# (Linux / WSL / Git Bash) and bash 4+.

utc_now_iso() {
    date -u +%Y-%m-%dT%H:%M:%SZ
}

utc_timestamp() {
    date -u +%Y%m%dT%H%M%SZ
}

log_info() {
    printf '[%s] INFO  %s\n' "$(utc_now_iso)" "$*"
}

log_warn() {
    printf '[%s] WARN  %s\n' "$(utc_now_iso)" "$*" >&2
}

log_error() {
    printf '[%s] ERROR %s\n' "$(utc_now_iso)" "$*" >&2
}

is_nonnegative_int() {
    case "$1" in
        ''|*[!0-9]*) return 1 ;;
        *) return 0 ;;
    esac
}

is_positive_int() {
    is_nonnegative_int "$1" || return 1
    [ "$1" -gt 0 ]
}

require_command() {
    local name="$1"
    if ! command -v "$name" >/dev/null 2>&1; then
        log_error "required command not found: $name"
        return 1
    fi
}

# True only for a UTC snapshot timestamp directory name (YYYYMMDDTHHMMSSZ).
is_snapshot_timestamp() {
    timestamp_to_epoch "$1" >/dev/null 2>&1
}

# Converts YYYYMMDDTHHMMSSZ to epoch seconds.  GNU date does not accept the
# compact basic format everywhere, so expand it to extended ISO-8601 first.
timestamp_to_epoch() {
    local name="$1"
    case "$name" in
        [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z) ;;
        *) return 1 ;;
    esac
    date -u -d "${name:0:4}-${name:4:2}-${name:6:2}T${name:9:2}:${name:11:2}:${name:13:2}Z" +%s
}

epoch_to_iso() {
    date -u -d "@$1" +%Y-%m-%dT%H:%M:%SZ
}

# Cutoff instant before which timestamp-named snapshots are expired.
retention_cutoff_epoch() {
    local days="$1" now_epoch="${2:-$(date -u +%s)}"
    printf '%s\n' "$((now_epoch - days * 86400))"
}

retention_cutoff_iso() {
    local days="$1" now_epoch="${2:-$(date -u +%s)}"
    epoch_to_iso "$((now_epoch - days * 86400))"
}

# prune_snapshots <directory> <retention_days> [now_epoch]
#
# Deletes direct child directories whose name is a snapshot timestamp strictly
# older than retention_days before now_epoch.  Files, symlinks, incomplete
# directories and unrelated names are never touched.  Prints removed names.
prune_snapshots() {
    local dir="$1" days="$2" now_epoch="${3:-$(date -u +%s)}" cutoff entry name ts_epoch
    if [ ! -d "$dir" ]; then
        return 0
    fi
    if ! is_positive_int "$days"; then
        log_error "retention days must be a positive integer"
        return 1
    fi
    cutoff="$(retention_cutoff_epoch "$days" "$now_epoch")"
    for entry in "$dir"/*; do
        [ -d "$entry" ] || continue
        [ -L "$entry" ] && continue
        name="$(basename -- "$entry")"
        if ! is_snapshot_timestamp "$name"; then
            continue
        fi
        ts_epoch="$(timestamp_to_epoch "$name")" || continue
        if [ "$ts_epoch" -lt "$cutoff" ]; then
            if rm -rf -- "$entry"; then
                printf '%s\n' "$name"
            else
                log_warn "failed to prune expired snapshot $entry"
                return 1
            fi
        fi
    done
}

sha256_file() {
    local path="$1" digest
    if command -v sha256sum >/dev/null 2>&1; then
        digest="$(sha256sum -- "$path" | awk '{print $1}')"
    elif command -v shasum >/dev/null 2>&1; then
        digest="$(shasum -a 256 -- "$path" | awk '{print $1}')"
    else
        log_error "sha256sum or shasum is required"
        return 1
    fi
    printf '%s\n' "$digest"
}

file_size_bytes() {
    local path="$1"
    wc -c < "$path" | tr -d '[:space:]'
}

# Validates the 5-byte custom-format archive magic produced by "pg_dump -Fc".
is_pg_dump_file() {
    local path="$1" magic
    [ -s "$path" ] || return 1
    magic="$(head -c 5 -- "$path" 2>/dev/null || true)"
    [ "$magic" = "PGDMP" ]
}

# Absolute path without requiring the target to exist.
abspath_portable() {
    local path="$1"
    case "$path" in
        /*) printf '%s\n' "$path" ;;
        *) printf '%s/%s\n' "$(pwd -P)" "$path" ;;
    esac
}

# Returns the newest complete snapshot directory under <snapshots_dir>, or
# nothing when none exists.  A snapshot is complete when it contains a
# manifest.json with "status": "complete" (checked with python3) and a
# database.dump file.
latest_complete_snapshot() {
    local snapshots_dir="$1" candidate
    local python_bin="${PYTHON_BIN:-python3}"
    [ -d "$snapshots_dir" ] || return 0
    for candidate in $(ls -1 "$snapshots_dir" 2>/dev/null | LC_ALL=C sort -r); do
        is_snapshot_timestamp "$candidate" || continue
        if [ -f "$snapshots_dir/$candidate/manifest.json" ] && \
           [ -f "$snapshots_dir/$candidate/database.dump" ] && \
           "$python_bin" -c 'import json,sys; sys.exit(0 if json.load(open(sys.argv[1],encoding="utf-8")).get("status")=="complete" else 1)' "$snapshots_dir/$candidate/manifest.json" 2>/dev/null; then
            printf '%s\n' "$snapshots_dir/$candidate"
            return 0
        fi
    done
}
