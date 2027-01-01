from __future__ import annotations

import csv
import hashlib
import io
import json
import secrets
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from otakuneko_backend.trial_admin import main as trial_admin_main
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet
from otakuneko_infrastructure.trial_repository import TrialRepository
from otakuneko_services.contracts import ServiceError
from otakuneko_services.identity import IdentityService
from otakuneko_services.trial import (
    AeadInviteCodeVerifier,
    InviteCodeVerifier,
    TrialProfile,
    TrialService,
    TrialSettings,
    VerifiedInviteVoucher,
)

SECRET = bytes(range(32))
UPSTREAM_KEY = "sk-trial-upstream-secret-do-not-leak"
PROFILE = TrialProfile(
    profile_id="deepseek_chat",
    display_name="DeepSeek Chat",
    model_name="deepseek-chat",
    endpoint="https://api.example.invalid/v1",
    upstream_api_key=UPSTREAM_KEY,
    cache_hit_micro_per_1m=1_100_000,
    cache_miss_micro_per_1m=2_100_000,
    output_micro_per_1m=3_100_000,
    max_output_tokens=100,
)
SECOND_PROFILE = TrialProfile(
    profile_id="deepseek_other",
    display_name="DeepSeek Other",
    model_name="deepseek-reasoner",
    endpoint="https://api.example.invalid/v1",
    upstream_api_key="sk-second-upstream-secret",
    cache_hit_micro_per_1m=100_000,
    cache_miss_micro_per_1m=200_000,
    output_micro_per_1m=300_000,
    max_output_tokens=50,
)
DAY_ONE = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)


class MutableClock:
    def __init__(self, moment: datetime) -> None:
        self.moment = moment

    def __call__(self) -> datetime:
        return self.moment

    def set(self, moment: datetime) -> None:
        self.moment = moment


