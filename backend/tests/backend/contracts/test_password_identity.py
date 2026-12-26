from __future__ import annotations

import hashlib
import threading
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from argon2 import PasswordHasher

from otakuneko_services.contracts import ServiceError
from otakuneko_services.identity import IdentityService


class Clock:
    def __init__(self, start: datetime) -> None:
        self.current = start

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs: float) -> None:
        self.current += timedelta(**kwargs)


def _service(repositories, clock: Clock | None = None, **kwargs) -> IdentityService:
    options: dict[str, object] = {
        "allow_remote_registration": True,
        "deployment_mode": "server_multi_user",
    }
    options.update(kwargs)
    if clock is not None:
        options["now"] = clock
    return IdentityService(repositories, **options)


def _error(code: str, function, *args, **kwargs) -> ServiceError:
    with pytest.raises(ServiceError) as excinfo:
        function(*args, **kwargs)
    assert excinfo.value.code == code
    return excinfo.value


def _credential_row(repositories, user_id: str) -> dict[str, object]:
    with repositories.transaction() as tx:
        row = tx.execute(
            "SELECT * FROM password_credentials WHERE user_id=?", (user_id,)
        ).fetchone()
    assert row is not None
    return dict(row)


def _session_rows(repositories, user_id: str) -> list[dict[str, object]]:
    with repositories.transaction() as tx:
        rows = tx.execute(
            "SELECT * FROM auth_sessions WHERE user_id=? ORDER BY issued_at, session_id",
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


@pytest.mark.parametrize(
    "username",
    [
        "ab",
        "a" * 33,
        "_alice",
        "-alice",
        "alice_",
        "alice-",
        "alice bob",
        "alice\tbob",
        "alice!",
        "Älice",
        "system:root",
        "",
        "   ",
    ],
)
def test_register_rejects_invalid_usernames(sqlite_repositories, username):
    identity = _service(sqlite_repositories)

    _error("invalid_username", identity.register_with_password, username, "CorrectHorse1")

    with sqlite_repositories.transaction() as tx:
        assert tx.execute("SELECT count(*) AS count FROM users").fetchone()["count"] == 0
        count = tx.execute("SELECT count(*) AS count FROM password_credentials").fetchone()
        assert count["count"] == 0


@pytest.mark.parametrize(
    "password",
    [
        "short",
        "x" * 129,
        "密" * 50,
    ],
)
def test_register_rejects_invalid_passwords(sqlite_repositories, password):
    identity = _service(sqlite_repositories)

    _error("invalid_password", identity.register_with_password, "alice", password)

    with sqlite_repositories.transaction() as tx:
        assert tx.execute("SELECT count(*) AS count FROM users").fetchone()["count"] == 0


def test_register_accepts_boundary_values(sqlite_repositories):
    identity = _service(sqlite_repositories)
    for username, password in (
        ("abc", "x" * 128),
        ("a" * 32, "密码密码密码密码"),
        ("A_1-b", "CorrectHorse1"),
    ):
        user, token, recovery = identity.register_with_password(username, password)
        assert user.display_name == username
        assert identity.principal_from_session(token).principal_id == user.user_id
        assert recovery


def test_register_validates_display_name_and_registration_flag(sqlite_repositories):
    disabled = IdentityService(sqlite_repositories, deployment_mode="server_multi_user")
    _error("registration_disabled", disabled.register_with_password, "alice", "CorrectHorse1")

    identity = _service(sqlite_repositories)
    for display_name in ("", "   ", "x" * 129):
        _error(
            "invalid_display_name",
            identity.register_with_password,
            "alice",
            "CorrectHorse1",
            display_name,
        )

    user, _, _ = identity.register_with_password("  Alice  ", "CorrectHorse1")
    assert user.display_name == "Alice"
    error = _error(
        "username_already_taken", identity.register_with_password, "alice", "CorrectHorse1"
    )
    assert "CorrectHorse1" not in str(error)


def test_password_registration_persists_phc_and_hashed_recovery_code(sqlite_repositories):
    clock = Clock(datetime(2026, 3, 1, 12, 0, tzinfo=UTC))
    identity = _service(sqlite_repositories, clock)

    first, first_token, first_recovery = identity.register_with_password(
        "  Alice  ", "CorrectHorse1", display_name="Alice Display"
    )
    second, second_token, second_recovery = identity.register_with_password("Bob", "CorrectHorse2")

    assert first.display_name == "Alice Display"
    assert second.display_name == "Bob"
    assert first.status == second.status == "active"
    assert first.user_id != second.user_id
    assert first.tenant_id != second.tenant_id
    assert first.tenant_id != first.user_id
    assert UUID(first.tenant_id).version == 4
    assert first_token != second_token
    assert first_recovery != second_recovery
    assert len(first_recovery) >= 32

    row = _credential_row(sqlite_repositories, first.user_id)
    assert row["username"] == "Alice"
    assert row["normalized_username"] == "alice"
    assert row["failed_attempts"] == 0
    assert row["locked_until"] is None
    password_hash = str(row["password_hash"])
    assert password_hash.startswith("$argon2id$v=19$m=19456,t=2,p=1$")
    assert "CorrectHorse1" not in password_hash
    recovery_hash = str(row["recovery_code_hash"])
    assert len(recovery_hash) == 64
    assert first_recovery not in recovery_hash
    assert recovery_hash != first_recovery

    sessions = _session_rows(sqlite_repositories, first.user_id)
    assert len(sessions) == 1
    session = sessions[0]
    assert session["auth_method"] == "password"
    assert session["token_digest"] == hashlib.sha256(first_token.encode()).hexdigest()
    assert first_token not in str(session["token_digest"])
    assert session["issued_at"] == clock.current.isoformat()
    assert session["expires_at"] == (clock.current + timedelta(days=7)).isoformat()
    assert session["absolute_expires_at"] == (clock.current + timedelta(days=30)).isoformat()
    assert session["last_seen_at"] == clock.current.isoformat()

    with sqlite_repositories.transaction() as tx:
        columns = {column["name"] for column in tx.execute("PRAGMA table_info(auth_sessions)")}
    assert "absolute_expires_at" in columns


def test_duplicate_username_is_case_insensitive_and_rolls_back(sqlite_repositories):
    identity = _service(sqlite_repositories)
    user, _, _ = identity.register_with_password("Alice", "CorrectHorse1")

    for candidate in ("alice", "ALICE", "aLiCe"):
        _error("username_already_taken", identity.register_with_password, candidate, "OtherHorse2")

    with sqlite_repositories.transaction() as tx:
        assert tx.execute("SELECT count(*) AS count FROM users").fetchone()["count"] == 1
        count = tx.execute("SELECT count(*) AS count FROM password_credentials").fetchone()
        assert count["count"] == 1
        count = tx.execute("SELECT count(*) AS count FROM auth_sessions").fetchone()
        assert count["count"] == 1
    token = identity.login_with_password("alice", "CorrectHorse1")
    assert identity.principal_from_session(token).principal_id == user.user_id


def test_concurrent_registration_allows_only_one_normalized_username(sqlite_repositories):
    identity = _service(sqlite_repositories)
    barrier = threading.Barrier(2)
    outcomes: list[tuple[str, object]] = []
    lock = threading.Lock()

    def register(username: str, password: str) -> None:
        barrier.wait()
        try:
            result = identity.register_with_password(username, password)
        except ServiceError as exc:
            with lock:
                outcomes.append(("error", exc.code))
        else:
            with lock:
                outcomes.append(("ok", result[0].user_id))

    threads = [
        threading.Thread(target=register, args=("Alice", "CorrectHorse1")),
        threading.Thread(target=register, args=("alice", "CorrectHorse2")),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(kind for kind, _ in outcomes) == ["error", "ok"]
    assert [value for kind, value in outcomes if kind == "error"] == ["username_already_taken"]
    with sqlite_repositories.transaction() as tx:
        assert tx.execute("SELECT count(*) AS count FROM users").fetchone()["count"] == 1
        count = tx.execute("SELECT count(*) AS count FROM password_credentials").fetchone()
        assert count["count"] == 1
        count = tx.execute("SELECT count(*) AS count FROM auth_sessions").fetchone()
        assert count["count"] == 1


def test_login_failures_lock_account_and_success_resets_state(sqlite_repositories):
    clock = Clock(datetime(2026, 4, 1, 8, 0, tzinfo=UTC))
    identity = _service(sqlite_repositories, clock, failed_login_limit=3, login_lock_seconds=60)
    user, _, _ = identity.register_with_password("Alice", "CorrectHorse1")

    for expected in (1, 2):
        _error("invalid_credentials", identity.login_with_password, "alice", "WrongHorse9")
        row = _credential_row(sqlite_repositories, user.user_id)
        assert row["failed_attempts"] == expected
        assert row["locked_until"] is None

    _error("invalid_credentials", identity.login_with_password, "alice", "WrongHorse9")
    row = _credential_row(sqlite_repositories, user.user_id)
    assert row["failed_attempts"] == 3
    assert row["locked_until"] == (clock.current + timedelta(seconds=60)).isoformat()

    error = _error("rate_limited", identity.login_with_password, "alice", "CorrectHorse1")
    assert error.retry_after_seconds == 60
    clock.advance(seconds=20)
    error = _error("rate_limited", identity.login_with_password, "alice", "WrongHorse9")
    assert error.retry_after_seconds == 40
    assert _credential_row(sqlite_repositories, user.user_id)["failed_attempts"] == 3

    clock.advance(seconds=41)
    token = identity.login_with_password("ALICE", "CorrectHorse1")
    principal = identity.principal_from_session(token)
    assert principal.principal_id == user.user_id
    assert principal.auth_method == "password"
    row = _credential_row(sqlite_repositories, user.user_id)
    assert row["failed_attempts"] == 0
    assert row["locked_until"] is None


def test_login_rejects_unknown_and_disabled_users_uniformly(sqlite_repositories):
    identity = _service(sqlite_repositories)
    _error("invalid_credentials", identity.login_with_password, "nobody", "CorrectHorse1")

    user, token, _ = identity.register_with_password("alice", "CorrectHorse1")
    context = identity.context_from_session(token)
    identity.disable_user(context)
    _error("invalid_credentials", identity.login_with_password, "alice", "CorrectHorse1")
    _error("authentication_required", identity.principal_from_session, token)
    assert _credential_row(sqlite_repositories, user.user_id)["failed_attempts"] == 0


def test_missing_user_login_runs_dummy_argon2_verification(sqlite_repositories, monkeypatch):
    identity = _service(sqlite_repositories)
    calls: list[str] = []
    original_verify = PasswordHasher.verify

    def recording_verify(self, hash: str, password: str) -> bool:
        calls.append(hash)
        return original_verify(self, hash, password)

    monkeypatch.setattr(PasswordHasher, "verify", recording_verify)
    _error("invalid_credentials", identity.login_with_password, "nobody", "CorrectHorse1")

    assert len(calls) == 1
    assert calls[0].startswith("$argon2id$")
    assert calls[0] != "CorrectHorse1"


def test_recovery_code_is_single_use_and_revokes_all_sessions(sqlite_repositories):
    identity = _service(sqlite_repositories)
    user, first_token, recovery_code = identity.register_with_password("Alice", "CorrectHorse1")
    second_token = identity.login_with_password("alice", "CorrectHorse1")

    new_recovery = identity.recover_with_password("ALICE", recovery_code, "CorrectHorse2")
    assert new_recovery != recovery_code
    assert len(new_recovery) >= 32
    sessions = _session_rows(sqlite_repositories, user.user_id)
    assert len(sessions) == 2
    assert all(session["revoked_at"] is not None for session in sessions)
    for token in (first_token, second_token):
        _error("authentication_required", identity.principal_from_session, token)
    _error("invalid_credentials", identity.login_with_password, "alice", "CorrectHorse1")
    _error(
        "invalid_recovery_code",
        identity.recover_with_password,
        "alice",
        recovery_code,
        "CorrectHorse3",
    )

    row = _credential_row(sqlite_repositories, user.user_id)
    assert row["recovery_code_hash"] is not None
    assert str(row["recovery_code_hash"]) != new_recovery
    assert new_recovery not in str(row["recovery_code_hash"])
    assert len(_session_rows(sqlite_repositories, user.user_id)) == 2

    token = identity.login_with_password("alice", "CorrectHorse2")
    assert identity.principal_from_session(token).principal_id == user.user_id
    newest = identity.recover_with_password("alice", new_recovery, "CorrectHorse3")
    assert newest != new_recovery
    assert identity.login_with_password("alice", "CorrectHorse3")


def test_recovery_failures_are_uniform(sqlite_repositories):
    identity = _service(sqlite_repositories)
    _, _, recovery = identity.register_with_password("alice", "CorrectHorse1")
    _error(
        "invalid_recovery_code",
        identity.recover_with_password,
        "nobody",
        "some-code",
        "CorrectHorse2",
    )
    _error(
        "invalid_recovery_code",
        identity.recover_with_password,
        "alice",
        "wrong-code",
        "CorrectHorse2",
    )
    _error("invalid_password", identity.recover_with_password, "alice", recovery, "short")

    _, token, bob_recovery = identity.register_with_password("bob", "CorrectHorse2")
    identity.disable_user(identity.context_from_session(token))
    _error(
        "invalid_recovery_code",
        identity.recover_with_password,
        "bob",
        bob_recovery,
        "CorrectHorse3",
    )
    assert identity.login_with_password("alice", "CorrectHorse1")


def test_concurrent_recovery_has_a_single_winner(sqlite_repositories):
    identity = _service(sqlite_repositories)
    user, _, recovery_code = identity.register_with_password("alice", "CorrectHorse1")
    barrier = threading.Barrier(2)
    outcomes: list[tuple[str, object]] = []
    lock = threading.Lock()

    def recover(password: str) -> None:
        barrier.wait()
        try:
            identity.recover_with_password("alice", recovery_code, password)
        except ServiceError as exc:
            with lock:
                outcomes.append(("error", exc.code))
        else:
            with lock:
                outcomes.append(("ok", password))

    threads = [
        threading.Thread(target=recover, args=("WinnerHorse1",)),
        threading.Thread(target=recover, args=("LoserHorse2",)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(kind for kind, _ in outcomes) == ["error", "ok"]
    assert [value for kind, value in outcomes if kind == "error"] == ["invalid_recovery_code"]
    winning_password = next(value for kind, value in outcomes if kind == "ok")
    sessions = _session_rows(sqlite_repositories, user.user_id)
    assert len(sessions) == 1
    assert all(session["revoked_at"] is not None for session in sessions)
    successes = 0
    for password in ("WinnerHorse1", "LoserHorse2"):
        try:
            identity.login_with_password("alice", password)
        except ServiceError as exc:
            assert exc.code == "invalid_credentials"
        else:
            successes += 1
            assert password == winning_password
    assert successes == 1


def test_change_password_keeps_current_session_and_revokes_others(sqlite_repositories):
    clock = Clock(datetime(2026, 5, 1, 9, 0, tzinfo=UTC))
    identity = _service(sqlite_repositories, clock)
    user, current_token, _ = identity.register_with_password("alice", "CorrectHorse1")
    other_token = identity.login_with_password("alice", "CorrectHorse1")
    third_token = identity.login_with_password("alice", "CorrectHorse1")
    context = identity.context_from_session(current_token)

    _error("invalid_password", identity.change_password, context, "CorrectHorse1", "short")
    _error(
        "invalid_credentials",
        identity.change_password,
        context,
        "WrongHorse9",
        "CorrectHorse2",
    )
    _error("invalid_credentials", identity.login_with_password, "alice", "CorrectHorse2")
    assert identity.principal_from_session(other_token).principal_id == user.user_id

    identity.change_password(context, "CorrectHorse1", "CorrectHorse2")
    assert identity.principal_from_session(current_token).principal_id == user.user_id
    for token in (other_token, third_token):
        _error("authentication_required", identity.principal_from_session, token)
    _error("invalid_credentials", identity.login_with_password, "alice", "CorrectHorse1")
    fresh_token = identity.login_with_password("alice", "CorrectHorse2")
    assert identity.principal_from_session(fresh_token).principal_id == user.user_id

    fresh_context = identity.context_from_session(fresh_token)
    identity.revoke_session(fresh_context)
    _error(
        "authentication_required",
        identity.change_password,
        fresh_context,
        "CorrectHorse2",
        "CorrectHorse3",
    )

    clock.advance(days=30)
    _error(
        "authentication_required",
        identity.change_password,
        context,
        "CorrectHorse2",
        "CorrectHorse3",
    )
    _error("authentication_required", identity.logout_all_sessions, context)


def test_logout_all_sessions_revokes_every_session_including_current(sqlite_repositories):
    identity = _service(sqlite_repositories)
    user, first_token, _ = identity.register_with_password("alice", "CorrectHorse1")
    second_token = identity.login_with_password("alice", "CorrectHorse1")
    context = identity.context_from_session(first_token)

    identity.logout_all_sessions(context)

    for token in (first_token, second_token):
        _error("authentication_required", identity.principal_from_session, token)
    _error("authentication_required", identity.logout_all_sessions, context)
    sessions = _session_rows(sqlite_repositories, user.user_id)
    assert all(session["revoked_at"] is not None for session in sessions)


def test_sliding_refresh_is_throttled_capped_and_absolute_expiry_wins(sqlite_repositories):
    start = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    clock = Clock(start)
    identity = _service(sqlite_repositories, clock)
    user, token, _ = identity.register_with_password("alice", "CorrectHorse1")

    initial = _session_rows(sqlite_repositories, user.user_id)[0]
    assert initial["expires_at"] == (start + timedelta(days=7)).isoformat()
    assert initial["absolute_expires_at"] == (start + timedelta(days=30)).isoformat()
    assert initial["last_seen_at"] == start.isoformat()

    clock.advance(minutes=59)
    assert identity.principal_from_session(token).principal_id == user.user_id
    throttled = _session_rows(sqlite_repositories, user.user_id)[0]
    assert throttled["expires_at"] == initial["expires_at"]
    assert throttled["last_seen_at"] == initial["last_seen_at"]

    refreshed_at = start + timedelta(hours=1, minutes=1)
    clock.current = refreshed_at
    assert identity.principal_from_session(token).principal_id == user.user_id
    refreshed = _session_rows(sqlite_repositories, user.user_id)[0]
    assert refreshed["last_seen_at"] == refreshed_at.isoformat()
    assert refreshed["expires_at"] == (refreshed_at + timedelta(days=7)).isoformat()

    clock.advance(minutes=30)
    assert identity.principal_from_session(token).principal_id == user.user_id
    unchanged = _session_rows(sqlite_repositories, user.user_id)[0]
    assert unchanged["expires_at"] == refreshed["expires_at"]
    assert unchanged["last_seen_at"] == refreshed["last_seen_at"]

    for day in (7, 13, 19):
        clock.current = start + timedelta(days=day)
        assert identity.principal_from_session(token).principal_id == user.user_id

    near_absolute = start + timedelta(days=25)
    clock.current = near_absolute
    assert identity.principal_from_session(token).principal_id == user.user_id
    capped = _session_rows(sqlite_repositories, user.user_id)[0]
    assert capped["last_seen_at"] == near_absolute.isoformat()
    assert capped["expires_at"] == (start + timedelta(days=30)).isoformat()
    assert capped["absolute_expires_at"] == (start + timedelta(days=30)).isoformat()

    clock.current = start + timedelta(days=29)
    assert identity.principal_from_session(token).principal_id == user.user_id
    clock.current = start + timedelta(days=30) - timedelta(seconds=1)
    assert identity.principal_from_session(token).principal_id == user.user_id
    clock.current = start + timedelta(days=30)
    _error("authentication_required", identity.principal_from_session, token)

    clock.current = start
    _, idle_token, _ = identity.register_with_password("bob", "CorrectHorse2")
    clock.current = start + timedelta(days=7, seconds=1)
    _error("authentication_required", identity.principal_from_session, idle_token)


def test_server_multi_user_rejects_local_auth_and_local_setup_sessions(sqlite_repositories):
    server = IdentityService(
        sqlite_repositories,
        local_setup_secret="one-time-setup-secret",
        deployment_mode="server_multi_user",
    )
    _error(
        "local_auth_disabled",
        server.initialize_local_owner,
        "one-time-setup-secret",
        display_name="Owner",
    )
    _error("local_auth_disabled", server.issue_local_session)
    _error("local_auth_disabled", server.login_with_username, "owner", "anything")

    local = IdentityService(sqlite_repositories, local_setup_secret="one-time-setup-secret")
    owner = local.initialize_local_owner("one-time-setup-secret", display_name="Local Owner")
    local_token = local.issue_local_session()
    assert local.principal_from_session(local_token).principal_id == owner.user_id

    _error("authentication_required", server.principal_from_session, local_token)
    _error(
        "authentication_required",
        server.change_password,
        local.context_from_session(local_token),
        "irrelevant",
        "CorrectHorse1",
    )


def test_local_single_user_mode_keeps_existing_behavior(sqlite_repositories):
    identity = IdentityService(sqlite_repositories, local_setup_secret="one-time-setup-secret")
    assert identity.deployment_mode == "local_single_user"
    owner = identity.initialize_local_owner("one-time-setup-secret", display_name="Local Owner")
    token = identity.issue_local_session()
    principal = identity.principal_from_session(token)
    assert principal.principal_id == owner.user_id
    assert principal.auth_method == "local_setup"
    assert token not in principal.session_ref
    context = identity.context_from_session(token)
    assert context.session_ref
    _error("authentication_required", identity.login_with_username, "owner", "anything")

    session = _session_rows(sqlite_repositories, owner.user_id)[0]
    assert session["auth_method"] == "local_setup"
    assert session["absolute_expires_at"] == session["expires_at"]
    issued_at = datetime.fromisoformat(str(session["issued_at"]))
    expires_at = datetime.fromisoformat(str(session["expires_at"]))
    assert expires_at - issued_at == timedelta(hours=12)
    identity.revoke_session(context)
    _error("authentication_required", identity.principal_from_session, token)


def test_legal_consent_validation_and_atomic_persistence(sqlite_repositories):
    identity = _service(
        sqlite_repositories,
        legal_terms_version="terms-v1",
        legal_privacy_version="privacy-v1",
    )
    _error(
        "legal_consent_required",
        identity.validate_legal_consent,
        accepted=False,
        terms_version="terms-v1",
        privacy_version="privacy-v1",
    )
    _error(
        "legal_consent_required",
        identity.validate_legal_consent,
        accepted=True,
        terms_version="",
        privacy_version="privacy-v1",
    )
    _error(
        "legal_version_outdated",
        identity.validate_legal_consent,
        accepted=True,
        terms_version="terms-old",
        privacy_version="privacy-v1",
    )
    consent = identity.validate_legal_consent(
        accepted=True,
        terms_version="terms-v1",
        privacy_version="privacy-v1",
    )
    assert consent == ("terms-v1", "privacy-v1")

    user, _, _ = identity.register_with_password(
        "consent_user", "CorrectHorse1", legal_consent=consent
    )
    identity.login_with_password("consent_user", "CorrectHorse1", legal_consent=consent)
    with sqlite_repositories.transaction() as tx:
        rows = tx.list_legal_consents(user.user_id)
    assert len(rows) == 2
    assert {row["scene"] for row in rows} == {"register", "login"}
    assert all(
        row["terms_version"] == "terms-v1" and row["privacy_version"] == "privacy-v1"
        for row in rows
    )
