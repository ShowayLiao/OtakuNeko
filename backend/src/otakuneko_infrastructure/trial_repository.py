"""SQL persistence for the RFC-04 managed trial ledger.

The service layer talks to this repository only through the factory injected by
composition (see `TrialService`), keeping SQL and dialect handling inside
`otakuneko_infrastructure`.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from otakuneko_infrastructure.repositories import BusinessRepositories


def _dict(row: Any | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return dict(row)


def _iso(value: Any | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).isoformat()
    return str(value)


def _int(value: Any) -> int:
    return int(value)


def _int_or_none(value: Any | None) -> int | None:
    return None if value is None else int(value)


class TrialRepository(BusinessRepositories):
    """Transaction-scoped trial tables for SQLite and PostgreSQL."""

    def _bool(self, value: bool) -> Any:
        if self.dialect == "postgresql":
            return bool(value)
        return 1 if value else 0

    def begin_immediate(self) -> None:
        """Take SQLite's write reservation up front so concurrent readers wait.

        PostgreSQL uses row locks in the same transaction instead.
        """

        if self.dialect == "sqlite":
            self.execute("BEGIN IMMEDIATE")

    # -- users / identity hooks -------------------------------------------
    def lock_user(self, user_id: str) -> None:
        if self.dialect == "postgresql":
            self.execute(
                "SELECT user_id FROM users WHERE user_id=? FOR UPDATE",
                (self._id(user_id),),
            ).fetchone()

    def get_user_status(self, user_id: str) -> str | None:
        row = self.execute(
            "SELECT status FROM users WHERE user_id=?",
            (self._id(user_id),),
        ).fetchone()
        return None if row is None else str(row["status"])

    def ban_account(self, user_id: str, updated_at: str) -> int:
        cursor = self.execute(
            "UPDATE trial_accounts SET status='suspended',updated_at=? WHERE user_id=?",
            (self._date(updated_at), self._id(user_id)),
        )
        return int(cursor.rowcount)

    def disable_user_by_id(self, user_id: str, updated_at: str) -> int:
        cursor = self.execute(
            "UPDATE users SET status='disabled',updated_at=? WHERE user_id=? AND status='active'",
            (self._date(updated_at), self._id(user_id)),
        )
        return int(cursor.rowcount)

    def count_active_sessions(self, user_id: str) -> int:
        row = self.execute(
            "SELECT COUNT(*) AS n FROM auth_sessions WHERE user_id=? AND revoked_at IS NULL",
            (self._id(user_id),),
        ).fetchone()
        return 0 if row is None else int(row["n"])

    # -- redemptions -------------------------------------------------------
    def count_redemptions_for_user(self, user_id: str) -> int:
        row = self.execute(
            "SELECT COUNT(*) AS n FROM trial_redemptions WHERE user_id=?",
            (self._id(user_id),),
        ).fetchone()
        return 0 if row is None else int(row["n"])

    @staticmethod
    def _normalize_redemption(row: Any | None) -> dict[str, Any] | None:
        value = _dict(row)
        if value is None:
            return None
        value["code_id"] = str(value["code_id"])
        value["user_id"] = str(value["user_id"]) if value["user_id"] is not None else None
        value["model_profile"] = str(value["model_profile"])
        value["granted_micro"] = _int(value["granted_micro"])
        value["redeemed_at"] = _iso(value["redeemed_at"])
        return value

    def get_redemption(self, code_id: str) -> dict[str, Any] | None:
        row = self.execute(
            "SELECT code_id,user_id,model_profile,granted_micro,redeemed_at "
            "FROM trial_redemptions WHERE code_id=?",
            (code_id,),
        ).fetchone()
        return self._normalize_redemption(row)

    def get_latest_redemption_for_user(self, user_id: str) -> dict[str, Any] | None:
        row = self.execute(
            "SELECT code_id,user_id,model_profile,granted_micro,redeemed_at "
            "FROM trial_redemptions WHERE user_id=? "
            "ORDER BY redeemed_at DESC, code_id DESC LIMIT 1",
            (self._id(user_id),),
        ).fetchone()
        return self._normalize_redemption(row)

    def list_redemption_code_ids(self, user_id: str) -> list[str]:
        rows = self.execute(
            "SELECT code_id FROM trial_redemptions WHERE user_id=? ORDER BY code_id",
            (self._id(user_id),),
        ).fetchall()
        return [str(row["code_id"]) for row in rows]

    def insert_redemption(
        self,
        code_id: str,
        user_id: str,
        model_profile: str,
        granted_micro: int,
        redeemed_at: str,
    ) -> None:
        self.execute(
            "INSERT INTO trial_redemptions"
            "(code_id,user_id,model_profile,granted_micro,redeemed_at) "
            "VALUES(?,?,?,?,?)",
            (
                code_id,
                self._id(user_id),
                model_profile,
                int(granted_micro),
                self._date(redeemed_at),
            ),
        )

    # -- accounts ----------------------------------------------------------
    @staticmethod
    def _normalize_account(row: Any | None) -> dict[str, Any] | None:
        value = _dict(row)
        if value is None:
            return None
        value["user_id"] = str(value["user_id"])
        value["model_profile"] = str(value["model_profile"])
        value["total_granted_micro"] = _int(value["total_granted_micro"])
        value["spent_micro"] = _int(value["spent_micro"])
        value["reserved_micro"] = _int(value["reserved_micro"])
        value["status"] = str(value["status"])
        value["updated_at"] = _iso(value["updated_at"])
        return value

    def get_account(self, user_id: str, *, for_update: bool = False) -> dict[str, Any] | None:
        sql = (
            "SELECT user_id,model_profile,total_granted_micro,spent_micro,"
            "reserved_micro,status,updated_at FROM trial_accounts WHERE user_id=?"
        )
        if for_update and self.dialect == "postgresql":
            sql += " FOR UPDATE"
        row = self.execute(sql, (self._id(user_id),)).fetchone()
        return self._normalize_account(row)

    def insert_account(
        self,
        user_id: str,
        model_profile: str,
        total_granted_micro: int,
        spent_micro: int,
        reserved_micro: int,
        status: str,
        updated_at: str,
    ) -> None:
        self.execute(
            "INSERT INTO trial_accounts"
            "(user_id,model_profile,total_granted_micro,spent_micro,reserved_micro,"
            "status,updated_at) VALUES(?,?,?,?,?,?,?)",
            (
                self._id(user_id),
                model_profile,
                int(total_granted_micro),
                int(spent_micro),
                int(reserved_micro),
                status,
                self._date(updated_at),
            ),
        )

    def save_account(self, account: Mapping[str, Any], updated_at: str) -> None:
        self.execute(
            "UPDATE trial_accounts SET model_profile=?,total_granted_micro=?,"
            "spent_micro=?,reserved_micro=?,status=?,updated_at=? WHERE user_id=?",
            (
                str(account["model_profile"]),
                int(account["total_granted_micro"]),
                int(account["spent_micro"]),
                int(account["reserved_micro"]),
                str(account["status"]),
                self._date(updated_at),
                self._id(str(account["user_id"])),
            ),
        )

    def account_counts(self) -> dict[str, int]:
        rows = self.execute(
            "SELECT status,COUNT(*) AS n FROM trial_accounts GROUP BY status"
        ).fetchall()
        return {str(row["status"]): int(row["n"]) for row in rows}

    # -- global control ----------------------------------------------------
    @staticmethod
    def _normalize_control(row: Any | None) -> dict[str, Any] | None:
        value = _dict(row)
        if value is None:
            return None
        value["control_id"] = str(value["control_id"])
        value["paused"] = bool(value["paused"])
        for key in (
            "total_budget_micro",
            "daily_budget_micro",
            "total_spent_micro",
            "total_reserved_micro",
            "daily_spent_micro",
            "daily_reserved_micro",
        ):
            value[key] = _int(value[key])
        value["daily_date_utc"] = str(value["daily_date_utc"])
        value["updated_at"] = _iso(value["updated_at"])
        return value

    def get_control(self, *, for_update: bool = False) -> dict[str, Any] | None:
        sql = (
            "SELECT control_id,paused,total_budget_micro,daily_budget_micro,"
            "total_spent_micro,total_reserved_micro,daily_date_utc,"
            "daily_spent_micro,daily_reserved_micro,updated_at "
            "FROM trial_global_control WHERE control_id='default'"
        )
        if for_update and self.dialect == "postgresql":
            sql += " FOR UPDATE"
        row = self.execute(sql).fetchone()
        return self._normalize_control(row)

    def insert_default_control(self, daily_date_utc: str, updated_at: str) -> None:
        self.execute(
            "INSERT INTO trial_global_control"
            "(control_id,paused,total_budget_micro,daily_budget_micro,"
            "total_spent_micro,total_reserved_micro,daily_date_utc,"
            "daily_spent_micro,daily_reserved_micro,updated_at) "
            "VALUES('default',?,0,0,0,0,?,0,0,?) "
            "ON CONFLICT(control_id) DO NOTHING",
            (self._bool(False), daily_date_utc, self._date(updated_at)),
        )

    def save_control(self, control: Mapping[str, Any], updated_at: str) -> None:
        self.execute(
            "UPDATE trial_global_control SET paused=?,total_budget_micro=?,"
            "daily_budget_micro=?,total_spent_micro=?,total_reserved_micro=?,"
            "daily_date_utc=?,daily_spent_micro=?,daily_reserved_micro=?,updated_at=? "
            "WHERE control_id='default'",
            (
                self._bool(bool(control["paused"])),
                int(control["total_budget_micro"]),
                int(control["daily_budget_micro"]),
                int(control["total_spent_micro"]),
                int(control["total_reserved_micro"]),
                str(control["daily_date_utc"]),
                int(control["daily_spent_micro"]),
                int(control["daily_reserved_micro"]),
                self._date(updated_at),
            ),
        )

    # -- revoked invite codes ---------------------------------------------
    @staticmethod
    def _normalize_revocation(row: Any | None) -> dict[str, Any] | None:
        value = _dict(row)
        if value is None:
            return None
        value["code_id"] = str(value["code_id"])
        value["reason"] = None if value["reason"] is None else str(value["reason"])
        value["revoked_at"] = _iso(value["revoked_at"])
        return value

    def revoke_code(self, code_id: str, reason: str | None, revoked_at: str) -> dict[str, Any]:
        self.execute(
            "INSERT INTO revoked_invite_codes(code_id,reason,revoked_at) VALUES(?,?,?) "
            "ON CONFLICT(code_id) DO NOTHING",
            (code_id, reason, self._date(revoked_at)),
        )
        row = self.execute(
            "SELECT code_id,reason,revoked_at FROM revoked_invite_codes WHERE code_id=?",
            (code_id,),
        ).fetchone()
        normalized = self._normalize_revocation(row)
        if normalized is None:
            raise RuntimeError("revoked invite code row disappeared")
        return normalized

    def list_revoked_codes(self) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT code_id,reason,revoked_at FROM revoked_invite_codes "
            "ORDER BY revoked_at, code_id"
        ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            normalized = self._normalize_revocation(row)
            if normalized is not None:
                result.append(normalized)
        return result

    # -- ledger ------------------------------------------------------------
    @staticmethod
    def _normalize_ledger(row: Any | None) -> dict[str, Any] | None:
        value = _dict(row)
        if value is None:
            return None
        for key in (
            "ledger_id",
            "model_call_id",
            "model_profile",
            "status",
            "created_at",
            "updated_at",
        ):
            if key in {"created_at", "updated_at"}:
                value[key] = _iso(value[key])
            else:
                value[key] = str(value[key])
        value["user_id"] = str(value["user_id"]) if value["user_id"] is not None else None
        value["code_id"] = str(value["code_id"]) if value["code_id"] is not None else None
        value["run_id"] = str(value["run_id"]) if value["run_id"] is not None else None
        value["reserved_micro"] = _int(value["reserved_micro"])
        value["settled_micro"] = _int_or_none(value["settled_micro"])
        for key in ("cache_read_tokens", "cache_miss_tokens", "output_tokens"):
            value[key] = _int_or_none(value[key])
        return value

    _LEDGER_COLUMNS = (
        "ledger_id,user_id,code_id,run_id,model_call_id,model_profile,status,"
        "reserved_micro,settled_micro,cache_read_tokens,cache_miss_tokens,"
        "output_tokens,created_at,updated_at"
    )

    def insert_ledger(
        self,
        ledger_id: str,
        user_id: str,
        code_id: str | None,
        run_id: str | None,
        model_call_id: str,
        model_profile: str,
        status: str,
        reserved_micro: int,
        created_at: str,
    ) -> None:
        self.execute(
            "INSERT INTO trial_ledger_entries("
            "ledger_id,user_id,code_id,run_id,model_call_id,model_profile,status,"
            "reserved_micro,settled_micro,cache_read_tokens,cache_miss_tokens,"
            "output_tokens,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,NULL,NULL,NULL,NULL,?,?)",
            (
                ledger_id,
                self._id(user_id),
                code_id,
                run_id,
                model_call_id,
                model_profile,
                status,
                int(reserved_micro),
                self._date(created_at),
                self._date(created_at),
            ),
        )

    def get_ledger(self, ledger_id: str, *, for_update: bool = False) -> dict[str, Any] | None:
        sql = f"SELECT {self._LEDGER_COLUMNS} FROM trial_ledger_entries WHERE ledger_id=?"
        if for_update and self.dialect == "postgresql":
            sql += " FOR UPDATE"
        row = self.execute(sql, (ledger_id,)).fetchone()
        return self._normalize_ledger(row)

    def get_ledger_by_model_call_id(self, model_call_id: str) -> dict[str, Any] | None:
        row = self.execute(
            f"SELECT {self._LEDGER_COLUMNS} FROM trial_ledger_entries WHERE model_call_id=?",
            (model_call_id,),
        ).fetchone()
        return self._normalize_ledger(row)

    def save_ledger(self, ledger: Mapping[str, Any], updated_at: str) -> None:
        self.execute(
            "UPDATE trial_ledger_entries SET status=?,reserved_micro=?,settled_micro=?,"
            "cache_read_tokens=?,cache_miss_tokens=?,output_tokens=?,updated_at=? "
            "WHERE ledger_id=?",
            (
                str(ledger["status"]),
                int(ledger["reserved_micro"]),
                None if ledger["settled_micro"] is None else int(ledger["settled_micro"]),
                None if ledger["cache_read_tokens"] is None else int(ledger["cache_read_tokens"]),
                None if ledger["cache_miss_tokens"] is None else int(ledger["cache_miss_tokens"]),
                None if ledger["output_tokens"] is None else int(ledger["output_tokens"]),
                self._date(updated_at),
                str(ledger["ledger_id"]),
            ),
        )

    def ledger_status_counts(self) -> dict[str, int]:
        rows = self.execute(
            "SELECT status,COUNT(*) AS n FROM trial_ledger_entries GROUP BY status"
        ).fetchall()
        return {str(row["status"]): int(row["n"]) for row in rows}

    def list_ledger_entries(self) -> list[dict[str, Any]]:
        rows = self.execute(
            f"SELECT {self._LEDGER_COLUMNS} FROM trial_ledger_entries "
            "ORDER BY created_at, ledger_id"
        ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            normalized = self._normalize_ledger(row)
            if normalized is not None:
                result.append(normalized)
        return result

    def redemption_count(self) -> int:
        row = self.execute("SELECT COUNT(*) AS n FROM trial_redemptions").fetchone()
        return 0 if row is None else int(row["n"])

    def list_all_redemption_code_ids(self) -> set[str]:
        rows = self.execute("SELECT code_id FROM trial_redemptions").fetchall()
        return {str(row["code_id"]) for row in rows}

    # -- stateful short invite codes ---------------------------------------
    @staticmethod
    def _normalize_invite_code(row: Any | None) -> dict[str, Any] | None:
        value = _dict(row)
        if value is None:
            return None
        value["code_id"] = str(value["code_id"])
        value["batch_id"] = str(value["batch_id"])
        value["model_profile"] = str(value["model_profile"])
        value["budget_micro"] = _int(value["budget_micro"])
        value["expires_at"] = _iso(value["expires_at"])
        value["created_at"] = _iso(value["created_at"])
        return value

    def insert_invite_code(
        self,
        code_id: str,
        batch_id: str,
        code_hash: str,
        model_profile: str,
        budget_micro: int,
        expires_at: str | None,
        created_at: str,
    ) -> None:
        self.execute(
            "INSERT INTO trial_invite_codes("
            "code_id,batch_id,code_hash,model_profile,budget_micro,expires_at,created_at"
            ") VALUES(?,?,?,?,?,?,?)",
            (
                code_id,
                batch_id,
                code_hash,
                model_profile,
                int(budget_micro),
                None if expires_at is None else self._date(expires_at),
                self._date(created_at),
            ),
        )

    def get_invite_code_by_hash(self, code_hash: str) -> dict[str, Any] | None:
        row = self.execute(
            "SELECT code_id,batch_id,model_profile,budget_micro,expires_at,created_at "
            "FROM trial_invite_codes WHERE code_hash=?",
            (code_hash,),
        ).fetchone()
        return self._normalize_invite_code(row)

    def batch_exists(self, batch_id: str) -> bool:
        row = self.execute(
            "SELECT 1 AS present FROM trial_invite_codes WHERE batch_id=? LIMIT 1",
            (batch_id,),
        ).fetchone()
        return row is not None

    def list_batch_ids(self) -> list[str]:
        rows = self.execute(
            "SELECT DISTINCT batch_id FROM trial_invite_codes ORDER BY batch_id"
        ).fetchall()
        return [str(row["batch_id"]) for row in rows]

    def list_invite_codes(self, batch_id: str | None = None) -> list[dict[str, Any]]:
        if batch_id is None:
            rows = self.execute(
                "SELECT code_id,batch_id,model_profile,budget_micro,expires_at,created_at "
                "FROM trial_invite_codes ORDER BY created_at, code_id"
            ).fetchall()
        else:
            rows = self.execute(
                "SELECT code_id,batch_id,model_profile,budget_micro,expires_at,created_at "
                "FROM trial_invite_codes WHERE batch_id=? ORDER BY code_id",
                (batch_id,),
            ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            normalized = self._normalize_invite_code(row)
            if normalized is not None:
                result.append(normalized)
        return result

    def invite_code_count(self) -> int:
        row = self.execute("SELECT COUNT(*) AS n FROM trial_invite_codes").fetchone()
        return 0 if row is None else int(row["n"])
