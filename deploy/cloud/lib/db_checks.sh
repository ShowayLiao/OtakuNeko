#!/usr/bin/env bash
# OtakuNeko Cloud PostgreSQL integrity helpers (RFC-06 4.2 / 5.1).
#
# Sourced or executed directly.  Subcommands:
#   collect-facts  --dump FILE [--image IMAGE]
#       Restore a pg_dump -Fc file into an isolated temporary postgres:16-alpine
#       container (no published host port, --network none, tmpfs data dir),
#       print JSON facts to stdout and remove the container again.
#   validate-facts --facts FILE [--manifest FILE] [--mode restore|live]
#                  [--dump FILE] [--output FILE]
#       Pure comparison/check step.  "restore" mode compares restored facts
#       with the backup manifest and evaluates all invariants; "live" mode
#       evaluates invariants only (for read-only post-rollback verification).
#       Exit 0 = all checks passed, 1 = invariant/mismatch failure.
#   live           --compose-file FILE --env-file FILE [--project-name NAME]
#                  [--postgres-service postgres] [--output FILE]
#       Run the same checks read-only against the running compose "postgres"
#       service.  Intended for rollback verification hooks.
#
# All commands emit JSON on stdout (logs/errors on stderr).  Python 3.8+ and
# Docker are required.  The module never prints .env contents, DSNs or
# passwords; docker errors are limited to the tail of stderr produced by
# docker/pg_restore.
set -euo pipefail

PYTHON_BIN="${PYTHON_BIN:-python3}"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
    echo "db_checks.sh: python3 is required (set PYTHON_BIN to override)" >&2
    exit 2
fi

exec "$PYTHON_BIN" - "$@" <<'PY'
"""PostgreSQL facts collection and integrity validation for OtakuNeko Cloud."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

FACTS_SCHEMA = "otakuneko.cloud.db-facts/v1"
REPORT_SCHEMA = "otakuneko.cloud.db-checks/v1"
MANIFEST_SCHEMA = "otakuneko.cloud.backup/v1"
DEFAULT_IMAGE = "postgres:16-alpine"
STARTUP_TIMEOUT_SECONDS = float(
    os.environ.get("OTAKUNEKO_VERIFY_STARTUP_TIMEOUT_SECONDS", "120") or "120"
)
MANAGED_SCHEMAS = ("public", "harness_journal", "harness_transcript", "harness_host")
# (schema, table, has "name" column)
MIGRATION_TABLES = (
    ("public", "schema_migrations", True),
    ("harness_journal", "schema_migrations", False),
    ("harness_transcript", "schema_migrations", False),
    ("harness_host", "catalog_schema_migrations", False),
    ("harness_host", "assist_schema_migrations", False),
)
TRIAL_TABLES = (
    "public.trial_accounts",
    "public.trial_ledger_entries",
    "public.trial_global_control",
)
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class CheckError(RuntimeError):
    """Operational failure while starting Docker, restoring or querying."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _tail(text: Optional[str], limit: int = 1200) -> str:
    cleaned = (text or "").strip()
    if len(cleaned) <= limit:
        return cleaned
    return "..." + cleaned[-limit:]


def _decode(data: Any) -> str:
    if data is None:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return str(data)


def _run(args: List[str], *, input_file: Any = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            args,
            stdin=input_file,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
    except FileNotFoundError:
        raise CheckError("docker executable not found") from None
    except OSError as exc:
        raise CheckError("cannot execute docker (%s)" % type(exc).__name__) from None


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _valid_identifier(name: str) -> bool:
    return bool(re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name))


class TempPsql:
    def __init__(self, container: str) -> None:
        self.container = container

    def query(self, sql: str) -> str:
        result = _run(
            [
                "docker",
                "exec",
                "-i",
                self.container,
                "psql",
                "-X",
                "-q",
                "-v",
                "ON_ERROR_STOP=1",
                "-U",
                "verify",
                "-d",
                "verify",
                "-At",
                "-c",
                sql,
            ]
        )
        if result.returncode != 0:
            raise CheckError(
                "temporary PostgreSQL query failed: " + _tail(_decode(result.stderr), 600)
            )
        return _decode(result.stdout)


