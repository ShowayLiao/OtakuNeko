"""Runtime-side schema enforcement assertions for model adapter tests.

Provider adapters only parse tool arguments structurally (bounded JSON object);
Schema defaults, ``additionalProperties``, ``const`` support and type/enum checks
are enforced by the Runtime ``ToolExecutor`` before an invocation is bound
(CONTRACTS.md: Adapter parses, Executor normalizes/validates).  These helpers
exercise that production gate directly instead of re-testing an adapter helper.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from tests.harness.support import make_context

from harness_adapters.fakes.tools import FAKE_SEARCH_CAPABILITY, FakeReadOnlySearchTool
from harness_core.contracts.models import ToolProposal
from harness_core.contracts.tools import ToolErrorCategory
from harness_core.policy.authorization import ToolPolicy
from harness_core.tools.executor import PreparedTool, ToolExecutor, ToolRejection
from harness_core.tools.registry import StaticCapabilityRegistry

__all__ = [
    "assert_runtime_accepts_arguments",
    "assert_runtime_rejects_arguments",
    "prepare_with_schema",
]


def prepare_with_schema(
    schema: Mapping[str, Any],
    arguments: Mapping[str, Any],
) -> PreparedTool | ToolRejection:
    """Run the production ``ToolExecutor.prepare`` gate with ``schema`` attached."""
    definition = replace(FAKE_SEARCH_CAPABILITY, input_schema=dict(schema))
    executor = ToolExecutor(
        registry=StaticCapabilityRegistry((definition,)),
        policy=ToolPolicy(),
        port=FakeReadOnlySearchTool(),
    )
    return executor.prepare(
        proposal=ToolProposal(
            proposal_id="proposal-model-enforcement",
            capability_id=definition.capability_id,
            capability_version=definition.capability_version,
            action_id=definition.action_id,
            arguments=arguments,
        ),
        context=make_context(),
        invocation_id="inv-model-enforcement",
        step_id="step-model-enforcement",
        model_call_id="model-model-enforcement",
        idempotency_key="idem-model-enforcement",
    )


def assert_runtime_rejects_arguments(
    schema: Mapping[str, Any],
    arguments: Mapping[str, Any],
) -> ToolRejection:
    """Assert invalid model-supplied arguments never become an executable invocation."""
    result = prepare_with_schema(schema, arguments)
    assert isinstance(result, ToolRejection), (
        f"Runtime accepted unsafe tool arguments: {dict(arguments)!r}"
    )
    assert result.reason_code == "invalid_arguments"
    assert result.error_category is ToolErrorCategory.VALIDATION
    return result


def assert_runtime_accepts_arguments(
    schema: Mapping[str, Any],
    arguments: Mapping[str, Any],
) -> PreparedTool:
    """Positive control: valid arguments still travel the production gate."""
    result = prepare_with_schema(schema, arguments)
    assert isinstance(result, PreparedTool), f"Runtime rejected safe arguments: {result!r}"
    return result
