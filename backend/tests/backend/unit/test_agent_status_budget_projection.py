"""Safe status projection of budget-exhausted Run termination."""

from types import SimpleNamespace

from harness_core.contracts.execution import PermissionMode, RunBudget, RunStatus
from otakuneko_backend.agent_http_api import _budget_exhausted_dimension, _view_status


def _state(
    *,
    budget: RunBudget,
    status: RunStatus = RunStatus.FAILED,
    terminal_error: str | None = "budget_exhausted",
) -> SimpleNamespace:
    return SimpleNamespace(
        run_id="run-1",
        status=status,
        terminal_error=terminal_error,
        state_version=4,
        last_durable_sequence=9,
        budget_snapshot=budget,
        permission_mode=PermissionMode.MANUAL,
        pending_approval_ref=None,
        pending_invocation_ref=None,
    )


def _status(state: SimpleNamespace) -> dict[str, object]:
    return _view_status(SimpleNamespace(state=state))


def test_exhausted_steps_keep_safe_code_and_project_the_dimension():
    budget = RunBudget(
        max_model_calls=12,
        max_tool_calls=20,
        max_steps=24,
        used_model_calls=4,
        used_tool_calls=20,
        used_steps=24,
    )

    body = _status(_state(budget=budget))

    assert body["safe_error_code"] == "budget_exhausted"
    assert body["budget_dimension"] == "steps"


def test_exhausted_tool_calls_project_the_tool_dimension():
    budget = RunBudget(
        max_model_calls=12,
        max_tool_calls=2,
        max_steps=8,
        used_model_calls=1,
        used_tool_calls=2,
        used_steps=3,
    )

    assert _budget_exhausted_dimension(_state(budget=budget)) == "tool_calls"
    assert _status(_state(budget=budget))["budget_dimension"] == "tool_calls"


def test_exhausted_model_calls_take_precedence_when_shared_steps_remain():
    budget = RunBudget(
        max_model_calls=1,
        max_tool_calls=4,
        max_steps=8,
        used_model_calls=1,
        used_steps=1,
    )

    assert _status(_state(budget=budget))["budget_dimension"] == "model_calls"


def test_provider_404_maps_to_model_unavailable_without_exposing_arbitrary_errors():
    budget = RunBudget(max_model_calls=2, max_tool_calls=2, max_steps=4)
    body = _status(_state(budget=budget, terminal_error="provider_http_404"))
    assert body["safe_error_code"] == "model_not_available"
    unknown = _status(_state(budget=budget, terminal_error="provider_http_404: private"))
    assert unknown["safe_error_code"] == "run_failed"


def test_non_budget_terminal_error_stays_generic_and_has_no_dimension():
    budget = RunBudget(max_model_calls=2, max_tool_calls=2, max_steps=4)

    body = _status(_state(budget=budget, terminal_error="internal_failure"))

    assert body["safe_error_code"] == "run_failed"
    assert "budget_dimension" not in body


def test_internal_error_terminal_code_is_exposed_without_details():
    budget = RunBudget(max_model_calls=2, max_tool_calls=2, max_steps=4)

    body = _status(_state(budget=budget, terminal_error="internal_error"))

    assert body["safe_error_code"] == "internal_error"
    assert "budget_dimension" not in body


def test_resume_run_maps_post_parse_value_error_to_500_internal_error():
    import asyncio

    from starlette.applications import Starlette
    from starlette.testclient import TestClient

    from harness_application.identity import AuthenticatedIdentity
    from harness_core.contracts.codec import ContractValidationError
    from otakuneko_backend.agent_http_api import create_agent_routes

    class _ExplodingSessionService:
        async def resume_agent_run(self, *args, **kwargs):
            del args, kwargs
            raise ContractValidationError("simulated internal contract error")

    actor = AuthenticatedIdentity(
        principal_id="user-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"member"}),
        scopes=frozenset(),
        capability_allowlist=frozenset(),
        policy_version="v1",
    )

    async def _read_json(request):
        return await request.json()

    routes = create_agent_routes(
        sessions=lambda: _ExplodingSessionService(),  # type: ignore[arg-type,return-value]
        identity=lambda _req: actor,
        payload_reader=_read_json,
        cursor_key=b"c" * 32,
        writes_enabled=True,
        credential_channel=lambda _req: True,
        model_endpoints=("https://api.example.com/v1/chat/completions",),
    )
    app = Starlette(routes=routes)
    client = TestClient(app)
    response = client.post(
        "/api/v2/agent/sessions/s1/runs/r1/resume",
        headers={
            "idempotency-key": "cmd-1",
            "x-model-credential": "sk-test",
        },
        json={
            "schema_version": "1.0",
            "command_id": "cmd-1",
            "expected_state_version": 2,
            "model": {
                "name": "gpt-test",
                "endpoint": "https://api.example.com/v1/chat/completions",
            },
        },
    )
    assert asyncio.iscoroutinefunction(_ExplodingSessionService.resume_agent_run)
    assert response.status_code == 500
    assert response.json() == {"error": {"code": "internal_error"}}


def test_resume_run_returns_waiting_reconciliation_status_on_recovery_error():
    from starlette.applications import Starlette
    from starlette.testclient import TestClient

    from harness_application.identity import AuthenticatedIdentity
    from harness_core.state.recovery import RecoveryError
    from otakuneko_backend.agent_http_api import _exception_response, create_agent_routes

    assert _exception_response(RecoveryError("needs reconciliation")).status_code == 409

    budget = RunBudget(max_model_calls=2, max_tool_calls=2, max_steps=4)
    parked = _state(
        budget=budget,
        status=RunStatus.WAITING_RECONCILIATION,
        terminal_error=None,
    )

    class _ParkingSessionService:
        async def resume_agent_run(self, *args, **kwargs):
            del args, kwargs
            raise RecoveryError("unknown outcome")

        async def get_run_view(self, actor, session_id, run_id):
            del actor, session_id, run_id
            return SimpleNamespace(run_id=parked.run_id, state=parked)

    actor = AuthenticatedIdentity(
        principal_id="user-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"member"}),
        scopes=frozenset(),
        capability_allowlist=frozenset(),
        policy_version="v1",
    )

    async def _read_json(request):
        return await request.json()

    routes = create_agent_routes(
        sessions=lambda: _ParkingSessionService(),  # type: ignore[arg-type,return-value]
        identity=lambda _req: actor,
        payload_reader=_read_json,
        cursor_key=b"c" * 32,
        writes_enabled=True,
        credential_channel=lambda _req: True,
        model_endpoints=("https://api.example.com/v1/chat/completions",),
    )
    app = Starlette(routes=routes)
    client = TestClient(app)
    response = client.post(
        "/api/v2/agent/sessions/s1/runs/r1/resume",
        headers={
            "idempotency-key": "cmd-2",
            "x-model-credential": "sk-test",
        },
        json={
            "schema_version": "1.0",
            "command_id": "cmd-2",
            "expected_state_version": 2,
            "model": {
                "name": "gpt-test",
                "endpoint": "https://api.example.com/v1/chat/completions",
            },
        },
    )
    assert response.status_code == 200
    assert response.json()["status"] == "waiting_reconciliation"