class LivePsql:
    """Read-only psql runner for the running compose postgres service."""

    def __init__(
        self,
        compose_file: str,
        env_file: str,
        project_name: Optional[str],
        service: str,
    ) -> None:
        self.prefix = ["docker", "compose", "--env-file", env_file, "-f", compose_file]
        if project_name:
            self.prefix = self.prefix + ["-p", project_name]
        self.service = service

    def query(self, sql: str) -> str:
        # The inner shell resolves credentials from the postgres container's own
        # environment; no host-side env parsing is required.
        script = (
            'exec psql -X -q -v ON_ERROR_STOP=1 -U "${POSTGRES_USER:-postgres}" '
            '-d "${POSTGRES_DB:-${POSTGRES_USER:-postgres}}" -At -c "$1"'
        )
        args = self.prefix + [
            "exec",
            "-T",
            "-e",
            "PGOPTIONS=-c default_transaction_read_only=on",
            self.service,
            "sh",
            "-c",
            script,
            "sh",
            sql,
        ]
        result = _run(args)
        if result.returncode != 0:
            raise CheckError("live PostgreSQL query failed: " + _tail(_decode(result.stderr), 600))
        return _decode(result.stdout)


class TempPostgres:
    """Isolated, port-less postgres:16-alpine container with a restored dump."""

    def __init__(
        self,
        dump_file: str,
        image: str = DEFAULT_IMAGE,
        startup_timeout: float = STARTUP_TIMEOUT_SECONDS,
    ) -> None:
        self.dump_file = dump_file
        self.image = image
        self.startup_timeout = startup_timeout
        compact = _utc_now().strftime("%Y%m%dT%H%M%SZ")
        self.name = "otakuneko-restore-check-%s-%d-%s" % (
            compact,
            os.getpid(),
            secrets.token_hex(3),
        )
        self.created = False
        self.runner = TempPsql(self.name)

    def _cleanup(self) -> None:
        _run(["docker", "rm", "-f", self.name])

    def __enter__(self) -> "TempPostgres":
        try:
            if not os.path.isfile(self.dump_file):
                raise CheckError("dump file does not exist")
            result = _run(
                [
                    "docker",
                    "run",
                    "-d",
                    "--rm",
                    "--name",
                    self.name,
                    "--network",
                    "none",
                    "--tmpfs",
                    "/var/lib/postgresql/data:rw",
                    "-e",
                    "POSTGRES_HOST_AUTH_METHOD=trust",
                    "-e",
                    "POSTGRES_USER=verify",
                    "-e",
                    "POSTGRES_PASSWORD=unused-local-restore-check",
                    "-e",
                    "POSTGRES_DB=verify",
                    "-e",
                    "POSTGRES_INITDB_ARGS=--no-sync",
                    self.image,
                ]
            )
            if result.returncode != 0:
                raise CheckError(
                    "failed to start temporary %s container: %s"
                    % (self.image, _tail(_decode(result.stderr), 600))
                )
            self.created = True
            deadline = time.monotonic() + self.startup_timeout
            ready = False
            last_error = "not ready"
            while time.monotonic() < deadline:
                try:
                    if self.runner.query("SELECT 1").strip() == "1":
                        # The official image briefly starts a temporary server
                        # during initdb; confirm the final server stays up.
                        time.sleep(0.4)
                        if self.runner.query("SELECT 1").strip() == "1":
                            ready = True
                            break
                except CheckError as exc:
                    last_error = str(exc)
                time.sleep(0.4)
            if not ready:
                logs = _run(["docker", "logs", "--tail", "20", self.name])
                raise CheckError(
                    "temporary PostgreSQL did not become ready: %s | %s"
                    % (last_error, _tail(_decode(logs.stderr) + _decode(logs.stdout), 500))
                )
            try:
                with open(self.dump_file, "rb") as handle:
                    restore = _run(
                        [
                            "docker",
                            "exec",
                            "-i",
                            self.name,
                            "pg_restore",
                            "-U",
                            "verify",
                            "-d",
                            "verify",
                            "--no-owner",
                            "--no-privileges",
                            "--exit-on-error",
                        ],
                        input_file=handle,
                    )
            except OSError as exc:
                raise CheckError("cannot read dump file (%s)" % type(exc).__name__) from None
            if restore.returncode != 0:
                raise CheckError(
                    "pg_restore failed (exit %s): %s"
                    % (restore.returncode, _tail(_decode(restore.stderr), 900))
                )
            return self
        except BaseException:
            self._cleanup()
            raise

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        if self.created:
            self._cleanup()
        return False


