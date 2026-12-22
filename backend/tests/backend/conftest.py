from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from importlib import import_module
from uuid import uuid4

import pytest

from otakuneko_infrastructure.auth import VerifiedExternalIdentity
from otakuneko_infrastructure.database import PostgresDatabase, SqliteDatabase
from otakuneko_infrastructure.repository_sets import PostgresRepositorySet, SqliteRepositorySet
from otakuneko_services.context import ServiceRequestContext
from otakuneko_services.identity import IdentityService


class FakeExternalIdentityVerifier:
    def __init__(self) -> None:
        self._assertions: dict[str, VerifiedExternalIdentity] = {}

    def add(self, credential: str, assertion: VerifiedExternalIdentity) -> None:
        self._assertions[credential] = assertion

    def verify(self, credential: str) -> VerifiedExternalIdentity:
        try:
            return self._assertions[credential]
        except KeyError as exc:
            raise ValueError("unknown test credential") from exc


@pytest.fixture
def fake_identity_verifier() -> FakeExternalIdentityVerifier:
    return FakeExternalIdentityVerifier()


@pytest.fixture
def sqlite_repositories(tmp_path) -> Iterator[SqliteRepositorySet]:
    repositories = SqliteRepositorySet(SqliteDatabase(tmp_path / "business.sqlite3"))
    repositories.migrate()
    yield repositories


@pytest.fixture
def repository_sets(tmp_path) -> Iterator[list[tuple[str, object]]]:
    """The same repository cases run against each available real database."""
    sqlite = SqliteRepositorySet(SqliteDatabase(tmp_path / "contract.sqlite3"))
    sqlite.migrate()
    yield [("sqlite", sqlite)]


@pytest.fixture
def owner_and_context(sqlite_repositories):
    identity = IdentityService(sqlite_repositories, local_setup_secret="one-time-setup-secret")
    owner = identity.initialize_local_owner("one-time-setup-secret", display_name="Local Owner")
    token = identity.issue_local_session()
    context = identity.context_from_session(token)
    return identity, owner, token, context


def user_context(user_id: str, tenant_id: str = "tenant-test") -> ServiceRequestContext:
    return ServiceRequestContext(
        principal_id=user_id,
        principal_kind="user",
        tenant_id=tenant_id,
        scopes=frozenset(
            {
                "catalog.read",
                "catalog.local.write",
                "sync.read",
                "sync.write",
                "sync.authorize",
                "library.read",
                "library.write",
                "progress.read",
                "progress.write",
                "calendar.read",
                "calendar.write",
                "calendar.propose",
                "profile.read",
                "profile.write",
                "settings.read",
                "settings.write",
                "identity.read",
                "identity.manage",
            }
        ),
        auth_method="test",
        session_ref="test-session",
        authorization_subject_ref=user_id,
        request_id="test-request",
    )


def delegated_context(
    *, actor_id: str, subject_id: str, delegation_ref: str, tenant_id: str = "tenant-test"
) -> ServiceRequestContext:
    return ServiceRequestContext(
        principal_id=actor_id,
        principal_kind="user",
        tenant_id=tenant_id,
        scopes=frozenset({"library.read", "library.write", "progress.read", "progress.write"}),
        auth_method="test",
        session_ref="delegate-session",
        authorization_subject_ref=subject_id,
        delegation_ref=delegation_ref,
        request_id="delegate-request",
    )


def expires_in_one_hour() -> datetime:
    return datetime.now(UTC) + timedelta(hours=1)


def _postgres_dsn() -> str | None:
    return os.environ.get("OTAKUNEKO_TEST_POSTGRES_DSN")


@pytest.fixture
def postgres_repository_set() -> Iterator[PostgresRepositorySet]:
    dsn = _postgres_dsn()
    if not dsn:
        pytest.skip("OTAKUNEKO_TEST_POSTGRES_DSN is not configured; real PostgreSQL is unavailable")
    database = PostgresDatabase(dsn)
    repositories = PostgresRepositorySet(database)
    repositories.migrate()
    try:
        yield repositories
    finally:
        database.close()


@pytest.fixture
def isolated_postgres_dsn() -> Iterator[str]:
    dsn = _postgres_dsn()
    if not dsn:
        pytest.skip("OTAKUNEKO_TEST_POSTGRES_DSN is not configured; real PostgreSQL is unavailable")

    psycopg = import_module("psycopg")
    sql = import_module("psycopg.sql")
    make_conninfo = import_module("psycopg.conninfo").make_conninfo
    schema = f"gate04_{uuid4().hex}"
    with psycopg.connect(dsn, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    isolated_dsn = make_conninfo(dsn, options=f"-c search_path={schema}")
    try:
        yield isolated_dsn
    finally:
        with psycopg.connect(dsn, autocommit=True) as connection:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


@pytest.fixture
def isolated_postgres_repository_set(isolated_postgres_dsn: str) -> Iterator[PostgresRepositorySet]:
    database = PostgresDatabase(isolated_postgres_dsn)
    repositories = PostgresRepositorySet(database)
    repositories.migrate()
    try:
        yield repositories
    finally:
        database.close()
