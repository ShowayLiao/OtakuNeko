"""GenUI 指令注入：仅启用 Run 获得扩展协议指令，并进入生产模型请求构造链。"""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.integration.test_core_v2_early_dispatch import (
    _GatedReadTool,
    _identity,
    _service,
)
from tests.harness.support import make_budget, make_context

from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_application.profiles import ProfileRegistry
from harness_core.context.builder import ContextBuilder
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.context import (
    InstructionComponent,
    InstructionComponentKind,
    TrustLabel,
)
from harness_core.contracts.execution import RunRequest, RunStatus, UserInput
from harness_core.contracts.genui_output import GENUI_OUTPUT_INSTRUCTION
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
)
from harness_core.contracts.profile import Profile, ProfileContextPolicy
from harness_core.contracts.rich_output import RICH_OUTPUT_INSTRUCTION

_PROFILE_INSTRUCTION = "GENUI-TEST-PROFILE-INSTRUCTION"


def _model() -> ScriptedModel:
    return ScriptedModel(
        provider_id="genui-test",
        model_id="scripted-v1",
        turns=(
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(disposition=Disposition.ANSWERED, content="好的"),
                ),
                finish_reason=FinishReason.STOP,
            ),
        ),
        capabilities=fake_model_capabilities(),
    )


def _run_request(*, session_id: str, key: str, **kwargs: object) -> RunRequest:
    return RunRequest(
        session_id=session_id,
        input=UserInput(text="你好"),
        client_request_id=key,
        agent_profile_ref="harness-browser-v1",
        **kwargs,  # type: ignore[arg-type]
    )


def _genui_messages(model: ScriptedModel) -> list[object]:
    return [
        message
        for request in model.requests
        for message in request.messages
        if ":::otaku-ui-v1" in message.content
    ]


def test_enabled_run_injects_instruction_into_production_request() -> None:
    model = _model()
    service = _service(model, _GatedReadTool())
    identity = _identity()
    session = service.create_session(identity)

    outcome = asyncio.run(
        service.run(
            identity,
            _run_request(
                session_id=session.session_id,
                key="genui-enabled-1",
                run_options={"genui": {"spec_version": 1}},
            ),
        )
    )

    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    # 只增加指令，不增加模型调用。
    assert len(model.requests) == 1
    injected = _genui_messages(model)
    assert len(injected) == 1
    assert injected[0].trust is TrustLabel.TRUSTED_INSTRUCTION
    assert "addSelectionToComposer" in injected[0].content
    assert '"specVersion":1' in injected[0].content
    assert ":::otaku-ui-v1 " in injected[0].content


def test_old_client_and_ordinary_runs_do_not_receive_instruction() -> None:
    model = _model()
    service = _service(model, _GatedReadTool())
    identity = _identity()
    session = service.create_session(identity)

    outcome = asyncio.run(
        service.run(
            identity,
            _run_request(session_id=session.session_id, key="genui-old-client-1"),
        )
    )

    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    assert len(model.requests) == 1
    assert _genui_messages(model) == []
    # 普通 Run 的系统指令保持原样且只有一个，不因 GenUI 变化。
    assert (
        len([m for m in model.requests[0].messages if m.trust is TrustLabel.TRUSTED_INSTRUCTION])
        == 1
    )


def test_other_run_options_do_not_enable_instruction() -> None:
    model = _model()
    service = _service(model, _GatedReadTool())
    identity = _identity()
    session = service.create_session(identity)

    outcome = asyncio.run(
        service.run(
            identity,
            _run_request(
                session_id=session.session_id,
                key="genui-unrelated-option-1",
                run_options={"debug_capture": False},
            ),
        )
    )

    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    assert _genui_messages(model) == []


def test_profile_instruction_precedes_genui_extension_in_request() -> None:
    registry = ProfileRegistry()
    registry.register(
        Profile(
            profile_id="genui-test-profile",
            version="1.0",
            input_schema={"type": "string"},
            output_schema={"type": "string"},
            system_instruction=_PROFILE_INSTRUCTION,
            context_policy=ProfileContextPolicy(source_allowlist=frozenset({"context_provider"})),
            required_capabilities=frozenset({"anime"}),
            capability_allowlist=frozenset({"anime"}),
        )
    )
    model = _model()
    harness = make_runtime(model=model, tool=_GatedReadTool(), profile_registry=registry)
    context = replace(
        make_context(profile_id="genui-test-profile", profile_version="1.0"),
        genui_spec_version=1,
    )

    outcome = asyncio.run(harness.runtime.run(make_run_request(), context))

    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    messages = model.requests[0].messages
    profile_indexes = [i for i, m in enumerate(messages) if _PROFILE_INSTRUCTION in m.content]
    genui_indexes = [i for i, m in enumerate(messages) if ":::otaku-ui-v1" in m.content]
    assert len(profile_indexes) == 1
    assert len(genui_indexes) == 1
    assert profile_indexes[0] < genui_indexes[0]
    assert messages[genui_indexes[0]].trust is TrustLabel.TRUSTED_INSTRUCTION


_BASE_COMPONENT = "GENUI-TEST-BASE-INSTRUCTION"
_TRUST_COMPONENT = "GENUI-TEST-TRUST-BOUNDARY-INSTRUCTION"
_CONFIGURED_COMPONENT = "GENUI-TEST-CONFIGURED-INSTRUCTION"
_OLD_PROFILE_COMPONENT = "GENUI-TEST-OLD-DECLARED-PROFILE"