def _psql_int(psql: Any, sql: str, what: str) -> int:
    raw = psql.query(sql).strip()
    try:
        return int(raw)
    except ValueError:
        raise CheckError("unexpected %s result from PostgreSQL" % what) from None


def _psql_json(psql: Any, sql: str, what: str) -> Any:
    raw = psql.query(sql).strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        raise CheckError("unexpected %s JSON from PostgreSQL" % what) from None


def _trial_facts_sql() -> str:
    return """
WITH outstanding AS (
    SELECT user_id, sum(reserved_micro) AS reserved_sum
    FROM public.trial_ledger_entries
    WHERE status IN ('reserved', 'pending_reconciliation') AND user_id IS NOT NULL
    GROUP BY user_id
), settled AS (
    SELECT user_id, sum(coalesce(settled_micro, 0)) AS spent_sum
    FROM public.trial_ledger_entries
    WHERE status = 'settled' AND user_id IS NOT NULL
    GROUP BY user_id
), control AS (
    SELECT * FROM public.trial_global_control WHERE control_id = 'default'
), daily AS (
    SELECT coalesce(sum(l.reserved_micro), 0) AS reserved_sum
    FROM public.trial_ledger_entries l
    CROSS JOIN control c
    WHERE l.status IN ('reserved', 'pending_reconciliation')
      AND to_char(l.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD') = c.daily_date_utc
)
SELECT json_build_object(
    'present', TRUE,
    'accounts', (SELECT count(*) FROM public.trial_accounts),
    'accounts_bad_balance', (
        SELECT count(*) FROM public.trial_accounts
        WHERE spent_micro + reserved_micro > total_granted_micro
           OR spent_micro < 0 OR reserved_micro < 0 OR total_granted_micro < 0
    ),
    'accounts_reserved_mismatch', (
        SELECT count(*) FROM public.trial_accounts a
        LEFT JOIN outstanding o ON o.user_id = a.user_id
        WHERE a.reserved_micro <> coalesce(o.reserved_sum, 0)
    ),
    'accounts_spent_mismatch', (
        SELECT count(*) FROM public.trial_accounts a
        LEFT JOIN settled s ON s.user_id = a.user_id
        WHERE a.spent_micro <> coalesce(s.spent_sum, 0)
    ),
    'ledger_orphans', (
        SELECT count(*) FROM public.trial_ledger_entries l
        WHERE l.user_id IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM public.trial_accounts a WHERE a.user_id = l.user_id)
    ),
    'ledger_settled_invalid', (
        SELECT count(*) FROM public.trial_ledger_entries
        WHERE status = 'settled'
          AND (settled_micro IS NULL OR settled_micro < 0 OR settled_micro > reserved_micro)
    ),
    'ledger_non_settled_with_amount', (
        SELECT count(*) FROM public.trial_ledger_entries
        WHERE status <> 'settled' AND settled_micro IS NOT NULL
    ),
    'outstanding_total_reserved_micro', (
        SELECT coalesce(sum(reserved_micro), 0) FROM public.trial_ledger_entries
        WHERE status IN ('reserved', 'pending_reconciliation')
    ),
    'settled_total_spent_micro', (
        SELECT coalesce(sum(coalesce(settled_micro, 0)), 0) FROM public.trial_ledger_entries
        WHERE status = 'settled'
    ),
    'control_rows', (SELECT count(*) FROM control),
    'control_total_reserved_micro', (SELECT total_reserved_micro FROM control),
    'control_total_spent_micro', (SELECT total_spent_micro FROM control),
    'control_daily_date_utc', (SELECT daily_date_utc FROM control),
    'control_daily_reserved_micro', (SELECT daily_reserved_micro FROM control),
    'outstanding_today_reserved_micro', (SELECT reserved_sum FROM daily),
    'ledger_status_counts', (
        SELECT coalesce(json_object_agg(status, n), '{}'::json) FROM (
            SELECT status, count(*) AS n FROM public.trial_ledger_entries GROUP BY status
        ) status_counts
    )
)::text
""".strip()