class TrialHarness:
    def __init__(
        self,
        tmp_path: Path,
        *,
        clock: MutableClock | None = None,
        settings: TrialSettings | None = None,
        profiles: list[TrialProfile] | None = None,
        enabled: bool = True,
    ) -> None:
        self.path = tmp_path / "trial.sqlite3"
        self.repositories = SqliteRepositorySet(SqliteDatabase(self.path))
        self.repositories.migrate()
        self.clock = clock if clock is not None else MutableClock(DAY_ONE)
        self.verifier = AeadInviteCodeVerifier(SECRET, now=self.clock)
        self.settings = settings if settings is not None else TrialSettings()
        self.service = TrialService(
            self.repositories,
            TrialRepository,
            verifier=self.verifier,
            profiles=profiles if profiles is not None else [PROFILE],
            settings=self.settings,
            enabled=enabled,
            now=self.clock,
        )

    def create_user(self, name: str = "Trial User", *, active: bool = True) -> str:
        user_id = str(uuid4())
        tenant_id = str(uuid4())
        now = self.clock().isoformat()
        with self.repositories.transaction() as tx:
            tx.create_user(user_id, tenant_id, name, now)
            if not active:
                tx.disable_user(tenant_id, user_id, now)
        return user_id

    def create_session(self, user_id: str) -> tuple[str, str]:
        token = secrets.token_urlsafe(32)
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        session_id = str(uuid4())
        real_now = datetime.now(UTC)
        with self.repositories.transaction() as tx:
            tx.create_auth_session(
                session_id,
                user_id,
                digest,
                "password",
                real_now.isoformat(),
                (real_now + timedelta(days=1)).isoformat(),
            )
        return session_id, token

    def mint(
        self,
        cid: str,
        *,
        profile: str = "deepseek_chat",
        budget_micro: int = 10_000,
        exp: int | None = None,
    ) -> str:
        return self.verifier.mint(cid=cid, profile=profile, budget_micro=budget_micro, exp=exp)

    def set_budget(self, total_micro: int = 1_000_000, daily_micro: int = 1_000_000) -> None:
        self.service.set_budget(total_micro, daily_micro, now=self.clock())

    def query(self, sql: str, parameters: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        with self.repositories.transaction() as tx:
            return [dict(row) for row in tx.execute(sql, parameters).fetchall()]

    def scalar(self, sql: str, parameters: tuple[Any, ...] = ()) -> Any:
        rows = self.query(sql, parameters)
        assert rows
        return next(iter(rows[0].values()))


def _expect_error(code: str, call: Any, *args: Any, **kwargs: Any) -> ServiceError:
    with pytest.raises(ServiceError) as captured:
        call(*args, **kwargs)
    assert captured.value.code == code
    return captured.value


def _assert_safe(payload: Any, *secrets_to_hide: str) -> None:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    for secret in (UPSTREAM_KEY, *secrets_to_hide):
        assert secret not in text
    if isinstance(payload, dict):
        assert not {
            "upstream_api_key",
            "endpoint",
            "api_key",
            "code",
            "raw_code",
            "token",
            "code_id",
            "cid",
        } & set(payload)


def test_redeem_once_status_is_safe_and_token_is_never_persisted(tmp_path: Path) -> None:
    harness = TrialHarness(tmp_path)
    harness.set_budget()
    user_id = harness.create_user()
    token = harness.mint("inv_batch_0001", budget_micro=10_000)
    initial = harness.service.status(user_id)
    assert initial == {
        "service_enabled": True,
        "paused": False,
        "bound": False,
        "profile": None,
        "display_name": None,
        "model_name": None,
        "reasoning_policy": None,
        "granted_micro": 0,
        "spent_micro": 0,
        "reserved_micro": 0,
        "available_micro": 0,
        "status": "unbound",
        "redeemed_at": None,
        "updated_at": None,
    }
    redeemed = harness.service.redeem(user_id, token)
    assert redeemed["bound"] is True
    assert redeemed["profile"] == "deepseek_chat"
    assert redeemed["display_name"] == "DeepSeek Chat"
    assert redeemed["model_name"] == "deepseek-chat"
    assert redeemed["reasoning_policy"] == "high"
    assert redeemed["granted_micro"] == 10_000
    assert redeemed["spent_micro"] == 0
    assert redeemed["reserved_micro"] == 0
    assert redeemed["available_micro"] == 10_000
    assert redeemed["status"] == "active"
    assert redeemed["paused"] is False
    assert redeemed["service_enabled"] is True
    assert redeemed["redeemed_at"] == harness.clock().isoformat()
    _assert_safe(redeemed, token)
    status = harness.service.status(user_id)
    _assert_safe(status, token)
    assert status["bound"] is True
    assert status["reasoning_policy"] == "high"
    assert status["granted_micro"] == 10_000

    _expect_error("invite_code_already_used", harness.service.redeem, user_id, token)
    other_user = harness.create_user("Other User")
    _expect_error("invite_code_already_used", harness.service.redeem, other_user, token)
    rows = harness.query("SELECT * FROM trial_redemptions")
    assert len(rows) == 1
    assert rows[0]["code_id"] == "inv_batch_0001"
    assert rows[0]["user_id"] == user_id
    assert rows[0]["model_profile"] == "deepseek_chat"
    assert rows[0]["granted_micro"] == 10_000
    assert rows[0]["redeemed_at"] == harness.clock().isoformat()
    for table in (
        "trial_redemptions",
        "trial_accounts",
        "trial_ledger_entries",
        "revoked_invite_codes",
        "trial_global_control",
    ):
        dump = json.dumps(harness.query(f"SELECT * FROM {table}"), default=str)
        assert token not in dump
        assert UPSTREAM_KEY not in dump


def test_redeem_rejects_bad_tokens_expiry_revocation_unknown_profile_and_auth(
    tmp_path: Path,
) -> None:
    harness = TrialHarness(tmp_path)
    harness.set_budget()
    user_id = harness.create_user()
    valid_token = harness.mint("inv_valid_0001")
    tampered = valid_token[:-1] + ("A" if valid_token[-1] != "A" else "B")
    _expect_error("invalid_invite_code", harness.service.redeem, user_id, tampered)
    _expect_error("invalid_invite_code", harness.service.redeem, user_id, "not-a-token")
    _expect_error("invalid_invite_code", harness.service.redeem, user_id, "")
    assert harness.scalar("SELECT COUNT(*) FROM trial_redemptions") == 0

    expired_token = harness.mint("inv_expired_0001", exp=int(harness.clock().timestamp()))
    _expect_error("invite_code_expired", harness.service.redeem, user_id, expired_token)
    assert harness.scalar("SELECT COUNT(*) FROM trial_redemptions") == 0

    unknown_profile_token = harness.mint("inv_unknown_0001", profile="missing_profile")
    _expect_error(
        "trial_profile_unavailable", harness.service.redeem, user_id, unknown_profile_token
    )

    harness.service.revoke_code("inv_revoked_0001", "leaked online")
    revoked_token = harness.mint("inv_revoked_0001")
    _expect_error("invite_code_revoked", harness.service.redeem, user_id, revoked_token)

    harness.service.revoke_batch(["inv_batch_0001", "inv_batch_0002"], "batch recall")
    _expect_error(
        "invite_code_revoked",
        harness.service.redeem,
        user_id,
        harness.mint("inv_batch_0001"),
    )
    _expect_error(
        "invite_code_revoked",
        harness.service.redeem,
        user_id,
        harness.mint("inv_batch_0002"),
    )

    harness.service.revoke_batch_prefix("inv_prefix_")
    _expect_error(
        "invite_code_revoked",
        harness.service.redeem,
        user_id,
        harness.mint("inv_prefix_0001"),
    )
    _expect_error(
        "invite_code_revoked",
        harness.service.redeem,
        user_id,
        harness.mint("inv_prefix_0002"),
    )
    assert harness.service.redeem(user_id, valid_token)["bound"] is True

    missing_user = str(uuid4())
    _expect_error(
        "authentication_required",
        harness.service.redeem,
        missing_user,
        harness.mint("inv_missing_user_0001"),
    )
    disabled_user = harness.create_user("Disabled", active=False)
    _expect_error(
        "authentication_required",
        harness.service.redeem,
        disabled_user,
        harness.mint("inv_disabled_user_0001"),
    )
    assert harness.scalar("SELECT COUNT(*) FROM trial_redemptions") == 1


def test_redeem_custom_verifier_service_checks_expiry_and_disabled_service(tmp_path: Path) -> None:
    harness = TrialHarness(tmp_path)
    harness.set_budget()
    user_id = harness.create_user()

    class StaticVerifier:
        def __init__(self, voucher: VerifiedInviteVoucher) -> None:
            self.voucher = voucher

        def verify(self, raw_token: str) -> VerifiedInviteVoucher:
            if raw_token == "custom-ok":
                return self.voucher
            raise ValueError("bad custom credential")

    verifier: InviteCodeVerifier = StaticVerifier(
        VerifiedInviteVoucher(cid="inv_custom_0001", profile="deepseek_chat", budget_micro=5000)
    )
    custom_service = TrialService(
        harness.repositories,
        TrialRepository,
        verifier=verifier,
        profiles=[PROFILE],
        now=harness.clock,
    )
    assert custom_service.redeem(user_id, "custom-ok")["granted_micro"] == 5000
    _expect_error("invalid_invite_code", custom_service.redeem, user_id, "custom-bad")

    other_user = harness.create_user("Expired Custom")
    expired_verifier = StaticVerifier(
        VerifiedInviteVoucher(
            cid="inv_custom_expired",
            profile="deepseek_chat",
            budget_micro=5000,
            exp=int(harness.clock().timestamp()) - 1,
        )
    )
    expired_service = TrialService(
        harness.repositories,
        TrialRepository,
        verifier=expired_verifier,
        profiles=[PROFILE],
        now=harness.clock,
    )
    _expect_error("invite_code_expired", expired_service.redeem, other_user, "custom-ok")
    assert (
        harness.scalar(
            "SELECT COUNT(*) FROM trial_redemptions WHERE code_id=?",
            ("inv_custom_expired",),
        )
        == 0
    )

    disabled_service = TrialService(
        harness.repositories,
        TrialRepository,
        verifier=harness.verifier,
        profiles=[PROFILE],
        enabled=False,
        now=harness.clock,
    )
    assert disabled_service.status(other_user)["service_enabled"] is False
    assert disabled_service.status(other_user)["status"] == "unbound"
    _expect_error(
        "trial_service_disabled",
        disabled_service.redeem,
        other_user,
        harness.mint("inv_disabled_service_0001"),
    )
    _expect_error(
        "trial_service_disabled",
        disabled_service.reserve,
        other_user,
        "run",
        "call",
        "deepseek_chat",
        10,
    )


def test_redeem_lifetime_code_limit_topup_and_profile_mismatch(tmp_path: Path) -> None:
    harness = TrialHarness(
        tmp_path,
        settings=TrialSettings(max_codes_per_user=2),
        profiles=[PROFILE, SECOND_PROFILE],
    )
    harness.set_budget()
    user_id = harness.create_user()
    first = harness.service.redeem(user_id, harness.mint("inv_multi_0001", budget_micro=5_000))
    assert first["granted_micro"] == 5_000
    _expect_error(
        "invite_code_already_used",
        harness.service.redeem,
        user_id,
        harness.mint("inv_multi_0001"),
    )
    _expect_error(
        "trial_profile_mismatch",
        harness.service.redeem,
        user_id,
        harness.mint("inv_multi_other", profile="deepseek_other", budget_micro=7_000),
    )
    assert (
        harness.scalar(
            "SELECT COUNT(*) FROM trial_redemptions WHERE code_id=?",
            ("inv_multi_other",),
        )
        == 0
    )
    second = harness.service.redeem(user_id, harness.mint("inv_multi_0002", budget_micro=7_000))
    assert second["granted_micro"] == 12_000
    assert second["available_micro"] == 12_000
    assert second["status"] == "active"
    _expect_error(
        "invite_code_limit_reached",
        harness.service.redeem,
        user_id,
        harness.mint("inv_multi_0003"),
    )
    assert harness.scalar("SELECT COUNT(*) FROM trial_redemptions") == 2
    other_user = harness.create_user("Other")
    assert harness.service.redeem(other_user, harness.mint("inv_multi_0003"))["bound"] is True

    default_harness = TrialHarness(tmp_path / "single")
    default_harness.set_budget()
    single_user = default_harness.create_user()
    default_harness.service.redeem(single_user, default_harness.mint("inv_single_0001"))
    _expect_error(
        "invite_code_limit_reached",
        default_harness.service.redeem,
        single_user,
        default_harness.mint("inv_single_0002"),
    )


def test_reserve_settle_exact_rounding_cap_idempotence_and_exhaustion(tmp_path: Path) -> None:
    harness = TrialHarness(tmp_path)
    harness.set_budget()
    user_id = harness.create_user()
    harness.service.redeem(user_id, harness.mint("inv_round_0001", budget_micro=10_000))

    reservation = harness.service.reserve(
        user_id, "run-1", "call-1", "deepseek_chat", 10, now=harness.clock()
    )
    assert reservation.reserved_micro == 331
    assert reservation.profile == "deepseek_chat"
    assert reservation.profile_id == "deepseek_chat"
    assert len(reservation.ledger_id) == 36
    _assert_safe(
        {
            "ledger_id": reservation.ledger_id,
            "reserved_micro": reservation.reserved_micro,
            "profile": reservation.profile,
        }
    )
    assert UPSTREAM_KEY not in repr(reservation)
    reserved_status = harness.service.status(user_id)
    assert reserved_status["reserved_micro"] == 331
    assert reserved_status["available_micro"] == 9_669
    assert reserved_status["spent_micro"] == 0
    ledger = harness.query("SELECT * FROM trial_ledger_entries")
    assert len(ledger) == 1
    assert ledger[0]["ledger_id"] == reservation.ledger_id
    assert ledger[0]["user_id"] == user_id
    assert ledger[0]["code_id"] == "inv_round_0001"
    assert ledger[0]["run_id"] == "run-1"
    assert ledger[0]["model_call_id"] == "call-1"
    assert ledger[0]["model_profile"] == "deepseek_chat"
    assert ledger[0]["status"] == "reserved"
    assert ledger[0]["reserved_micro"] == 331
    assert ledger[0]["settled_micro"] is None
    assert ledger[0]["cache_read_tokens"] is None
    assert ledger[0]["cache_miss_tokens"] is None
    assert ledger[0]["output_tokens"] is None
    control = harness.query("SELECT * FROM trial_global_control WHERE control_id='default'")[0]
    assert control["total_reserved_micro"] == 331
    assert control["daily_reserved_micro"] == 331
    assert control["total_spent_micro"] == 0
    assert control["daily_spent_micro"] == 0

    settled = harness.service.settle(
        reservation.ledger_id,
        cache_read_tokens=1,
        cache_miss_tokens=1,
        output_tokens=1,
        now=harness.clock(),
    )
    assert settled["status"] == "settled"
    assert settled["reserved_micro"] == 331
    assert settled["settled_micro"] == 9
    assert settled["cache_read_tokens"] == 1
    assert settled["cache_miss_tokens"] == 1
    assert settled["output_tokens"] == 1
    status = harness.service.status(user_id)
    assert status["spent_micro"] == 9
    assert status["reserved_micro"] == 0
    assert status["available_micro"] == 9_991
    assert status["status"] == "active"
    control = harness.query("SELECT * FROM trial_global_control WHERE control_id='default'")[0]
    assert control["total_spent_micro"] == 9
    assert control["total_reserved_micro"] == 0
    assert control["daily_spent_micro"] == 9
    assert control["daily_reserved_micro"] == 0

    repeated = harness.service.settle(
        reservation.ledger_id,
        cache_miss_tokens=99_999,
        output_tokens=99_999,
        now=harness.clock(),
    )
    assert repeated["settled_micro"] == 9
    assert repeated["cache_miss_tokens"] == 1
    assert repeated["output_tokens"] == 1
    assert harness.service.status(user_id)["spent_micro"] == 9
    control = harness.query("SELECT * FROM trial_global_control WHERE control_id='default'")[0]
    assert control["total_spent_micro"] == 9

    fallback = harness.service.reserve(
        user_id, "run-1", "call-2", "deepseek_chat", 10, now=harness.clock()
    )
    assert fallback.reserved_micro == 331
    fallback_settled = harness.service.settle(
        fallback.ledger_id, input_tokens=1, output_tokens=1, now=harness.clock()
    )
    assert fallback_settled["settled_micro"] == 7
    assert fallback_settled["cache_read_tokens"] == 0
    assert fallback_settled["cache_miss_tokens"] == 1
    assert fallback_settled["output_tokens"] == 1
    assert harness.service.status(user_id)["spent_micro"] == 16

    capped = harness.service.reserve(
        user_id, "run-1", "call-3", "deepseek_chat", 10, now=harness.clock()
    )
    assert capped.reserved_micro == 331
    capped_result = harness.service.settle(
        capped.ledger_id,
        cache_miss_tokens=1_000,
        output_tokens=1_000,
        now=harness.clock(),
    )
    assert capped_result["settled_micro"] == 331
    assert capped_result["reserved_micro"] == 331
    assert capped_result["settled_micro"] <= capped_result["reserved_micro"]
    status = harness.service.status(user_id)
    assert status["spent_micro"] == 347
    assert status["reserved_micro"] == 0
    assert status["available_micro"] == 9_653
    assert (
        harness.service.settle(
            capped.ledger_id, cache_miss_tokens=0, output_tokens=0, now=harness.clock()
        )["settled_micro"]
        == 331
    )
    assert harness.service.status(user_id)["spent_micro"] == 347

    _expect_error(
        "invalid_usage",
        harness.service.settle,
        capped.ledger_id,
        input_tokens=1,
        cache_read_tokens=1,
    )
    _expect_error(
        "invalid_usage",
        harness.service.settle,
        capped.ledger_id,
        output_tokens=-1,
    )
    _expect_error(
        "model_call_already_reserved",
        harness.service.reserve,
        user_id,
        "run-1",
        "call-1",
        "deepseek_chat",
        10,
        now=harness.clock(),
    )
    assert harness.scalar("SELECT COUNT(*) FROM trial_ledger_entries") == 3

    thin_user = harness.create_user("Thin Balance")
    harness.service.redeem(thin_user, harness.mint("inv_thin_0001", budget_micro=640))
    thin_reservation = harness.service.reserve(
        thin_user, "run-thin", "call-thin", "deepseek_chat", 10, now=harness.clock()
    )
    assert thin_reservation.reserved_micro == 331
    thin_settled = harness.service.settle(
        thin_reservation.ledger_id, cache_miss_tokens=1_000, now=harness.clock()
    )
    assert thin_settled["settled_micro"] == 331
    thin_status = harness.service.status(thin_user)
    assert thin_status["available_micro"] == 309
    assert thin_status["available_micro"] > 0
    assert thin_status["available_micro"] < PROFILE.minimum_reserve_micro()
    assert thin_status["status"] == "exhausted"
    _expect_error(
        "trial_quota_exhausted",
        harness.service.reserve,
        thin_user,
        "run-thin",
        "call-thin-2",
        "deepseek_chat",
        0,
        now=harness.clock(),
    )
    assert (
        harness.scalar("SELECT COUNT(*) FROM trial_ledger_entries WHERE user_id=?", (thin_user,))
        == 1
    )


def test_release_pending_reconciliation_and_idempotence(tmp_path: Path) -> None:
    harness = TrialHarness(tmp_path)
    harness.set_budget()
    user_id = harness.create_user()
    harness.service.redeem(user_id, harness.mint("inv_life_0001", budget_micro=10_000))

    first = harness.service.reserve(
        user_id, "run-life", "call-release", "deepseek_chat", 10, now=harness.clock()
    )
    released = harness.service.release(first.ledger_id, now=harness.clock())
    assert released["status"] == "released"
    assert released["settled_micro"] is None
    status = harness.service.status(user_id)
    assert status["reserved_micro"] == 0
    assert status["spent_micro"] == 0
    assert status["available_micro"] == 10_000
    control = harness.query("SELECT * FROM trial_global_control WHERE control_id='default'")[0]
    assert control["total_reserved_micro"] == 0
    assert control["daily_reserved_micro"] == 0
    assert harness.service.release(first.ledger_id, now=harness.clock())["status"] == "released"
    assert harness.service.status(user_id)["available_micro"] == 10_000
    control = harness.query("SELECT * FROM trial_global_control WHERE control_id='default'")[0]
    assert control["total_reserved_micro"] == 0
    _expect_error("trial_ledger_released", harness.service.settle, first.ledger_id)
    _expect_error("trial_ledger_released", harness.service.mark_pending, first.ledger_id)

    second = harness.service.reserve(
        user_id, "run-life", "call-pending", "deepseek_chat", 10, now=harness.clock()
    )
    pending = harness.service.mark_pending(second.ledger_id, now=harness.clock())
    assert pending["status"] == "pending_reconciliation"
    status = harness.service.status(user_id)
    assert status["reserved_micro"] == 331
    assert status["available_micro"] == 9_669
    assert status["spent_micro"] == 0
    control = harness.query("SELECT * FROM trial_global_control WHERE control_id='default'")[0]
    assert control["total_reserved_micro"] == 331
    assert control["daily_reserved_micro"] == 331
    assert (
        harness.service.mark_pending(second.ledger_id, now=harness.clock())["status"]
        == "pending_reconciliation"
    )
    assert harness.service.status(user_id)["reserved_micro"] == 331
    _expect_error("trial_ledger_pending_reconciliation", harness.service.settle, second.ledger_id)
    _expect_error("trial_ledger_pending_reconciliation", harness.service.release, second.ledger_id)
    reconciled_release = harness.service.reconcile(
        second.ledger_id, release=True, now=harness.clock()
    )
    assert reconciled_release["status"] == "released"
    status = harness.service.status(user_id)
    assert status["reserved_micro"] == 0
    assert status["spent_micro"] == 0
    assert status["available_micro"] == 10_000
    assert (
        harness.service.reconcile(second.ledger_id, release=True, now=harness.clock())["status"]
        == "released"
    )
    assert harness.service.status(user_id)["available_micro"] == 10_000
    _expect_error(
        "trial_ledger_released",
        harness.service.reconcile,
        second.ledger_id,
        settle_micro=10,
    )

    third = harness.service.reserve(
        user_id, "run-life", "call-reconcile", "deepseek_chat", 10, now=harness.clock()
    )
    harness.service.mark_pending(third.ledger_id, now=harness.clock())
    reconciled = harness.service.reconcile(third.ledger_id, settle_micro=50, now=harness.clock())
    assert reconciled["status"] == "settled"
    assert reconciled["settled_micro"] == 50
    assert reconciled["reserved_micro"] == 331
    status = harness.service.status(user_id)
    assert status["spent_micro"] == 50
    assert status["reserved_micro"] == 0
    assert status["available_micro"] == 9_950
    control = harness.query("SELECT * FROM trial_global_control WHERE control_id='default'")[0]
    assert control["total_spent_micro"] == 50
    assert control["total_reserved_micro"] == 0
    assert control["daily_spent_micro"] == 50
    assert control["daily_reserved_micro"] == 0
    assert (
        harness.service.reconcile(third.ledger_id, settle_micro=999, now=harness.clock())[
            "settled_micro"
        ]
        == 50
    )
    assert harness.service.status(user_id)["spent_micro"] == 50
    _expect_error("trial_ledger_settled", harness.service.release, third.ledger_id)
    _expect_error("trial_ledger_settled", harness.service.mark_pending, third.ledger_id)
    _expect_error(
        "trial_ledger_settled",
        harness.service.reconcile,
        third.ledger_id,
        release=True,
    )

    fourth = harness.service.reserve(
        user_id, "run-life", "call-not-pending", "deepseek_chat", 10, now=harness.clock()
    )
    _expect_error(
        "trial_ledger_not_pending",
        harness.service.reconcile,
        fourth.ledger_id,
        settle_micro=1,
    )
    _expect_error(
        "invalid_reconcile_request",
        harness.service.reconcile,
        fourth.ledger_id,
        release=True,
        settle_micro=1,
    )
    _expect_error(
        "invalid_reconcile_amount",
        harness.service.reconcile,
        fourth.ledger_id,
        settle_micro=-1,
    )
    _expect_error("trial_ledger_not_found", harness.service.settle, str(uuid4()))
    _expect_error("trial_ledger_not_found", harness.service.release, str(uuid4()))
    _expect_error("trial_ledger_not_found", harness.service.mark_pending, str(uuid4()))
    _expect_error("trial_ledger_not_found", harness.service.reconcile, str(uuid4()), release=True)


def test_insufficient_balance_and_budget_failures_leave_zero_ledger_and_reservation(
    tmp_path: Path,
) -> None:
    harness = TrialHarness(tmp_path)
    harness.set_budget(total_micro=1_000_000, daily_micro=1_000_000)
    user_id = harness.create_user()
    harness.service.redeem(user_id, harness.mint("inv_budget_0001", budget_micro=100))
    _expect_error(
        "trial_quota_exhausted",
        harness.service.reserve,
        user_id,
        "run-budget",
        "call-low-balance",
        "deepseek_chat",
        0,
        now=harness.clock(),
    )
    assert harness.scalar("SELECT COUNT(*) FROM trial_ledger_entries") == 0
    status = harness.service.status(user_id)
    assert status["reserved_micro"] == 0
    assert status["spent_micro"] == 0
    control = harness.query("SELECT * FROM trial_global_control WHERE control_id='default'")[0]
    assert control["total_reserved_micro"] == 0
    assert control["daily_reserved_micro"] == 0

    unbound = harness.create_user("Unbound")
    _expect_error(
        "trial_not_bound",
        harness.service.reserve,
        unbound,
        "run-budget",
        "call-unbound",
        "deepseek_chat",
        10,
        now=harness.clock(),
    )
    _expect_error(
        "trial_profile_unavailable",
        harness.service.reserve,
        user_id,
        "run-budget",
        "call-missing-profile",
        "missing_profile",
        10,
        now=harness.clock(),
    )
    _expect_error(
        "invalid_request",
        harness.service.reserve,
        user_id,
        "run-budget",
        "call-bad-input",
        "deepseek_chat",
        -1,
        now=harness.clock(),
    )

    funded = harness.create_user("Funded")
    harness.service.redeem(funded, harness.mint("inv_funded_0001", budget_micro=10_000))
    harness.set_budget(total_micro=100, daily_micro=1_000)
    _expect_error(
        "trial_global_budget_exhausted",
        harness.service.reserve,
        funded,
        "run-budget",
        "call-global-total",
        "deepseek_chat",
        10,
        now=harness.clock(),
    )
    harness.set_budget(total_micro=10_000, daily_micro=100)
    _expect_error(
        "trial_global_budget_exhausted",
        harness.service.reserve,
        funded,
        "run-budget",
        "call-global-daily",
        "deepseek_chat",
        10,
        now=harness.clock(),
    )
    assert harness.scalar("SELECT COUNT(*) FROM trial_ledger_entries") == 0
    assert harness.service.status(funded)["reserved_micro"] == 0
    control = harness.query("SELECT * FROM trial_global_control WHERE control_id='default'")[0]
    assert control["total_reserved_micro"] == 0
    assert control["daily_reserved_micro"] == 0

    harness.set_budget(total_micro=331, daily_micro=331)
    exact = harness.service.reserve(
        funded, "run-budget", "call-exact", "deepseek_chat", 10, now=harness.clock()
    )
    assert exact.reserved_micro == 331
    _expect_error(
        "trial_global_budget_exhausted",
        harness.service.reserve,
        funded,
        "run-budget",
        "call-exact-over",
        "deepseek_chat",
        10,
        now=harness.clock(),
    )
    assert harness.scalar("SELECT COUNT(*) FROM trial_ledger_entries") == 1
    assert harness.service.status(funded)["reserved_micro"] == 331

    harness.set_budget(total_micro=1_000_000, daily_micro=1_000_000)
    harness.service.pause(now=harness.clock())
    paused_status = harness.service.status(funded)
    assert paused_status["paused"] is True
    assert paused_status["service_enabled"] is True
    _expect_error(
        "trial_service_paused",
        harness.service.reserve,
        funded,
        "run-budget",
        "call-paused",
        "deepseek_chat",
        10,
        now=harness.clock(),
    )
    assert harness.scalar("SELECT COUNT(*) FROM trial_ledger_entries") == 1
    assert harness.service.status(funded)["reserved_micro"] == 331
    resumed = harness.service.resume(now=harness.clock())
    assert resumed["paused"] is False
    assert harness.service.status(funded)["paused"] is False
    after_resume = harness.service.reserve(
        funded, "run-budget", "call-resumed", "deepseek_chat", 10, now=harness.clock()
    )
    assert after_resume.reserved_micro == 331
    _expect_error(
        "invalid_budget",
        harness.service.set_budget,
        -1,
        100,
        now=harness.clock(),
    )


def test_daily_reset_and_cross_day_settlement_with_injected_clock(tmp_path: Path) -> None:
    clock = MutableClock(datetime(2026, 12, 21, 23, 59, 0, tzinfo=UTC))
    harness = TrialHarness(tmp_path, clock=clock)
    harness.set_budget(total_micro=1_000, daily_micro=500)
    user_id = harness.create_user()
    harness.service.redeem(user_id, harness.mint("inv_day_0001", budget_micro=10_000))

    day_one = harness.service.reserve(
        user_id, "run-day", "call-day-1", "deepseek_chat", 10, now=clock()
    )
    assert day_one.reserved_micro == 331
    control = harness.query("SELECT * FROM trial_global_control WHERE control_id='default'")[0]
    assert control["daily_date_utc"] == "2026-12-21"
    assert control["daily_reserved_micro"] == 331
    _expect_error(
        "trial_global_budget_exhausted",
        harness.service.reserve,
        user_id,
        "run-day",
        "call-day-1-over",
        "deepseek_chat",
        10,
        now=clock(),
    )
    settled_day_one = harness.service.settle(
        day_one.ledger_id,
        cache_read_tokens=1,
        cache_miss_tokens=1,
        output_tokens=1,
        now=clock(),
    )
    assert settled_day_one["settled_micro"] == 9
    control = harness.query("SELECT * FROM trial_global_control WHERE control_id='default'")[0]
    assert control["total_spent_micro"] == 9
    assert control["total_reserved_micro"] == 0
    assert control["daily_spent_micro"] == 9
    assert control["daily_reserved_micro"] == 0

    clock.set(datetime(2026, 12, 22, 0, 1, 0, tzinfo=UTC))
    today_before_mutation = harness.service.report(now=clock())
    assert today_before_mutation["date"] == "2026-12-22"
    assert today_before_mutation["daily_spent_micro"] == 0
    assert today_before_mutation["daily_reserved_micro"] == 0
    assert today_before_mutation["total_spent_micro"] == 9
    yesterday = harness.service.report(date="2026-12-21", now=clock())
    assert yesterday["daily_spent_micro"] == 9
    assert yesterday["daily_reserved_micro"] == 0
    assert yesterday["total_spent_micro"] == 9

    day_two = harness.service.reserve(
        user_id, "run-day", "call-day-2", "deepseek_chat", 10, now=clock()
    )
    assert day_two.reserved_micro == 331
    control = harness.query("SELECT * FROM trial_global_control WHERE control_id='default'")[0]
    assert control["daily_date_utc"] == "2026-12-22"
    assert control["daily_spent_micro"] == 0
    assert control["daily_reserved_micro"] == 331
    assert control["total_spent_micro"] == 9
    assert control["total_reserved_micro"] == 331
    _expect_error(
        "trial_global_budget_exhausted",
        harness.service.reserve,
        user_id,
        "run-day",
        "call-day-2-over",
        "deepseek_chat",
        10,
        now=clock(),
    )

    clock.set(datetime(2026, 12, 23, 0, 5, 0, tzinfo=UTC))
    settled_day_three = harness.service.settle(
        day_two.ledger_id,
        cache_read_tokens=1,
        cache_miss_tokens=1,
        output_tokens=1,
        now=clock(),
    )
    assert settled_day_three["settled_micro"] == 9
    control = harness.query("SELECT * FROM trial_global_control WHERE control_id='default'")[0]
    assert control["daily_date_utc"] == "2026-12-23"
    assert control["daily_spent_micro"] == 9
    assert control["daily_reserved_micro"] == 0
    assert control["total_spent_micro"] == 18
    assert control["total_reserved_micro"] == 0
    status = harness.service.status(user_id)
    assert status["spent_micro"] == 18
    assert status["reserved_micro"] == 0
    assert status["available_micro"] == 9_982
    report = harness.service.report(now=clock())
    assert report["total_budget_micro"] == 1_000
    assert report["total_spent_micro"] == 18
    assert report["total_reserved_micro"] == 0
    assert report["total_remaining_micro"] == 982
    assert report["daily_budget_micro"] == 500
    assert report["daily_spent_micro"] == 9
    assert report["daily_reserved_micro"] == 0
    assert report["daily_remaining_micro"] == 491
    assert report["ledger"]["settled"] == 2
    assert report["ledger"]["total"] == 2
    assert report["accounts"] == {
        "active": 1,
        "exhausted": 0,
        "suspended": 0,
        "total": 1,
    }
    assert report["account_counts"] == report["accounts"]
    _assert_safe(report)
    _expect_error("invalid_date", harness.service.report, "2026/12/21", now=clock())
    _expect_error("invalid_date", harness.service.report, "2026-13-40", now=clock())


def test_admin_revoke_pause_resume_budget_report_and_ban(tmp_path: Path) -> None:
    harness = TrialHarness(tmp_path)
    harness.set_budget(total_micro=20_000, daily_micro=10_000)
    first_user = harness.create_user("First User")
    second_user = harness.create_user("Second User")
    first_session, first_token = harness.create_session(first_user)
    second_session, second_token = harness.create_session(second_user)
    first_code = harness.mint("inv_admin_0001", budget_micro=10_000)
    second_code = harness.mint("inv_admin_0002", budget_micro=10_000)
    unused_code = harness.mint("inv_unused_0001", budget_micro=10_000)
    assert harness.service.redeem(first_user, first_code)["bound"] is True
    assert harness.service.redeem(second_user, second_code)["bound"] is True

    empty_report = harness.service.report(now=harness.clock())
    assert empty_report["paused"] is False
    assert empty_report["total_budget_micro"] == 20_000
    assert empty_report["total_remaining_micro"] == 20_000
    assert empty_report["daily_remaining_micro"] == 10_000
    assert empty_report["redemptions"] == 2
    assert empty_report["accounts"]["total"] == 2
    assert empty_report["accounts"]["active"] == 2
    assert empty_report["ledger"]["total"] == 0
    _assert_safe(empty_report, first_code, second_code)

    revoked = harness.service.revoke_code("inv_unused_0001", "test reason", now=harness.clock())
    assert revoked == {
        "code_id": "inv_unused_0001",
        "reason": "test reason",
        "revoked_at": harness.clock().isoformat(),
        "already_revoked": False,
    }
    revoked_again = harness.service.revoke_code(
        "inv_unused_0001", "changed reason", now=harness.clock() + timedelta(minutes=1)
    )
    assert revoked_again["already_revoked"] is True
    assert revoked_again["reason"] == "test reason"
    assert revoked_again["revoked_at"] == harness.clock().isoformat()
    _expect_error("invite_code_revoked", harness.service.redeem, first_user, unused_code)

    harness.service.revoke_code("inv_admin_0001", "abuse", now=harness.clock())
    _expect_error(
        "trial_code_revoked",
        harness.service.reserve,
        first_user,
        "run-admin",
        "call-revoked-code",
        "deepseek_chat",
        10,
        now=harness.clock(),
    )
    assert harness.service.status(first_user)["reserved_micro"] == 0
    assert harness.scalar("SELECT COUNT(*) FROM trial_ledger_entries") == 0

    paused = harness.service.pause(now=harness.clock())
    assert paused["paused"] is True
    assert harness.service.status(second_user)["paused"] is True
    _expect_error(
        "trial_service_paused",
        harness.service.reserve,
        second_user,
        "run-admin",
        "call-paused",
        "deepseek_chat",
        10,
        now=harness.clock(),
    )
    resumed = harness.service.resume(now=harness.clock())
    assert resumed["paused"] is False
    reserved = harness.service.reserve(
        second_user, "run-admin", "call-live", "deepseek_chat", 10, now=harness.clock()
    )
    assert reserved.reserved_micro == 331
    assert harness.service.status(second_user)["reserved_micro"] == 331

    banned_code = harness.service.ban_code("inv_admin_0002", "chargeback", now=harness.clock())
    assert banned_code["code_id"] == "inv_admin_0002"
    assert banned_code["revoked"] is True
    assert banned_code["banned"] is True
    assert banned_code["user_id"] == second_user
    assert banned_code["trial_status"] == "suspended"
    assert banned_code["revoked_sessions"] == 1
    assert harness.scalar("SELECT status FROM users WHERE user_id=?", (second_user,)) == "disabled"
    assert (
        harness.scalar("SELECT status FROM trial_accounts WHERE user_id=?", (second_user,))
        == "suspended"
    )
    assert (
        harness.scalar("SELECT revoked_at FROM auth_sessions WHERE session_id=?", (second_session,))
        is not None
    )
    identity = IdentityService(harness.repositories)
    _expect_error("authentication_required", identity.principal_from_session, second_token)
    second_status = harness.service.status(second_user)
    assert second_status["bound"] is True
    assert second_status["status"] == "suspended"
    assert second_status["reserved_micro"] == 331
    assert second_status["available_micro"] == 9_669
    _expect_error(
        "trial_account_suspended",
        harness.service.reserve,
        second_user,
        "run-admin",
        "call-suspended",
        "deepseek_chat",
        10,
        now=harness.clock(),
    )
    _expect_error(
        "authentication_required",
        harness.service.redeem,
        second_user,
        harness.mint("inv_after_ban_0001"),
    )

    banned_user = harness.service.ban_user(first_user, now=harness.clock())
    assert banned_user["banned"] is True
    assert banned_user["user_status"] == "disabled"
    assert banned_user["trial_status"] == "suspended"
    assert banned_user["trial_bound"] is True
    assert banned_user["revoked_sessions"] == 1
    assert (
        harness.scalar("SELECT revoked_at FROM auth_sessions WHERE session_id=?", (first_session,))
        is not None
    )
    _expect_error("authentication_required", identity.principal_from_session, first_token)
    assert harness.service.status(first_user)["status"] == "suspended"
    _expect_error(
        "trial_account_suspended",
        harness.service.reserve,
        first_user,
        "run-admin",
        "call-first-suspended",
        "deepseek_chat",
        10,
        now=harness.clock(),
    )
    _expect_error("user_not_found", harness.service.ban_user, str(uuid4()))

    unused_ban = harness.service.ban_code("inv_never_redeemed", "abuse", now=harness.clock())
    assert unused_ban["banned"] is False
    assert unused_ban["user_id"] is None
    assert unused_ban["revoked"] is True
    _expect_error(
        "invite_code_revoked",
        harness.service.redeem,
        harness.create_user("New User"),
        harness.mint("inv_never_redeemed"),
    )

    summary = harness.service.set_budget(30_000, 5_000, now=harness.clock())
    assert summary["total_budget_micro"] == 30_000
    assert summary["daily_budget_micro"] == 5_000
    report = harness.service.report(now=harness.clock())
    assert report["paused"] is False
    assert report["total_budget_micro"] == 30_000
    assert report["total_spent_micro"] == 0
    assert report["total_reserved_micro"] == 331
    assert report["total_remaining_micro"] == 29_669
    assert report["daily_budget_micro"] == 5_000
    assert report["daily_spent_micro"] == 0
    assert report["daily_reserved_micro"] == 331
    assert report["daily_remaining_micro"] == 4_669
    assert report["accounts"]["suspended"] == 2
    assert report["accounts"]["total"] == 2
    assert report["redemptions"] == 2
    assert report["ledger"]["reserved"] == 1
    assert report["ledger"]["total"] == 1
    assert report["revoked_codes"] >= 4
    _assert_safe(report, first_code, second_code, first_token, second_token)


def test_deleted_user_keeps_redemption_used_and_ledger_accounting(tmp_path: Path) -> None:
    harness = TrialHarness(tmp_path)
    harness.set_budget()
    user_id = harness.create_user()
    token = harness.mint("inv_deleted_0001", budget_micro=10_000)
    harness.service.redeem(user_id, token)
    reservation = harness.service.reserve(
        user_id, "run-deleted", "call-deleted", "deepseek_chat", 10, now=harness.clock()
    )
    with harness.repositories.transaction() as tx:
        tx.execute("DELETE FROM users WHERE user_id=?", (user_id,))
    redemption = harness.query(
        "SELECT * FROM trial_redemptions WHERE code_id=?", ("inv_deleted_0001",)
    )
    assert len(redemption) == 1
    assert redemption[0]["user_id"] is None
    assert redemption[0]["granted_micro"] == 10_000
    assert harness.scalar("SELECT COUNT(*) FROM trial_accounts WHERE user_id=?", (user_id,)) == 0
    ledger = harness.query(
        "SELECT * FROM trial_ledger_entries WHERE ledger_id=?", (reservation.ledger_id,)
    )
    assert len(ledger) == 1
    assert ledger[0]["user_id"] is None
    assert ledger[0]["code_id"] == "inv_deleted_0001"
    assert ledger[0]["status"] == "reserved"
    other_user = harness.create_user("Other User")
    _expect_error("invite_code_already_used", harness.service.redeem, other_user, token)
    settled = harness.service.settle(
        reservation.ledger_id,
        cache_read_tokens=1,
        cache_miss_tokens=1,
        output_tokens=1,
        now=harness.clock(),
    )
    assert settled["settled_micro"] == 9
    control = harness.query("SELECT * FROM trial_global_control WHERE control_id='default'")[0]
    assert control["total_spent_micro"] == 9
    assert control["total_reserved_micro"] == 0
    assert control["daily_spent_micro"] == 9
    assert control["daily_reserved_micro"] == 0


def test_sqlite_trial_schema_is_strict_and_enforces_checks(tmp_path: Path) -> None:
    harness = TrialHarness(tmp_path)
    with harness.repositories.transaction() as tx:
        tables = {
            row["name"]: dict(row)
            for row in tx.execute("PRAGMA table_list").fetchall()
            if str(row["name"]).startswith("trial_") or row["name"] == "revoked_invite_codes"
        }
    expected_tables = {
        "trial_invite_codes",
        "trial_redemptions",
        "trial_accounts",
        "trial_ledger_entries",
        "revoked_invite_codes",
        "trial_global_control",
    }
    assert set(tables) == expected_tables
    for table in expected_tables:
        assert int(tables[table]["strict"]) == 1
    with sqlite3.connect(harness.path) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    control = harness.query("SELECT * FROM trial_global_control")
    assert len(control) == 1
    assert control[0]["control_id"] == "default"
    assert control[0]["paused"] == 0
    assert control[0]["total_budget_micro"] == 0
    assert control[0]["daily_budget_micro"] == 0

    user_id = harness.create_user()
    now = harness.clock().isoformat()
    with pytest.raises(sqlite3.IntegrityError), harness.repositories.transaction() as tx:
        tx.execute(
            "INSERT INTO trial_accounts(user_id,model_profile,total_granted_micro,"
            "spent_micro,reserved_micro,status,updated_at) VALUES(?,?,?,?,?,?,?)",
            (user_id, "deepseek_chat", 100, 80, 30, "active", now),
        )
    with pytest.raises(sqlite3.IntegrityError), harness.repositories.transaction() as tx:
        tx.execute(
            "INSERT INTO trial_accounts(user_id,model_profile,total_granted_micro,"
            "spent_micro,reserved_micro,status,updated_at) VALUES(?,?,?,?,?,?,?)",
            (user_id, "deepseek_chat", 100, 0, 0, "unknown", now),
        )
    with (
        pytest.raises(sqlite3.IntegrityError),
        harness.repositories.transaction() as tx,
    ):
        tx.execute(
            "INSERT INTO trial_ledger_entries(ledger_id,user_id,code_id,run_id,"
            "model_call_id,model_profile,status,reserved_micro,settled_micro,"
            "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                str(uuid4()),
                user_id,
                None,
                None,
                "call-bad",
                "deepseek_chat",
                "bogus",
                1,
                None,
                now,
                now,
            ),
        )
    ledger_id = str(uuid4())
    with harness.repositories.transaction() as tx:
        tx.execute(
            "INSERT INTO trial_ledger_entries(ledger_id,user_id,code_id,run_id,"
            "model_call_id,model_profile,status,reserved_micro,settled_micro,"
            "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                ledger_id,
                user_id,
                None,
                None,
                "call-unique",
                "deepseek_chat",
                "reserved",
                10,
                None,
                now,
                now,
            ),
        )
    with (
        pytest.raises(sqlite3.IntegrityError),
        harness.repositories.transaction() as tx,
    ):
        tx.execute(
            "INSERT INTO trial_ledger_entries(ledger_id,user_id,code_id,run_id,"
            "model_call_id,model_profile,status,reserved_micro,settled_micro,"
            "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                str(uuid4()),
                user_id,
                None,
                None,
                "call-unique",
                "deepseek_chat",
                "reserved",
                10,
                None,
                now,
                now,
            ),
        )


