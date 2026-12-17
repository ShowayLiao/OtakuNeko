from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT / "src"))

from otakuneko_migration.legacy_import.importer import (  # noqa: E402
    fingerprint_postgresql_snapshot,
    fingerprint_sqlite_snapshot,
    run_import,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Offline, one-time legacy snapshot importer")
    commands = parser.add_subparsers(dest="command", required=True)

    fingerprint = commands.add_parser(
        "fingerprint", help="Validate and fingerprint a source snapshot"
    )
    sources = fingerprint.add_mutually_exclusive_group(required=True)
    sources.add_argument("--source-sqlite", type=Path)
    sources.add_argument("--source-postgresql-env")

    run = commands.add_parser("run", help="Run a dry-run or approved target import")
    run.add_argument("--manifest", type=Path, required=True)
    targets = run.add_mutually_exclusive_group(required=True)
    targets.add_argument("--target-sqlite", type=Path)
    targets.add_argument("--target-postgresql-env")
    run.add_argument(
        "--staging",
        type=Path,
        default=BACKEND_ROOT / ".artifacts" / "legacy-import" / "staging.sqlite3",
    )
    run.add_argument(
        "--report",
        type=Path,
        default=BACKEND_ROOT / ".artifacts" / "legacy-import" / "report.json",
    )
    run.add_argument("--apply", action="store_true", help="Commit the reviewed batch")
    run.add_argument("--approval-ref", help="Owner approval reference recorded in the manifest")
    return parser


def main() -> int:
    args = _parser().parse_args()
    if args.command == "fingerprint":
        try:
            if args.source_sqlite:
                fingerprint = fingerprint_sqlite_snapshot(args.source_sqlite)
            else:
                dsn = os.environ.get(args.source_postgresql_env)
                if not dsn:
                    print(
                        "FAIL: source PostgreSQL DSN environment variable is unset",
                        file=sys.stderr,
                    )
                    return 2
                fingerprint = fingerprint_postgresql_snapshot(dsn)
        except ValueError as error:
            print(f"FAIL: {error}", file=sys.stderr)
            return 2
        except Exception:
            print("FAIL: could not fingerprint the source snapshot", file=sys.stderr)
            return 1
        print(fingerprint)
        return 0

    target_postgres_dsn = None
    if args.target_postgresql_env:
        target_postgres_dsn = os.environ.get(args.target_postgresql_env)
        if not target_postgres_dsn:
            print("FAIL: target PostgreSQL DSN environment variable is unset", file=sys.stderr)
            return 2
    try:
        report = run_import(
            manifest_path=args.manifest,
            target_sqlite=args.target_sqlite,
            target_postgres_dsn=target_postgres_dsn,
            staging_path=args.staging,
            report_path=args.report,
            apply=args.apply,
            approval_ref=args.approval_ref,
        )
    except ValueError as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 2
    except Exception:
        print(
            "FAIL: import transaction failed; verify the target transaction before resuming",
            file=sys.stderr,
        )
        return 1
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