def collect_facts(psql: Any) -> Dict[str, Any]:
    """Collect deterministic facts from a restored or live PostgreSQL database."""

    facts: Dict[str, Any] = {
        "schema": FACTS_SCHEMA,
        "collected_at": _iso(_utc_now()),
        "postgres_version": psql.query("SHOW server_version").strip(),
        "tables": {},
        "schema_migrations": {},
        "unvalidated_foreign_keys": _psql_int(
            psql,
            "SELECT count(*) FROM pg_constraint WHERE contype = 'f' AND NOT convalidated",
            "unvalidated foreign key count",
        ),
        "trial": {"present": False},
    }

    table_rows = psql.query(
        "SELECT n.nspname || '.' || c.relname "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname IN ('public', 'harness_journal', 'harness_transcript', 'harness_host') "
        "AND c.relkind IN ('r', 'p') AND NOT c.relispartition ORDER BY 1"
    ).splitlines()
    table_keys: List[Tuple[str, str]] = []
    for raw_key in table_rows:
        key = raw_key.strip()
        if not key:
            continue
        schema, _, table = key.partition(".")
        if not _valid_identifier(schema) or not _valid_identifier(table):
            raise CheckError("unsupported table identifier encountered while collecting facts")
        table_keys.append((schema, table))
    if table_keys:
        parts = []
        for schema, table in table_keys:
            key = "%s.%s" % (schema, table)
            parts.append(
                "SELECT %s AS tbl, count(*) AS cnt FROM %s.%s"
                % (_sql_literal(key), _quote_ident(schema), _quote_ident(table))
            )
        count_sql = (
            "SELECT coalesce(json_object_agg(tbl, cnt), '{}'::json)::text FROM ("
            + " UNION ALL ".join(parts)
            + ") AS counted"
        )
        counted = _psql_json(psql, count_sql, "table counts")
        if not isinstance(counted, dict):
            raise CheckError("unexpected table counts result from PostgreSQL")
        facts["tables"] = {str(k): int(v) for k, v in counted.items()}

    for schema, table, has_name in MIGRATION_TABLES:
        key = "%s.%s" % (schema, table)
        exists = psql.query("SELECT to_regclass(%s) IS NOT NULL" % _sql_literal(key)).strip()
        if exists != "t":
            continue
        if has_name:
            sql = (
                "SELECT coalesce(json_agg(json_build_object("
                "'version', version, 'name', name, 'checksum', checksum) ORDER BY version), "
                "'[]'::json)::text FROM %s.%s" % (_quote_ident(schema), _quote_ident(table))
            )
        else:
            sql = (
                "SELECT coalesce(json_agg(json_build_object("
                "'version', version, 'checksum', checksum) ORDER BY version), "
                "'[]'::json)::text FROM %s.%s" % (_quote_ident(schema), _quote_ident(table))
            )
        rows = _psql_json(psql, sql, "schema migrations " + key)
        facts["schema_migrations"][key] = rows if isinstance(rows, list) else []

    trial_exists = True
    for key in TRIAL_TABLES:
        if psql.query("SELECT to_regclass(%s) IS NOT NULL" % _sql_literal(key)).strip() != "t":
            trial_exists = False
            break
    if trial_exists:
        trial = _psql_json(psql, _trial_facts_sql(), "trial ledger facts")
        if isinstance(trial, dict):
            trial["present"] = True
            facts["trial"] = trial
    return facts