def _new_service_for_path(
    path: Path, clock: MutableClock, settings: TrialSettings | None = None
) -> TrialService:
    repositories = SqliteRepositorySet(SqliteDatabase(path, busy_timeout_ms=10_000))
    verifier = AeadInviteCodeVerifier(SECRET, now=clock)
    return TrialService(
        repositories,
        TrialRepository,
        verifier=verifier,
        profiles=[PROFILE],
        settings=settings,
        now=clock,
    )


def test_concurrent_same_cid_redemption_has_exactly_one_winner(tmp_path: Path) -> None:
    harness = TrialHarness(tmp_path)
    harness.set_budget()
    users = [harness.create_user(f"Concurrent {index}") for index in range(10)]
    token = harness.mint("inv_concurrent_0001", budget_micro=10_000)
    barrier = threading.Barrier(len(users))

    def worker(user_id: str) -> tuple[str, str]:
        service = _new_service_for_path(harness.path, harness.clock)
        barrier.wait(timeout=10)
        try:
            service.redeem(user_id, token)
            return ("ok", user_id)
        except ServiceError as exc:
            return ("error", exc.code)

    with ThreadPoolExecutor(max_workers=len(users)) as pool:
        results = list(pool.map(worker, users))
    assert sum(1 for outcome, _ in results if outcome == "ok") == 1
    errors = [detail for outcome, detail in results if outcome == "error"]
    assert errors == ["invite_code_already_used"] * (len(users) - 1)
    assert harness.scalar("SELECT COUNT(*) FROM trial_redemptions") == 1
    assert harness.scalar("SELECT COUNT(*) FROM trial_accounts") == 1


