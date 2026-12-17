"""Contract tests for the unified five-level reasoning selection."""

from __future__ import annotations

import pytest
from tests.harness.batch02_support import make_run_request
from tests.harness.support import make_run_state

from harness_adapters.fakes.models import fake_model_capabilities, fake_reasoning_capabilities
from harness_core.contracts.codec import digest_json
from harness_core.contracts.execution import RunRequest, RunState
from harness_core.contracts.reasoning import (
    ReasoningCapabilities,
    ReasoningMode,
    ReasoningSelection,
    ReasoningSelectionInvalid,
    available_selections,
    parse_reasoning_selection,
    selection_supported,
)
from harness_core.contracts.session import CommandActor
from harness_core.runtime.admission import admission_request_fingerprint


def _reasoning_capabilities() -> ReasoningCapabilities:
    capabilities = fake_reasoning_capabilities().reasoning
    assert capabilities is not None
    return capabilities


def test_parse_accepts_the_five_levels_and_rejects_unknown_values() -> None:
    assert parse_reasoning_selection(None) is None
    for selection in ReasoningSelection:
        assert parse_reasoning_selection(selection.value) is selection
        assert parse_reasoning_selection(selection) is selection
    with pytest.raises(ReasoningSelectionInvalid) as raised:
        parse_reasoning_selection("extreme")
    assert raised.value.code == "reasoning_invalid"
    with pytest.raises(ReasoningSelectionInvalid):
        parse_reasoning_selection(3)


def test_selection_maps_to_provider_agnostic_config() -> None:
    assert ReasoningSelection.OFF.to_config().mode is ReasoningMode.DISABLED
    assert ReasoningSelection.AUTO.to_config().mode is ReasoningMode.AUTO
    for selection in (ReasoningSelection.LOW, ReasoningSelection.HIGH, ReasoningSelection.MAX):
        config = selection.to_config()
        assert config.mode is ReasoningMode.ENABLED
        assert config.effort == selection.value


def test_selection_support_matrix_is_conservative() -> None:
    capabilities = _reasoning_capabilities()
    assert selection_supported(ReasoningSelection.AUTO, capabilities)
    assert selection_supported(ReasoningSelection.OFF, capabilities)
    assert selection_supported(ReasoningSelection.LOW, capabilities)
    assert selection_supported(ReasoningSelection.HIGH, capabilities)
    assert not selection_supported(ReasoningSelection.MAX, capabilities)

    plain = fake_model_capabilities().reasoning
    assert plain is not None
    assert not selection_supported(ReasoningSelection.LOW, plain)
    assert selection_supported(ReasoningSelection.OFF, plain)
    assert available_selections(plain) == (ReasoningSelection.AUTO,)


def test_available_selections_follow_canonical_order() -> None:
    assert available_selections(_reasoning_capabilities()) == (
        ReasoningSelection.OFF,
        ReasoningSelection.AUTO,
        ReasoningSelection.LOW,
        ReasoningSelection.HIGH,
    )


def test_run_request_omits_reasoning_when_unset_and_round_trips_when_set() -> None:
    legacy = make_run_request()
    assert "reasoning" not in legacy.to_dict()
    assert digest_json(legacy.to_dict()) == digest_json(
        {key: value for key, value in legacy.to_dict().items() if key != "reasoning"}
    )

    selected = RunRequest.from_dict(
        {
            **legacy.to_dict(),
            "reasoning": "high",
        }
    )
    assert selected.reasoning is ReasoningSelection.HIGH
    assert selected.to_dict()["reasoning"] == "high"


def test_run_request_rejects_unknown_reasoning_levels() -> None:
    payload = {**make_run_request().to_dict(), "reasoning": "extreme"}
    with pytest.raises(ReasoningSelectionInvalid):
        RunRequest.from_dict(payload)


def test_run_state_persists_reasoning_as_schema_1_3() -> None:
    state = make_run_state(
        reasoning_requested=ReasoningSelection.HIGH,
        reasoning_effective=ReasoningSelection.HIGH,
    )
    assert state.schema_version == "1.3"
    payload = state.to_dict()
    assert payload["schema_version"] == "1.3"
    assert payload["reasoning_requested"] == "high"
    assert payload["reasoning_effective"] == "high"
    restored = RunState.from_dict(payload)
    assert restored.reasoning_requested is ReasoningSelection.HIGH
    assert restored.reasoning_effective is ReasoningSelection.HIGH


def test_run_state_rejects_half_set_reasoning_fields() -> None:
    with pytest.raises(Exception, match="must be set together"):
        make_run_state(reasoning_requested=ReasoningSelection.LOW)


def test_legacy_run_state_dict_without_reasoning_stays_compatible() -> None:
    payload = make_run_state().to_dict()
    payload.pop("reasoning_requested", None)
    payload.pop("reasoning_effective", None)
    restored = RunState.from_dict(payload)
    assert restored.reasoning_requested is None
    assert restored.reasoning_effective is None
    assert restored.to_dict() == make_run_state().to_dict()


def test_reasoning_changes_the_admission_fingerprint() -> None:
    actor = CommandActor(principal_id="user-1", tenant_id="tenant-1", session_id="session-1")
    legacy = make_run_request()
    selected = RunRequest(
        session_id=legacy.session_id,
        input=legacy.input,
        agent_profile_ref=legacy.agent_profile_ref,
        client_request_id=legacy.client_request_id,
        reasoning=ReasoningSelection.HIGH,
    )
    assert admission_request_fingerprint(legacy, actor) != admission_request_fingerprint(
        selected, actor
    )


__all__: list[str] = []
