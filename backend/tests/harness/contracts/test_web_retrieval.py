"""WEB-P0: offline contract checks for optional web retrieval.

Covers the four acceptance behaviors without any live network access:

* no new tool projection is exposed while web retrieval is disabled;
* the legacy RunRequest projection stays byte-compatible;
* valid web calls follow the standard Run permission mode;
* ``web.execute`` is ``EXTERNAL_SIDE_EFFECT`` + ``NO_RETRY`` + ``REQUIRED`` so an
  unknown outcome suspends the Run for reconciliation instead of re-dispatching.

Contract: ``docs/contracts/web-retrieval-v1.md``; decision ``ADR-0040``.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_budget, make_context

from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn, fake_model_capabilities
from harness_adapters.fakes.tools import FAKE_SEARCH_CAPABILITY
from harness_core.contracts.approval import (
    ApprovalDecision,
    CommandActor,
    SubmitApprovalCommand,
)
from harness_core.contracts.approval_policy import (
    ApprovalPolicyDecision,
    ApprovalPolicyRequest,
)
from harness_core.contracts.codec import ContractValidationError, digest_json
from harness_core.contracts.execution import (
    ExecutionContext,
    PermissionMode,
    RunRequest,
    RunStatus,
)
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from harness_core.contracts.tools import (
    EffectClass,
    IdempotencyRequirement,
    ReconciliationMode,
    RetryClass,
    RiskClass,
    ToolErrorCategory,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)
from harness_core.contracts.web_retrieval import (
    WEB_CONFIRM_SCOPE,
    WEB_EXECUTE_SCOPE,
    WEB_RETRIEVAL_APPROVAL_POLICY_REF,
    WEB_RETRIEVAL_CAPABILITY_ID,
    WEB_RETRIEVAL_CAPABILITY_VERSION,
    WEB_RETRIEVAL_CONTRACT_VERSION,
    WEB_SOURCE_REFERENCE_VERSION,
    WebRetrievalConfirmationPolicy,
    WebRetrievalRunOptions,
    WebSourceReference,
    parse_web_retrieval_options,
    web_retrieval_confirmation_decision,
    web_retrieval_granted_scopes,
    web_retrieval_options_from_run_options,
)
from harness_core.ports.approval_policy import ApprovalPolicy
from harness_core.runtime.engine import RunOutcome
from harness_core.state.recovery import RecoveryError
from harness_core.tools.registry import StaticCapabilityRegistry
from harness_core.tools.validation import ToolArgumentException, validate_arguments
from harness_core.tools.web_retrieval import (
    MAX_CONTENT_CHARS,
    MAX_QUERY_CHARS,
    MAX_SEARCH_RESULTS,
    MAX_TITLE_CHARS,
    MAX_URL_CHARS,
    WEB_ERROR_CATEGORIES,
    WEB_FETCH_DEFINITION,
    WEB_RETRIEVAL_DEFINITIONS,
    WEB_SEARCH_DEFINITION,
    web_error_category,
    web_fetch_display_url,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "contracts" / "web_retrieval"

_WEB_SCOPES = frozenset({WEB_EXECUTE_SCOPE, WEB_CONFIRM_SCOPE})


def _fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _approval_request(
    *,
    capability_id: str = WEB_RETRIEVAL_CAPABILITY_ID,
    capability_version: str = WEB_RETRIEVAL_CAPABILITY_VERSION,
    action_id: str = "search",
    scopes: tuple[str, ...] = (WEB_EXECUTE_SCOPE,),
    capability_allowed: bool = True,
    permission_mode: str = "manual",
) -> ApprovalPolicyRequest:
    return ApprovalPolicyRequest(
        run_id="run-web-1",
        trace_id="trace-web-1",
        invocation_id="inv-web-1",
        run_kind="conversation",
        permission_mode=permission_mode,
        capability_id=capability_id,
        capability_version=capability_version,
        action_id=action_id,
        arguments={"query": "示例查询"},
        arguments_digest="approval-json-v1:sha256:" + "0" * 64,
        risk_class="medium",
        effect_class="external_side_effect",
        policy_version=WEB_RETRIEVAL_CONTRACT_VERSION,
        principal_kind="user",
        authorization_summary={
            "principal_kind": "user",
            "scopes": list(scopes),
            "capability_allowed": capability_allowed,
        },
    )


def _web_proposal(action_id: str = "search") -> ToolProposal:
    arguments: Mapping[str, Any] = (
        {"query": "今天的公开资讯"}
        if action_id == "search"
        else {"url": "https://example.com/news"}
    )
    return ToolProposal(
        proposal_id=f"proposal-web-{action_id}",
        capability_id=WEB_RETRIEVAL_CAPABILITY_ID,
        capability_version=WEB_RETRIEVAL_CAPABILITY_VERSION,
        action_id=action_id,
        arguments=arguments,
    )


def _web_model(action_id: str = "search") -> ScriptedModel:
    return ScriptedModel(
        provider_id="web-contract-fake",
        model_id="web-contract-script",
        turns=(
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.INVOKE,
                    proposals=(_web_proposal(action_id),),
                ),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(disposition=Disposition.ANSWERED, content="完成"),
                ),
                finish_reason=FinishReason.STOP,
            ),
        ),
        capabilities=fake_model_capabilities(),
    )


class _WebTool:
    """Offline executor: records invocations and returns a scripted status."""

    def __init__(self, status: ToolStatus = ToolStatus.SUCCEEDED) -> None:
        self.invocations: list[ToolInvocation] = []
        self._status = status

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        self.invocations.append(invocation)
        if self._status is ToolStatus.SUCCEEDED:
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.SUCCEEDED,
                attempt=invocation.attempt,
                output={
                    "query": invocation.arguments.get("query", ""),
                    "results": [],
                    "fetched_at": "2026-12-13T00:00:00Z",
                },
            )
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=self._status,
            attempt=invocation.attempt,
            error_category=ToolErrorCategory.UNKNOWN_OUTCOME,
            error_code="web_unknown_outcome",
        )


def _web_context() -> ExecutionContext:
    return make_context(
        capability_allowlist=(WEB_RETRIEVAL_CAPABILITY_ID,),
        scopes=_WEB_SCOPES,
    )


def _run_web(
    mode: PermissionMode,
    *,
    tool: _WebTool | None = None,
    approval_policies: Sequence[ApprovalPolicy] = (WebRetrievalConfirmationPolicy(),),
) -> tuple[RunOutcome, _WebTool]:
    execution_tool = tool if tool is not None else _WebTool()
    harness = make_runtime(
        model=_web_model(),
        definitions=WEB_RETRIEVAL_DEFINITIONS,
        tool=execution_tool,
        budget=make_budget(max_steps=4),
        approval_policies=approval_policies,
    )
    outcome = asyncio.run(
        harness.runtime.run(
            replace(make_run_request(), permission_mode=mode),
            _web_context(),
        )
    )
    return outcome, execution_tool


# --- Capability contract -----------------------------------------------------


def test_web_capability_metadata_is_external_idempotent_and_manual() -> None:
    for definition in WEB_RETRIEVAL_DEFINITIONS:
        assert definition.capability_id == WEB_RETRIEVAL_CAPABILITY_ID
        assert definition.capability_version == WEB_RETRIEVAL_CAPABILITY_VERSION
        assert definition.effect_class is EffectClass.EXTERNAL_SIDE_EFFECT
        assert definition.retry_class is RetryClass.NO_RETRY
        assert definition.idempotency_requirement is IdempotencyRequirement.REQUIRED
        assert definition.reconciliation_mode is ReconciliationMode.MANUAL
        assert definition.approval_policy_ref == WEB_RETRIEVAL_APPROVAL_POLICY_REF
        assert definition.permission_requirements == (WEB_EXECUTE_SCOPE,)
        assert definition.risk_class is RiskClass.MEDIUM
        assert definition.timeout_seconds > 0


def test_web_schemas_reject_unbounded_or_unknown_arguments() -> None:
    with pytest.raises(ToolArgumentException):
        validate_arguments(
            WEB_SEARCH_DEFINITION.input_schema,
            {"query": "x" * (MAX_QUERY_CHARS + 1)},
        )
    with pytest.raises(ToolArgumentException):
        validate_arguments(
            WEB_SEARCH_DEFINITION.input_schema,
            {"query": "ok", "max_results": 1000},
        )
    with pytest.raises(ToolArgumentException):
        validate_arguments(WEB_SEARCH_DEFINITION.input_schema, {"query": "ok", "extra": True})
    with pytest.raises(ToolArgumentException):
        validate_arguments(
            WEB_FETCH_DEFINITION.input_schema,
            {"url": "x" * (MAX_URL_CHARS + 1)},
        )
    validate_arguments(WEB_SEARCH_DEFINITION.input_schema, {"query": "ok", "max_results": 3})
    validate_arguments(WEB_FETCH_DEFINITION.input_schema, {"url": "https://example.com/a"})


def test_web_error_codes_map_to_contract_categories() -> None:
    for code in WEB_ERROR_CATEGORIES:
        assert isinstance(web_error_category(code), ToolErrorCategory)
    with pytest.raises(ValueError):
        web_error_category("web.not_a_real_code")


# --- Projection narrowing ----------------------------------------------------


def test_disabled_web_retrieval_adds_no_tool_projection() -> None:
    legacy_registry = StaticCapabilityRegistry((FAKE_SEARCH_CAPABILITY,))
    web_registry = StaticCapabilityRegistry((FAKE_SEARCH_CAPABILITY, *WEB_RETRIEVAL_DEFINITIONS))

    legacy_visible = legacy_registry.list_visible(make_context())
    web_visible = web_registry.list_visible(make_context())

    assert digest_json([item.to_dict() for item in legacy_visible]) == digest_json(
        [item.to_dict() for item in web_visible]
    )


def test_web_retrieval_projection_is_visible_only_with_its_capability() -> None:
    web_registry = StaticCapabilityRegistry((FAKE_SEARCH_CAPABILITY, *WEB_RETRIEVAL_DEFINITIONS))
    enabled = make_context(
        capability_allowlist=("anime", WEB_RETRIEVAL_CAPABILITY_ID),
        scopes=frozenset({"anime:read", *_WEB_SCOPES}),
    )

    projections = web_registry.list_visible(enabled)
    capability_ids = [projection.capability_id for projection in projections]

    assert capability_ids.count(WEB_RETRIEVAL_CAPABILITY_ID) == 2
    assert "anime" in capability_ids


# --- Legacy request projection ----------------------------------------------


def test_legacy_run_request_projection_is_byte_compatible() -> None:
    legacy = _fixture("legacy_run_request_v1.json")
    old_payload = {key: value for key, value in legacy.items() if key != "run_options"}

    request = RunRequest.from_dict(old_payload)

    assert request.to_dict() == legacy
    assert request.run_options == {}
    assert web_retrieval_options_from_run_options(request.run_options) is None


def test_web_run_options_parse_strictly() -> None:
    assert parse_web_retrieval_options(None) is None
    assert parse_web_retrieval_options({"enabled": True}) == WebRetrievalRunOptions(
        confirm_each_call=True
    )
    assert parse_web_retrieval_options({"enabled": True, "confirm_each_call": False}) == (
        WebRetrievalRunOptions(confirm_each_call=False)
    )
    for invalid in (
        {"enabled": False},
        {"enabled": "yes"},
        {"confirm_each_call": True},
        {"enabled": True, "confirm_each_call": None},
        {"enabled": True, "unknown": True},
    ):
        with pytest.raises(ContractValidationError):
            parse_web_retrieval_options(invalid)


# --- Authorization grant matrix ---------------------------------------------


def test_authorization_matrix_grants_both_scopes_when_authorized() -> None:
    """WEB-R1: an authorized Run always receives ``web.execute`` + ``web.confirm``.

    The frozen fixture predates the v1.1 rule that per-call confirmation cannot be
    downgraded, so the fixture's own ``expected_scopes`` for legacy
    ``confirm_each_call=false`` clients is stale by design; the fixture cases and
    inputs remain the shared matrix. The v1.1 rule is asserted below.
    """

    matrix = _fixture("authorization_matrix_v1.json")
    expected = {
        "disabled_omits_the_option": frozenset(),
        "server_policy_rejects_the_capability": frozenset(),
        "confirm_each_call_defaults_to_true": _WEB_SCOPES,
        "explicit_confirmation_per_call": _WEB_SCOPES,
        # legacy opt-out is accepted but grants no downgrade
        "confirmation_off_once_per_run": _WEB_SCOPES,
    }
    assert {case["name"] for case in matrix["cases"]} == set(expected)
    for case in matrix["cases"]:
        options = parse_web_retrieval_options(case["options"])
        granted = web_retrieval_granted_scopes(options, authorized=case["authorized"])
        assert granted == expected[case["name"]], case["name"]


def test_legacy_confirm_each_call_false_cannot_downgrade_confirmation() -> None:
    options = parse_web_retrieval_options({"enabled": True, "confirm_each_call": False})

    assert options is not None
    assert options.confirm_each_call is False
    assert web_retrieval_granted_scopes(options, authorized=True) == _WEB_SCOPES


# --- Forced confirmation across permission modes ----------------------------


def test_authorized_web_calls_defer_to_standard_approval() -> None:
    matrix = _fixture("approval_matrix_v1.json")
    for case in matrix["cases"]:
        request = _approval_request(
            scopes=tuple(case["scopes"]),
            capability_allowed=case["capability_allowed"],
            permission_mode=case["permission_mode"],
        )
        decision = web_retrieval_confirmation_decision(request)
        assert decision.value == case["expected"], case["name"]

    for mode in ("manual", "auto", "full_access"):
        request = _approval_request(
            scopes=(WEB_EXECUTE_SCOPE, WEB_CONFIRM_SCOPE),
            permission_mode=mode,
        )
        assert web_retrieval_confirmation_decision(request) is ApprovalPolicyDecision.ABSTAIN, mode


def test_confirmation_policy_is_a_registrable_approval_policy() -> None:
    policy = WebRetrievalConfirmationPolicy()

    assert isinstance(policy, ApprovalPolicy)
    decision = asyncio.run(policy.decide(_approval_request()))
    assert decision is ApprovalPolicyDecision.ABSTAIN

    legacy_request = _approval_request(scopes=(WEB_EXECUTE_SCOPE,))
    assert web_retrieval_confirmation_decision(legacy_request) is ApprovalPolicyDecision.ABSTAIN


def test_confirmation_policy_denies_unknown_capability_version() -> None:
    decision = web_retrieval_confirmation_decision(_approval_request(capability_version="9.9.9"))

    assert decision is ApprovalPolicyDecision.DENY


def test_confirmation_policy_abstains_for_other_capabilities() -> None:
    decision = web_retrieval_confirmation_decision(
        _approval_request(
            capability_id="anime",
            capability_version="1.0.0",
            action_id="search",
            scopes=("anime:read",),
        )
    )

    assert decision is ApprovalPolicyDecision.ABSTAIN


@pytest.mark.parametrize(
    "mode",
    [PermissionMode.MANUAL, PermissionMode.AUTO, PermissionMode.FULL_ACCESS],
)
def test_web_uses_standard_approval_without_reviewer(mode: PermissionMode) -> None:
    outcome, tool = _run_web(mode)
    if mode is PermissionMode.FULL_ACCESS:
        assert len(tool.invocations) == 1
        return

    assert outcome.state.status is RunStatus.WAITING_APPROVAL, mode
    assert tool.invocations == []


# --- Unknown outcome never re-dispatches ------------------------------------


def _actor() -> CommandActor:
    return CommandActor(principal_id="user-1", tenant_id="tenant-1", session_id="session-1")


def _run_web_to_unknown() -> tuple[Any, _WebTool]:
    async def _drive() -> tuple[Any, _WebTool]:
        tool = _WebTool(ToolStatus.UNKNOWN_OUTCOME)
        harness = make_runtime(
            model=_web_model(),
            definitions=WEB_RETRIEVAL_DEFINITIONS,
            tool=tool,
            budget=make_budget(max_steps=4),
            approval_policies=(WebRetrievalConfirmationPolicy(),),
        )
        request = replace(make_run_request(), permission_mode=PermissionMode.MANUAL)
        context = _web_context()
        waiting = await harness.runtime.run(request, context)
        assert waiting.state.status is RunStatus.WAITING_APPROVAL
        assert waiting.state.pending_approval_ref is not None
        await harness.runtime.submit_approval(
            SubmitApprovalCommand(
                command_id="approve-web-unknown",
                expected_state_version=waiting.state.state_version,
                actor=_actor(),
                run_id=context.run_id,
                approval_id=waiting.state.pending_approval_ref,
                decision=ApprovalDecision.APPROVE,
            )
        )
        with pytest.raises(RecoveryError, match="requires reconciliation"):
            await harness.runtime.resume(request, context)
        state = await harness.journal.load_run(context.run_id)
        assert state is not None
        return state, tool

    return asyncio.run(_drive())


def test_unknown_outcome_waits_for_reconciliation_without_redispatch() -> None:
    state, tool = _run_web_to_unknown()

    assert state.status is RunStatus.WAITING_RECONCILIATION
    assert len(tool.invocations) == 1
    assert state.pending_invocation_ref is not None


# --- Result fixtures and display projection --------------------------------


def test_result_fixtures_match_the_output_contract() -> None:
    fixture = _fixture("results_v1.json")

    validate_arguments(WEB_SEARCH_DEFINITION.output_schema, fixture["search_success"])
    validate_arguments(WEB_SEARCH_DEFINITION.output_schema, fixture["search_zero_results"])
    validate_arguments(WEB_FETCH_DEFINITION.output_schema, fixture["fetch_success"])
    validate_arguments(WEB_FETCH_DEFINITION.output_schema, fixture["fetch_truncated"])
    assert fixture["search_zero_results"]["results"] == []

    for failure in fixture["failures"]:
        assert web_error_category(failure["error_code"]).value == failure["error_category"]
        assert failure["retryable"] is False
        if failure["status"] == "unknown_outcome":
            assert web_error_category(failure["error_code"]) is ToolErrorCategory.UNKNOWN_OUTCOME


def test_fetch_display_url_strips_private_parts() -> None:
    assert (
        web_fetch_display_url("https://user:pw@example.com/private/path?token=secret#frag")
        == "https://example.com/private/path"
    )
    assert web_fetch_display_url("https://example.com/a?q=private") == "https://example.com/a"
    assert web_fetch_display_url("not a url") == ""
    long_url = "https://example.com/" + "a" * (MAX_URL_CHARS * 2)
    assert len(web_fetch_display_url(long_url)) <= 200


def test_result_fixtures_respect_the_declared_bounds() -> None:
    fixture = _fixture("results_v1.json")
    assert len(fixture["search_success"]["results"]) <= MAX_SEARCH_RESULTS
    for result in fixture["search_success"]["results"]:
        assert len(result["title"]) <= MAX_TITLE_CHARS
        assert len(result["url"]) <= MAX_URL_CHARS
        assert len(result["snippet"]) <= 500
    assert len(fixture["fetch_success"]["content_text"]) <= MAX_CONTENT_CHARS


# --- Same-Run tool catalog stability ---------------------------------------


def test_same_run_tool_catalog_digest_is_stable() -> None:
    context = make_context(
        capability_allowlist=("anime", WEB_RETRIEVAL_CAPABILITY_ID),
        scopes=frozenset({"anime:read", WEB_EXECUTE_SCOPE}),
    )
    first = StaticCapabilityRegistry((FAKE_SEARCH_CAPABILITY, *WEB_RETRIEVAL_DEFINITIONS))
    reordered = StaticCapabilityRegistry((*WEB_RETRIEVAL_DEFINITIONS, FAKE_SEARCH_CAPABILITY))

    digest_one = digest_json([item.to_dict() for item in first.list_visible(context)])
    digest_two = digest_json([item.to_dict() for item in reordered.list_visible(context)])
    digest_again = digest_json([item.to_dict() for item in first.list_visible(context)])

    assert digest_one == digest_two == digest_again


# --- Public source references ----------------------------------------------


def test_source_reference_fixture_round_trips() -> None:
    fixture = _fixture("references_v1.json")
    assert fixture["schema_version"] == WEB_SOURCE_REFERENCE_VERSION

    for payload in fixture["source_references"]:
        reference = WebSourceReference.from_dict(payload)
        assert reference.to_dict() == payload


def test_source_reference_rejects_unverifiable_or_malformed_payloads() -> None:
    for case in _fixture("references_v1.json")["invalid"]:
        payload = case["payload"]
        with pytest.raises(ContractValidationError):
            WebSourceReference.from_dict(payload)


def test_source_reference_requires_committed_identity() -> None:
    with pytest.raises(ContractValidationError):
        WebSourceReference(
            source_id="web-src-0001",
            run_id="run-1",
            invocation_id="",
            result_ordinal=0,
            url="https://example.com/news",
        )
