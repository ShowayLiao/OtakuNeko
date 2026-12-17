"""Runtime repeated/empty tool-call detection feeding the controller notes."""

from types import SimpleNamespace

from harness_core.runtime.engine import AgentRuntime


def _session(**kwargs: object) -> SimpleNamespace:
    return SimpleNamespace(
        **{
            "tool_call_signatures": {},
            "empty_result_signatures": [],
            **kwargs,
        }
    )


def test_repeated_tool_calls_and_empty_results_produce_controller_notes() -> None:
    session = _session(
        tool_call_signatures={"bangumi.api:aaaaaaaaaaaa": 3},
        empty_result_signatures=["bangumi.api:bbbbbbbbbbbb"],
    )

    notes = AgentRuntime._controller_notes(session)

    assert len(notes) == 2
    assert any("returned no items" in note for note in notes)
    assert any("3 times with identical arguments" in note for note in notes)


def test_controller_notes_are_capped_and_do_not_repeat_empty_query_notes() -> None:
    session = _session(
        tool_call_signatures={
            "alpha:1": 2,
            "beta:2": 2,
            "gamma:3": 2,
            "bangumi.api:empty": 4,
        },
        empty_result_signatures=["bangumi.api:empty"],
    )

    notes = AgentRuntime._controller_notes(session)

    assert len(notes) == 3
    assert any("bangumi.api" in note and "returned no items" in note for note in notes)
    assert not any("bangumi.api has already been called" in note for note in notes)
    assert AgentRuntime._controller_notes(_session()) == ()


def test_result_without_items_is_detected_conservatively() -> None:
    assert AgentRuntime._result_has_no_items("[]") is True
    assert AgentRuntime._result_has_no_items('{"data": [], "total": 0}') is True
    assert AgentRuntime._result_has_no_items('{"items": {}}') is True
    assert AgentRuntime._result_has_no_items('{"data": [{"id": 1}]}') is False
    assert AgentRuntime._result_has_no_items("") is False
    assert AgentRuntime._result_has_no_items("plain text") is False