def _int_or_none(value: Any) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _short(value: Any, limit: int = 140) -> str:
    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, sort_keys=True, separators=(",", ":"))
        except (TypeError, ValueError):
            text = repr(value)
    if len(text) > limit:
        return text[: limit - 3] + "..."
    return text


def _diff_maps(expected: Any, actual: Any, limit: int = 8) -> str:
    if not isinstance(expected, dict) or not isinstance(actual, dict):
        return "expected and actual must both be objects"
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    changed = sorted(k for k in set(expected) & set(actual) if expected[k] != actual[k])
    parts: List[str] = []
    if missing:
        parts.append("missing=" + ",".join(str(k) for k in missing[:limit]))
    if extra:
        parts.append("unexpected=" + ",".join(str(k) for k in extra[:limit]))
    if changed:
        shown = [
            "%s(manifest=%s, restored=%s)"
            % (k, _short(expected[k], 80), _short(actual[k], 80))
            for k in changed[:limit]
        ]
        parts.append("changed=" + "; ".join(shown))
    if (len(missing) + len(extra) + len(changed)) > limit:
        parts.append("...")
    return "; ".join(parts)


def _file_sha256(path: str) -> Tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def validate_facts(
    facts: Any,
    *,
    manifest: Any = None,
    mode: str = "restore",
    dump_path: Optional[str] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Compare facts against invariants (and the manifest in restore mode)."""

    if mode not in ("restore", "live"):
        raise ValueError("mode must be restore or live")
    checks: List[Dict[str, Any]] = []

    def add(check_id: str, ok: bool, detail: str) -> None:
        checks.append({"id": check_id, "ok": bool(ok), "detail": detail})

    facts_obj: Dict[str, Any] = facts if isinstance(facts, dict) else {}
    add(
        "facts_format",
        facts_obj.get("schema") == FACTS_SCHEMA,
        "facts schema=%s" % _short(facts_obj.get("schema")),
    )

    unvalidated = _int_or_none(facts_obj.get("unvalidated_foreign_keys"))
    add(
        "foreign_keys_validated",
        unvalidated == 0,
        "unvalidated foreign key constraints=%s (expected 0)" % _short(unvalidated),
    )

    migrations = facts_obj.get("schema_migrations")
    migrations_obj: Dict[str, Any] = migrations if isinstance(migrations, dict) else {}
    public_rows = migrations_obj.get("public.schema_migrations")
    add(
        "schema_migrations_present",
        isinstance(public_rows, list) and len(public_rows) > 0,
        "public.schema_migrations rows=%s"
        % (len(public_rows) if isinstance(public_rows, list) else "missing"),
    )
    for key in sorted(migrations_obj):
        rows = migrations_obj[key]
        ok = isinstance(rows, list) and len(rows) > 0
        problems: List[str] = []
        versions: List[int] = []
        if isinstance(rows, list):
            for row in rows:
                if not isinstance(row, dict):
                    ok = False
                    problems.append("row not object")
                    continue
                version = row.get("version")
                checksum = row.get("checksum")
                if isinstance(version, bool) or not isinstance(version, int):
                    ok = False
                    problems.append("bad version")
                    continue
                versions.append(version)
                if not isinstance(checksum, str) or not _HEX64.match(checksum):
                    ok = False
                    problems.append("bad checksum at version %s" % version)
                if key == "public.schema_migrations" and (
                    not isinstance(row.get("name"), str) or not str(row.get("name")).strip()
                ):
                    ok = False
                    problems.append("missing migration name at version %s" % version)
            if sorted(versions) != list(range(1, len(versions) + 1)):
                ok = False
                problems.append("versions are not contiguous from 1")
        else:
            problems.append("rows are not a list")
        if not rows:
            problems.append("no migration rows")
        detail = (
            "%s: %d migration(s), versions 1..%d, checksums valid"
            % (key, len(versions), len(versions))
            if ok
            else "%s invalid: %s" % (key, "; ".join(problems[:4]))
        )
        add("migrations." + key, ok, detail)

    trial = facts_obj.get("trial")
    trial_obj: Dict[str, Any] = trial if isinstance(trial, dict) else {}
    trial_present = trial_obj.get("present") is True
    add(
        "trial_present",
        trial_present,
        "trial tables present" if trial_present else "trial ledger tables are missing from the database",
    )

    def num(key: str) -> Optional[int]:
        return _int_or_none(trial_obj.get(key))

    if trial_present:
        bad = num("accounts_bad_balance")
        add(
            "trial_accounts_balance",
            bad == 0,
            "accounts=%s, rows violating spent+reserved<=granted=%s"
            % (_short(num("accounts")), _short(bad)),
        )
        mismatch = num("accounts_reserved_mismatch")
        add(
            "trial_account_reserved_consistency",
            mismatch == 0,
            "accounts whose reserved_micro differs from outstanding ledger reservations=%s"
            % _short(mismatch),
        )
        mismatch = num("accounts_spent_mismatch")
        add(
            "trial_account_spent_consistency",
            mismatch == 0,
            "accounts whose spent_micro differs from settled ledger entries=%s"
            % _short(mismatch),
        )
        orphans = num("ledger_orphans")
        invalid_settled = num("ledger_settled_invalid")
        non_settled_amount = num("ledger_non_settled_with_amount")
        add(
            "trial_ledger_integrity",
            orphans == 0 and invalid_settled == 0 and non_settled_amount == 0,
            "orphan ledger rows=%s, invalid settled rows=%s, non-settled rows with settled_micro=%s"
            % (_short(orphans), _short(invalid_settled), _short(non_settled_amount)),
        )
        rows = num("control_rows")
        control_reserved = num("control_total_reserved_micro")
        ledger_reserved = num("outstanding_total_reserved_micro")
        add(
            "trial_control_total_reserved",
            rows == 1 and control_reserved is not None and control_reserved == ledger_reserved,
            "trial_global_control rows=%s, control.total_reserved_micro=%s, outstanding ledger reservations=%s"
            % (_short(rows), _short(control_reserved), _short(ledger_reserved)),
        )
        control_spent = num("control_total_spent_micro")
        ledger_spent = num("settled_total_spent_micro")
        add(
            "trial_control_total_spent",
            rows == 1 and control_spent is not None and control_spent == ledger_spent,
            "trial_global_control rows=%s, control.total_spent_micro=%s, settled ledger spend=%s"
            % (_short(rows), _short(control_spent), _short(ledger_spent)),
        )
        daily_reserved = num("control_daily_reserved_micro")
        today_reserved = num("outstanding_today_reserved_micro")
        add(
            "trial_control_daily_reserved",
            rows == 1 and daily_reserved is not None and daily_reserved == today_reserved,
            "trial_global_control rows=%s, control.daily_reserved_micro=%s, today's outstanding ledger reservations=%s"
            % (_short(rows), _short(daily_reserved), _short(today_reserved)),
        )
    else:
        for check_id in (
            "trial_accounts_balance",
            "trial_account_reserved_consistency",
            "trial_account_spent_consistency",
            "trial_ledger_integrity",
            "trial_control_total_reserved",
            "trial_control_total_spent",
            "trial_control_daily_reserved",
        ):
            add(check_id, False, "trial ledger tables are missing from the database")

    if mode == "restore":
        manifest_obj: Dict[str, Any] = manifest if isinstance(manifest, dict) else {}
        add(
            "manifest_status",
            manifest_obj.get("status") == "complete",
            "backup manifest status=%s" % _short(manifest_obj.get("status")),
        )
        database = manifest_obj.get("database")
        database_obj: Dict[str, Any] = database if isinstance(database, dict) else {}
        expected_sha = database_obj.get("sha256")
        expected_bytes = database_obj.get("bytes")
        expected_tables = database_obj.get("tables")
        expected_migrations = database_obj.get("schema_migrations")
        format_ok = (
            manifest_obj.get("schema") == MANIFEST_SCHEMA
            and isinstance(expected_sha, str)
            and _HEX64.match(expected_sha) is not None
            and isinstance(expected_bytes, int)
            and not isinstance(expected_bytes, bool)
            and expected_bytes > 0
            and isinstance(expected_tables, dict)
            and len(expected_tables) > 0
            and isinstance(expected_migrations, dict)
            and len(expected_migrations) > 0
            and isinstance(database_obj.get("trial"), dict)
        )
        add(
            "manifest_format",
            format_ok,
            "backup manifest has dump checksum/size, table counts, migrations and trial facts"
            if format_ok
            else "backup manifest is missing required database evidence",
        )
        if dump_path is not None:
            try:
                actual_sha, actual_bytes = _file_sha256(dump_path)
                checksum_ok = (
                    format_ok and actual_sha == expected_sha and actual_bytes == expected_bytes
                )
                detail = (
                    "dump sha256 and byte size match manifest"
                    if checksum_ok
                    else "dump sha256/bytes differ from manifest (actual bytes=%s)" % actual_bytes
                )
            except OSError as exc:
                checksum_ok = False
                detail = "cannot read dump file (%s)" % type(exc).__name__
            add("dump_checksum", checksum_ok, detail)

        actual_tables = facts_obj.get("tables")
        actual_tables_obj: Dict[str, Any] = actual_tables if isinstance(actual_tables, dict) else {}
        tables_ok = (
            isinstance(expected_tables, dict)
            and len(expected_tables) > 0
            and expected_tables == actual_tables_obj
        )
        add(
            "table_counts_match_manifest",
            tables_ok,
            "%d restored table counts equal manifest" % len(actual_tables_obj)
            if tables_ok
            else "table counts differ: " + _diff_maps(expected_tables, actual_tables_obj),
        )

        migrations_ok = (
            isinstance(expected_migrations, dict)
            and len(expected_migrations) > 0
            and expected_migrations == migrations_obj
        )
        add(
            "schema_migrations_match_manifest",
            migrations_ok,
            "%d migration table(s) equal manifest" % len(migrations_obj)
            if migrations_ok
            else "schema migrations differ: " + _diff_maps(expected_migrations, migrations_obj),
        )

        expected_trial = database_obj.get("trial")
        trial_match = isinstance(expected_trial, dict) and expected_trial == trial_obj
        add(
            "trial_facts_match_manifest",
            trial_match,
            "trial ledger facts equal manifest"
            if trial_match
            else "trial facts differ: " + _diff_maps(expected_trial, trial_obj),
        )

    summary: Dict[str, Any] = {
        "postgres_version": facts_obj.get("postgres_version"),
        "tables_counted": len(facts_obj.get("tables") or {})
        if isinstance(facts_obj.get("tables"), dict)
        else 0,
        "migration_tables": {k: len(v) for k, v in migrations_obj.items() if isinstance(v, list)},
        "unvalidated_foreign_keys": unvalidated,
        "trial_present": trial_present,
    }
    if trial_present:
        summary["trial_accounts"] = num("accounts")
        summary["trial_ledger_status_counts"] = trial_obj.get("ledger_status_counts")

    failed = [check["id"] for check in checks if not check["ok"]]
    return {
        "schema": REPORT_SCHEMA,
        "mode": mode,
        "ok": not failed,
        "checked_at": _iso(now or _utc_now()),
        "failed_checks": failed,
        "checks": checks,
        "summary": summary,
    }


def _emit(payload: Any, path: Optional[str] = None, *, compact: bool = False) -> None:
    if compact:
        rendered = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    else:
        rendered = json.dumps(payload, ensure_ascii=True, sort_keys=True, indent=2)
    if path:
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(rendered)
            handle.write("\n")
    sys.stdout.write(rendered + "\n")


def _read_json(path: str, label: str) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except OSError as exc:
        raise ValueError("cannot read %s file (%s)" % (label, type(exc).__name__)) from None
    except json.JSONDecodeError as exc:
        raise ValueError("%s is not valid JSON (line %d, column %d)" % (label, exc.lineno, exc.colno)) from None


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="deploy/cloud/lib/db_checks.sh",
        description="OtakuNeko Cloud PostgreSQL backup facts and restore/live integrity checks.",
    )
    sub = parser.add_subparsers(dest="command")

    collect = sub.add_parser(
        "collect-facts",
        help="restore a dump into an isolated temporary postgres:16-alpine and print facts JSON",
    )
    collect.add_argument("--dump", required=True, help="pg_dump -Fc file to restore")
    collect.add_argument(
        "--image",
        default=os.environ.get("OTAKUNEKO_VERIFY_PG_IMAGE", DEFAULT_IMAGE),
        help="PostgreSQL image (default: postgres:16-alpine)",
    )

    validate = sub.add_parser(
        "validate-facts", help="compare facts JSON with a backup manifest and/or invariants"
    )
    validate.add_argument("--facts", required=True, help="facts JSON produced by collect-facts/live")
    validate.add_argument("--manifest", default=None, help="backup manifest.json (restore mode)")
    validate.add_argument("--mode", choices=("restore", "live"), default=None)
    validate.add_argument("--dump", default=None, help="optional dump file for checksum check")
    validate.add_argument("--output", default=None, help="also write the report here")

    live = sub.add_parser(
        "live", help="run the same checks read-only against the running compose postgres service"
    )
    live.add_argument("--compose-file", required=True)
    live.add_argument("--env-file", required=True)
    live.add_argument("--project-name", default=None)
    live.add_argument("--postgres-service", default="postgres")
    live.add_argument("--output", default=None)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help(sys.stderr)
        return 2
    try:
        if args.command == "collect-facts":
            try:
                with TempPostgres(args.dump, image=args.image) as postgres:
                    facts = collect_facts(postgres.runner)
            except CheckError as exc:
                sys.stderr.write("db_checks.sh: error: %s\n" % exc)
                return 1
            _emit(facts, compact=True)
            return 0

        if args.command == "validate-facts":
            mode = args.mode or ("restore" if args.manifest else "live")
            if mode == "restore" and not args.manifest:
                raise ValueError("--manifest is required in restore mode")
            facts = _read_json(args.facts, "facts")
            manifest = _read_json(args.manifest, "manifest") if args.manifest else None
            report = validate_facts(
                facts, manifest=manifest, mode=mode, dump_path=args.dump
            )
            _emit(report, args.output)
            return 0 if report["ok"] else 1

        if args.command == "live":
            if not os.path.isfile(args.compose_file):
                raise ValueError("compose file does not exist")
            if not os.path.isfile(args.env_file):
                raise ValueError("env file does not exist")
            psql = LivePsql(
                args.compose_file, args.env_file, args.project_name, args.postgres_service
            )
            try:
                facts = collect_facts(psql)
            except CheckError as exc:
                sys.stderr.write("db_checks.sh: error: %s\n" % exc)
                return 1
            report = validate_facts(facts, manifest=None, mode="live")
            _emit(report, args.output)
            return 0 if report["ok"] else 1

        parser.print_help(sys.stderr)
        return 2
    except ValueError as exc:
        sys.stderr.write("db_checks.sh: error: %s\n" % exc)
        return 2
    except OSError as exc:
        sys.stderr.write("db_checks.sh: error: %s\n" % type(exc).__name__)
        return 2


if __name__ == "__main__":
    sys.exit(main())
PY
