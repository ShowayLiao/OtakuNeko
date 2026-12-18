"""Batch01 安全测试：身份污染、作用域、隐私与离线执行。"""

from __future__ import annotations

import socket

import pytest
from tests.harness.support import (
    FIXED_NOW,
    NetworkAccessBlocked,
    make_context,
    make_invocation,
)

from harness_adapters.fakes.memory import ScopedFakeMemory
from harness_core.contracts.codec import (
    ContractValidationError,
    PayloadTooLargeError,
    digest_json,
)
from harness_core.contracts.events import (
    EventDurability,
    EventEnvelope,
    EventType,
    SensitivePayloadError,
)
from harness_core.contracts.execution import (
    AUTHORITY_RESERVED_FIELDS,
    AuthorityFieldError,
    ExecutionContext,
    RunRequest,
    UserInput,
)
from harness_core.contracts.memory import (
    MemoryKind,
    MemoryQuery,
    MemoryRecord,
    MemorySourceKind,
    MemoryStatus,
)
from harness_core.contracts.models import ModelStreamEvent, StreamEventKind, ToolProposal
from harness_core.contracts.tools import ToolInvocation

CANARY = "CANARY-REASONING-SECRET-7f3a"


def _run_request(run_options: object) -> RunRequest:
    return RunRequest(
        session_id="session-1",
        input=UserInput(text="hello"),
        agent_profile_ref="profile-1",
        client_request_id="client-1",
        run_options=run_options,  # type: ignore[arg-type]
    )


def test_run_options_cannot_forge_identity() -> None:
    with pytest.raises(AuthorityFieldError) as excinfo:
        _run_request({"nested": {"tenant_id": "tenant-2"}})
    assert "$.nested.tenant_id" in str(excinfo.value)
    with pytest.raises(AuthorityFieldError):
        _run_request({"roles": ["admin"]})
    with pytest.raises(AuthorityFieldError):
        _run_request({"items": [{"principal_id": "user-2"}]})


def test_legitimate_resource_ids_are_not_identity_pollution() -> None:
    proposal = ToolProposal(
        proposal_id="proposal-1",
        capability_id="anime",
        capability_version="1.0.0",
        action_id="search",
        arguments={
            "user_id": "user-42",
            "owner_id": "user-42",
            "resource_id": "subject-100",
            "subject_id": 100,
        },
    )
    assert proposal.arguments["resource_id"] == "subject-100"

    invocation = make_invocation(arguments={"user_id": "user-42", "resource_id": "subject-100"})
    assert invocation.arguments_digest == digest_json(
        {"user_id": "user-42", "resource_id": "subject-100"}
    )


@pytest.mark.parametrize(
    "field",
    [
        "principal_id",
        "tenant_id",
        "roles",
        "scopes",
        "capability_allowlist",
        "policy_version",
        "trusted_context",
        "is_admin",
    ],
)
def test_tool_proposal_rejects_each_reserved_authority_field(field: str) -> None:
    with pytest.raises(AuthorityFieldError):
        ToolProposal(
            proposal_id="proposal-1",
            capability_id="anime",
            capability_version="1.0.0",
            action_id="search",
            arguments={"query": "科幻", field: "forged"},
        )


def test_tool_invocation_authority_comes_from_server_not_arguments() -> None:
    with pytest.raises(AuthorityFieldError):
        make_invocation(arguments={"query": "x", "tenant_id": "tenant-2"})

    arguments = {"query": "科幻"}
    invocation = make_invocation(arguments=arguments)
    original_digest = invocation.arguments_digest
    arguments["query"] = "被篡改"
    assert invocation.arguments["query"] == "科幻"
    assert invocation.arguments_digest == original_digest
    assert invocation.trusted_principal_id == "user-1"
    assert invocation.trusted_tenant_id == "tenant-1"
    assert "trusted_tenant_id" not in invocation.arguments


def test_memory_query_cannot_name_owner_or_tenant() -> None:
    with pytest.raises(TypeError):
        MemoryQuery(owner_id="user-2")  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        MemoryQuery(tenant_id="tenant-2")  # type: ignore[call-arg]
    with pytest.raises(ContractValidationError):
        MemoryQuery.from_dict({"owner_id": "user-2"})
    with pytest.raises(ContractValidationError):
        MemoryQuery.from_dict({"sql": "select * from memory"})