def test_concurrent_different_codes_for_same_user_respects_lifetime_limit(
    tmp_path: Path,
) -> None:
    harness = TrialHarness(tmp_path)
    harness.set_budget()
    user_id = harness.create_user()
    tokens = [harness.mint(f"inv_limit_{index:04d}", budget_micro=1_000) for index in range(6)]
    barrier = threading.Barrier(len(tokens))

    def worker(token: str) -> tuple[str, str]:
        service = _new_service_for_path(harness.path, harness.clock)
        barrier.wait(timeout=10)
        try:
            service.redeem(user_id, token)
            return ("ok", user_id)
        except ServiceError as exc:
            return ("error", exc.code)

    with ThreadPoolExecutor(max_workers=len(tokens)) as pool:
        results = list(pool.map(worker, tokens))
    assert sum(1 for outcome, _ in results if outcome == "ok") == 1
    errors = [detail for outcome, detail in results if outcome == "error"]
    assert errors == ["invite_code_limit_reached"] * (len(tokens) - 1)
    assert harness.scalar("SELECT COUNT(*) FROM trial_redemptions") == 1
    assert harness.service.status(user_id)["granted_micro"] == 1_000


def test_concurrent_reservations_do_not_oversell_account_or_daily_budget(tmp_path: Path) -> None:
    harness = TrialHarness(tmp_path)
    harness.set_budget(total_micro=10_000, daily_micro=10_000)
    user_id = harness.create_user()
    harness.service.redeem(user_id, harness.mint("inv_race_0001", budget_micro=500))
    barrier = threading.Barrier(6)

    def worker(index: int) -> tuple[str, int | str]:
        service = _new_service_for_path(harness.path, harness.clock)
        barrier.wait(timeout=10)
        try:
            reservation = service.reserve(
                user_id,
                "run-race",
                f"call-race-{index}",
                "deepseek_chat",
                10,
                now=harness.clock(),
            )
            return ("ok", reservation.reserved_micro)
        except ServiceError as exc:
            return ("error", exc.code)

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(worker, range(6)))
    assert [detail for outcome, detail in results if outcome == "ok"] == [331]
    errors = [detail for outcome, detail in results if outcome == "error"]
    assert errors == ["trial_quota_exhausted"] * 5
    status = harness.service.status(user_id)
    assert status["reserved_micro"] == 331
    assert status["spent_micro"] == 0
    assert status["available_micro"] == 169
    control = harness.query("SELECT * FROM trial_global_control WHERE control_id='default'")[0]
    assert control["total_reserved_micro"] == 331
    assert control["daily_reserved_micro"] == 331
    assert harness.scalar("SELECT COUNT(*) FROM trial_ledger_entries") == 1


