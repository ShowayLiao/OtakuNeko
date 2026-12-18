"""WEB-P4: citation resolution, bounded web facts and Inspector whitelisting."""

from __future__ import annotations

from typing import Any

import pytest

from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.events import EventDurability, EventEnvelope, EventType
from harness_core.contracts.tools import ToolResult, ToolStatus
from harness_core.contracts.web_retrieval import WEB_RETRIEVAL_CAPABILITY_ID
from harness_core.events.projector import EventProjector
from harness_core.tools.web_retrieval import (
    WebCommittedSource,
    resolve_web_source_references,
    web_result_facts,
    web_source_id,
)
from harness_host.run_inspector_contract import safe_event_data


def _result(output: dict[str, Any]) -> ToolResult:
    return ToolResult(
        invocation_id="inv-1",
        status=ToolStatus.SUCCEEDED,
        attempt=1,
        output=output,
    )


def _event_envelope(result: ToolResult, *, capability_id: str) -> EventEnvelope:
    return EventProjector().tool_finished(
        event_id="event-1",
        run_id="run-1",
        sequence=1,
        occurred_at="2026-12-13T00:00:00Z",
        result=result,
        capability_id=capability_id,
    )


def _event_payload(result: ToolResult, *, capability_id: str) -> dict[str, Any]:
    return dict(_event_envelope(result, capability_id=capability_id).payload)


def test_source_id_is_stable_and_bound_to_invocation_identity() -> None:
    first = web_source_id("inv-a", 0)
    assert first == web_source_id("inv-a", 0)
    assert first.startswith("web-")
    assert len(first) == len("web-") + 16
    assert first != web_source_id("inv-a", 1)
    assert first != web_source_id("inv-b", 0)
    with pytest.raises(ContractValidationError):
        web_source_id("", 0)


def test_resolver_uses_committed_facts_not_answer_text() -> None:
    committed = (
        WebCommittedSource(
            run_id="run-1",
            invocation_id="inv-a",
            result_ordinal=0,
            url="https://committed.example/one",
            title="Committed One",
        ),
        WebCommittedSource(
            run_id="run-1",
            invocation_id="inv-a",
            result_ordinal=1,
            url="https://committed.example/two",
            title="Committed Two",
        ),
    )
    answer = (
        f"先看 {committed[1].source_id}，再看 {committed[0].source_id}，"
        f"再看 {committed[1].source_id}；伪造链接 https://evil.example/x。"
    )
    references, unresolved = resolve_web_source_references(
        run_id="run-1", answer=answer, committed=committed
    )
    assert unresolved == ()
    assert [reference.source_id for reference in references] == [
        committed[1].source_id,
        committed[0].source_id,
    ]
    assert [reference.url for reference in references] == [
        "https://committed.example/two",
        "https://committed.example/one",
    ]
    assert [reference.title for reference in references] == ["Committed Two", "Committed One"]
    assert "evil.example" not in {reference.url for reference in references}


def test_resolver_rejects_sources_committed_for_another_run() -> None:
    with pytest.raises(ContractValidationError):
        resolve_web_source_references(
            run_id="run-1",
            answer="web-0123456789abcdef",
            committed=(
                WebCommittedSource(
                    run_id="run-2",
                    invocation_id="inv-a",
                    result_ordinal=0,
                    url="https://committed.example/one",
                ),
            ),
        )


def test_resolver_reports_fabricated_tokens_as_unresolved() -> None:
    committed = (
        WebCommittedSource(
            run_id="run-1",
            invocation_id="inv-a",
            result_ordinal=0,
            url="https://committed.example/one",
        ),
    )
    fabricated = web_source_id("inv-zzz", 7)
    references, unresolved = resolve_web_source_references(
        run_id="run-1",
        answer=f"{committed[0].source_id} 和 {fabricated}",
        committed=committed,
    )
    assert [reference.source_id for reference in references] == [committed[0].source_id]
    assert unresolved == (fabricated,)


def test_web_result_facts_are_bounded_and_drop_payload_text() -> None:
    output = {
        "query": "隐藏查询",
        "results": [
            {
                "position": 1,
                "title": "标题",
                "url": "https://example.com/a/deep/path?q=secret",
                "snippet": "隐藏摘要",
                "source_id": web_source_id("inv-1", 0),
            },
            {
                "position": 2,
                "title": "标题二",
                "url": "https://other.example/b",
                "snippet": "隐藏摘要二",
                "source_id": web_source_id("inv-1", 1),
            },
        ],
        "fetched_at": "2026-12-13T00:00:00Z",
    }
    facts = web_result_facts(_result(output))
    assert facts["source_count"] == 2
    assert facts["domains"] == ["example.com", "other.example"]
    assert "query" not in facts
    assert "results" not in facts
    serialized = repr(facts)
    assert "隐藏" not in serialized
    assert "/a/deep/path" not in serialized


def test_projector_emits_web_facts_only_for_the_web_capability() -> None:
    output = {
        "results": [
            {
                "position": 1,
                "title": "标题",
                "url": "https://example.com/a",
                "snippet": "摘要",
                "source_id": web_source_id("inv-1", 0),
            }
        ],
        "query": "q",
        "fetched_at": "2026-12-13T00:00:00Z",
    }
    web_payload = _event_payload(_result(output), capability_id=WEB_RETRIEVAL_CAPABILITY_ID)
    assert web_payload["web_facts"]["source_count"] == 1
    other_payload = _event_payload(_result(output), capability_id="anime")
    assert "web_facts" not in other_payload


def test_inspector_exposes_web_facts_but_never_raw_web_payload() -> None:
    payload: dict[str, Any] = {
        "invocation_id": "inv-1",
        "status": "succeeded",
        "latency_ms": 12,
        "output_digest": "sha256:" + "0" * 64,
        "capability_id": WEB_RETRIEVAL_CAPABILITY_ID,
        "action_id": "search",
        "web_facts": {
            "source_count": 2,
            "domains": ["example.com"],
            "content_text": "完整正文",
            "query": "隐藏查询",
        },
        "content_text": "完整正文",
        "url": "https://example.com/a?q=secret",
    }
    envelope = EventEnvelope(
        event_id="event-1",
        run_id="run-1",
        sequence=1,
        occurred_at="2026-12-13T00:00:00Z",
        event_type=EventType.TOOL_COMPLETED.value,
        payload_type="ToolCompleted",
        durability=EventDurability.DURABLE_FACT,
        payload=payload,
    )
    data = safe_event_data(envelope)
    assert data["web_facts"] == {"source_count": 2, "domains": ["example.com"]}
    assert "content_text" not in data
    assert "url" not in data


def test_event_payload_web_facts_survive_a_round_trip_of_the_safe_projection() -> None:
    result = _result(
        {
            "url": "https://example.com/a",
            "final_url": "https://example.com/a",
            "title": "标题",
            "content_text": "正文",
            "truncated": True,
            "read_back": True,
            "artifact_ref": "artifact:sha256:" + "a" * 64,
            "fetched_at": "2026-12-13T00:00:00Z",
            "source_id": web_source_id("inv-1", 0),
        }
    )
    envelope = _event_envelope(result, capability_id=WEB_RETRIEVAL_CAPABILITY_ID)
    data = safe_event_data(envelope)
    facts = data["web_facts"]
    assert facts["read_back"] is True
    assert facts["truncated"] is True
    assert facts["artifact_ref"] == "artifact:sha256:" + "a" * 64
    assert "content_text" not in data