def test_memory_scope_comes_only_from_execution_context() -> None:
    def record(memory_id: str, owner: str, tenant: str, content: str) -> MemoryRecord:
        return MemoryRecord(
            memory_id=memory_id,
            owner_id=owner,
            tenant_id=tenant,
            scope="user",
            domain="anime",
            kind=MemoryKind.PREFERENCE,
            content=content,
            source_refs=("source-1",),
            source_kind=MemorySourceKind.EXPLICIT,
            observed_at=FIXED_NOW,
            updated_at=FIXED_NOW,
            status=MemoryStatus.ACTIVE,
        )

    memory = ScopedFakeMemory(
        (
            record("own", "user-1", "tenant-1", "own data"),
            record("other-principal", "user-2", "tenant-1", "other principal"),
            record("other-tenant", "user-1", "tenant-2", "other tenant"),
        )
    )

    async def query(principal: str, tenant: str) -> tuple[str, ...]:
        result = await memory.query(
            MemoryQuery(limit=10),
            make_context(principal_id=principal, tenant_id=tenant),
        )
        return tuple(item.memory_id for item in result.records)

    import asyncio

    assert asyncio.run(query("user-1", "tenant-1")) == ("own",)
    assert asyncio.run(query("user-2", "tenant-1")) == ("other-principal",)
    assert asyncio.run(query("user-1", "tenant-2")) == ("other-tenant",)


def test_event_payload_rejects_reasoning_and_credentials() -> None:
    for payload, expected_path in (
        ({"reasoning_content": CANARY}, "$.reasoning_content"),
        ({"nested": {"api_key": "sk-test"}}, "$.nested.api_key"),
        ({"items": [{"provider_payload": {"raw": True}}]}, "$.items[0].provider_payload"),
    ):
        with pytest.raises(SensitivePayloadError) as excinfo:
            EventEnvelope(
                event_id="evt-1",
                run_id="run-1",
                sequence=1,
                occurred_at=FIXED_NOW,
                event_type=EventType.MODEL_COMPLETED.value,
                payload_type="ModelCompleted",
                durability=EventDurability.DURABLE_FACT,
                payload=payload,
            )
        assert expected_path in str(excinfo.value)
        assert CANARY not in str(excinfo.value)


def test_safe_usage_fields_are_not_over_blocked() -> None:
    event = EventEnvelope(
        event_id="evt-1",
        run_id="run-1",
        sequence=1,
        occurred_at=FIXED_NOW,
        event_type=EventType.MODEL_COMPLETED.value,
        payload_type="ModelCompleted",
        durability=EventDurability.DURABLE_FACT,
        payload={"input_tokens": 120, "output_tokens": None, "status": "completed"},
    )
    assert event.payload["input_tokens"] == 120


def test_stream_payload_rejects_reasoning_and_oversize() -> None:
    with pytest.raises(SensitivePayloadError):
        ModelStreamEvent(
            model_call_id="model-call-1",
            kind=StreamEventKind.TEXT_DELTA,
            ordered_offset=0,
            safe_payload={"reasoning_content": CANARY},
        )
    with pytest.raises(PayloadTooLargeError):
        ModelStreamEvent(
            model_call_id="model-call-1",
            kind=StreamEventKind.TEXT_DELTA,
            ordered_offset=0,
            safe_payload={"text": "x" * 40_000},
        )


def test_execution_context_rejects_empty_identity() -> None:
    with pytest.raises(ContractValidationError):
        make_context(principal_id="")
    with pytest.raises(ContractValidationError):
        make_context(tenant_id="   ")
    with pytest.raises(ContractValidationError):
        make_context(capability_allowlist=("",))


def test_network_access_is_blocked_in_offline_tests() -> None:
    with pytest.raises(NetworkAccessBlocked):
        connection = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            connection.connect(("127.0.0.1", 9))
        finally:
            connection.close()


def test_execution_context_type_is_not_accepted_from_tool_invocation_fields() -> None:
    invocation = make_invocation()
    assert isinstance(invocation, ToolInvocation)
    assert not isinstance(invocation.arguments.get("trusted_context"), ExecutionContext)


def test_authority_reserved_names_are_documented() -> None:
    assert {"principal_id", "tenant_id", "roles", "scopes"} <= AUTHORITY_RESERVED_FIELDS
    assert "user_id" not in AUTHORITY_RESERVED_FIELDS
    assert "resource_id" not in AUTHORITY_RESERVED_FIELDS
