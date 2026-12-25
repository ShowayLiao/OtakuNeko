"""Operator CLI for the RFC-04 managed trial provider.

Commands are intentionally server-side only.  `mint` is fully offline and does
not open a database.  Database commands honour `OTAKUNEKO_DB_BACKEND`,
`OTAKUNEKO_SQLITE_PATH`, `OTAKUNEKO_POSTGRES_DSN`, and the optional global
`--dsn` override, then run the normal sequential migration runner.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import stat
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, TextIO

from otakuneko_infrastructure.database import PostgresDatabase, SqliteDatabase
from otakuneko_infrastructure.repository_sets import (
    PostgresRepositorySet,
    SqliteRepositorySet,
)
from otakuneko_infrastructure.trial_repository import TrialRepository
from otakuneko_services.contracts import ServiceError, utc_now
from otakuneko_services.trial import (
    AeadInviteCodeVerifier,
    TrialService,
    TrialSettings,
    load_trial_profiles_from_env,
    mint_invite_token,
    parse_invite_token_secret,
)

_MICRO_PER_CNY = Decimal(1_000_000)


def cny_to_micro(value: str | Decimal | int) -> int:
    """Convert a decimal CNY amount to integer micro-units without float math."""

    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValueError("CNY amount is not a valid decimal number") from None
    if not amount.is_finite() or amount < 0:
        raise ValueError("CNY amount must be a non-negative finite number")
    micro = amount * _MICRO_PER_CNY
    if micro != micro.to_integral_value():
        raise ValueError("CNY amount has more than 6 decimal places")
    return int(micro)


def mint_invite_batch(
    secret: str | bytes,
    *,
    batch: str,
    count: int,
    profile: str,
    budget_micro: int,
    expires_at: int | None = None,
) -> list[dict[str, Any]]:
    """Mint `count` offline invite tokens with deterministic cids.

    Cids are `<batch>_0001` ... `<batch>_<count>`; token ciphertexts use fresh
    random nonces.  No database connection or profile key is required.
    """

    key = parse_invite_token_secret(secret)
    if not isinstance(batch, str) or not batch.strip():
        raise ValueError("batch id must be a non-empty string")
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise ValueError("count must be a positive integer")
    if not isinstance(profile, str) or not profile.strip():
        raise ValueError("profile must be a non-empty string")
    if isinstance(budget_micro, bool) or not isinstance(budget_micro, int) or budget_micro <= 0:
        raise ValueError("budget_micro must be a positive integer")
    if expires_at is not None and (
        isinstance(expires_at, bool) or not isinstance(expires_at, int) or expires_at <= 0
    ):
        raise ValueError("expires_at must be a positive integer timestamp")
    codes: list[dict[str, Any]] = []
    for index in range(1, count + 1):
        cid = f"{batch}_{index:04d}"
        token = mint_invite_token(
            key,
            cid=cid,
            profile=profile,
            budget_micro=budget_micro,
            exp=expires_at,
        )
        codes.append(
            {
                "cid": cid,
                "token": token,
                "profile": profile,
                "budget_micro": budget_micro,
                "expires_at": expires_at,
            }
        )
    return codes


def _utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def _resolve_database(env: Mapping[str, str], dsn: str | None) -> Any:
    if dsn is not None:
        if not isinstance(dsn, str) or not dsn.strip():
            raise ValueError("--dsn must not be empty")
        if dsn.startswith("sqlite:///"):
            return SqliteDatabase(dsn[len("sqlite:///") :])
        if dsn.startswith("sqlite:"):
            return SqliteDatabase(dsn[len("sqlite:") :])
        return PostgresDatabase(dsn)
    backend = (env.get("OTAKUNEKO_DB_BACKEND") or "").strip().lower()
    if backend == "sqlite":
        path = env.get("OTAKUNEKO_SQLITE_PATH")
        if path is None or not path.strip():
            raise ValueError("OTAKUNEKO_SQLITE_PATH is required for sqlite backend")
        return SqliteDatabase(path)
    if backend in {"postgresql", "postgres"}:
        pg_dsn = env.get("OTAKUNEKO_POSTGRES_DSN")
        if pg_dsn is None or not pg_dsn.strip():
            raise ValueError("OTAKUNEKO_POSTGRES_DSN is required for postgresql backend")
        return PostgresDatabase(pg_dsn)
    raise ValueError("OTAKUNEKO_DB_BACKEND must be sqlite or postgresql")


def _env_enabled(env: Mapping[str, str], profiles_present: bool, secret: str | None) -> bool:
    raw = env.get("OTAKUNEKO_TRIAL_ENABLED")
    if raw is not None:
        return raw.strip().lower() in {"1", "true", "yes", "on"}
    server_mode = env.get("OTAKUNEKO_DEPLOYMENT_MODE", "local_single_user").strip()
    return server_mode == "server_multi_user" and profiles_present and bool(secret)


def _load_service(
    env: Mapping[str, str],
    *,
    dsn: str | None,
    now: datetime | None,
) -> tuple[TrialService, Any]:
    clock = utc_now if now is None else (lambda: now)
    database = _resolve_database(env, dsn)
    if database.dialect == "postgresql":
        repositories: Any = PostgresRepositorySet(database)
    else:
        repositories = SqliteRepositorySet(database)
    repositories.migrate()

    raw_profiles = env.get("OTAKUNEKO_TRIAL_PROFILES_JSON")
    profiles_present = bool(raw_profiles and raw_profiles.strip())
    profiles = load_trial_profiles_from_env(env) if profiles_present else {}

    raw_max_codes = env.get("OTAKUNEKO_TRIAL_MAX_CODES_PER_USER", "1")
    try:
        max_codes = int(raw_max_codes)
    except ValueError:
        raise ValueError(
            "OTAKUNEKO_TRIAL_MAX_CODES_PER_USER must be a non-negative integer"
        ) from None
    settings = TrialSettings(max_codes_per_user=max_codes)

    secret = env.get("OTAKUNEKO_INVITE_TOKEN_SECRET")
    verifier = AeadInviteCodeVerifier(secret, now=clock) if secret else None
    service = TrialService(
        repositories,
        TrialRepository,
        verifier=verifier,
        profiles=profiles,
        settings=settings,
        enabled=_env_enabled(env, profiles_present, secret),
        now=clock,
    )
    return service, database


def _close_database(database: Any) -> None:
    close = getattr(database, "close", None)
    if callable(close):
        close()


def _format_micro_cny(micro: int) -> str:
    amount = (Decimal(micro) / _MICRO_PER_CNY).normalize()
    text = format(amount, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _write_sensitive_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    if os.name != "nt":
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)


def _render_distribution_csv(result: Mapping[str, Any], channel: str | None) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(
        [
            "cid",
            "code",
            "batch",
            "profile",
            "budget_cny",
            "expires_at",
            "recipient",
            "channel",
            "notes",
        ]
    )
    budget_cny = _format_micro_cny(int(result["budget_micro"]))
    batch = str(result["batch"])
    profile = str(result["profile"])
    expires_at = "" if result.get("expires_at") is None else str(result["expires_at"])
    channel_value = channel or ""
    for item in result["codes"]:
        writer.writerow(
            [
                item["cid"],
                item["code"],
                batch,
                profile,
                budget_cny,
                expires_at,
                "",
                channel_value,
                "",
            ]
        )
    return buffer.getvalue()


def _add_dsn_alias(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--dsn", default=argparse.SUPPRESS, help=argparse.SUPPRESS)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="otakuneko-trial-admin",
        description="RFC-04 managed trial provider operator CLI",
    )
    parser.add_argument("--dsn", default=None, help="PostgreSQL DSN override (or sqlite:///path)")
    subparsers = parser.add_subparsers(dest="command", required=True)

    mint = subparsers.add_parser("mint", help="offline mint otk1 invite tokens")
    _add_dsn_alias(mint)
    mint.add_argument("--batch", required=True)
    mint.add_argument("--count", required=True, type=int)
    budget = mint.add_mutually_exclusive_group(required=True)
    budget.add_argument("--budget-cny")
    budget.add_argument("--budget-micro", type=int)
    mint.add_argument("--profile", required=True)
    mint.add_argument("--expires-days", type=int, default=None)
    mint.add_argument("--out", default=None, help="optional JSON manifest path")

    issue = subparsers.add_parser(
        "issue",
        help="issue stateful short invite codes (NEKO-XXXX-XXXX) and persist keyed hashes",
    )
    _add_dsn_alias(issue)
    batch_group = issue.add_mutually_exclusive_group(required=True)
    batch_group.add_argument("--batch", help="explicit unique batch id (e.g. wx_20261224_01)")
    batch_group.add_argument(
        "--channel",
        help="channel name to auto-allocate <channel>_<YYYYMMDD>_<NN> batch id",
    )
    issue.add_argument("--count", required=True, type=int)
    issue_budget = issue.add_mutually_exclusive_group(required=True)
    issue_budget.add_argument("--budget-cny")
    issue_budget.add_argument("--budget-micro", type=int)
    issue.add_argument("--profile", required=True)
    issue.add_argument("--expires-days", type=int, default=None)
    issue.add_argument(
        "--allow-unconfigured-profile",
        action="store_true",
        help="allow issuing for a profile not present in OTAKUNEKO_TRIAL_PROFILES_JSON",
    )
    issue.add_argument("--out", default=None, help="optional JSON manifest path (keep secret)")
    issue.add_argument(
        "--csv",
        default=None,
        help="optional CSV distribution ledger path with recipient/notes columns (keep secret)",
    )
    issue.add_argument("--json", action="store_true", help="emit JSON result on stdout")

    batches = subparsers.add_parser(
        "batches",
        help="list aggregate status for issued short-code batches (no secrets)",
    )
    _add_dsn_alias(batches)
    batches.add_argument("--batch", default=None, help="optional batch id filter")

    revoke = subparsers.add_parser("revoke", help="revoke invite code ids or a batch prefix")
    _add_dsn_alias(revoke)
    revoke.add_argument("--code-id", action="append", default=[])
    revoke.add_argument("--batch", default=None)
    revoke.add_argument("--reason", default=None)

    pause = subparsers.add_parser("pause", help="pause managed trial calls")
    _add_dsn_alias(pause)
    resume = subparsers.add_parser("resume", help="resume managed trial calls")
    _add_dsn_alias(resume)

    set_budget = subparsers.add_parser("set-budget", help="set global total and daily budgets")
    _add_dsn_alias(set_budget)
    total_group = set_budget.add_mutually_exclusive_group(required=True)
    total_group.add_argument("--total-cny")
    total_group.add_argument("--total-micro", type=int)
    daily_group = set_budget.add_mutually_exclusive_group(required=True)
    daily_group.add_argument("--daily-cny")
    daily_group.add_argument("--daily-micro", type=int)

    reconcile = subparsers.add_parser("reconcile", help="reconcile a pending ledger entry")
    _add_dsn_alias(reconcile)
    reconcile.add_argument("--ledger-id", required=True)
    reconcile.add_argument("--action", choices=("settle", "release"), required=True)
    reconcile.add_argument("--actual-micro", type=int, default=None)

    ban = subparsers.add_parser("ban", help="ban a user or the user bound to a code")
    _add_dsn_alias(ban)
    ban.add_argument("--user-id", default=None)
    ban.add_argument("--code-id", default=None)
    ban.add_argument("--reason", default=None)

    report = subparsers.add_parser("report", help="print aggregate trial accounting")
    _add_dsn_alias(report)
    report.add_argument("--date", default=None)

    return parser


def _dispatch(service: TrialService, args: argparse.Namespace) -> Any:
    command = args.command
    if command == "revoke":
        results: list[dict[str, Any]] = []
        for code_id in args.code_id or []:
            results.append(service.revoke_code(code_id, args.reason))
        if args.batch:
            results.append(service.revoke_batch_prefix(args.batch, args.reason))
        if not results:
            raise ValueError("revoke requires --code-id or --batch")
        if len(results) == 1:
            return results[0]
        return {"revoked": results, "count": len(results)}
    if command == "pause":
        return service.pause()
    if command == "resume":
        return service.resume()
    if command == "set-budget":
        total = cny_to_micro(args.total_cny) if args.total_cny is not None else args.total_micro
        daily = cny_to_micro(args.daily_cny) if args.daily_cny is not None else args.daily_micro
        if total is None or daily is None:
            raise ValueError("both total and daily budgets are required")
        return service.set_budget(total, daily)
    if command == "reconcile":
        if args.action == "release":
            return service.reconcile(args.ledger_id, release=True)
        return service.reconcile(args.ledger_id, settle_micro=args.actual_micro)
    if command == "ban":
        if bool(args.user_id) == bool(args.code_id):
            raise ValueError("ban requires exactly one of --user-id or --code-id")
        if args.user_id:
            return service.ban_user(args.user_id)
        return service.ban_code(args.code_id, reason=args.reason)
    if command == "batches":
        return {"batches": service.list_batches(batch_id=args.batch)}
    if command == "report":
        return service.report(date=args.date)
    raise ValueError(f"unknown command: {command}")


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    now: datetime | None = None,
) -> int:
    parser = build_parser()
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        exit_code = exc.code
        if isinstance(exit_code, int):
            return exit_code
        return 0 if exit_code is None else 1
    source_env = os.environ if env is None else env
    try:
        if args.command == "mint":
            secret = source_env.get("OTAKUNEKO_INVITE_TOKEN_SECRET")
            if not secret:
                raise ValueError("OTAKUNEKO_INVITE_TOKEN_SECRET is required for mint")
            if args.budget_cny is not None:
                budget_micro = cny_to_micro(args.budget_cny)
            else:
                budget_micro = args.budget_micro
            if budget_micro is None or budget_micro <= 0:
                raise ValueError("budget must be positive")
            expires_at: int | None = None
            if args.expires_days is not None:
                if args.expires_days < 1:
                    raise ValueError("--expires-days must be a positive integer")
                moment = utc_now() if now is None else now
                expires_at = int(_utc(moment).timestamp()) + args.expires_days * 86400
            codes = mint_invite_batch(
                secret,
                batch=args.batch,
                count=args.count,
                profile=args.profile,
                budget_micro=budget_micro,
                expires_at=expires_at,
            )
            if args.out:
                manifest = {
                    "batch": args.batch,
                    "profile": args.profile,
                    "budget_micro": budget_micro,
                    "expires_at": expires_at,
                    "codes": [{"cid": code["cid"], "token": code["token"]} for code in codes],
                }
                _write_sensitive_text(
                    Path(args.out),
                    json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                )
            for issued in codes:
                print(f"{issued['cid']} {issued['token']}", file=out)
            return 0
        if args.command == "issue":
            if args.budget_cny is not None:
                budget_micro = cny_to_micro(args.budget_cny)
            else:
                budget_micro = args.budget_micro
            if budget_micro is None or budget_micro <= 0:
                raise ValueError("budget must be positive")
            expires_dt: datetime | None = None
            if args.expires_days is not None:
                if args.expires_days < 1:
                    raise ValueError("--expires-days must be a positive integer")
                moment = _utc(utc_now() if now is None else now)
                expires_dt = moment + timedelta(days=args.expires_days)
            dsn = getattr(args, "dsn", None)
            service, database = _load_service(source_env, dsn=dsn, now=now)
            try:
                issued_result = service.issue_short_codes(
                    batch=args.batch,
                    channel=args.channel,
                    count=args.count,
                    profile=args.profile,
                    budget_micro=budget_micro,
                    expires_at=expires_dt,
                    allow_unconfigured_profile=bool(args.allow_unconfigured_profile),
                    now=now,
                )
            finally:
                _close_database(database)
            if args.out:
                _write_sensitive_text(
                    Path(args.out),
                    json.dumps(issued_result, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                )
                print(
                    f"note: wrote sensitive manifest to {args.out}; keep it out of git",
                    file=err,
                )
            if args.csv:
                _write_sensitive_text(
                    Path(args.csv),
                    _render_distribution_csv(issued_result, args.channel),
                )
                print(
                    f"note: wrote sensitive CSV ledger to {args.csv}; keep it out of git",
                    file=err,
                )
            if not issued_result["global_budget_configured"]:
                print(
                    "warning: global trial budget is 0; run "
                    "'otakuneko-trial-admin set-budget --total-cny <TOTAL> --daily-cny <DAILY>' "
                    "before users start chatting",
                    file=err,
                )
            if args.json:
                print(json.dumps(issued_result, ensure_ascii=False, sort_keys=True), file=out)
            else:
                for entry in issued_result["codes"]:
                    print(f"{entry['cid']} {entry['code']}", file=out)
            return 0
        dsn = getattr(args, "dsn", None)
        service, database = _load_service(source_env, dsn=dsn, now=now)
        try:
            result = _dispatch(service, args)
        finally:
            _close_database(database)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True), file=out)
        return 0
    except ServiceError as exc:
        detail = f": {exc.message}" if exc.message and exc.message != exc.code else ""
        print(f"error: {exc.code}{detail}", file=err)
        return 2
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=err)
        return 2
    except Exception as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=err)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
