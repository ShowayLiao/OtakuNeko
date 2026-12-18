"""G2-S acceptance: the Personal service in an isolated business-only environment.

The business wheel must run without any Harness Core package installed or started.
These tests exercise the standalone entry composition (HTTP and Personal MCP),
SQLite/PostgreSQL persistence, ACL/revocation, forget constraints, migrations,
backup/restore and the installed-wheel import contract using synthetic data only.

G2-H (Harness <-> Personal integration with a real model/memory loop) is NOT part
of this module; it depends on G2-S and the Core-P6b re-validation.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.metadata as importlib_metadata
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, cast

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.server.auth.provider import AccessToken, TokenVerifier
from starlette.testclient import TestClient
from tests.backend.acceptance.test_standalone import HARNESS_BLOCKED_ENTRY_PROBE
from tests.backend.personal_forget_support import (
    request as forget_request,
)
from tests.backend.personal_forget_support import (
    retrieval as forget_retrieval,
)
from tests.backend.personal_forget_support import (
    seed as seed_forget,
)
from tests.backend.personal_p5_support import learning as learning_services
from tests.backend.personal_p5_support import make_task
from tests.backend.personal_retrieval_support import (
    FakeAccessAuthority,
    FakeSourceAuthority,
    FakeTranscript,
)
from uvicorn import Config as UvicornConfig
from uvicorn import Server as UvicornServer

from otakuneko_backend.composition import (
    BackendServices,
    PersonalServiceDependencies,
    apply_personal_dependencies,
    build_services,
)
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.http_api import SESSION_COOKIE_NAME, create_app
from otakuneko_backend.mcp.identity import MCP_ACCESS_SCOPE
from otakuneko_backend.mcp.server import MCPHTTPSettings, create_mcp_app
from otakuneko_infrastructure.auth import VerifiedExternalIdentity
from otakuneko_personal.contracts import (
    Evidence,
    MemoryChangeProposal,
    SourceRef,
    TrustedPersonalContext,
)
from otakuneko_personal.retrieval import (
    PersonalRetrievalService,
    RetrievalQuery,
    TranscriptMessageHit,
)
from otakuneko_personal.service import PersonalMemoryService
from otakuneko_personal.types import BUILTIN_PERSONAL_TYPES, PersonalInformationTypeRegistry
from otakuneko_personal_infrastructure.repository import PersonalRepository
from otakuneko_services.contracts import USER_SCOPES

ISSUER = "https://identity.example.test"
TENANT = "tenant-personal-p8"
SUBJECT = "p8-personal-subject"
SETUP_SECRET = "personal-p8-setup-secret"
CURSOR_SECRET = "personal-p8-http-cursor-secret-32-bytes"
_PERSONAL_TOKEN = "p8-personal-token"
_BUSINESS_TOKEN = "p8-business-token"
_MCP_PERSONAL_TOKEN = "p8-mcp-personal-token"
_MCP_BUSINESS_TOKEN = "p8-mcp-business-token"


def _config(
    database_path: Path | None = None,
    *,
    dsn: str | None = None,
    agent_data_dir: Path | None = None,
) -> BackendConfig:
    return BackendConfig(
        database_backend="postgresql" if dsn is not None else "sqlite",
        sqlite_path=database_path,
        postgres_dsn=dsn,
        agent_data_dir=agent_data_dir,
        local_setup_secret=SETUP_SECRET,
        trusted_issuers=frozenset({ISSUER}),
        allow_remote_registration=True,
        http_cursor_secret=CURSOR_SECRET,
        bangumi_enabled=False,
    )


def _services(app: Any) -> BackendServices:
    return cast(BackendServices, app.state.backend_services)


def _client(app: Any, token: str | None) -> TestClient:
    options: dict[str, Any] = {"cookies": {SESSION_COOKIE_NAME: token}} if token else {}
    return TestClient(
        app,
        client=("127.0.0.1", 43120),
        base_url="http://127.0.0.1",
        headers={"Origin": "http://127.0.0.1"},
        **options,
    )


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _owner_context(user: Any) -> TrustedPersonalContext:
    return TrustedPersonalContext(
        actor_ref=user.user_id,
        tenant_id=user.tenant_id,
        subject_ref=user.user_id,
        authorization_ref="authorization:p8-owner",
        authorization_version=1,
        scopes=frozenset({*USER_SCOPES, "personal.types.manage"}),
        audit_ref="audit:p8-owner",
        received_at="2026-11-02T00:00:00Z",
        delegation_ref=None,
    )


def _seed_memory(
    services: BackendServices,
    context: TrustedPersonalContext,
    *,
    owner_service: str,
    source_ref_id: str,
    evidence_id: str,
    memory_id: str,
    source_id: str,
    span_ref: str,
    statement: str,
) -> tuple[SourceRef, Evidence, FakeSourceAuthority]:
    repository = PersonalRepository(cast(Any, services.repositories).database)
    source = SourceRef(
        schema_version="1.0",
        tenant_id=context.tenant_id,
        source_ref_id=source_ref_id,
        subject_ref=context.subject_ref,
        owner_service=owner_service,
        source_kind="conversation_entry" if owner_service == "session" else "user_note",
        source_id=source_id,
        source_version="1",
        access_scope="subject",
        occurred_at="2026-11-02T00:00:00Z",
        observed_at="2026-11-02T00:00:01Z",
        source_updated_at=None,
        audit_ref=f"audit:{source_ref_id}",
    )
    evidence = Evidence(
        schema_version="1.0",
        evidence_id=evidence_id,
        tenant_id=context.tenant_id,
        subject_ref=context.subject_ref,
        source_ref_id=source.source_ref_id,
        source_span_ref=span_ref,
        relation="support",
        excerpt_or_digest=statement,
        valid_status="valid",
        version=1,
        registered_at="2026-11-02T00:00:02Z",
        audit_ref=f"audit:{evidence_id}",
    )
    repository.add_source(source)
    repository.add_evidence(evidence)
    authority = FakeSourceAuthority((source,))
    memory = PersonalMemoryService(
        repository,
        PersonalInformationTypeRegistry(BUILTIN_PERSONAL_TYPES),
        source_authority=authority,
    )
    memory.register_builtin_types(context)
    memory.apply(
        context,
        MemoryChangeProposal(
            schema_version="1.0",
            operation="create",
            memory_id=memory_id,
            type_id="personal_fact",
            type_version=1,
            payload={"statement": statement},
            source_refs=(source.source_ref_id,),
            evidence_refs=(evidence.evidence_id,),
            applicability={},
            expected_version=0,
            operation_key=f"seed-{memory_id}",
        ),
    )
    return source, evidence, authority


class _MCPTokenVerifier(TokenVerifier):
    def __init__(self, resource_url: str, tokens: dict[str, tuple[str, tuple[str, ...]]]) -> None:
        self.resource_url = resource_url
        self.tokens = tokens

    async def verify_token(self, token: str) -> AccessToken | None:
        entry = self.tokens.get(token)
        if entry is None:
            return None
        subject, scopes = entry
        return AccessToken(
            token=token,
            client_id="personal-p8-client",
            scopes=list(scopes),
            expires_at=int(time.time()) + 600,
            resource=self.resource_url,
            subject=subject,
            claims={"iss": ISSUER},
        )


@contextlib.asynccontextmanager
async def _running_mcp(app: Any, settings: MCPHTTPSettings) -> AsyncIterator[None]:
    server = UvicornServer(
        UvicornConfig(
            app,
            host="127.0.0.1",
            port=settings.port,
            log_config=None,
            access_log=False,
        )
    )
    task = asyncio.create_task(server.serve())
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            if time.monotonic() > deadline:
                raise TimeoutError("MCP loopback server failed to start")
            await asyncio.sleep(0.02)
        yield
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, timeout=10)


async def _mcp_search(resource_url: str, token: str, *, query: str = "concise") -> dict[str, Any]:
    async with httpx2.AsyncClient(
        headers={"Authorization": f"Bearer {token}"}, timeout=5
    ) as http_client:
        transport = streamable_http_client(resource_url, http_client=http_client)
        async with Client(transport, mode="legacy") as client:
            result = await client.call_tool("personal_memory_search", {"query": query, "limit": 10})
            return {
                "is_error": bool(result.is_error),
                "structured": cast(dict[str, Any], result.structured_content),
            }


def _sqlite_backup(source_path: Path, target_path: Path) -> None:
    source = sqlite3.connect(source_path)
    target = sqlite3.connect(target_path)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()


def _sqlite_table_count(path: Path) -> int:
    with sqlite3.connect(path) as connection:
        rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return len(rows)


def test_http_and_personal_mcp_share_injected_personal_dependencies(
    tmp_path: Path, fake_identity_verifier: Any
) -> None:
    config = _config(tmp_path / "personal-p8-shared.sqlite3")
    plain_app = create_app(config=config)
    plain = _services(plain_app)
    assert plain.personal_transcript is None
    assert plain.personal_source_authority is None

    fake_identity_verifier.add(_PERSONAL_TOKEN, VerifiedExternalIdentity(ISSUER, SUBJECT, "oidc"))
    host_services = build_services(config, identity_verifier=fake_identity_verifier)
    owner = host_services.identity.register_external_user(
        _PERSONAL_TOKEN, tenant_id=TENANT, display_name="P8 Owner"
    )
    context = _owner_context(owner)
    source, evidence, authority = _seed_memory(
        host_services,
        context,
        owner_service="session",
        source_ref_id="30000000-0000-4000-8000-000000000201",
        evidence_id="50000000-0000-4000-8000-000000000201",
        memory_id="60000000-0000-4000-8000-000000000201",
        source_id="p8-session:entry",
        span_ref="p8-entry",
        statement="The user prefers concise summaries.",
    )
    hit = TranscriptMessageHit(
        session_id="p8-session",
        entry_id="p8-entry",
        role="user",
        text="The user prefers concise summaries.",
        occurred_at="2026-11-02T00:00:03Z",
        source_ref_id=source.source_ref_id,
        source_span_ref=evidence.source_span_ref,
        source_version="1",
    )
    transcript = FakeTranscript((hit,))

    fail_closed = PersonalRetrievalService(
        host_services.personal_search,
        host_services.personal_search,
        transcript=None,
        access_authority=FakeAccessAuthority(),
        source_authority=None,
    )
    closed = asyncio.run(
        fail_closed.search(context, RetrievalQuery(keywords=("concise",), limit=10))
    )
    assert closed.fragments == ()
    assert closed.unverified is True
    assert closed.warnings == ("no_exact_source",)

    app = create_app(
        config=config,
        personal_dependencies=PersonalServiceDependencies(
            source_authority=authority,
            transcript=transcript,
        ),
    )
    services = _services(app)
    assert services.personal_transcript is transcript
    assert services.personal_source_authority is authority
    partial = apply_personal_dependencies(
        services,
        PersonalServiceDependencies(transcript=FakeTranscript(), source_authority=None),
    )
    assert partial.personal_transcript is transcript
    assert partial.personal_source_authority is authority

    token = host_services.identity.issue_session_for_identity(_PERSONAL_TOKEN)
    authenticated = _client(app, token)
    ready = authenticated.get("/readyz")
    assert ready.status_code == 200
    assert ready.json()["local"]["status"] == "ready"
    me = authenticated.get("/api/v2/me")
    assert me.status_code == 200
    assert me.json()["user_id"] == owner.user_id
    settings = authenticated.get("/api/v2/personal/learning-settings")
    assert settings.status_code == 200
    assert settings.json()["settings"]["version"] == 1
    assert settings.json()["background_runtime"] == {
        "available": False,
        "reason_code": "server_model_not_configured",
        "model_authorized": False,
        "last_consumed_at": None,
        "pending_evidence_count": 0,
    }
    assert settings.json()["effective_budget"]["max_evidence_items_per_run"] == 20
    assert settings.json()["effective_budget"]["max_runs_per_day"] == 4
    assert settings.json()["effective_budget"]["dispatched_runs_today"] == 0
    assert _client(app, None).get("/api/v2/me").status_code == 401

    revoked_token = host_services.identity.issue_session_for_identity(_PERSONAL_TOKEN)
    host_services.identity.revoke_session(
        host_services.identity.context_from_session(revoked_token)
    )
    assert _client(app, revoked_token).get("/api/v2/me").status_code == 401

    port = _free_port()
    resource_url = f"http://127.0.0.1:{port}/mcp"
    settings_mcp = MCPHTTPSettings(ISSUER, resource_url, catalog="personal", port=port)
    verifier = _MCPTokenVerifier(
        resource_url,
        {
            _MCP_PERSONAL_TOKEN: (
                SUBJECT,
                (
                    MCP_ACCESS_SCOPE,
                    "personal.memory.read",
                    "personal.memory.search",
                    "session:read",
                ),
            ),
            _MCP_BUSINESS_TOKEN: (SUBJECT, (MCP_ACCESS_SCOPE,)),
        },
    )
    mcp_app = create_mcp_app(
        host_services,
        settings_mcp,
        verifier,
        personal_dependencies=PersonalServiceDependencies(
            source_authority=authority,
            transcript=transcript,
        ),
    )

    async def exercise() -> None:
        async with _running_mcp(mcp_app, settings_mcp):
            async with httpx2.AsyncClient(
                headers={"Authorization": f"Bearer {_MCP_PERSONAL_TOKEN}"}, timeout=5
            ) as http_client:
                transport = streamable_http_client(resource_url, http_client=http_client)
                async with Client(transport, mode="legacy") as client:
                    directory = await client.list_tools()
                    names = {tool.name for tool in directory.tools}
                    assert {
                        "personal_memory_search",
                        "personal_memory_expand",
                        "personal_goal_list",
                        "personal_schedule_list",
                    } <= names
            personal = await _mcp_search(resource_url, _MCP_PERSONAL_TOKEN)
            assert personal["is_error"] is False
            assert personal["structured"]["ok"] is True
            data = personal["structured"]["data"]
            kinds = {fragment["kind"] for fragment in data["fragments"]}
            assert {"memory", "evidence", "conversation"} <= kinds
            assert all(fragment["verification"] == "verified" for fragment in data["fragments"])
            assert data["unverified"] is False
            assert data["warnings"] == []
            business = await _mcp_search(resource_url, _MCP_BUSINESS_TOKEN)
            assert business["is_error"] is True
            assert business["structured"]["error"]["code"] == "permission_denied"

    asyncio.run(exercise())


def test_serve_forwards_injected_dependencies(monkeypatch: Any, tmp_path: Path) -> None:
    from otakuneko_backend.mcp import server as mcp_server

    environment = {
        "OTAKUNEKO_DB_BACKEND": "sqlite",
        "OTAKUNEKO_SQLITE_PATH": str(tmp_path / "personal-p8-serve.sqlite3"),
        "OTAKUNEKO_LOCAL_SETUP_SECRET": SETUP_SECRET,
        "OTAKUNEKO_HTTP_CURSOR_SECRET": CURSOR_SECRET,
        "OTAKUNEKO_BANGUMI_ENABLED": "false",
        "OTAKUNEKO_MCP_ISSUER_URL": ISSUER,
        "OTAKUNEKO_MCP_RESOURCE_URL": "http://127.0.0.1:8123/mcp",
        "OTAKUNEKO_MCP_INTERNAL_URL": "http://127.0.0.1:8123/mcp",
        "OTAKUNEKO_MCP_INTERNAL_SECRET": "personal-p8-internal-secret-value",
        "OTAKUNEKO_MCP_CATALOG": "personal",
        "OTAKUNEKO_MCP_PORT": "8123",
    }
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    captured: dict[str, Any] = {}

    class _RecordingServer:
        def __init__(self, config: Any) -> None:
            captured["uvicorn_config"] = config

        async def serve(self) -> None:
            captured["served"] = True

    def _record_create_mcp_app(
        services: Any, settings: Any, verifier: Any, **kwargs: Any
    ) -> object:
        captured["services"] = services
        captured["dependencies"] = kwargs.get("personal_dependencies")
        return object()

    monkeypatch.setattr(mcp_server, "create_mcp_app", _record_create_mcp_app)
    monkeypatch.setattr(mcp_server, "UvicornServer", _RecordingServer)

    host_services = build_services(_config(tmp_path / "personal-p8-serve.sqlite3"))
    dependencies = PersonalServiceDependencies(
        source_authority=FakeSourceAuthority(()),
        transcript=FakeTranscript(),
    )
    asyncio.run(mcp_server._serve(services=host_services, personal_dependencies=dependencies))
    assert captured["services"] is host_services
    assert captured["dependencies"] is dependencies
    assert captured["served"] is True

    built = object()
    monkeypatch.setattr(mcp_server, "build_services", lambda config: built)
    asyncio.run(mcp_server._serve(personal_dependencies=dependencies))
    assert captured["services"] is built
    assert captured["dependencies"] is dependencies


def test_forgotten_memory_and_revoked_source_are_hidden_from_reads(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path / "personal-p8-forget.sqlite3"))
    database = cast(Any, _services(app).repositories).database
    setup = seed_forget(database)
    query = RetrievalQuery(keywords=("concise",), limit=10)

    before = asyncio.run(forget_retrieval(setup).search(setup.context, query))
    assert any(fragment.kind == "memory" for fragment in before.fragments)

    setup.forget.forget(
        setup.context,
        forget_request("memory", setup.memory.memory_id, operation_key="p8-forget-memory"),
    )
    after_memory = asyncio.run(forget_retrieval(setup).search(setup.context, query))
    assert setup.memory.memory_id not in {
        fragment.memory_id for fragment in after_memory.fragments if fragment.memory_id
    }

    setup.forget.forget(
        setup.context,
        forget_request("source", setup.source.source_ref_id, operation_key="p8-forget-source"),
    )
    after_source = asyncio.run(forget_retrieval(setup).search(setup.context, query))
    assert after_source.fragments == ()


def test_business_wheel_installs_and_imports_without_harness(tmp_path: Path) -> None:
    backend_root = Path(__file__).resolve().parents[3]
    dist_dir = tmp_path / "dist"
    built = subprocess.run(
        [
            sys.executable,
            "-m",
            "build",
            "--no-isolation",
            "--wheel",
            "--outdir",
            str(dist_dir),
            "business",
        ],
        cwd=backend_root,
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr
    wheels = sorted(dist_dir.glob("otakuneko_backend-*.whl"))
    assert len(wheels) == 1, wheels
    wheel = wheels[0]
    with zipfile.ZipFile(wheel) as archive:
        roots = {
            name.split("/", 1)[0] for name in archive.namelist() if name and not name.endswith("/")
        }
    forbidden = {"harness_core", "harness_application", "harness_adapters", "harness_host"}
    assert roots.isdisjoint(forbidden), roots & forbidden

    install_root = tmp_path / "installed"
    install_root.mkdir()
    temp_dir = tmp_path / "temp"
    temp_dir.mkdir()
    process_env = dict(os.environ)
    process_env.update({"TEMP": str(temp_dir), "TMP": str(temp_dir), "TMPDIR": str(temp_dir)})
    uv = shutil.which("uv")
    assert uv is not None, "uv is required to install the business wheel offline"
    installed = subprocess.run(
        [
            uv,
            "pip",
            "install",
            "--offline",
            "--no-cache",
            "--no-deps",
            "--target",
            str(install_root),
            str(wheel),
        ],
        cwd=tmp_path,
        env=process_env,
        capture_output=True,
        text=True,
    )
    assert installed.returncode == 0, installed.stderr

    probe = tmp_path / "p8_entry_probe.py"
    probe.write_text(HARNESS_BLOCKED_ENTRY_PROBE, encoding="utf-8")
    repository_root = Path(__file__).resolve().parents[4]
    probe_env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    checked = subprocess.run(
        [
            sys.executable,
            str(probe),
            str(install_root),
            str(repository_root),
            "otakuneko_backend.http_api",
            "otakuneko_backend.mcp.server",
        ],
        cwd=tmp_path,
        env=probe_env,
        capture_output=True,
        text=True,
    )
    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert "ENTRY IMPORT CHECK PASS" in checked.stdout
    assert "harness_core" not in checked.stdout


def _copy_clean_wheel_runtime_dependencies(wheel: Path, clean_python: Path) -> None:
    """Populate only the wheel's declared third-party runtime dependencies.

    The target is a freshly created virtual environment. No repository source
    directory, editable install or Harness distribution is copied; the wheel is
    installed into that environment separately with ``uv pip install --no-deps``.
    """

    purelib = Path(
        subprocess.check_output(
            [
                str(clean_python),
                "-I",
                "-c",
                "import sysconfig; print(sysconfig.get_paths()['purelib'])",
            ],
            text=True,
        ).strip()
    )
    with zipfile.ZipFile(wheel) as archive:
        metadata_name = next(
            name for name in archive.namelist() if name.endswith(".dist-info/METADATA")
        )
        metadata_text = archive.read(metadata_name).decode("utf-8")
    requirements = [
        line.split(":", 1)[1].strip()
        for line in metadata_text.splitlines()
        if line.startswith("Requires-Dist:")
    ]
    installed = {
        (distribution.metadata.get("Name") or "").lower().replace("_", "-"): distribution
        for distribution in importlib_metadata.distributions()
    }

    def requirement_name(requirement: str) -> str:
        return re.split(r"[\[<>=!~;\s]", requirement.strip())[0].lower().replace("_", "-")

    # Optional extras are not part of a base wheel install; missing
    # platform-conditional distributions are ignored because the isolated
    # import/server smoke below proves the closure is complete.
    queue = [
        requirement_name(requirement)
        for requirement in requirements
        if "extra ==" not in requirement
    ]
    seen: set[str] = set()
    while queue:
        name = queue.pop(0)
        if name in seen:
            continue
        seen.add(name)
        distribution = installed.get(name)
        if distribution is None:
            continue
        for relative in distribution.files or ():
            source = distribution.locate_file(relative)
            if not source.is_file():
                continue
            relative_path = Path(str(relative))
            if relative_path.is_absolute() or ".." in relative_path.parts:
                continue
            target = purelib / relative_path
            if target.exists():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        for requirement in distribution.requires or ():
            if "extra ==" in requirement:
                continue
            queue.append(requirement_name(requirement))


def test_business_wheel_runs_in_clean_environment_without_source_or_harness(
    tmp_path: Path,
) -> None:
    """Install and run the business wheel in a truly clean venv without source/Harness."""

    backend_root = Path(__file__).resolve().parents[3]
    dist_dir = tmp_path / "dist"
    built = subprocess.run(
        [
            sys.executable,
            "-m",
            "build",
            "--no-isolation",
            "--wheel",
            "--outdir",
            str(dist_dir),
            "business",
        ],
        cwd=backend_root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert built.returncode == 0, built.stderr
    wheel = next(dist_dir.glob("otakuneko_backend-*.whl"))

    clean_venv = tmp_path / "clean-venv"
    created = subprocess.run(
        [sys.executable, "-m", "venv", "--without-pip", str(clean_venv)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert created.returncode == 0, created.stderr
    clean_python = clean_venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    uv = shutil.which("uv")
    assert uv is not None, "uv is required to install the business wheel offline"
    temp_dir = tmp_path / "temp"
    temp_dir.mkdir()
    process_env = {key: value for key, value in os.environ.items() if key.upper() != "PYTHONPATH"}
    process_env.update({"TEMP": str(temp_dir), "TMP": str(temp_dir), "TMPDIR": str(temp_dir)})
    installed = subprocess.run(
        [
            uv,
            "pip",
            "install",
            "--offline",
            "--no-cache",
            "--no-deps",
            "--python",
            str(clean_python),
            str(wheel),
        ],
        cwd=tmp_path,
        env=process_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert installed.returncode == 0, installed.stderr
    _copy_clean_wheel_runtime_dependencies(wheel, clean_python)

    run_dir = tmp_path / "run"
    run_dir.mkdir()
    database_path = tmp_path / "standalone-clean.sqlite3"
    server_env = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith("OTAKUNEKO_")
        and key.upper() not in {"PYTHONPATH", "PYTHONHOME"}
    }
    server_env.update(
        {
            "TEMP": str(temp_dir),
            "TMP": str(temp_dir),
            "TMPDIR": str(temp_dir),
            "OTAKUNEKO_DB_BACKEND": "sqlite",
            "OTAKUNEKO_SQLITE_PATH": str(database_path),
            "OTAKUNEKO_LOCAL_SETUP_SECRET": "standalone-clean-setup-secret",
            "OTAKUNEKO_HTTP_CURSOR_SECRET": "standalone-clean-cursor-secret-32-bytes",
            "OTAKUNEKO_HTTP_HOST": "127.0.0.1",
            "OTAKUNEKO_HTTP_PORT": "18000",
            "OTAKUNEKO_BANGUMI_ENABLED": "false",
            "OTAKUNEKO_AGENT_DATA_DIR": str(tmp_path / "agent-data"),
            "OTAKUNEKO_ATTACHMENT_DATA_DIR": str(tmp_path / "attachments"),
        }
    )
    runtime_probe = r"""