def test_trial_admin_cli_database_commands_against_real_sqlite(tmp_path: Path) -> None:
    harness = TrialHarness(tmp_path)
    user_id = harness.create_user()
    token = harness.mint("inv_cli_admin_0001", budget_micro=10_000)
    harness.set_budget()
    harness.service.redeem(user_id, token)
    reservation = harness.service.reserve(
        user_id, "run-cli", "call-cli", "deepseek_chat", 10, now=harness.clock()
    )
    harness.service.mark_pending(reservation.ledger_id, now=harness.clock())
    env = {
        "OTAKUNEKO_DB_BACKEND": "sqlite",
        "OTAKUNEKO_SQLITE_PATH": str(harness.path),
        "OTAKUNEKO_TRIAL_ENABLED": "true",
    }

    def run(*argv: str) -> tuple[int, Any, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        code = trial_admin_main(
            list(argv), env=env, stdout=stdout, stderr=stderr, now=harness.clock()
        )
        payload = json.loads(stdout.getvalue()) if stdout.getvalue().strip() else None
        return code, payload, stderr.getvalue()

    code, payload, stderr = run("set-budget", "--total-cny", "20", "--daily-cny", "10")
    assert code == 0
    assert stderr == ""
    assert payload["total_budget_micro"] == 20_000_000
    assert payload["daily_budget_micro"] == 10_000_000
    assert payload["total_reserved_micro"] == 331
    assert payload["daily_reserved_micro"] == 331

    code, payload, _ = run("pause")
    assert code == 0
    assert payload["paused"] is True
    code, payload, _ = run("resume")
    assert code == 0
    assert payload["paused"] is False

    code, payload, _ = run(
        "reconcile",
        "--ledger-id",
        reservation.ledger_id,
        "--action",
        "settle",
        "--actual-micro",
        "9",
    )
    assert code == 0
    assert payload["status"] == "settled"
    assert payload["settled_micro"] == 9
    assert harness.service.status(user_id)["spent_micro"] == 9

    code, payload, _ = run("revoke", "--batch", "inv_cli_", "--reason", "cli recall")
    assert code == 0
    assert payload["pattern"] == "inv_cli_*"
    assert payload["reason"] == "cli recall"
    _expect_error(
        "invite_code_revoked",
        harness.service.redeem,
        harness.create_user("Recalled"),
        harness.mint("inv_cli_unused_0001"),
    )

    code, payload, _ = run("report")
    assert code == 0
    assert payload["total_budget_micro"] == 20_000_000
    assert payload["total_spent_micro"] == 9
    assert payload["total_reserved_micro"] == 0
    assert payload["daily_spent_micro"] == 9
    assert payload["daily_reserved_micro"] == 0
    assert payload["accounts"]["active"] == 1
    assert payload["redemptions"] == 1
    assert payload["service_enabled"] is True
    _assert_safe(payload, token)

    session_id, session_token = harness.create_session(user_id)
    code, payload, _ = run("ban", "--user-id", user_id, "--reason", "cli ban")
    assert code == 0
    assert payload["banned"] is True
    assert payload["revoked_sessions"] == 1
    assert (
        harness.scalar("SELECT status FROM trial_accounts WHERE user_id=?", (user_id,))
        == "suspended"
    )
    assert (
        harness.scalar("SELECT revoked_at FROM auth_sessions WHERE session_id=?", (session_id,))
        is not None
    )
    _expect_error(
        "authentication_required",
        IdentityService(harness.repositories).principal_from_session,
        session_token,
    )

    code, payload, _ = run("ban")
    assert code == 2
    assert payload is None
    code, payload, _ = run("reconcile", "--ledger-id", str(uuid4()), "--action", "release")
    assert code == 2
    assert payload is None
    code, payload, stderr = run(
        "reconcile",
        "--ledger-id",
        reservation.ledger_id,
        "--action",
        "release",
    )
    assert code == 2
    assert payload is None
    assert "trial_ledger_settled" in stderr


def test_stateful_short_codes_issue_redeem_revoke_expiry_and_batch_collision(
    tmp_path: Path,
) -> None:
    harness = TrialHarness(tmp_path)
    harness.set_budget()

    # Channel auto-allocates <channel>_<YYYYMMDD>_<NN> without collision.
    first_batch = harness.service.issue_short_codes(
        channel="wx",
        count=3,
        profile="deepseek_chat",
        budget_micro=2_000_000,
        expires_at=harness.clock() + timedelta(days=7),
    )
    assert first_batch["batch"] == "wx_20261221_01"
    assert first_batch["global_budget_configured"] is True
    assert len(first_batch["codes"]) == 3
    first_codes = first_batch["codes"]
    assert [c["cid"] for c in first_codes] == [
        "wx_20261221_01_0001",
        "wx_20261221_01_0002",
        "wx_20261221_01_0003",
    ]

    second_batch = harness.service.issue_short_codes(
        channel="wx",
        count=1,
        profile="deepseek_chat",
        budget_micro=1_000_000,
    )
    assert second_batch["batch"] == "wx_20261221_02"

    # Reusing an existing explicit batch id is rejected before inserting any rows.
    _expect_error(
        "invite_batch_already_exists",
        harness.service.issue_short_codes,
        batch="wx_20261221_01",
        count=1,
        profile="deepseek_chat",
        budget_micro=1_000_000,
    )
    # Unconfigured profile is rejected by default.
    _expect_error(
        "trial_profile_unavailable",
        harness.service.issue_short_codes,
        batch="bad_profile_01",
        count=1,
        profile="deepseek-chat",
        budget_micro=1_000_000,
    )

    # Empty profiles config also rejects unless allow_unconfigured_profile=True.
    empty_profile_service = TrialService(
        harness.repositories,
        TrialRepository,
        verifier=AeadInviteCodeVerifier(SECRET),
        profiles=(),
        enabled=True,
    )
    _expect_error(
        "trial_profile_unavailable",
        empty_profile_service.issue_short_codes,
        batch="empty_profiles_01",
        count=1,
        profile="deepseek_chat",
        budget_micro=1_000_000,
    )

    # Plaintext short codes are never persisted in SQLite.
    stored_rows = harness.query("SELECT * FROM trial_invite_codes")
    assert len(stored_rows) == 4
    serialized_db = json.dumps(stored_rows)
    for item in first_codes + second_batch["codes"]:
        assert item["code"] not in serialized_db

    # Case-insensitive + whitespace-tolerant redemption succeeds and shares the same ledger.
    alice = harness.create_user("Alice")
    redeemed = harness.service.redeem(alice, f"  {first_codes[0]['code'].lower()}  ")
    assert redeemed["bound"] is True
    assert redeemed["granted_micro"] == 2_000_000
    _assert_safe(redeemed, first_codes[0]["code"])

    # Unknown short code of valid format fails with invalid_invite_code.
    bob = harness.create_user("Bob")
    _expect_error("invalid_invite_code", harness.service.redeem, bob, "NEKO-2345-6789")

    # Single-code revocation blocks that code while leaving sibling codes intact.
    harness.service.revoke_code(first_codes[1]["cid"], "leaked")
    _expect_error("invite_code_revoked", harness.service.redeem, bob, first_codes[1]["code"])

    # Batch summary reflects redeemed/revoked/available accurately without secrets or hashes.
    batches = harness.service.list_batches()
    by_batch = {b["batch"]: b for b in batches}
    assert by_batch["wx_20261221_01"]["issued"] == 3
    assert by_batch["wx_20261221_01"]["redeemed"] == 1
    assert by_batch["wx_20261221_01"]["revoked"] == 1
    assert by_batch["wx_20261221_01"]["expired"] == 0
    assert by_batch["wx_20261221_01"]["available"] == 1
    assert "code_hash" not in json.dumps(batches)
    for item in first_codes:
        assert item["code"] not in json.dumps(batches)

    # Expiry blocks redemption after expires_at and updates batch counts.
    harness.clock.set(harness.clock() + timedelta(days=8))
    _expect_error("invite_code_expired", harness.service.redeem, bob, first_codes[2]["code"])
    expired_summary = harness.service.list_batches(batch_id="wx_20261221_01")[0]
    assert expired_summary["expired"] == 1
    assert expired_summary["available"] == 0

    # Batch prefix revocation also revokes stateful short codes.
    harness.service.revoke_batch_prefix("wx_20261221_02", "channel recall")
    _expect_error(
        "invite_code_revoked",
        harness.service.redeem,
        bob,
        second_batch["codes"][0]["code"],
    )


def test_stateful_short_code_concurrent_redemption_only_succeeds_once(tmp_path: Path) -> None:
    harness = TrialHarness(tmp_path)
    harness.set_budget()
    issued = harness.service.issue_short_codes(
        channel="race",
        count=1,
        profile="deepseek_chat",
        budget_micro=1_000_000,
    )
    short_code = issued["codes"][0]["code"]
    users = [harness.create_user(f"Racer{i}") for i in range(6)]
    barrier = threading.Barrier(len(users))

    def worker(uid: str) -> str:
        barrier.wait()
        try:
            harness.service.redeem(uid, short_code)
            return "ok"
        except ServiceError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=len(users)) as pool:
        outcomes = list(pool.map(worker, users))
    assert outcomes.count("ok") == 1
    assert outcomes.count("invite_code_already_used") == len(users) - 1