def _declared_builder(
    *,
    profile_placeholder: bool = False,
    extension: InstructionComponent | None = None,
) -> ContextBuilder:
    components: list[InstructionComponent] = [
        InstructionComponent(
            component_id="declared-base",
            kind=InstructionComponentKind.BASE,
            version="1",
            content=_BASE_COMPONENT,
        )
    ]
    if profile_placeholder:
        components.append(
            InstructionComponent(
                component_id="declared-profile",
                kind=InstructionComponentKind.PROFILE,
                version="1",
                content=_OLD_PROFILE_COMPONENT,
            )
        )
    components.append(
        InstructionComponent(
            component_id="declared-trust",
            kind=InstructionComponentKind.TRUST_BOUNDARY,
            version="1",
            content=_TRUST_COMPONENT,
        )
    )
    if extension is not None:
        components.append(extension)
    components.append(
        InstructionComponent(
            component_id="declared-configured",
            kind=InstructionComponentKind.CONFIGURED,
            version="1",
            content=_CONFIGURED_COMPONENT,
        )
    )
    return ContextBuilder(
        system_instruction="",
        instruction_components=tuple(components),
        model_context_limit=16384,
        reserved_output_tokens=256,
    )


def _profile_registry_for_components() -> ProfileRegistry:
    registry = ProfileRegistry()
    registry.register(
        Profile(
            profile_id="genui-components-profile",
            version="1.0",
            input_schema={"type": "string"},
            output_schema={"type": "string"},
            system_instruction=_PROFILE_INSTRUCTION,
            context_policy=ProfileContextPolicy(source_allowlist=frozenset({"context_provider"})),
            required_capabilities=frozenset({"anime"}),
            capability_allowlist=frozenset({"anime"}),
        )
    )
    return registry


def _trusted_instruction_contents(model: ScriptedModel) -> list[str]:
    return [
        message.content
        for message in model.requests[0].messages
        if message.trust is TrustLabel.TRUSTED_INSTRUCTION
    ]


@pytest.mark.parametrize(
    ("spec_version", "expected_extension"),
    [(None, None), (1, GENUI_OUTPUT_INSTRUCTION), (2, RICH_OUTPUT_INSTRUCTION)],
)
def test_declared_instruction_components_are_preserved_and_ordered(
    spec_version: int | None, expected_extension: str | None
) -> None:
    model = _model()
    harness = make_runtime(
        model=model,
        tool=_GatedReadTool(),
        context_builder=_declared_builder(),
        context_limit=16384,
        budget=make_budget(max_input_tokens=65536),
    )
    context = make_context()
    if spec_version is not None:
        context = replace(context, genui_spec_version=spec_version)

    outcome = asyncio.run(harness.runtime.run(make_run_request(), context))

    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    expected = [_BASE_COMPONENT, _TRUST_COMPONENT]
    if expected_extension is not None:
        expected.append(expected_extension)
    expected.append(_CONFIGURED_COMPONENT)
    assert _trusted_instruction_contents(model) == expected


@pytest.mark.parametrize("spec_version", [1, 2])
def test_declared_components_merge_session_profile_and_extension_by_kind(
    spec_version: int,
) -> None:
    model = _model()
    harness = make_runtime(
        model=model,
        tool=_GatedReadTool(),
        profile_registry=_profile_registry_for_components(),
        context_builder=_declared_builder(profile_placeholder=True),
        context_limit=16384,
        budget=make_budget(max_input_tokens=65536),
    )
    context = replace(
        make_context(profile_id="genui-components-profile", profile_version="1.0"),
        genui_spec_version=spec_version,
    )

    outcome = asyncio.run(harness.runtime.run(make_run_request(), context))

    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    extension = GENUI_OUTPUT_INSTRUCTION if spec_version == 1 else RICH_OUTPUT_INSTRUCTION
    contents = _trusted_instruction_contents(model)
    assert contents == [
        _BASE_COMPONENT,
        _PROFILE_INSTRUCTION,
        _TRUST_COMPONENT,
        extension,
        _CONFIGURED_COMPONENT,
    ]
    assert _OLD_PROFILE_COMPONENT not in contents


def test_declared_same_id_extension_is_replaced_by_current_version() -> None:
    old_extension = InstructionComponent(
        component_id="genui-output-v1",
        kind=InstructionComponentKind.EXTENSION_PROTOCOL,
        version="0",
        content="GENUI-TEST-OLD-DECLARED-EXTENSION",
    )
    model = _model()
    harness = make_runtime(
        model=model,
        tool=_GatedReadTool(),
        context_builder=_declared_builder(extension=old_extension),
        context_limit=16384,
        budget=make_budget(max_input_tokens=65536),
    )
    context = replace(make_context(), genui_spec_version=1)

    outcome = asyncio.run(harness.runtime.run(make_run_request(), context))

    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    contents = _trusted_instruction_contents(model)
    assert contents == [
        _BASE_COMPONENT,
        _TRUST_COMPONENT,
        GENUI_OUTPUT_INSTRUCTION,
        _CONFIGURED_COMPONENT,
    ]
    assert old_extension.content not in contents


def test_declared_conflicting_extension_raises_instead_of_dropping() -> None:
    other_extension = InstructionComponent(
        component_id="other-extension",
        kind=InstructionComponentKind.EXTENSION_PROTOCOL,
        version="1",
        content="GENUI-TEST-OTHER-EXTENSION",
    )
    model = _model()
    harness = make_runtime(
        model=model,
        tool=_GatedReadTool(),
        context_builder=_declared_builder(extension=other_extension),
        context_limit=16384,
        budget=make_budget(max_input_tokens=65536),
    )
    context = replace(make_context(), genui_spec_version=1)

    with pytest.raises(ContractValidationError, match="conflicts"):
        asyncio.run(harness.runtime.run(make_run_request(), context))
    assert model.requests == ()
