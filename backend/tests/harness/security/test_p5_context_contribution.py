"""P5：动态 Context Contributor 经真实模型调用路径进入 Snapshot 的安全测试。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_budget, make_context

from harness_adapters.fakes.context import FakeContextProvider
from harness_adapters.fakes.models import FakeModelA
from harness_adapters.fakes.tools import FAKE_SEARCH_CAPABILITY, FakeReadOnlySearchTool
from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_application.profiles import ProfileRegistry
from harness_core.context.builder import ContextBuilder
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.context import (
    ContextFragment,
    ContextLifecycleScope,
    ContextProviderRequest,
    ContextProviderResult,
    ContextSemanticType,
    ContextSourceManifest,
    ContextSourceRule,
    ContextUpdatePolicy,
    InjectionPoint,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
    context_source_key,
)
from harness_core.contracts.events import EventDurability, EventEnvelope, EventType
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.profile import Profile, ProfileContextPolicy
from harness_core.events.projector import EventProjector
from harness_core.policy.authorization import ToolPolicy
from harness_core.runtime.engine import AgentRuntime
from harness_core.tools.executor import ToolExecutor
from harness_core.tools.registry import StaticCapabilityRegistry
from harness_host.composition import build_approval_lifecycle


def _fragment(
    ref_id: str,
    content: str,
    *,
    expires_at: str | None = None,
) -> ContextFragment:
    return ContextFragment(
        source=SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id=ref_id),
        trust=TrustLabel.UNTRUSTED_DATA,
        content=content,
        source_version="v1",
        expires_at=expires_at,
    )


class _Contributor:
    contributor_id = "project-context"
    contributor_version = "1.0"

    def __init__(
        self,
        *,
        fragments: tuple[ContextFragment, ...] = (),
        excluded_sources: tuple[SourceRef, ...] = (),
        fail: bool = False,
    ) -> None:
        self._fragments = fragments
        self._excluded_sources = excluded_sources
        self._fail = fail
        self.requests: list[ContextProviderRequest] = []

    async def contribute(
        self, request: ContextProviderRequest, context: object
    ) -> ContextProviderResult:
        self.requests.append(request)
        if self._fail:
            raise RuntimeError("contributor exploded")
        return ContextProviderResult(
            fragments=self._fragments,
            excluded_sources=self._excluded_sources,
        )


def _profile_registry(
    *, allowlist: frozenset[str] = frozenset({"context_provider"})
) -> ProfileRegistry:
    registry = ProfileRegistry()
    registry.register(
        Profile(
            profile_id="personal",
            version="1.0",
            input_schema={"type": "string"},
            output_schema={"type": "string"},
            system_instruction="Answer using authorized project context.",
            context_policy=ProfileContextPolicy(source_allowlist=allowlist),
            required_capabilities=frozenset({"anime"}),
            capability_allowlist=frozenset({"anime"}),
        )
    )
    return registry


def _context():
    return make_context(profile_id="personal", profile_version="1.0")


def _text(model: FakeModelA) -> str:
    return "\n".join(message.content for request in model.requests for message in request.messages)


def _rule(
    ref_id: str,
    *,
    injection_point: InjectionPoint = InjectionPoint.DYNAMIC_APPEND,
    lifecycle: ContextLifecycleScope = ContextLifecycleScope.SESSION,
    update_policy: ContextUpdatePolicy = ContextUpdatePolicy.APPEND,
) -> ContextSourceRule:
    return ContextSourceRule(
        source_id=context_source_key(SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id=ref_id)),
        semantic_type=ContextSemanticType.REFERENCE,
        injection_point=injection_point,
        lifecycle=lifecycle,
        update_policy=update_policy,
    )


def _runtime_with_rules(
    model: FakeModelA,
    *,
    contributor: _Contributor,
    rules: dict[str, ContextSourceRule] | None,
    profile_registry: ProfileRegistry,
    max_input_tokens: int | None = None,
) -> AgentRuntime:
    """Assemble the Host wiring with an explicit contributor placement rule."""

    registry = StaticCapabilityRegistry((FAKE_SEARCH_CAPABILITY,))
    executor = ToolExecutor(
        registry=registry,
        policy=ToolPolicy(),
        port=FakeReadOnlySearchTool(),
    )
    budget = make_budget()
    if max_input_tokens is not None:
        budget = make_budget(max_input_tokens=max_input_tokens)
    return AgentRuntime(
        journal=InMemoryRunJournal(),
        model=model,
        registry=registry,
        tool_executor=executor,
        context_builder=ContextBuilder(
            system_instruction="You are a test assistant.",
            model_context_limit=4096,
            reserved_output_tokens=256,
        ),
        projector=EventProjector(),
        budget=budget,
        profile_registry=profile_registry,
        lifecycle=build_approval_lifecycle(
            None,
            contributors=(contributor,),
            contributor_rules=rules,
        ),
    )


def _manifest(**overrides: object) -> ContextSourceManifest:
    values: dict[str, object] = {
        "session_history_version": "session:1",
        "journal_cursor": 1,
        "memory_scope_version": "memory:1",
        "visible_tool_definitions_version": "tools:1",
        "policy_template_version": "policy:1",
        "run_budget_version": "budget:1",
        "compaction_policy_version": "compaction:1",
    }
    values.update(overrides)
    return ContextSourceManifest(**values)  # type: ignore[arg-type]


def _model_started_event(versions: dict[str, object], *, suffix: str = "1") -> EventEnvelope:
    return EventEnvelope(
        event_id=f"event-{suffix}",
        run_id="run-1",
        occurred_at="2026-10-28T12:00:00Z",
        event_type=EventType.MODEL_STARTED.value,
        payload_type="context.model_started",
        durability=EventDurability.DURABLE_FACT,
        sequence=int(suffix),
        payload={
            "model_call_id": f"model-{suffix}",
            "context_source_versions": versions,
        },
    )


class _RestoreSession:
    """Minimal durable-session projection for restore-baseline checks."""

    def __init__(self, events: tuple[EventEnvelope, ...]) -> None:
        self.events = events
        self.history: tuple[object, ...] = ()
        self.loop = SimpleNamespace(
            context_summary_status="idle",
            context_summary_model_call_id="summary-call",
        )
        self.session_order_version = ""
        self.baseline_tool_definitions_version: str | None = None
        self.baseline_fragment_versions: dict[str, str] = {}


def test_contribution_reaches_each_model_call_once() -> None:
    async def scenario() -> None:
        contributor = _Contributor(
            fragments=(_fragment("provider:project", "PROJECT BACKGROUND v1"),)
        )
        model = FakeModelA()
        harness = make_runtime(
            model=model,
            context_contributors=(contributor,),
            profile_registry=_profile_registry(),
        )

        outcome = await harness.runtime.run(make_run_request(), _context())

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
        assert "PROJECT BACKGROUND v1" in _text(model)
        assert len(model.requests) == 2
        assert len(contributor.requests) == len(model.requests)
        assert [request.model_call_id for request in contributor.requests] == [
            request.model_call_id for request in model.requests
        ]

    asyncio.run(scenario())


def test_optional_contribution_failure_continues_with_a_safe_warning() -> None:
    async def scenario() -> None:
        contributor = _Contributor(fail=True)
        model = FakeModelA()
        harness = make_runtime(
            model=model,
            context_contributors=(contributor,),
            profile_registry=_profile_registry(),
        )

        outcome = await harness.runtime.run(make_run_request(), _context())

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
        assert "context_contribution_failed" in outcome.snapshots[0].warnings
        assert len(contributor.requests) == 2  # once per model call

    asyncio.run(scenario())


def test_contribution_outside_the_run_allowlist_is_rejected() -> None:
    async def scenario() -> None:
        contributor = _Contributor(fragments=(_fragment("provider:project", "UNAUTHORIZED"),))
        model = FakeModelA()
        harness = make_runtime(
            model=model,
            context_contributors=(contributor,),
            profile_registry=_profile_registry(allowlist=frozenset({"memory"})),
        )

        outcome = await harness.runtime.run(make_run_request(), _context())

        assert outcome.state.status is RunStatus.FAILED
        assert outcome.result is not None
        assert outcome.result.safe_error_code == "invalid_context_sources"
        assert not model.requests

    asyncio.run(scenario())


def test_provider_source_wins_over_a_duplicate_contribution() -> None:
    async def scenario() -> None:
        provider = FakeContextProvider(fragments=(_fragment("provider:shared", "provider body"),))
        contributor = _Contributor(fragments=(_fragment("provider:shared", "contributor body"),))
        model = FakeModelA()
        harness = make_runtime(
            model=model,
            context_provider=provider,
            context_contributors=(contributor,),
            profile_registry=_profile_registry(),
        )

        outcome = await harness.runtime.run(make_run_request(), _context())

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
        text = _text(model)
        assert text.count("provider body") >= 1
        assert "contributor body" not in text
        assert "context_contribution_conflict" in outcome.snapshots[0].warnings

    asyncio.run(scenario())


def test_expired_contribution_never_reaches_the_model() -> None:
    async def scenario() -> None:
        now = datetime(2026, 10, 28, 12, 0, tzinfo=UTC)
        contributor = _Contributor(
            fragments=(
                _fragment(
                    "provider:expired",
                    "EXPIRED project context must not be sent",
                    expires_at=(now - timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
                ),
            )
        )
        model = FakeModelA()
        harness = make_runtime(
            model=model,
            context_contributors=(contributor,),
            profile_registry=_profile_registry(),
            clock=lambda: now,
        )

        outcome = await harness.runtime.run(make_run_request(), _context())

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
        assert "EXPIRED project context" not in _text(model)
        assert "context_source_expired" in outcome.snapshots[0].warnings

    asyncio.run(scenario())


def test_contributor_rule_places_fragment_in_the_static_zone() -> None:
    async def scenario() -> None:
        contributor = _Contributor(fragments=(_fragment("provider:static", "STATIC PLACED"),))
        model = FakeModelA()
        rule = _rule(
            "provider:static",
            injection_point=InjectionPoint.STATIC_SYSTEM_AFTER,
            lifecycle=ContextLifecycleScope.GLOBAL,
            update_policy=ContextUpdatePolicy.FROZEN,
        )
        runtime = _runtime_with_rules(
            model,
            contributor=contributor,
            rules={contributor.contributor_id: rule},
            profile_registry=_profile_registry(),
        )

        outcome = await runtime.run(make_run_request(), _context())

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
        messages = model.requests[0].messages
        assert messages[0].role is MessageRole.SYSTEM
        assert messages[1].role is MessageRole.USER
        assert messages[1].source.kind is SourceKind.CONTEXT_PROVIDER
        assert "STATIC PLACED" in messages[1].content
        assert messages[2].source.kind is SourceKind.USER_INPUT
        assert sum("STATIC PLACED" in message.content for message in messages) == 1
        snapshot = outcome.snapshots[0]
        assert snapshot.source_versions is not None
        digest = snapshot.source_versions.lifecycle_registry_digest
        assert digest.startswith("sha256:")
        started = next(
            event for event in outcome.events if event.event_type == EventType.MODEL_STARTED.value
        )
        assert started.payload["context_source_versions"]["lifecycle_registry_digest"] == digest

    asyncio.run(scenario())


def test_contributor_rule_places_fragment_at_the_semi_static_slot() -> None:
    async def scenario() -> None:
        contributor = _Contributor(fragments=(_fragment("provider:semi", "SEMI STATIC CONTEXT"),))
        model = FakeModelA()
        rule = _rule(
            "provider:semi",
            injection_point=InjectionPoint.SEMI_STATIC_BEFORE_HISTORY,
            update_policy=ContextUpdatePolicy.FROZEN,
        )
        runtime = _runtime_with_rules(
            model,
            contributor=contributor,
            rules={contributor.contributor_id: rule},
            profile_registry=_profile_registry(),
            max_input_tokens=16_384,
        )

        outcome = await runtime.run(make_run_request(), _context())

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
        first = outcome.snapshots[0]
        sources = [block.source for block in first.blocks]
        assert sources[0].kind is SourceKind.INSTRUCTION
        assert sources[1].kind is SourceKind.CONTEXT_PROVIDER
        assert "SEMI STATIC CONTEXT" in first.blocks[1].content
        # Before the current turn, not appended at the tail (dynamic.append default).
        assert sources[2].kind is SourceKind.USER_INPUT
        second = outcome.snapshots[-1]
        tail_sources = [block.source for block in second.blocks]
        assert tail_sources[1].kind is SourceKind.CONTEXT_PROVIDER
        # The static slot precedes the whole exchange; the tail carries the dynamic
        # control block, never a second copy of the semi-static contribution.
        assert all(source.kind is not SourceKind.CONTEXT_PROVIDER for source in tail_sources[2:])
        assert tail_sources[-1].kind is SourceKind.RUNTIME_CONTROL

    asyncio.run(scenario())


def test_static_rule_with_session_lifecycle_fails_closed() -> None:
    async def scenario() -> None:
        contributor = _Contributor(fragments=(_fragment("provider:invalid", "INVALID"),))
        model = FakeModelA()
        rule = _rule(
            "provider:invalid",
            injection_point=InjectionPoint.STATIC_SYSTEM_AFTER,
            update_policy=ContextUpdatePolicy.FROZEN,
        )
        runtime = _runtime_with_rules(
            model,
            contributor=contributor,
            rules={contributor.contributor_id: rule},
            profile_registry=_profile_registry(),
        )

        outcome = await runtime.run(make_run_request(), _context())

        assert outcome.state.status is RunStatus.FAILED
        assert outcome.result is not None
        assert outcome.result.safe_error_code == "invalid_context_sources"
        assert not model.requests

    asyncio.run(scenario())


def test_zero_contributor_manifest_keeps_the_p2_shape() -> None:
    async def scenario() -> None:
        model = FakeModelA()
        harness = make_runtime(model=model, profile_registry=_profile_registry())

        outcome = await harness.runtime.run(make_run_request(), _context())

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
        started = next(
            event for event in outcome.events if event.event_type == EventType.MODEL_STARTED.value
        )
        versions = started.payload["context_source_versions"]
        assert "lifecycle_registry_digest" not in versions
        assert "selection_policy_version" not in versions

    asyncio.run(scenario())


def test_restored_run_rejects_a_changed_lifecycle_registry() -> None:
    contributor = _Contributor()
    rule = _rule("provider:restore", injection_point=InjectionPoint.DYNAMIC_APPEND)
    runtime = _runtime_with_rules(
        FakeModelA(),
        contributor=contributor,
        rules={contributor.contributor_id: rule},
        profile_registry=_profile_registry(),
    )
    digest = runtime._lifecycle.context_registry_digest  # type: ignore[union-attr]
    assert digest is not None

    matching = _RestoreSession(
        (_model_started_event(_manifest(lifecycle_registry_digest=digest).to_dict()),)
    )
    runtime._restore_context_baseline(matching)
    assert matching.baseline_fragment_versions == {}

    legacy = _RestoreSession((_model_started_event(_manifest().to_dict()),))
    runtime._restore_context_baseline(legacy)  # pre-digest runs are not judged

    mismatched = _RestoreSession(
        (_model_started_event(_manifest(lifecycle_registry_digest="sha256:" + "1" * 64).to_dict()),)
    )
    with pytest.raises(ContractValidationError, match="lifecycle registry"):
        runtime._restore_context_baseline(mismatched)

    inconsistent = _RestoreSession(
        (
            _model_started_event(_manifest(lifecycle_registry_digest=digest).to_dict()),
            _model_started_event(
                _manifest(lifecycle_registry_digest="sha256:" + "2" * 64).to_dict(), suffix="2"
            ),
        )
    )
    with pytest.raises(ContractValidationError, match="lifecycle registry"):
        runtime._restore_context_baseline(inconsistent)


def test_profile_instruction_is_a_single_versioned_component():
    async def scenario() -> None:
        model = FakeModelA()
        harness = make_runtime(model=model, profile_registry=_profile_registry())
        outcome = await harness.runtime.run(make_run_request(), _context())

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
        assert len(outcome.snapshots) == 2
        instruction_blocks = [
            block
            for snapshot in outcome.snapshots
            for block in snapshot.blocks
            if block.source.kind is SourceKind.INSTRUCTION
        ]
        assert {block.source.ref_id for block in instruction_blocks} == {
            "instruction:profile:personal:1.0"
        }
        assert {block.content for block in instruction_blocks} == {
            "Answer using authorized project context."
        }

        manifests = []
        for event in outcome.events:
            if event.event_type != EventType.MODEL_STARTED.value:
                continue
            journaled = dict(event.payload["context_source_versions"])
            # The format marker is recovery metadata, not part of the manifest schema.
            journaled.pop("context_versions_format", None)
            manifests.append(ContextSourceManifest.from_dict(journaled))
        assert len(manifests) == 2
        assert all(item.baseline_version for item in manifests)
        assert len({item.baseline_version for item in manifests}) == 1

    asyncio.run(scenario())