def test_trial_admin_cli_issue_and_batches_commands(tmp_path: Path) -> None:
    harness = TrialHarness(tmp_path)
    env = {
        "OTAKUNEKO_DB_BACKEND": "sqlite",
        "OTAKUNEKO_SQLITE_PATH": str(harness.path),
        "OTAKUNEKO_INVITE_TOKEN_SECRET": SECRET.hex(),
        "OTAKUNEKO_TRIAL_PROFILES_JSON": json.dumps(
            {
                "deepseek_chat": {
                    "display_name": "DeepSeek Chat",
                    "model_name": "deepseek-chat",
                    "endpoint": "https://api.example.invalid/v1",
                    "upstream_api_key": UPSTREAM_KEY,
                    "cache_hit_micro_per_1m": 100_000,
                    "cache_miss_micro_per_1m": 1_000_000,
                    "output_micro_per_1m": 2_000_000,
                    "max_output_tokens": 1024,
                }
            }
        ),
        "OTAKUNEKO_TRIAL_ENABLED": "true",
    }

    manifest_json = tmp_path / "manifests" / "batch.json"
    manifest_csv = tmp_path / "manifests" / "batch.csv"
    stdout = io.StringIO()
    stderr = io.StringIO()
    exit_code = trial_admin_main(
        [
            "issue",
            "--channel",
            "discord",
            "--count",
            "2",
            "--budget-cny",
            "2.5",
            "--profile",
            "deepseek_chat",
            "--expires-days",
            "14",
            "--out",
            str(manifest_json),
            "--csv",
            str(manifest_csv),
        ],
        env=env,
        stdout=stdout,
        stderr=stderr,
        now=harness.clock(),
    )
    assert exit_code == 0, stderr.getvalue()
    # Global budget is still 0, so CLI warns operator on stderr.
    assert "global trial budget is 0" in stderr.getvalue()
    lines = stdout.getvalue().strip().splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("discord_20261221_01_0001 NEKO-")
    assert SECRET.hex() not in stdout.getvalue()
    assert UPSTREAM_KEY not in stdout.getvalue()

    manifest = json.loads(manifest_json.read_text(encoding="utf-8"))
    assert manifest["batch"] == "discord_20261221_01"
    assert manifest["budget_micro"] == 2_500_000
    assert manifest["global_budget_configured"] is False

    rows = list(csv.DictReader(io.StringIO(manifest_csv.read_text(encoding="utf-8"))))
    assert len(rows) == 2
    assert rows[0]["cid"] == "discord_20261221_01_0001"
    assert rows[0]["budget_cny"] == "2.5"
    assert rows[0]["channel"] == "discord"
    assert "recipient" in rows[0] and "notes" in rows[0]

    batches_out = io.StringIO()
    batches_err = io.StringIO()
    assert (
        trial_admin_main(
            ["batches"],
            env=env,
            stdout=batches_out,
            stderr=batches_err,
            now=harness.clock(),
        )
        == 0
    )
    batches_payload = json.loads(batches_out.getvalue())
    assert batches_payload["batches"][0]["batch"] == "discord_20261221_01"
    assert batches_payload["batches"][0]["issued"] == 2
    assert batches_payload["batches"][0]["available"] == 2
    assert rows[0]["code"] not in batches_out.getvalue()
