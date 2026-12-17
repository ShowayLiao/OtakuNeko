"""Browser acceptance support app for the Harness Run Inspector V2.

V2-9 needs a *real* same-origin HTTP application (Auth + Agent + Inspector +
SQLite) that a Playwright run can point at, seeded with deterministic synthetic
Runs.  This module builds exactly that in an isolated temporary directory, on an
ephemeral loopback port, with scripted fakes only (FakeModelB, no network).

Programmatic usage (pytest / Playwright fixture)::

    from tests.backend.support.inspector_browser_app import start_inspector_browser_app

    app = start_inspector_browser_app()      # blocks briefly while seeding
    try:
        app.base_url        # http://127.0.0.1:<ephemeral-port>
        app.session_id      # session the seeded Runs belong to
        app.run_ids         # dict[str, str] run purpose -> run id
        app.owner           # AuthenticatedIdentity of the browser owner
    finally:
        app.stop()          # shuts the server down and removes the temp dir

Context manager form::

    with start_inspector_browser_app() as app:
        ...

Standalone usage (for the Playwright harness's global setup)::

    cd backend
    uv run --locked python -m tests.backend.support.inspector_browser_app

prints one JSON line on stdout::

    {"base_url": "...", "session_id": "...", "session_id_secondary": "...",
     "run_ids": {...}, "owner": {...}}

then serves until SIGINT/SIGTERM.  `--check` performs the same bootstrap,
GETs the inspector list/prefix/export endpoints once, prints a compact result
and exits (used for offline smoke verification).

Browser (Playwright) integration
--------------------------------
The app serves plain HTTP on 127.0.0.1 while production cookies are ``Secure``
for ``https://localhost:3443``; drive the UI through the frontend dev proxy:
point its ``/api/v2`` upstream at ``base_url`` and open
``https://localhost:3443`` in the browser.  The normal local-auth flow
(``POST /api/v2/auth/sessions/local``) then issues a session cookie for the
pre-provisioned owner ("Inspector Browser Owner"; a second
``POST /api/v2/auth/setup`` is not needed).

If Playwright talks to ``base_url`` directly instead, every request must carry
``Host: localhost:3443``, ``Origin: https://localhost:3443`` and
``X-OtakuNeko-Frontend-Proxy-Secret:
synthetic-frontend-proxy-secret-with-32-bytes``, and the cookie has to be
injected manually (``POST /api/v2/auth/sessions/local`` with those headers,
then ``context.add_cookies([{name, value, url: base_url}])``).

Inspector reads need no debug scope; capture bodies additionally require
``debug:capture:read``, which this app grants
(``agent_debug_capture_enabled=True``).  ``describe()["run_ids"]`` maps the
scripted purposes to concrete run ids for the acceptance script.

Seeded dataset (deterministic timestamps, no network, no real data):
  run-short-call            completed, one model call
  run-long-tool-46100       completed, 46.1s tool_observed span
  run-tool-failed-retry     failed, tool failure followed by a retried tool call
  run-approval-wait         live waiting_pause Run paused on a pending approval
  run-approval-resume       completed, approval wait requested -> resolved
  run-compaction            completed, context compaction operation
  run-hook                  completed, approval review (Hook) operation
  run-child-authorized      completed, authorized child Run reference
  run-child-unauthorized    completed, child Run owned by another principal
  run-old-history           completed, earliest retained sequence > 1
  run-frozen-prefix         completed, suitable for `through=` replay checks
  run-other-session         completed, second Session (list pagination/filters)

Debug capture fixtures (only readable with `debug:capture:read`): one available
model_request body, one expired body, one redacted body, one truncated body and
one failed descriptor on `run-short-call`; one tool_dispatch body on
`run-long-tool-46100`.  These are synthetic canaries, never real data.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import http.cookiejar
import json
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Self
from urllib.parse import urlencode

import uvicorn
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context, make_run_state

from harness_adapters.fakes.models import FakeModelB
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionService
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_core.contracts.debug_capture import DebugCaptureKind, create_debug_capture_fact
from harness_core.contracts.events import EventDurability, EventEnvelope, EventType
from harness_core.contracts.execution import RunResult, RunStatus
from harness_core.contracts.journal import JournalCommit
from harness_core.contracts.session import CommandActor, CreateRunCommand
from harness_host.debug_capture import DebugCapturePolicy, DebugCaptureStore
from harness_host.run_inspector import RunInspectorService
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.http_api import create_app

CANARY = "INSPECTOR-BROWSER-CANARY"
_SETUP_SECRET = "test-only-setup-secret"
_PROXY_SECRET = "synthetic-frontend-proxy-secret-with-32-bytes"
_PUBLIC_ORIGIN = "https://localhost:3443"
_CREDENTIAL_HEADER = "SYNTHETIC_AGENT_API_TEST_CREDENTIAL"
_CURSOR_KEY = b"inspector-browser-cursor-key-0000001"
# All Inspector reads use a fixed clock so "expired" capture fixtures stay
# deterministic instead of depending on the wall clock.
_FIXED_NOW = "2026-12-02T00:00:00Z"
_FIXED_CLOCK = datetime(2026, 12, 2, tzinfo=UTC)


def _fixed_clock() -> datetime:
    return _FIXED_CLOCK


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _base_time(index: int) -> datetime:
    """Deterministic per-run creation time (distinct list ordering keys)."""

    return datetime(2026, 11, 1, tzinfo=UTC) + timedelta(days=index)


_ENVELOPE_ID_FIELDS = (
    "step_id",
    "model_call_id",
    "invocation_id",
    "causation_id",
    "correlation_id",
)


def _event(
    run_id: str,
    sequence: int,
    base: datetime,
    event_type: EventType,
    payload: dict[str, Any] | None = None,
    **ids: str,
) -> EventEnvelope:
    occurred_at = _iso(base + timedelta(seconds=sequence))
    # Only durable-envelope reference columns are accepted here; domain ids
    # (approval_id, review_id, operation_id, child_run_id, pause_ref) stay in
    # the payload exactly like the Runtime's committed Events.
    envelope_ids = {key: value for key, value in ids.items() if key in _ENVELOPE_ID_FIELDS}
    return EventEnvelope(
        event_id=f"{run_id}-evt-{sequence:04d}",
        run_id=run_id,
        occurred_at=occurred_at,
        event_type=event_type.value,
        payload_type=event_type.value,
        durability=EventDurability.DURABLE_FACT,
        payload=payload or {},
        sequence=sequence,
        **envelope_ids,
    )


def _actor(identity: AuthenticatedIdentity, session_id: str) -> CommandActor:
    return CommandActor(
        principal_id=identity.principal_id,
        tenant_id=identity.tenant_id,
        session_id=session_id,
        run_kind="conversation",
        principal_kind=identity.principal_kind,
        authorization_subject_ref=identity.principal_id,
    )


def _secure_config(database_path: Path) -> BackendConfig:
    base = BackendConfig(
        database_backend="sqlite",
        sqlite_path=database_path,
        postgres_dsn=None,
        local_setup_secret=_SETUP_SECRET,
        trusted_issuers=frozenset(),
        allow_remote_registration=False,
        http_cursor_secret="test-only-http-cursor-secret-with-32-bytes",
    )
    return replace(
        base,
        public_origin=_PUBLIC_ORIGIN,
        frontend_proxy_secret=_PROXY_SECRET,
        allow_local_auth_via_proxy=True,
        agent_model_endpoints=("https://provider.example/v1", "https://api.deepseek.com"),
    )


class InspectorBrowserApp:
    """Started browser acceptance app. Call :meth:`stop` when finished."""

    def __init__(self) -> None:
        self._temp_dir: Path | None = None
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        self._journal: SQLiteRunJournal | None = None
        self._transcript: SQLiteTranscript | None = None
        self._session_service: SessionService | None = None
        self._captures: DebugCaptureStore | None = None
        self._app: Any | None = None
        self._opener: urllib.request.OpenerDirector | None = None
        self._jar: http.cookiejar.CookieJar | None = None
        self._ready = threading.Event()
        self._error: BaseException | None = None
        self.base_url = ""
        self.session_id = ""
        self.session_id_secondary = ""
        self.run_ids: dict[str, str] = {}
        self.owner: AuthenticatedIdentity | None = None

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> Self:
        thread = threading.Thread(
            target=self._serve,
            name="inspector-browser-app",
            daemon=True,
        )
        self._thread = thread
        thread.start()
        if not self._ready.wait(timeout=180.0):
            raise RuntimeError("inspector browser support app did not start in time")
        if self._error is not None:
            error = self._error
            self.stop()
            raise RuntimeError(f"inspector browser support app failed: {error!r}") from error
        if not self.base_url:
            raise RuntimeError("inspector browser support app failed to start")
        return self

    def _serve(self) -> None:
        try:
            asyncio.run(self._serve_async())
        except BaseException as error:  # pragma: no cover - surfaced through start()
            self._error = error
            self._ready.set()

    async def _serve_async(self) -> None:
        serve_task: asyncio.Task[None] | None = None
        try:
            self._build_graph()
            config = uvicorn.Config(
                self._app,
                host="127.0.0.1",
                port=0,
                log_level="warning",
                lifespan="off",
                access_log=False,
            )
            server = uvicorn.Server(config)
            self._server = server
            serve_task = asyncio.create_task(server.serve())
            while not server.started:
                if serve_task.done():
                    serve_task.result()
                    raise RuntimeError("inspector browser support app failed to start")
                await asyncio.sleep(0.01)
            assert server.servers
            port = server.servers[0].sockets[0].getsockname()[1]
            self.base_url = f"http://127.0.0.1:{port}"
            await self._bootstrap()
            self._ready.set()
            await serve_task
            serve_task = None
        except BaseException as error:
            self._error = error
            self._ready.set()
            if self._server is not None:
                self._server.should_exit = True
            if serve_task is not None:
                with contextlib.suppress(BaseException):
                    await serve_task
        finally:
            self._shutdown_graph()

    def _build_graph(self) -> None:
        self._temp_dir = Path(tempfile.mkdtemp(prefix="otakuneko-inspector-browser-"))
        self._journal = SQLiteRunJournal(self._temp_dir / "journal.sqlite3")
        self._transcript = SQLiteTranscript(self._temp_dir / "transcript.sqlite3")
        runtime = make_runtime(model=FakeModelB(), journal=self._journal).runtime
        self._session_service = SessionService(
            runtime=runtime,
            journal=self._journal,
            transcript=self._transcript,
        )
        self._captures = DebugCaptureStore(
            policy=DebugCapturePolicy(enabled=True),
            clock=_fixed_clock,
        )
        inspector = RunInspectorService(
            authorizer=self._session_service,
            reader=self._journal,
            captures=self._captures,
            cursor_key=_CURSOR_KEY,
            clock=lambda: _FIXED_NOW,
        )
        self._app = create_app(
            config=_secure_config(self._temp_dir / "business.sqlite3"),
            agent_sessions=self._session_service,
            agent_inspector=inspector,
            agent_writes_enabled=True,
            agent_debug_capture_enabled=True,
        )

    def _shutdown_graph(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
            self._server = None
        if self._journal is not None:
            self._journal.close()
            self._journal = None
        if self._transcript is not None:
            self._transcript.close()
            self._transcript = None
        if self._temp_dir is not None:
            shutil.rmtree(self._temp_dir, ignore_errors=True)
            self._temp_dir = None

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=30.0)
        self._thread = None
        self._app = None
        self._opener = None
        self._jar = None

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(self, *_: object) -> None:
        self.stop()

    def describe(self) -> dict[str, Any]:
        owner = self.owner
        return {
            "base_url": self.base_url,
            "session_id": self.session_id,
            "session_id_secondary": self.session_id_secondary,
            "run_ids": dict(self.run_ids),
            "owner": {
                "principal_id": None if owner is None else owner.principal_id,
                "tenant_id": None if owner is None else owner.tenant_id,
            },
        }

    # -- HTTP server -------------------------------------------------------

    def _headers(self) -> dict[str, str]:
        return {
            "Host": "localhost:3443",
            "Content-Type": "application/json",
            "Origin": _PUBLIC_ORIGIN,
            "X-OtakuNeko-Frontend-Proxy-Secret": _PROXY_SECRET,
            "X-Model-Credential": _CREDENTIAL_HEADER,
            "Accept": "application/json",
        }

    def _cookie_header(self) -> str | None:
        # The App sets Secure cookies for its https public origin; the support
        # app serves plain http on loopback, so cookies are attached manually
        # instead of relying on the cookiejar's scheme matching.
        if self._jar is None:
            return None
        parts = [f"{cookie.name}={cookie.value}" for cookie in self._jar]
        return "; ".join(parts) or None

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, Any]:
        assert self._opener is not None, "support app is not started"
        data = None if body is None else json.dumps(body).encode("utf-8")
        merged = self._headers()
        merged.update(headers or {})
        cookie = self._cookie_header()
        if cookie is not None:
            merged["Cookie"] = cookie
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            method=method,
            headers=merged,
        )
        try:
            with self._opener.open(request, timeout=30.0) as response:
                raw = response.read()
                return response.status, json.loads(raw or b"null")
        except urllib.error.HTTPError as error:  # pragma: no cover - diagnostics only
            raw = error.read()
            try:
                payload = json.loads(raw) if raw else None
            except json.JSONDecodeError:
                payload = raw.decode("utf-8", "replace")
            return error.code, payload

    # -- bootstrap + seeding ----------------------------------------------
    async def _bootstrap(self) -> None:
        assert self._transcript is not None
        jar = http.cookiejar.CookieJar()
        self._jar = jar
        self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        # The App owns the identity, so the owner row must be created through
        # the real auth routes. The blocking HTTP calls run in a worker thread
        # while the serving event loop stays free to answer them.
        await asyncio.to_thread(self._bootstrap_requests)
        owner_row = self._transcript.owner(self.session_id)
        if owner_row is None:  # pragma: no cover - defensive: setup just created it
            raise RuntimeError("bootstrap session owner row is missing")
        principal_id, tenant_id = owner_row
        self.owner = AuthenticatedIdentity(
            principal_id=principal_id,
            principal_kind="user",
            tenant_id=tenant_id,
            roles=frozenset({"user"}),
            scopes=frozenset({"anime:read"}),
            capability_allowlist=frozenset({"anime"}),
            policy_version="policy-1",
        )
        await self._seed(self.owner)

    def _bootstrap_requests(self) -> None:
        status, setup_body = self._request(
            "POST",
            "/api/v2/auth/setup",
            body={"display_name": "Inspector Browser Owner"},
            headers={"X-Local-Setup-Secret": _SETUP_SECRET},
        )
        if status != 201:
            raise RuntimeError(f"owner setup failed with HTTP {status}: {setup_body!r}")
        status, body = self._request(
            "POST",
            "/api/v2/agent/sessions",
            body={},
            headers={"Idempotency-Key": "inspector-browser-session-primary"},
        )
        if status != 201:
            raise RuntimeError(f"session creation failed with HTTP {status}: {body!r}")
        self.session_id = str(body["session_id"])
        status, body = self._request(
            "POST",
            "/api/v2/agent/sessions",
            body={},
            headers={"Idempotency-Key": "inspector-browser-session-secondary"},
        )
        if status != 201:
            raise RuntimeError(f"secondary session creation failed with HTTP {status}")
        self.session_id_secondary = str(body["session_id"])

    async def _seed(self, owner: AuthenticatedIdentity) -> None:
        assert self._journal is not None and self._captures is not None
        journal = self._journal
        primary = self.session_id
        secondary = self.session_id_secondary
        runs = self.run_ids

        async def seed(
            run_id: str,
            index: int,
            events: list[tuple[EventType, dict[str, Any], dict[str, str]]],
            *,
            status: RunStatus = RunStatus.SUCCEEDED,
            terminal: EventType | None = EventType.RUN_COMPLETED,
            terminal_error: str | None = None,
            session_id: str = "",
            actor: AuthenticatedIdentity | None = None,
            state_overrides: dict[str, Any] | None = None,
        ) -> None:
            session = session_id or primary
            identity = actor or owner
            base = _base_time(index)
            await journal.reserve(
                CreateRunCommand(
                    command_id=f"request-{run_id}",
                    expected_state_version=0,
                    actor=_actor(identity, session),
                    request=make_run_request(
                        session_id=session, client_request_id=f"request-{run_id}"
                    ),
                    execution_context=make_context(
                        principal_id=identity.principal_id,
                        tenant_id=identity.tenant_id,
                        run_id=run_id,
                        session_id=session,
                    ),
                ),
                run_id=run_id,
            )
            envelope = [
                _event(run_id, seq, base, kind, payload, **ids)
                for seq, (kind, payload, ids) in enumerate(events, start=1)
            ]
            terminal_event = None if terminal is None else envelope[-1]
            if terminal_event is not None:
                assert terminal_event.event_type == terminal.value
            result = (
                RunResult(
                    run_id=run_id,
                    status=status,
                    finished_at=_iso(base + timedelta(seconds=len(envelope))),
                )
                if status
                in {
                    RunStatus.SUCCEEDED,
                    RunStatus.FAILED,
                    RunStatus.CANCELLED,
                    RunStatus.TIMED_OUT,
                }
                else None
            )
            if len(envelope) == 1:
                await journal.commit(
                    JournalCommit(
                        run_id=run_id,
                        expected_state_version=0,
                        new_state=make_run_state(
                            run_id=run_id,
                            state_version=1,
                            status=status,
                            last_durable_sequence=1,
                            created_at=_iso(base),
                            updated_at=_iso(base + timedelta(seconds=1)),
                            terminal_error=terminal_error,
                            **(state_overrides or {}),
                        ),
                        events=tuple(envelope),
                        run_result=result,
                    )
                )
                runs[run_id] = run_id
                return
            await journal.commit(
                JournalCommit(
                    run_id=run_id,
                    expected_state_version=0,
                    new_state=make_run_state(
                        run_id=run_id,
                        state_version=1,
                        status=RunStatus.RUNNING,
                        last_durable_sequence=1,
                        created_at=_iso(base),
                        updated_at=_iso(base + timedelta(seconds=1)),
                    ),
                    events=tuple(envelope[:1]),
                )
            )
            await journal.commit(
                JournalCommit(
                    run_id=run_id,
                    expected_state_version=1,
                    new_state=make_run_state(
                        run_id=run_id,
                        state_version=2,
                        status=status,
                        last_durable_sequence=len(envelope),
                        created_at=_iso(base),
                        updated_at=_iso(base + timedelta(seconds=len(envelope))),
                        terminal_error=terminal_error,
                        **(state_overrides or {}),
                    ),
                    events=tuple(envelope[1:]),
                    run_result=result,
                )
            )
            runs[run_id] = run_id

        # 1. short completed model call
        await seed(
            "run-short-call",
            1,
            [
                (EventType.RUN_STARTED, {}, {}),
                (
                    EventType.MODEL_STARTED,
                    {
                        "model_call_id": "mc-short-1",
                        "context_snapshot_ref": "ctx-short-1",
                        "context_snapshot_hash": "hash-short-1",
                        "compaction_count": 0,
                    },
                    {"model_call_id": "mc-short-1", "step_id": "step-short-1"},
                ),
                (
                    EventType.MODEL_COMPLETED,
                    {
                        "model_call_id": "mc-short-1",
                        "finish_reason": "stop",
                        "latency_ms": 12,
                        "usage": {"input_tokens": 100, "output_tokens": 20},
                        "decision": {"kind": "final"},
                    },
                    {"model_call_id": "mc-short-1", "step_id": "step-short-1"},
                ),
                (EventType.RUN_COMPLETED, {"status": "succeeded"}, {}),
            ],
        )
        # 2. long 46.1s tool call
        await seed(
            "run-long-tool-46100",
            2,
            [
                (EventType.RUN_STARTED, {}, {}),
                (
                    EventType.MODEL_STARTED,
                    {
                        "model_call_id": "mc-long-1",
                        "context_snapshot_ref": "ctx-long-1",
                        "context_snapshot_hash": "hash-long-1",
                    },
                    {"model_call_id": "mc-long-1"},
                ),
                (
                    EventType.TOOL_INTENT,
                    {
                        "invocation_id": "inv-long-1",
                        "capability_id": "anime",
                        "action_id": "search",
                    },
                    {"invocation_id": "inv-long-1", "model_call_id": "mc-long-1"},
                ),
                (
                    EventType.TOOL_COMPLETED,
                    {
                        "invocation_id": "inv-long-1",
                        "status": "succeeded",
                        "latency_ms": 46100,
                        "output_digest": "digest-long-1",
                    },
                    {"invocation_id": "inv-long-1"},
                ),
                (
                    EventType.MODEL_COMPLETED,
                    {
                        "model_call_id": "mc-long-1",
                        "finish_reason": "stop",
                        "latency_ms": 9,
                        "usage": {"input_tokens": 200, "output_tokens": 30},
                        "decision": {"kind": "final"},
                    },
                    {"model_call_id": "mc-long-1"},
                ),
                (EventType.RUN_COMPLETED, {"status": "succeeded"}, {}),
            ],
        )
        # 3. failed tool + retry
        await seed(
            "run-tool-failed-retry",
            3,
            [
                (EventType.RUN_STARTED, {}, {}),
                (
                    EventType.TOOL_INTENT,
                    {
                        "invocation_id": "inv-fail-1",
                        "capability_id": "anime",
                        "action_id": "search",
                    },
                    {"invocation_id": "inv-fail-1"},
                ),
                (
                    EventType.TOOL_FAILED,
                    {
                        "invocation_id": "inv-fail-1",
                        "status": "failed",
                        "error_code": "tool_timeout",
                        "latency_ms": 12000,
                    },
                    {"invocation_id": "inv-fail-1"},
                ),
                (
                    EventType.TOOL_INTENT,
                    {
                        "invocation_id": "inv-retry-1",
                        "capability_id": "anime",
                        "action_id": "search",
                    },
                    {"invocation_id": "inv-retry-1"},
                ),
                (
                    EventType.TOOL_COMPLETED,
                    {
                        "invocation_id": "inv-retry-1",
                        "status": "succeeded",
                        "latency_ms": 800,
                        "output_digest": "digest-retry-1",
                    },
                    {"invocation_id": "inv-retry-1"},
                ),
                (EventType.RUN_FAILED, {"status": "failed"}, {}),
            ],
            status=RunStatus.FAILED,
            terminal=EventType.RUN_FAILED,
            terminal_error="tool_timeout",
        )
        # 4. live waiting_approval run (non-terminal) is seeded last: a session
        # may only own one active Run at a time (SessionBusy otherwise).
        # 5. approval wait resolved + resumed
        await seed(
            "run-approval-resume",
            5,
            [
                (EventType.RUN_STARTED, {}, {}),
                (
                    EventType.TOOL_INTENT,
                    {
                        "invocation_id": "inv-approve-1",
                        "capability_id": "anime",
                        "action_id": "write",
                    },
                    {"invocation_id": "inv-approve-1"},
                ),
                (
                    EventType.RUN_PAUSED,
                    {"pause_ref": "pause-approve-1"},
                    {"pause_ref": "pause-approve-1"},
                ),
                (
                    EventType.APPROVAL_REQUESTED,
                    {
                        "approval_id": "approval-approve-1",
                        "invocation_id": "inv-approve-1",
                        "capability_id": "anime",
                        "action_id": "write",
                        "expires_at": _iso(_FIXED_CLOCK),
                    },
                    {"approval_id": "approval-approve-1", "invocation_id": "inv-approve-1"},
                ),
                (
                    EventType.APPROVAL_RESOLVED,
                    {"approval_id": "approval-approve-1", "status": "approved"},
                    {"approval_id": "approval-approve-1", "invocation_id": "inv-approve-1"},
                ),
                (
                    EventType.RUN_CONTINUED,
                    {"pause_ref": "pause-approve-1"},
                    {"pause_ref": "pause-approve-1"},
                ),
                (
                    EventType.TOOL_COMPLETED,
                    {
                        "invocation_id": "inv-approve-1",
                        "status": "succeeded",
                        "latency_ms": 2100,
                        "output_digest": "digest-approve-1",
                    },
                    {"invocation_id": "inv-approve-1"},
                ),
                (EventType.RUN_COMPLETED, {"status": "succeeded"}, {}),
            ],
        )
        # 6. context compaction
        await seed(
            "run-compaction",
            6,
            [
                (EventType.RUN_STARTED, {}, {}),
                (
                    EventType.MODEL_STARTED,
                    {"model_call_id": "mc-comp-1"},
                    {"model_call_id": "mc-comp-1"},
                ),
                (
                    EventType.CONTEXT_COMPACTION_STARTED,
                    {
                        "operation_id": "comp-1",
                        "strategy": "summary",
                        "estimated_tokens_before": 9000,
                    },
                    {"operation_id": "comp-1"},
                ),
                (
                    EventType.CONTEXT_COMPACTION_COMPLETED,
                    {
                        "operation_id": "comp-1",
                        "estimated_tokens_after": 1200,
                        "entry_count": 7,
                    },
                    {"operation_id": "comp-1"},
                ),
                (
                    EventType.MODEL_COMPLETED,
                    {
                        "model_call_id": "mc-comp-1",
                        "finish_reason": "stop",
                        "latency_ms": 18,
                        "decision": {"kind": "final"},
                    },
                    {"model_call_id": "mc-comp-1"},
                ),
                (EventType.RUN_COMPLETED, {"status": "succeeded"}, {}),
            ],
        )
        # 7. Hook / approval review
        await seed(
            "run-hook",
            7,
            [
                (EventType.RUN_STARTED, {}, {}),
                (
                    EventType.TOOL_INTENT,
                    {"invocation_id": "inv-hook-1", "capability_id": "anime", "action_id": "write"},
                    {"invocation_id": "inv-hook-1"},
                ),
                (
                    EventType.APPROVAL_REVIEW_STARTED,
                    {
                        "review_id": "review-hook-1",
                        "invocation_id": "inv-hook-1",
                        "reviewer_id": "reviewer-synthetic",
                        "reviewer_version": "1.0",
                        "policy_version": "policy-1",
                    },
                    {"invocation_id": "inv-hook-1"},
                ),
                (
                    EventType.APPROVAL_REVIEW_RESOLVED,
                    {"review_id": "review-hook-1", "decision": "allow"},
                    {"invocation_id": "inv-hook-1"},
                ),
                (
                    EventType.APPROVAL_REVIEW_APPLIED,
                    {"review_id": "review-hook-1", "decision": "allow"},
                    {"invocation_id": "inv-hook-1"},
                ),
                (
                    EventType.TOOL_COMPLETED,
                    {
                        "invocation_id": "inv-hook-1",
                        "status": "succeeded",
                        "latency_ms": 600,
                        "output_digest": "digest-hook-1",
                    },
                    {"invocation_id": "inv-hook-1"},
                ),
                (EventType.RUN_COMPLETED, {"status": "succeeded"}, {}),
            ],
        )
        # 8. authorized child run (same owner, same session)
        await seed(
            "run-child-authorized-child",
            9,
            [
                (EventType.RUN_STARTED, {}, {}),
                (EventType.RUN_COMPLETED, {"status": "succeeded"}, {}),
            ],
        )
        await seed(
            "run-child-authorized",
            8,
            [
                (EventType.RUN_STARTED, {}, {}),
                (
                    EventType.CHILD_RUN_REQUESTED,
                    {"child_run_id": "run-child-authorized-child", "intent": "search"},
                    {"child_run_id": "run-child-authorized-child"},
                ),
                (
                    EventType.CHILD_RUN_COMPLETED,
                    {"child_run_id": "run-child-authorized-child", "status": "succeeded"},
                    {"child_run_id": "run-child-authorized-child"},
                ),
                (EventType.RUN_COMPLETED, {"status": "succeeded"}, {}),
            ],
        )
        # 9. unauthorized child run (another principal owns the child run)
        foreign = AuthenticatedIdentity(
            principal_id="foreign-user",
            principal_kind="user",
            tenant_id="tenant-foreign",
            roles=frozenset({"user"}),
            scopes=frozenset({"anime:read"}),
            capability_allowlist=frozenset({"anime"}),
            policy_version="policy-1",
        )
        foreign_session = "foreign-session-1"
        self._transcript.create_session(  # type: ignore[union-attr]
            foreign_session,
            owner_ref=foreign.principal_id,
            tenant_id=foreign.tenant_id,
            created_at=_iso(_FIXED_CLOCK),
        )
        await seed(
            "run-child-unauthorized-child",
            10,
            [
                (EventType.RUN_STARTED, {}, {}),
                (EventType.RUN_COMPLETED, {"status": "succeeded"}, {}),
            ],
            session_id=foreign_session,
            actor=foreign,
        )
        await seed(
            "run-child-unauthorized",
            11,
            [
                (EventType.RUN_STARTED, {}, {}),
                (
                    EventType.CHILD_RUN_REQUESTED,
                    {"child_run_id": "run-child-unauthorized-child", "intent": "search"},
                    {"child_run_id": "run-child-unauthorized-child"},
                ),
                (
                    EventType.CHILD_RUN_COMPLETED,
                    {"child_run_id": "run-child-unauthorized-child", "status": "succeeded"},
                    {"child_run_id": "run-child-unauthorized-child"},
                ),
                (EventType.RUN_COMPLETED, {"status": "succeeded"}, {}),
            ],
        )
        # 10. old-history run: drop the two earliest retained sequences.
        await seed(
            "run-old-history",
            12,
            [
                (EventType.RUN_STARTED, {}, {}),
                (
                    EventType.MODEL_STARTED,
                    {"model_call_id": "mc-old-1"},
                    {"model_call_id": "mc-old-1"},
                ),
                (
                    EventType.MODEL_COMPLETED,
                    {"model_call_id": "mc-old-1", "latency_ms": 15, "decision": {"kind": "final"}},
                    {"model_call_id": "mc-old-1"},
                ),
                (EventType.RUN_COMPLETED, {"status": "succeeded"}, {}),
            ],
        )
        with journal._connection:  # type: ignore[attr-defined]
            journal._connection.execute(  # type: ignore[attr-defined]
                "DELETE FROM runtime_events WHERE run_id = ? AND sequence < 3",
                ("run-old-history",),
            )
        # 11. frozen-prefix run
        await seed(
            "run-frozen-prefix",
            13,
            [
                (EventType.RUN_STARTED, {}, {}),
                (
                    EventType.TOOL_INTENT,
                    {
                        "invocation_id": "inv-frozen-1",
                        "capability_id": "anime",
                        "action_id": "search",
                    },
                    {"invocation_id": "inv-frozen-1"},
                ),
                (
                    EventType.TOOL_FAILED,
                    {
                        "invocation_id": "inv-frozen-1",
                        "status": "failed",
                        "error_code": "tool_timeout",
                        "latency_ms": 46100,
                    },
                    {"invocation_id": "inv-frozen-1"},
                ),
                (EventType.RUN_FAILED, {"status": "failed"}, {}),
            ],
            status=RunStatus.FAILED,
            terminal=EventType.RUN_FAILED,
            terminal_error="tool_timeout",
        )
        # 12. second session run (list pagination / session filter)
        await seed(
            "run-other-session",
            14,
            [
                (EventType.RUN_STARTED, {}, {}),
                (EventType.RUN_COMPLETED, {"status": "succeeded"}, {}),
            ],
            session_id=secondary,
        )
        # 13. live paused run: seeded last because a session may only own one
        # active Run at a time.
        await seed(
            "run-approval-wait",
            4,
            [
                (EventType.RUN_STARTED, {}, {}),
                (
                    EventType.TOOL_INTENT,
                    {"invocation_id": "inv-wait-1", "capability_id": "anime", "action_id": "write"},
                    {"invocation_id": "inv-wait-1"},
                ),
                (
                    EventType.RUN_PAUSED,
                    {"pause_ref": "pause-wait-1"},
                    {"pause_ref": "pause-wait-1"},
                ),
                (
                    EventType.APPROVAL_REQUESTED,
                    {
                        "approval_id": "approval-wait-1",
                        "invocation_id": "inv-wait-1",
                        "capability_id": "anime",
                        "action_id": "write",
                        "expires_at": _iso(_FIXED_CLOCK),
                    },
                    {"approval_id": "approval-wait-1", "invocation_id": "inv-wait-1"},
                ),
            ],
            status=RunStatus.WAITING_PAUSE,
            terminal=None,
            state_overrides={"pending_pause_ref": "pause-wait-1"},
        )
        await self._seed_captures()

    async def _seed_captures(self) -> None:
        assert self._captures is not None
        store = self._captures
        run_id = "run-long-tool-46100"
        await store.capture(
            create_debug_capture_fact(
                capture_id="capture-tool-dispatch-1",
                run_id=run_id,
                tenant_id=_owner(self).tenant_id,
                principal_id=_owner(self).principal_id,
                kind=DebugCaptureKind.TOOL_DISPATCH,
                occurred_at=_FIXED_NOW,
                payload={
                    "capability_id": "anime",
                    "action_id": "search",
                    "arguments": {"query": CANARY},
                },
                invocation_id="inv-long-1",
            )
        )
        short = "run-short-call"
        owner = _owner(self)
        available_at = _FIXED_NOW
        # Past the 24h default retention of the real store so the descriptor reports
        # capture_expired instead of available.
        expired_at = _iso(_FIXED_CLOCK - timedelta(hours=25))
        await store.capture(
            create_debug_capture_fact(
                capture_id="capture-model-request-available",
                run_id=short,
                tenant_id=owner.tenant_id,
                principal_id=owner.principal_id,
                kind=DebugCaptureKind.MODEL_REQUEST,
                occurred_at=available_at,
                payload={
                    "model_id": "fixture-model",
                    "messages": [{"role": "user", "content": CANARY}],
                },
                model_call_id="mc-short-1",
            )
        )
        await store.capture(
            create_debug_capture_fact(
                capture_id="capture-model-request-expired",
                run_id=short,
                tenant_id=owner.tenant_id,
                principal_id=owner.principal_id,
                kind=DebugCaptureKind.MODEL_REQUEST,
                occurred_at=expired_at,
                payload={"messages": [{"role": "user", "content": CANARY}]},
                model_call_id="mc-short-1",
            )
        )
        await store.capture(
            create_debug_capture_fact(
                capture_id="capture-model-request-redacted",
                run_id=short,
                tenant_id=owner.tenant_id,
                principal_id=owner.principal_id,
                kind=DebugCaptureKind.MODEL_REQUEST,
                occurred_at=available_at,
                payload={"api_key": CANARY, "messages": [{"role": "user", "content": "synthetic"}]},
                model_call_id="mc-short-1",
            )
        )
        await store.capture(
            create_debug_capture_fact(
                capture_id="capture-model-response-truncated",
                run_id=short,
                tenant_id=owner.tenant_id,
                principal_id=owner.principal_id,
                kind=DebugCaptureKind.MODEL_RESPONSE,
                occurred_at=available_at,
                payload={"content": "x" * 4000, "secret": CANARY},
                model_call_id="mc-short-1",
                max_bytes=64,
            )
        )
        store.record_failure(
            run_id=short,
            kind=DebugCaptureKind.MODEL_RESPONSE,
            occurred_at=available_at,
            model_call_id="mc-short-1",
        )


def _owner(app: InspectorBrowserApp) -> AuthenticatedIdentity:
    assert app.owner is not None, "support app is not started"
    return app.owner


def start_inspector_browser_app() -> InspectorBrowserApp:
    """Start the isolated browser acceptance app and return it."""

    return InspectorBrowserApp().start()


def _run_check(app: InspectorBrowserApp) -> dict[str, Any]:
    status, listing = app._request("GET", "/api/v2/agent/inspector/runs?" + urlencode({"limit": 5}))
    result: dict[str, Any] = {"list_status": status, "list_count": None, "error": listing}
    if status == 200:
        result["list_count"] = len(listing.get("items", []))
        snapshot_path = (
            f"/api/v2/agent/sessions/{app.session_id}/runs/run-frozen-prefix/inspector/snapshot"
            + "?"
            + urlencode({"through": 1})
        )
        snap_status, snapshot = app._request("GET", snapshot_path)
        result["snapshot_status"] = snap_status
        if snap_status == 200:
            result["snapshot_through"] = snapshot.get("through_sequence")
            result["snapshot_events"] = [
                event.get("sequence") for event in snapshot.get("events", [])
            ]
            result["snapshot_execution_state"] = snapshot.get("run", {}).get("execution_state")
        else:
            result["snapshot_error"] = snapshot
        retention_path = (
            f"/api/v2/agent/sessions/{app.session_id}/runs/run-old-history/inspector/snapshot"
            + "?"
            + urlencode({"through": 1})
        )
        retention_status, retention = app._request("GET", retention_path)
        result["retention_status"] = retention_status
        if retention_status != 200:
            result["retention_error"] = retention
        payloads_status, payloads = app._request(
            "GET",
            f"/api/v2/agent/sessions/{app.session_id}/runs/run-short-call/inspector/payloads",
        )
        result["payload_descriptor_status"] = payloads_status
        result["payload_descriptor_count"] = (
            len(payloads.get("payloads", [])) if payloads_status == 200 else payloads
        )
        short_status, short_snapshot = app._request(
            "GET",
            f"/api/v2/agent/sessions/{app.session_id}/runs/run-short-call/inspector/snapshot",
        )
        result["operation_descriptor_status"] = short_status
        if short_status == 200:
            attached = [
                {
                    "operation_id": operation.get("operation_id"),
                    "operation_kind": operation.get("kind"),
                    "slot_id": slot.get("slot_id"),
                    "payload_kind": slot.get("kind"),
                    "capture_state": slot.get("capture_state"),
                }
                for operation in short_snapshot.get("operations", [])
                for slot in operation.get("payload_slots", [])
                if isinstance(slot, dict)
            ]
            result["attached_payload_slots"] = attached
            result["context_operation_slot_kinds"] = sorted(
                {slot["payload_kind"] for slot in attached if slot["operation_kind"] == "context"}
            )
        else:  # pragma: no cover - diagnostics only
            result["operation_descriptor_error"] = short_snapshot
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Start the isolated Harness Run Inspector browser acceptance app.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="bootstrap, exercise the Inspector routes once, print a summary and exit",
    )
    arguments = parser.parse_args(argv)
    app = start_inspector_browser_app()
    try:
        if arguments.check:
            print(json.dumps({"app": app.describe(), "check": _run_check(app)}, default=str))
            return 0
        print(json.dumps(app.describe()), flush=True)
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:  # pragma: no cover - interactive shutdown
        return 0
    finally:
        app.stop()


if __name__ == "__main__":  # pragma: no cover - manual / Playwright entry point
    sys.exit(main())
