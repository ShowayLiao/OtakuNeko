from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from tests.harness.support import make_context

from harness_adapters.fakes.tools import FAKE_SEARCH_CAPABILITY
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.models import ToolProposal
from harness_core.contracts.tools import (
    ToolErrorCategory,
    ToolResult,
    ToolStatus,
)
from harness_core.policy.authorization import ToolPolicy
from harness_core.tools.executor import PreparedTool, ToolExecutor
from harness_core.tools.registry import StaticCapabilityRegistry


@pytest.mark.parametrize(
    "authority_field",
    (
        "principal_id",
        "authorization_subject_ref",
        "delegation_ref",
        "tenant_id",
        "scopes",
    ),
)
def test_model_proposal_cannot_carry_trusted_authority_fields(authority_field: str) -> None:
    with pytest.raises(ContractValidationError):
        ToolProposal(
            proposal_id="proposal-forged-authority",
            capability_id="anime",
            capability_version="1.0.0",
            action_id="search",
            arguments={"query": "space", authority_field: "forged"},
        )


def test_fake_domain_service_rechecks_resource_acl_after_core_policy_allows() -> None:
    definition = replace(
        FAKE_SEARCH_CAPABILITY,
        capability_id="resources",
        action_id="read",
        input_schema={
            "type": "object",
            "properties": {"resource_id": {"type": "string"}},
            "required": ["resource_id"],
            "additionalProperties": False,
        },
        output_schema={
            "type": "object",
            "properties": {"value": {"type": "string"}},
            "required": ["value"],
            "additionalProperties": False,
        },
        permission_requirements=("resources:read",),
    )
    context = make_context(
        capability_allowlist=("resources",),
        scopes=frozenset({"resources:read"}),
    )

    class ResourceAclPort:
        def __init__(self) -> None:
            self.received: tuple[object, ExecutionContext] | None = None

        async def invoke(self, invocation, trusted_context):
            self.received = (invocation, trusted_context)
            resource_owners = {"private-resource": "another-user"}
            if resource_owners.get(invocation.arguments["resource_id"]) != (
                trusted_context.authorization_subject_ref
            ):
                return ToolResult(
                    invocation_id=invocation.invocation_id,
                    status=ToolStatus.REJECTED,
                    attempt=invocation.attempt,
                    error_category=ToolErrorCategory.AUTHORIZATION,
                    error_code="resource_forbidden",
                )
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.SUCCEEDED,
                attempt=invocation.attempt,
                output={"value": "private"},
            )

    port = ResourceAclPort()
    executor = ToolExecutor(
        registry=StaticCapabilityRegistry((definition,)),
        policy=ToolPolicy(),
        port=port,
    )
    prepared = executor.prepare(
        proposal=ToolProposal(
            proposal_id="proposal-private-resource",
            capability_id="resources",
            capability_version="1.0.0",
            action_id="read",
            arguments={"resource_id": "private-resource"},
        ),
        context=context,
        invocation_id="inv-private-resource",
        step_id="step-private-resource",
        model_call_id="model-private-resource",
        idempotency_key="idem-private-resource",
    )
    assert isinstance(prepared, PreparedTool)

    result = asyncio.run(executor.execute(prepared, context))

    assert result.status is ToolStatus.REJECTED
    assert result.error_category is ToolErrorCategory.AUTHORIZATION
    assert result.error_code == "resource_forbidden"
    assert port.received is not None
    invocation, received_context = port.received
    assert received_context == context
    assert invocation.arguments == {"resource_id": "private-resource"}