import importlib.util
import json
import sys
from pathlib import Path

from starlette.testclient import TestClient

import otakuneko_backend.http_api as http_api
import otakuneko_backend.web_retrieval_deployment as deployment
import otakuneko_backend.web_retrieval_settings as settings

clean_root = Path(sys.prefix).resolve()
for module in (http_api, deployment, settings):
    origin = Path(module.__file__).resolve()
    assert origin.is_relative_to(clean_root), (module.__name__, str(origin))
for forbidden in (
    "harness_core",
    "harness_application",
    "harness_adapters",
    "harness_host",
):
    assert importlib.util.find_spec(forbidden) is None, forbidden

app = http_api.create_app()
client = TestClient(
    app,
    client=("127.0.0.1", 43120),
    base_url="http://127.0.0.1",
    headers={"Origin": "http://127.0.0.1"},
)
with client:
    ready = client.get("/readyz")
    assert ready.status_code == 200, ready.text
    assert ready.json()["local"]["database_backend"] == "sqlite"
    setup = client.post(
        "/api/v2/auth/setup",
        json={"display_name": "Clean Wheel Owner"},
        headers={"X-Local-Setup-Secret": "standalone-clean-setup-secret"},
    )
    assert setup.status_code == 201, setup.text
    me = client.get("/api/v2/me")
    assert me.status_code == 200, me.text
    assert me.json()["display_name"] == "Clean Wheel Owner"
    created = client.post(
        "/api/v2/personal/goals",
        json={"title": "Clean wheel goal", "progress": 5},
        headers={"Idempotency-Key": "clean-wheel-goal"},
    )
    assert created.status_code == 201, created.text
    goal_id = created.json()["goal"]["goal_id"]
    listed = client.get("/api/v2/personal/goals")
    assert listed.status_code == 200, listed.text
    assert goal_id in {item["goal_id"] for item in listed.json()["items"]}
    config = client.get("/api/v2/agent/web-retrieval/config")
    assert config.status_code == 200, config.text
    payload = config.json()
    assert payload["schema_version"] == "2.0"
    assert payload["deployment"]["unavailable_reason"] == "web_retrieval_unconfigured"
