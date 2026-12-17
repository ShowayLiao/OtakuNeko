"""P5：context.contribute 内核的顺序、隔离、必选与诊断契约测试。"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

import pytest
from tests.harness.support import make_context

from harness_core.contracts.context import (
    ContextFragment,
    ContextLifecycleScope,
    ContextProviderRequest,
    ContextProviderResult,
    ContextSemanticType,
    ContextSourceRule,
    ContextUpdatePolicy,
    InjectionPoint,
    SourceKind,
    SourceRef,
    TrustLabel,
    context_source_key,
)
from harness_core.lifecycle.kernel import (
    LifecycleCallOutcome,
    LifecycleKernel,
)
from harness_core.lifecycle.registry import (
    ExtensionMatch,
    ExtensionPoint,
    ExtensionRegistration,
    ExtensionRegistry,
    LifecycleRegistrationError,
)


def _fragment(ref_id: str, content: str = "contributed context") -> ContextFragment:
    return ContextFragment(
        source=SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id=ref_id),
        trust=TrustLabel.UNTRUSTED_DATA,
        content=content,
        source_version="v1",
    )


def _result(
    *fragments: ContextFragment, excluded: tuple[SourceRef, ...] = ()
) -> ContextProviderResult:
    return ContextProviderResult(fragments=fragments, excluded_sources=excluded)


def _request(*, run_id: str = "run-1") -> ContextProviderRequest:
    return ContextProviderRequest(
        run_id=run_id,
        model_call_id="model-1",
        run_kind="conversation",
        model_context_limit=4096,
        reserved_output_tokens=256,
        context_policy_version="policy-1",
        source_allowlist=frozenset({"context_provider"}),
    )


def _wildcard_rule() -> ContextSourceRule:
    return ContextSourceRule(
        source_id=ContextSourceRule.WILDCARD_SOURCE_ID,
        semantic_type=ContextSemanticType.REFERENCE,
    )


def _concrete_rule(ref_id: str) -> ContextSourceRule:
    return ContextSourceRule(
        source_id=context_source_key(SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id=ref_id)),
        semantic_type=ContextSemanticType.REFERENCE,
        injection_point=InjectionPoint.STATIC_SYSTEM_AFTER,
        lifecycle=ContextLifecycleScope.GLOBAL,
        update_policy=ContextUpdatePolicy.FROZEN,
    )


class _Contributor:
    def __init__(
        self,
        contributor_id: str,
        handler: Callable[[ContextProviderRequest], Awaitable[object]],
    ) -> None:
        self.contributor_id = contributor_id
        self.contributor_version = "1.0"
        self._handler = handler
        self.requests: list[ContextProviderRequest] = []

    async def contribute(self, request: ContextProviderRequest, context: object) -> object:
        self.requests.append(request)
        return await self._handler(request)


def _kernel(
    contributors: list[tuple[object, dict[str, object]]],
    *,
    diagnostics_limit: int = 256,
) -> LifecycleKernel:
    registry = ExtensionRegistry()
    for order, (contributor, overrides) in enumerate(contributors):
        options: dict[str, object] = {
            "order": order,
            "timeout_ms": 10_000,
            "singleton": False,
        }
        options.update(overrides)
        registry.register(
            ExtensionRegistration(
                extension_id=contributor.contributor_id,
                version=contributor.contributor_version,
                point=ExtensionPoint.CONTEXT_CONTRIBUTE,
                handler=contributor,
                **options,  # type: ignore[arg-type]
            )
        )
    return LifecycleKernel(registry.freeze(), diagnostics_limit=diagnostics_limit)


async def _resolved(value: object) -> object:
    return value


def test_kernel_rejects_non_contributor_handler_at_context_contribute() -> None:
    registry = ExtensionRegistry()
    registry.register(
        ExtensionRegistration(
            extension_id="not-a-contributor",
            version="1.0",
            point=ExtensionPoint.CONTEXT_CONTRIBUTE,
            handler=object(),
        )
    )
    with pytest.raises(LifecycleRegistrationError):
        LifecycleKernel(registry.freeze())


def test_contributors_run_in_registration_order_and_record_diagnostics() -> None:
    async def scenario() -> tuple[object, LifecycleKernel]:
        first = _Contributor("first", lambda request: _resolved(_result(_fragment("p:first"))))
        second = _Contributor(
            "second",
            lambda request: _resolved(
                _result(
                    _fragment("p:second"),
                    excluded=(SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id="p:revoked"),),
                )
            ),
        )
        kernel = _kernel([(first, {}), (second, {})])
        return (
            await kernel.contribute_context(_request(), make_context(), run_kind="conversation"),
            kernel,
        )

    outcome, kernel = asyncio.run(scenario())

    assert outcome.outcome is LifecycleCallOutcome.RETURNED
    assert [fragment.source.ref_id for fragment in outcome.fragments] == ["p:first", "p:second"]
    assert [source.ref_id for source in outcome.excluded_sources] == ["p:revoked"]
    assert kernel.has_point(ExtensionPoint.CONTEXT_CONTRIBUTE)
    assert [record.extension_id for record in kernel.diagnostics] == ["first", "second"]
    assert all(record.outcome is LifecycleCallOutcome.RETURNED for record in kernel.diagnostics)


def test_optional_failure_records_reason_code_and_continues() -> None:
    def fail(request: ContextProviderRequest) -> Awaitable[object]:
        raise RuntimeError("contributor exploded")

    async def scenario() -> object:
        broken = _Contributor("broken", fail)
        healthy = _Contributor("healthy", lambda request: _resolved(_result(_fragment("p:ok"))))
        kernel = _kernel([(broken, {}), (healthy, {})])
        return await kernel.contribute_context(_request(), make_context(), run_kind="conversation")

    outcome = asyncio.run(scenario())

    assert outcome.outcome is LifecycleCallOutcome.RETURNED
    assert "context_contribution_failed" in outcome.warnings
    assert outcome.required_failure is None
    assert [fragment.source.ref_id for fragment in outcome.fragments] == ["p:ok"]


def test_required_failure_stops_aggregation_and_reports_the_code() -> None:
    def fail(request: ContextProviderRequest) -> Awaitable[object]:
        raise RuntimeError("required contributor exploded")

    async def scenario() -> tuple[object, _Contributor]:
        required = _Contributor("required", fail)
        later = _Contributor("later", lambda request: _resolved(_result(_fragment("p:late"))))
        kernel = _kernel([(required, {"required": True}), (later, {})])
        return (
            await kernel.contribute_context(_request(), make_context(), run_kind="conversation"),
            later,
        )

    outcome, later = asyncio.run(scenario())

    assert outcome.outcome is LifecycleCallOutcome.FAILED
    assert outcome.required_failure == "context_contribution_failed"
    assert outcome.fragments == ()
    assert later.requests == []


def test_contribution_times_out_at_the_registration_budget() -> None:
    async def slow(request: ContextProviderRequest) -> object:
        await asyncio.sleep(0.5)
        return _result(_fragment("p:slow"))

    async def scenario() -> object:
        kernel = _kernel([(_Contributor("slow", slow), {"timeout_ms": 10})])
        return await kernel.contribute_context(_request(), make_context(), run_kind="conversation")

    outcome = asyncio.run(scenario())

    assert "context_contribution_timeout" in outcome.warnings
    assert outcome.fragments == ()
    assert outcome.required_failure is None


def test_required_contribution_timeout_reports_its_code() -> None:
    async def slow(request: ContextProviderRequest) -> object:
        await asyncio.sleep(0.5)
        return _result(_fragment("p:slow"))

    async def scenario() -> object:
        kernel = _kernel([(_Contributor("slow", slow), {"timeout_ms": 10, "required": True})])
        return await kernel.contribute_context(_request(), make_context(), run_kind="conversation")

    outcome = asyncio.run(scenario())

    assert outcome.outcome is LifecycleCallOutcome.TIMED_OUT
    assert outcome.required_failure == "context_contribution_timeout"


def test_invalid_result_is_isolated_behind_an_optional_code() -> None:
    async def bad(request: ContextProviderRequest) -> object:
        return {"fragments": []}

    async def scenario() -> object:
        kernel = _kernel([(_Contributor("bad", bad), {})])
        return await kernel.contribute_context(_request(), make_context(), run_kind="conversation")

    outcome = asyncio.run(scenario())

    assert outcome.outcome is LifecycleCallOutcome.RETURNED
    assert "context_contribution_invalid" in outcome.warnings
    assert outcome.fragments == ()


def test_duplicate_source_ref_is_reported_and_first_wins() -> None:
    async def scenario() -> object:
        first = _Contributor(
            "first", lambda request: _resolved(_result(_fragment("p:dup", "first body")))
        )
        second = _Contributor(
            "second", lambda request: _resolved(_result(_fragment("p:dup", "second body")))
        )
        kernel = _kernel([(first, {}), (second, {})])
        return await kernel.contribute_context(_request(), make_context(), run_kind="conversation")

    outcome = asyncio.run(scenario())

    assert [fragment.content for fragment in outcome.fragments] == ["first body"]
    assert "context_contribution_conflict" in outcome.warnings


def test_contribution_rejects_reentrancy_on_the_same_run() -> None:
    inner: list[object] = []
    holder: list[LifecycleKernel] = []

    async def reentrant(request: ContextProviderRequest) -> object:
        inner.append(
            await holder[0].contribute_context(_request(), make_context(), run_kind="conversation")
        )
        return _result(_fragment("p:outer"))

    async def scenario() -> tuple[object, LifecycleKernel]:
        kernel = _kernel([(_Contributor("outer", reentrant), {})])
        holder.append(kernel)
        return (
            await kernel.contribute_context(_request(), make_context(), run_kind="conversation"),
            kernel,
        )

    outcome, kernel = asyncio.run(scenario())

    assert outcome.outcome is LifecycleCallOutcome.RETURNED
    assert inner[0].outcome is LifecycleCallOutcome.REENTRANT
    assert "context_contribution_reentrant" in inner[0].warnings
    assert LifecycleCallOutcome.REENTRANT in {record.outcome for record in kernel.diagnostics}


def test_contribution_propagates_cancellation_and_records_it() -> None:
    entered = asyncio.Event()

    async def block(request: ContextProviderRequest) -> object:
        entered.set()
        await asyncio.sleep(30)
        return _result(_fragment("p:never"))

    async def scenario() -> tuple[LifecycleKernel, BaseException]:
        kernel = _kernel([(_Contributor("blocked", block), {})])
        task = asyncio.create_task(
            kernel.contribute_context(_request(), make_context(), run_kind="conversation")
        )
        await entered.wait()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError as error:
            return kernel, error
        raise AssertionError("cancelled contribution did not raise")

    kernel, error = asyncio.run(scenario())

    assert isinstance(error, asyncio.CancelledError)
    assert kernel.diagnostics[-1].outcome is LifecycleCallOutcome.CANCELLED


def test_no_matching_contributor_reports_not_matched() -> None:
    async def scenario() -> tuple[object, LifecycleKernel]:
        kernel = _kernel(
            [
                (
                    _Contributor("task-only", lambda request: _resolved(_result())),
                    {"match": ExtensionMatch(run_kinds=frozenset({"task"}))},
                )
            ]
        )
        return (
            await kernel.contribute_context(_request(), make_context(), run_kind="conversation"),
            kernel,
        )

    outcome, kernel = asyncio.run(scenario())

    assert outcome.outcome is LifecycleCallOutcome.NOT_MATCHED
    assert kernel.diagnostics[-1].outcome is LifecycleCallOutcome.NOT_MATCHED
    assert kernel.diagnostics[-1].extension_id is None


def test_kernel_exposes_the_context_registry_digest() -> None:
    empty = LifecycleKernel(ExtensionRegistry().freeze())
    assert empty.context_registry_digest is None

    def contributor() -> _Contributor:
        return _Contributor("digest", lambda request: _resolved(_result()))

    with_rule = _kernel([(contributor(), {"context_rule": _wildcard_rule()})])
    without_rule = _kernel([(contributor(), {})])
    repeated = _kernel([(contributor(), {"context_rule": _wildcard_rule()})])

    assert with_rule.context_registry_digest is not None
    assert with_rule.context_registry_digest == repeated.context_registry_digest
    assert with_rule.context_registry_digest != without_rule.context_registry_digest


def test_wildcard_rule_binds_every_accepted_source() -> None:
    async def scenario() -> object:
        contributor = _Contributor(
            "multi",
            lambda request: _resolved(_result(_fragment("p:one"), _fragment("p:two"))),
        )
        kernel = _kernel([(contributor, {"context_rule": _wildcard_rule()})])
        return await kernel.contribute_context(_request(), make_context(), run_kind="conversation")

    outcome = asyncio.run(scenario())

    accepted = [context_source_key(fragment.source) for fragment in outcome.fragments]
    assert [source_id for source_id, _rule in outcome.context_rules] == accepted
    # A wildcard binding is resolved to the concrete source keys it claimed.
    assert all(rule.source_id == source_id for source_id, rule in outcome.context_rules)


def test_concrete_rule_must_match_the_contributed_source() -> None:
    async def scenario(overrides: dict[str, object]) -> object:
        contributor = _Contributor(
            "mismatch",
            lambda request: _resolved(_result(_fragment("p:other"))),
        )
        kernel = _kernel([(contributor, {"context_rule": _concrete_rule("p:bound"), **overrides})])
        return await kernel.contribute_context(_request(), make_context(), run_kind="conversation")

    optional = asyncio.run(scenario({}))
    assert optional.context_rules == ()
    assert "context_contribution_invalid" in optional.warnings

    required = asyncio.run(scenario({"required": True}))
    assert required.context_rules == ()
    assert required.outcome is LifecycleCallOutcome.INVALID_RESULT
    assert required.required_failure == "context_contribution_invalid"


def test_concrete_rule_binds_its_matching_source() -> None:
    async def scenario() -> object:
        contributor = _Contributor(
            "bound",
            lambda request: _resolved(_result(_fragment("p:bound"), _fragment("p:extra"))),
        )
        kernel = _kernel([(contributor, {"context_rule": _concrete_rule("p:bound")})])
        return await kernel.contribute_context(_request(), make_context(), run_kind="conversation")

    outcome = asyncio.run(scenario())

    assert [source_id for source_id, _rule in outcome.context_rules] == ["context_provider:p:bound"]
    assert outcome.context_rules[0][1].source_id == "context_provider:p:bound"