print("CLEAN WHEEL RUNTIME PASS")
"""
    runtime = subprocess.run(
        [str(clean_python), "-I", "-c", runtime_probe],
        cwd=run_dir,
        env=server_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert runtime.returncode == 0, runtime.stdout + runtime.stderr
    assert "CLEAN WHEEL RUNTIME PASS" in runtime.stdout
    assert database_path.is_file() and database_path.stat().st_size > 0
    with contextlib.closing(sqlite3.connect(database_path)) as check:
        assert check.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert (
            check.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0] > 0
        )


def test_standalone_postgres_service_and_http_smoke(
    isolated_postgres_dsn: str, tmp_path: Path
) -> None:
    app = create_app(
        config=_config(
            dsn=isolated_postgres_dsn,
            agent_data_dir=tmp_path / "agent-data",
        )
    )
    services = _services(app)
    owner = services.identity.initialize_local_owner(SETUP_SECRET, display_name="Postgres Owner")
    token = services.identity.issue_local_session()
    client = _client(app, token)
    assert client.get("/readyz").status_code == 200
    me = client.get("/api/v2/me")
    assert me.status_code == 200
    assert me.json()["user_id"] == owner.user_id
    settings = client.get("/api/v2/personal/learning-settings")
    assert settings.status_code == 200
    created = client.post(
        "/api/v2/personal/goals",
        json={"title": "Postgres goal", "progress": 5},
        headers={"Idempotency-Key": "p8-postgres-goal"},
    )
    assert created.status_code == 201, created.text
    goal_id = created.json()["goal"]["goal_id"]
    listed = client.get("/api/v2/personal/goals")
    assert listed.status_code == 200
    assert goal_id in {row["goal_id"] for row in listed.json()["items"]}


def test_sqlite_backup_and_restore_preserve_personal_state(tmp_path: Path) -> None:
    database_path = tmp_path / "personal-p8-live.sqlite3"
    app = create_app(config=_config(database_path))
    services = _services(app)
    assert _sqlite_table_count(database_path) >= 10
    owner = services.identity.initialize_local_owner(SETUP_SECRET, display_name="Standalone Owner")
    token = services.identity.issue_local_session()
    client = _client(app, token)

    initial = client.get("/api/v2/personal/learning-settings")
    assert initial.status_code == 200
    assert initial.json()["settings"]["version"] == 1
    updated = client.patch(
        "/api/v2/personal/learning-settings",
        json={"expected_version": 1, "changes": {"incremental_enabled": True}},
        headers={"Idempotency-Key": "p8-settings-update"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["settings"]["version"] == 2
    assert updated.json()["settings"]["incremental_enabled"] is True

    goal_response = client.post(
        "/api/v2/personal/goals",
        json={"title": "Restore goal"},
        headers={"Idempotency-Key": "p8-goal-create"},
    )
    assert goal_response.status_code == 201, goal_response.text
    goal_id = goal_response.json()["goal"]["goal_id"]
    schedule_response = client.post(
        "/api/v2/personal/schedules",
        json={"title": "Restore schedule", "starts_at": "2026-12-01T09:00:00Z"},
        headers={"Idempotency-Key": "p8-schedule-create"},
    )
    assert schedule_response.status_code == 201, schedule_response.text
    schedule_id = schedule_response.json()["schedule"]["schedule_id"]

    context = _owner_context(owner)
    source, evidence, authority = _seed_memory(
        services,
        context,
        owner_service="memory",
        source_ref_id="30000000-0000-4000-8000-000000000211",
        evidence_id="50000000-0000-4000-8000-000000000211",
        memory_id="60000000-0000-4000-8000-000000000211",
        source_id="p8-note:entry",
        span_ref="p8-note-entry",
        statement="The user prefers concise summaries.",
    )
    database = cast(Any, services.repositories).database
    _learning_repository, _settings, planner, _outcomes = learning_services(database)
    task = make_task(planner, context, source, (evidence,))
    tasks = client.get("/api/v2/personal/analysis-tasks")
    assert tasks.status_code == 200
    assert task.task_id in {row["task_id"] for row in tasks.json()["items"]}
    assert tasks.json()["total"] >= 1

    live_retrieval = PersonalRetrievalService(
        services.personal_search,
        services.personal_search,
        transcript=None,
        access_authority=FakeAccessAuthority(),
        source_authority=authority,
    )
    live = asyncio.run(
        live_retrieval.search(context, RetrievalQuery(keywords=("concise",), limit=10))
    )
    assert any(fragment.kind == "memory" for fragment in live.fragments)

    backup_path = tmp_path / "personal-p8-backup.sqlite3"
    _sqlite_backup(database_path, backup_path)
    restored_app = create_app(
        config=_config(backup_path),
        personal_dependencies=PersonalServiceDependencies(source_authority=authority),
    )
    restored = _services(restored_app)
    restored_client = _client(restored_app, token)
    restored_me = restored_client.get("/api/v2/me")
    assert restored_me.status_code == 200
    assert restored_me.json()["user_id"] == owner.user_id
    restored_settings = restored_client.get("/api/v2/personal/learning-settings")
    assert restored_settings.status_code == 200
    assert restored_settings.json()["settings"]["incremental_enabled"] is True
    assert restored_settings.json()["settings"]["version"] == 2
    restored_goals = restored_client.get("/api/v2/personal/goals")
    assert goal_id in {row["goal_id"] for row in restored_goals.json()["items"]}
    restored_schedules = restored_client.get("/api/v2/personal/schedules")
    assert schedule_id in {row["schedule_id"] for row in restored_schedules.json()["items"]}
    restored_tasks = restored_client.get("/api/v2/personal/analysis-tasks")
    assert task.task_id in {row["task_id"] for row in restored_tasks.json()["items"]}

    restored_retrieval = PersonalRetrievalService(
        restored.personal_search,
        restored.personal_search,
        transcript=None,
        access_authority=FakeAccessAuthority(),
        source_authority=authority,
    )
    restored_result = asyncio.run(
        restored_retrieval.search(context, RetrievalQuery(keywords=("concise",), limit=10))
    )
    memory_fragments = [
        fragment for fragment in restored_result.fragments if fragment.kind == "memory"
    ]
    assert memory_fragments
    assert memory_fragments[0].memory_id == "60000000-0000-4000-8000-000000000211"
