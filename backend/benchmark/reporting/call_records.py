"""Per-model-call evidence records for the context benchmark.

The benchmark Runner already persists one JSON report per Run and the Journal
keeps the authoritative event log, but neither is shaped for the
context-engineering questions P2 has to answer:

* which context components (and in which order) did a model call see;
* was the request payload byte-identical to another sample / Run;
* what did the provider report (usage, cache, request evidence);
* where did two consecutive turns diverge.

This module builds a *derived*, benchmark-owned view on top of the already
captured ``ModelRequest`` objects (the adapter records every request the
Runtime handed to the model gateway) plus the Journal's ``model.*`` and
``context.compaction.*`` facts.  It never re-runs the Runtime and never
mutates production contracts.

Determinism rule (P2 acceptance): two records for the same logical call differ
only in volatile identity/latency fields.  ``deterministic_payload`` strips
exactly those fields so tests can compare complete call records.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from benchmark.datasets import canonical_digest, canonical_json
from harness_core.contracts.codec import to_jsonable

CALL_RECORD_SCHEMA_VERSION = "call-records/1.0"

#: Run and invocation identifiers embedded in session-history source refs and
#: tool observations. They are volatile between repeats and between the record
#: and replay passes, so fingerprints normalise them to stable markers.
_VOLATILE_IDENTIFIERS: tuple[re.Pattern[str], ...] = (
    re.compile(r"run-[0-9a-f]{32}"),
    re.compile(r"inv-[0-9a-f]{64}"),
)

#: Collapsed-history segment refs embed a digest of the session events, so the
#: digest itself is re-minted whenever a run id changes even though the collapsed
#: block is logically identical. Deterministic comparison replaces it.
_VOLATILE_SEGMENT_DIGEST = re.compile(r"collapse:[0-9a-f]{64}")

#: Fields that legitimately change between two executions of the same logical
#: request.  Everything else must be byte-identical under ``repeat``.
VOLATILE_RECORD_FIELDS: frozenset[str] = frozenset(
    {
        "model_call_id",
        "run_id",
        "session_id",
        "latency_ms",
        "first_token_latency_ms",
        "created_at",
        # The reference is the previous call's provider-facing id, which is
        # re-minted on every execution; prefix *sizes* stay comparable.
        "comparison_reference_call_id",
    }
)

_TRACE_FIELDS: tuple[str, ...] = (
    "model_call_id",
    "run_id",
    "session_id",
    "latency_ms",
    "first_token_latency_ms",
    "created_at",
)

_REQUEST_PAYLOAD_SKIP: frozenset[str] = frozenset(
    {"model_call_id", "run_id", "trace_id", "context_snapshot_ref", "deadline"}
)

_BUDGET_NOTICE_MARKERS: tuple[str, ...] = (
    "run budget",
    "budget remaining",
    "remaining model calls",
    "remaining input tokens",
)

_BUDGET_VERSION_KEYS: tuple[str, ...] = (
    "run_budget_version",
    "budget_version",
    "budget_id",
)


def _jsonable(value: Any) -> Any:
    """Best-effort JSON view of contract objects without importing them all."""

    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        try:
            return _jsonable(to_dict())
        except Exception:  # pragma: no cover - defensive for exotic mapping types
            pass
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted(canonical_json(_jsonable(item)) for item in value)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _stringify(value: Any) -> str:
    if isinstance(value, str):
        return value
    return canonical_json(_jsonable(value))


def normalized_request_payload(
    request: Any,
    *,
    provider_id: str | None = None,
    model_id: str | None = None,
) -> dict[str, Any]:
    """Provider-independent canonical view of a ``ModelRequest``.

    Stable identity fields (call ids, run ids, deadlines) are excluded so two
    executions of the same logical request produce the same digest.
    """

    payload: dict[str, Any] = {
        "provider_id": provider_id,
        "model_id": model_id,
        "messages": [_message_view(message) for message in getattr(request, "messages", ())],
        "tool_definitions": [
            _jsonable(definition) for definition in getattr(request, "tool_definitions", ())
        ],
        "model_policy": _jsonable(getattr(request, "model_policy", None)),
        "required_provider_features": sorted(
            _stringify(item) for item in getattr(request, "required_provider_features", ())
        ),
        "output_reserve_tokens": getattr(request, "output_reserve_tokens", None),
        "response_schema": _jsonable(getattr(request, "response_schema", None)),
        "stream": bool(getattr(request, "stream", False)),
        "reasoning": _jsonable(getattr(request, "reasoning", None)),
        "continuations": [
            _jsonable(continuation) for continuation in getattr(request, "continuations", ())
        ],
    }
    for key in _REQUEST_PAYLOAD_SKIP:
        payload.pop(key, None)
    return payload


def _message_view(message: Any) -> dict[str, Any]:
    source = getattr(message, "source", None)
    source_kind = getattr(source, "kind", None)
    view: dict[str, Any] = {
        "role": _stringify(getattr(message, "role", "")),
        "content": _canonical_source_ref_id(getattr(message, "content", None)),
        "trust": _stringify(getattr(message, "trust", "")),
        "source_kind": _stringify(source_kind) if source_kind is not None else None,
        "source_ref_id": _canonical_source_ref_id(getattr(source, "ref_id", None)),
        "tool_call_id": getattr(message, "tool_call_id", None),
        "continuation_ref": _canonical_source_ref_id(getattr(message, "continuation_ref", None)),
        "assistant_tool_calls": _jsonable(getattr(message, "assistant_tool_calls", ())),
        "parts": _jsonable(getattr(message, "parts", ())),
    }
    return view


def _canonical_source_ref_id(value: Any) -> Any:
    """Normalise volatile run/invocation identifiers embedded in request data.

    Session-history source refs are shaped ``session_history:run-<id>:role``,
    tool observations embed ``inv-<id>`` and collapsed-history refs carry a
    ``collapse:<digest>`` segment id. All three are volatile across repeats and
    across replay while the logical reference is stable, so the fingerprints
    and context diffs replace them with a marker.
    """

    if not isinstance(value, str):
        return value
    for pattern in _VOLATILE_IDENTIFIERS:
        value = pattern.sub(
            lambda match: "run-<id>" if match.group(0).startswith("run-") else "inv-<id>",
            value,
        )
    return _VOLATILE_SEGMENT_DIGEST.sub("collapse:<id>", value)


def canonicalize_volatile_identifiers(value: Any) -> Any:
    """Public form of the volatile-id normalisation used by deterministic digests."""

    return _canonical_source_ref_id(value)


def _component_content(message_view: Mapping[str, Any]) -> str:
    body = {
        "role": message_view.get("role"),
        "content": message_view.get("content"),
        "tool_call_id": message_view.get("tool_call_id"),
        "assistant_tool_calls": message_view.get("assistant_tool_calls"),
        "parts": message_view.get("parts"),
    }
    return canonical_json(body)


def context_components(request: Any) -> tuple[dict[str, Any], ...]:
    """Ordered component identity list for a request (context diff input)."""

    components: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    for index, message in enumerate(getattr(request, "messages", ())):
        view = _message_view(message)
        base = (
            f"{view.get('source_kind') or 'message'}:"
            f"{view.get('source_ref_id') or view.get('role')}"
        )
        occurrence = seen.get(base, 0) + 1
        seen[base] = occurrence
        components.append(
            {
                "component_id": f"{base}#{occurrence}",
                "source_kind": view.get("source_kind") or "message",
                "source_ref_id": view.get("source_ref_id"),
                "trust": view.get("trust"),
                "index": index,
                "content_sha256": canonical_digest(_component_content(view)),
                "content_bytes": len(_component_content(view).encode("utf-8")),
            }
        )
    tool_index = len(components)
    for offset, definition in enumerate(getattr(request, "tool_definitions", ())):
        payload = _jsonable(definition)
        capability_id = str(payload.get("capability_id", "tool"))
        action_id = str(payload.get("action_id", ""))
        components.append(
            {
                "component_id": f"tool_definition:{capability_id}:{action_id}",
                "source_kind": "tool_definition",
                "source_ref_id": capability_id,
                "trust": "trusted_instruction",
                "index": tool_index + offset,
                "content_sha256": canonical_digest(payload),
                "content_bytes": len(canonical_json(payload).encode("utf-8")),
            }
        )
    return tuple(components)


def request_fingerprints(
    request: Any,
    *,
    provider_id: str | None = None,
    model_id: str | None = None,
) -> dict[str, str]:
    payload = normalized_request_payload(request, provider_id=provider_id, model_id=model_id)
    messages = canonical_json(payload["messages"])
    tools = canonical_json(payload["tool_definitions"])
    system_messages = [
        message
        for message in payload["messages"]
        if message.get("source_kind") == "instruction" or message.get("role") == "system"
    ]
    return {
        "request_sha256": canonical_digest(payload),
        "messages_sha256": canonical_digest(messages),
        "tools_sha256": canonical_digest(tools),
        "system_sha256": canonical_digest(system_messages),
    }


def extract_budget_notice(messages: Sequence[Mapping[str, Any]]) -> str | None:
    """Return the first message content that carries a run-budget notice."""

    for message in messages:
        content = message.get("content")
        if not isinstance(content, str):
            continue
        lowered = content.lower()
        if any(marker in lowered for marker in _BUDGET_NOTICE_MARKERS):
            return content
    return None


def _payload_compaction_count(payload: Mapping[str, Any]) -> int:
    value = payload.get("compaction_count")
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return 0


def _payload_budget(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    budget = payload.get("context_budget")
    return budget if isinstance(budget, Mapping) else {}


def _payload_context_limit(payload: Mapping[str, Any]) -> int | None:
    value = _payload_budget(payload).get("model_context_limit")
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


def _payload_reserved_output(payload: Mapping[str, Any]) -> int | None:
    value = _payload_budget(payload).get("reserved_output_tokens")
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _payload_window_source(payload: Mapping[str, Any]) -> str | None:
    value = _payload_budget(payload).get("context_window_source")
    return value if isinstance(value, str) and value else None


def _payload_pressure(payload: Mapping[str, Any]) -> str | None:
    budget = payload.get("context_budget")
    if isinstance(budget, Mapping):
        pressure = budget.get("pressure")
        if isinstance(pressure, str):
            return pressure
        assessment = budget.get("assessment")
        if isinstance(assessment, Mapping) and isinstance(assessment.get("pressure"), str):
            return str(assessment["pressure"])
    return None


def _payload_budget_version(payload: Mapping[str, Any]) -> str | None:
    versions = payload.get("context_source_versions")
    if isinstance(versions, Mapping):
        value = versions.get("run_budget_version")
        if isinstance(value, str):
            return value
    budget = payload.get("context_budget")
    if isinstance(budget, Mapping):
        for key in _BUDGET_VERSION_KEYS:
            value = budget.get(key)
            if isinstance(value, str):
                return value
    return None


@dataclass(frozen=True, slots=True)
class CallRecord:
    """One model call as seen by the benchmark wrapper."""

    schema_version: str
    case_id: str
    suite_id: str
    execution_mode: str
    repeat_index: int
    sample_index: int
    turn_index: int
    turn_id: str | None
    call_index: int
    model_call_id: str
    run_id: str
    session_id: str | None
    call_kind: str
    attempt: int
    retried_from: str | None
    provider_id: str | None
    model_id: str | None
    request_sha256: str
    messages_sha256: str
    tools_sha256: str
    system_sha256: str
    message_count: int
    tool_count: int
    component_count: int
    components: tuple[dict[str, Any], ...]
    tool_capability_ids: tuple[str, ...]
    decision_kind: str | None
    finish_reason: str | None
    error_code: str | None
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    cache_read_tokens: int | None
    cache_write_tokens: int | None
    reasoning_tokens: int | None
    usage_source: str | None
    usage_complete: bool | None
    latency_ms: int | float | None
    first_token_latency_ms: int | float | None
    pressure: str | None
    budget_version: str | None
    budget_notice_sha256: str | None
    compaction_events: tuple[dict[str, Any], ...]
    request_evidence: Mapping[str, Any] | None
    journal_usage_simulated: bool
    compaction_count: int = 0
    context_limit_tokens: int | None = None
    reserved_output_tokens: int | None = None
    context_window_source: str | None = None
    cache_miss_tokens: int | None = None
    provider_usage: Mapping[str, Any] | None = None
    stage: str = "measurement"
    business_domain: str | None = None
    message_digests: tuple[str, ...] = ()
    context_segment_hashes: Mapping[str, str] | None = None
    comparison_reference_call_id: str | None = None
    common_prefix_bytes: int | None = None
    common_prefix_tokens_estimate: int | None = None
    first_changed_message_index: int | None = None
    first_changed_segment: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "case_id": self.case_id,
            "suite_id": self.suite_id,
            "execution_mode": self.execution_mode,
            "repeat_index": self.repeat_index,
            "sample_index": self.sample_index,
            "turn_index": self.turn_index,
            "turn_id": self.turn_id,
            "call_index": self.call_index,
            "model_call_id": self.model_call_id,
            "run_id": self.run_id,
            "session_id": self.session_id,
            "call_kind": self.call_kind,
            "attempt": self.attempt,
            "retried_from": self.retried_from,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "request_sha256": self.request_sha256,
            "messages_sha256": self.messages_sha256,
            "tools_sha256": self.tools_sha256,
            "system_sha256": self.system_sha256,
            "message_count": self.message_count,
            "tool_count": self.tool_count,
            "component_count": self.component_count,
            "components": [dict(component) for component in self.components],
            "tool_capability_ids": list(self.tool_capability_ids),
            "decision_kind": self.decision_kind,
            "finish_reason": self.finish_reason,
            "error_code": self.error_code,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "usage_source": self.usage_source,
            "usage_complete": self.usage_complete,
            "latency_ms": self.latency_ms,
            "first_token_latency_ms": self.first_token_latency_ms,
            "pressure": self.pressure,
            "budget_version": self.budget_version,
            "budget_notice_sha256": self.budget_notice_sha256,
            "compaction_events": [dict(event) for event in self.compaction_events],
            "compaction_count": self.compaction_count,
            "context_limit_tokens": self.context_limit_tokens,
            "reserved_output_tokens": self.reserved_output_tokens,
            "context_window_source": self.context_window_source,
            "request_evidence": (
                to_jsonable(self.request_evidence) if self.request_evidence else None
            ),
            "journal_usage_simulated": self.journal_usage_simulated,
        }
        # Live runs can carry the provider's own cache-miss count and raw token
        # breakdown; offline records keep the historical shape byte-identical.
        if self.cache_miss_tokens is not None:
            payload["cache_miss_tokens"] = self.cache_miss_tokens
        if self.provider_usage is not None:
            payload["provider_usage"] = dict(self.provider_usage)
        # Warmup/measurement separation and prefix diagnostics are additive fields:
        payload["stage"] = self.stage
        if self.business_domain is not None:
            payload["business_domain"] = self.business_domain
        if self.message_digests:
            payload["message_digests"] = list(self.message_digests)
        if self.context_segment_hashes is not None:
            payload["context_segment_hashes"] = dict(self.context_segment_hashes)
        if self.comparison_reference_call_id is not None:
            payload["comparison_reference_call_id"] = self.comparison_reference_call_id
        if self.common_prefix_bytes is not None:
            payload["common_prefix_bytes"] = self.common_prefix_bytes
        if self.common_prefix_tokens_estimate is not None:
            payload["common_prefix_tokens_estimate"] = self.common_prefix_tokens_estimate
        if self.first_changed_message_index is not None:
            payload["first_changed_message_index"] = self.first_changed_message_index
        if self.first_changed_segment is not None:
            payload["first_changed_segment"] = self.first_changed_segment
        return payload

    @classmethod
    def from_dict(cls, data: Any) -> CallRecord:
        if not isinstance(data, Mapping):
            raise ValueError("call record must be an object")
        record = cls(
            schema_version=str(data.get("schema_version", CALL_RECORD_SCHEMA_VERSION)),
            case_id=str(data["case_id"]),
            suite_id=str(data["suite_id"]),
            execution_mode=str(data["execution_mode"]),
            repeat_index=int(data.get("repeat_index", 0)),
            sample_index=int(data.get("sample_index", 0)),
            turn_index=int(data.get("turn_index", 0)),
            turn_id=data.get("turn_id"),
            call_index=int(data.get("call_index", 0)),
            model_call_id=str(data["model_call_id"]),
            run_id=str(data["run_id"]),
            session_id=data.get("session_id"),
            call_kind=str(data.get("call_kind", "conversation")),
            attempt=int(data.get("attempt", 1)),
            retried_from=data.get("retried_from"),
            provider_id=data.get("provider_id"),
            model_id=data.get("model_id"),
            request_sha256=str(data["request_sha256"]),
            messages_sha256=str(data["messages_sha256"]),
            tools_sha256=str(data["tools_sha256"]),
            system_sha256=str(data["system_sha256"]),
            message_count=int(data.get("message_count", 0)),
            tool_count=int(data.get("tool_count", 0)),
            component_count=int(data.get("component_count", 0)),
            components=tuple(dict(item) for item in data.get("components", ())),
            tool_capability_ids=tuple(str(item) for item in data.get("tool_capability_ids", ())),
            decision_kind=data.get("decision_kind"),
            finish_reason=data.get("finish_reason"),
            error_code=data.get("error_code"),
            input_tokens=data.get("input_tokens"),
            output_tokens=data.get("output_tokens"),
            total_tokens=data.get("total_tokens"),
            cache_read_tokens=data.get("cache_read_tokens"),
            cache_write_tokens=data.get("cache_write_tokens"),
            reasoning_tokens=data.get("reasoning_tokens"),
            usage_source=data.get("usage_source"),
            usage_complete=data.get("usage_complete"),
            latency_ms=data.get("latency_ms"),
            first_token_latency_ms=data.get("first_token_latency_ms"),
            pressure=data.get("pressure"),
            budget_version=data.get("budget_version"),
            budget_notice_sha256=data.get("budget_notice_sha256"),
            compaction_events=tuple(dict(item) for item in data.get("compaction_events", ())),
            request_evidence=data.get("request_evidence"),
            journal_usage_simulated=bool(data.get("journal_usage_simulated", False)),
            compaction_count=int(data.get("compaction_count", 0) or 0),
            context_limit_tokens=data.get("context_limit_tokens"),
            reserved_output_tokens=data.get("reserved_output_tokens"),
            context_window_source=data.get("context_window_source"),
            cache_miss_tokens=data.get("cache_miss_tokens"),
            provider_usage=(
                dict(data["provider_usage"])
                if isinstance(data.get("provider_usage"), Mapping)
                else None
            ),
            stage=str(data.get("stage", "measurement")),
            business_domain=data.get("business_domain"),
            message_digests=tuple(str(item) for item in data.get("message_digests", ())),
            context_segment_hashes=(
                dict(data["context_segment_hashes"])
                if isinstance(data.get("context_segment_hashes"), Mapping)
                else None
            ),
            comparison_reference_call_id=data.get("comparison_reference_call_id"),
            common_prefix_bytes=data.get("common_prefix_bytes"),
            common_prefix_tokens_estimate=data.get("common_prefix_tokens_estimate"),
            first_changed_message_index=data.get("first_changed_message_index"),
            first_changed_segment=data.get("first_changed_segment"),
        )
        return record

    def deterministic_payload(self) -> dict[str, Any]:
        payload = self.to_dict()
        for key in VOLATILE_RECORD_FIELDS:
            payload.pop(key, None)
        return payload


def write_call_records(path: Path, records: Sequence[CallRecord]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [canonical_json(record.to_dict()) for record in records]
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def read_call_records(path: Path) -> tuple[CallRecord, ...]:
    records: list[CallRecord] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        records.append(CallRecord.from_dict(json.loads(line)))
    return tuple(records)


def _event_payloads(observation: Any) -> dict[str, list[Mapping[str, Any]]]:
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    for event in getattr(observation, "events", ()):
        event_type = str(getattr(event, "event_type", ""))
        payload = getattr(event, "payload", None)
        if not isinstance(payload, Mapping):
            continue
        grouped.setdefault(event_type, []).append(payload)
    return grouped


def _tool_capability_ids(event_payload: Mapping[str, Any] | None) -> tuple[str, ...]:
    if event_payload is None:
        return ()
    decision = event_payload.get("decision")
    proposals: Sequence[Any] = ()
    if isinstance(decision, Mapping):
        raw = decision.get("proposals")
        if isinstance(raw, (list, tuple)):
            proposals = raw
    capability_ids: list[str] = []
    for proposal in proposals:
        if isinstance(proposal, Mapping):
            capability_id = proposal.get("capability_id")
            if isinstance(capability_id, str):
                capability_ids.append(capability_id)
    return tuple(capability_ids)


def _message_views(request: Any) -> list[dict[str, Any]]:
    return [_message_view(message) for message in getattr(request, "messages", ())]


def _message_identity(message_view: Mapping[str, Any]) -> bytes:
    return canonical_json(_component_content(message_view)).encode("utf-8")


def _segment_hashes(
    message_views: Sequence[Mapping[str, Any]], tools_canonical: str
) -> dict[str, str]:
    system_views = [
        view
        for view in message_views
        if view.get("source_kind") == "instruction" or view.get("role") == "system"
    ]
    return {
        "system_prompt": canonical_digest(system_views),
        "tools": canonical_digest(tools_canonical),
        "messages": canonical_digest([_component_content(view) for view in message_views]),
    }


def _prefix_diagnostics(
    previous_views: Sequence[Mapping[str, Any]],
    previous_segments: Mapping[str, str],
    previous_call_id: str,
    message_views: Sequence[Mapping[str, Any]],
    segments: Mapping[str, str],
) -> dict[str, Any]:
    """Compare the effective context of two consecutive calls of one case.

    The comparison uses normalised message views (volatile ``run-*``/``inv-*``
    identifiers replaced), i.e. the effective model context, not the transport
    JSON bytes. ``request_evidence.request_hash`` remains the source of truth for
    the exact wire bytes.
    """

    identities = [_message_identity(view) for view in message_views]
    previous_identities = [_message_identity(view) for view in previous_views]
    common = 0
    for left, right in zip(previous_identities, identities, strict=False):
        if left != right:
            break
        common += 1
    common_bytes = sum(len(identity) for identity in identities[:common])
    first_changed_message_index: int | None = None
    if common < len(identities) or common < len(previous_identities):
        first_changed_message_index = common
    first_changed_segment: str | None = None
    if segments.get("system_prompt") != previous_segments.get("system_prompt"):
        first_changed_segment = "system_prompt"
    elif segments.get("tools") != previous_segments.get("tools"):
        first_changed_segment = "tools"
    elif segments.get("messages") != previous_segments.get("messages"):
        first_changed_segment = "messages"
    return {
        "comparison_reference_call_id": previous_call_id,
        "common_prefix_bytes": common_bytes,
        "common_prefix_tokens_estimate": max(common_bytes // 4, 0) if common else 0,
        "first_changed_message_index": first_changed_message_index,
        "first_changed_segment": first_changed_segment,
    }


def build_call_records(
    *,
    case: Any,
    observation: Any,
    suite_id: str,
    execution_mode: str,
    repeat_index: int = 0,
    sample_index: int = 0,
    session_id: str | None = None,
    turn_ids: Sequence[str] = (),
    journal_usage_simulated: bool = False,
    identity: tuple[str | None, str | None] | None = None,
    stage: str = "measurement",
    business_domain: str | None = None,
) -> tuple[CallRecord, ...]:
    """Derive ordered ``CallRecord`` objects from one scenario observation."""

    requests = tuple(getattr(observation, "model_requests", ()))
    grouped = _event_payloads(observation)
    started_by_call: dict[str, Mapping[str, Any]] = {}
    completed_by_call: dict[str, Mapping[str, Any]] = {}
    failed_by_call: dict[str, Mapping[str, Any]] = {}
    compaction_by_call: dict[str, list[Mapping[str, Any]]] = {}
    for payload in grouped.get("model.started", ()):
        call_id = payload.get("model_call_id")
        if isinstance(call_id, str):
            started_by_call[call_id] = payload
    for payload in grouped.get("model.completed", ()):
        call_id = payload.get("model_call_id")
        if isinstance(call_id, str):
            completed_by_call[call_id] = payload
    for payload in grouped.get("model.failed", ()):
        call_id = payload.get("model_call_id")
        if isinstance(call_id, str):
            failed_by_call[call_id] = payload
    for payload in grouped.get("context.compaction.completed", ()):
        call_id = payload.get("model_call_id")
        if isinstance(call_id, str):
            compaction_by_call.setdefault(call_id, []).append(payload)

    # The model completion payload only stores the decision kind, so tool
    # capabilities have to be attributed causally: tool intents emitted after a
    # model call started and before the next one began belong to that call.
    tool_calls_by_call: dict[str, list[str]] = {}
    current_call_id: str | None = None
    for event in getattr(observation, "events", ()):
        event_type = str(getattr(event, "event_type", ""))
        event_payload = getattr(event, "payload", None)
        if event_type == "model.started":
            call_id = getattr(event, "model_call_id", None)
            if call_id is None and isinstance(event_payload, Mapping):
                call_id = event_payload.get("model_call_id")
            if isinstance(call_id, str):
                current_call_id = call_id
        elif event_type == "tool.intent" and current_call_id is not None:
            capability_id = (
                event_payload.get("capability_id") if isinstance(event_payload, Mapping) else None
            )
            if isinstance(capability_id, str):
                tool_calls_by_call.setdefault(current_call_id, []).append(capability_id)

    run_ids = tuple(str(run_id) for run_id in getattr(observation, "run_ids", ()))
    run_order = {run_id: index for index, run_id in enumerate(run_ids)}
    model_spec = getattr(case, "model", None)
    provider_id = getattr(model_spec, "provider_id", None) if model_spec is not None else None
    model_id = getattr(model_spec, "model_id", None) if model_spec is not None else None
    if identity is not None:
        # Live captures and their replays are stamped with the real provider/model that
        # actually produced the exchange, not the dataset's scripted stub identity.
        provider_id = identity[0] or provider_id
        model_id = identity[1] or model_id
    records: list[CallRecord] = []
    per_turn_calls: dict[int, int] = {}
    previous_call_id: str | None = None
    previous_messages: list[dict[str, Any]] | None = None
    previous_segments: Mapping[str, str] | None = None
    for request in requests:
        call_id = str(getattr(request, "model_call_id", ""))
        run_id = str(getattr(request, "run_id", ""))
        turn_index = run_order.get(run_id, 0)
        call_index = per_turn_calls.get(turn_index, 0)
        per_turn_calls[turn_index] = call_index + 1
        started = started_by_call.get(call_id)
        completed = completed_by_call.get(call_id)
        failed = failed_by_call.get(call_id)
        payload = completed or failed or {}
        fingerprints = request_fingerprints(request, provider_id=provider_id, model_id=model_id)
        normalized = normalized_request_payload(request, provider_id=provider_id, model_id=model_id)
        messages = normalized["messages"]
        tools_canonical = canonical_json(normalized["tool_definitions"])
        notice = extract_budget_notice(messages)
        segments = _segment_hashes(messages, tools_canonical)
        message_digests = tuple(canonical_digest(canonical_json(view)) for view in messages)
        prefix_fields: dict[str, Any] = {}
        if previous_call_id is not None and previous_messages is not None:
            prefix_fields = _prefix_diagnostics(
                previous_messages,
                previous_segments or {},
                previous_call_id,
                messages,
                segments,
            )
        usage = payload.get("usage") if isinstance(payload.get("usage"), Mapping) else None
        raw_provider_usage = (
            dict(usage["provider_usage"])
            if usage is not None and isinstance(usage.get("provider_usage"), Mapping)
            else None
        )
        compaction_events = tuple(
            {
                "strategy": event.get("strategy"),
                "estimated_tokens_before": event.get("estimated_tokens_before"),
                "estimated_tokens_after": event.get("estimated_tokens_after"),
                "entry_count": event.get("entry_count"),
                "trigger_ref": event.get("trigger_ref"),
            }
            for event in compaction_by_call.get(call_id, ())
        )
        record = CallRecord(
            schema_version=CALL_RECORD_SCHEMA_VERSION,
            case_id=str(getattr(case, "case_id", "")),
            suite_id=suite_id,
            execution_mode=execution_mode,
            repeat_index=repeat_index,
            sample_index=sample_index,
            turn_index=turn_index,
            turn_id=turn_ids[turn_index] if turn_index < len(turn_ids) else None,
            call_index=call_index,
            model_call_id=call_id,
            run_id=run_id,
            session_id=session_id or getattr(observation, "session_id", None),
            call_kind=str(payload.get("call_kind") or "conversation"),
            attempt=int(payload.get("attempt") or 1),
            retried_from=payload.get("retried_from"),
            provider_id=provider_id,
            model_id=model_id,
            request_sha256=fingerprints["request_sha256"],
            messages_sha256=fingerprints["messages_sha256"],
            tools_sha256=fingerprints["tools_sha256"],
            system_sha256=fingerprints["system_sha256"],
            message_count=len(getattr(request, "messages", ())),
            tool_count=len(getattr(request, "tool_definitions", ())),
            component_count=len(getattr(request, "messages", ()))
            + len(getattr(request, "tool_definitions", ())),
            components=context_components(request),
            tool_capability_ids=tuple(tool_calls_by_call.get(call_id, ())),
            decision_kind=(
                payload.get("decision") if isinstance(payload.get("decision"), str) else None
            ),
            finish_reason=payload.get("finish_reason"),
            error_code=payload.get("error_code"),
            input_tokens=usage.get("input_tokens") if usage else None,
            output_tokens=usage.get("output_tokens") if usage else None,
            total_tokens=usage.get("total_tokens") if usage else None,
            cache_read_tokens=usage.get("cache_read_tokens") if usage else None,
            cache_write_tokens=usage.get("cache_write_tokens") if usage else None,
            reasoning_tokens=usage.get("reasoning_tokens") if usage else None,
            usage_source=payload.get("usage_source"),
            usage_complete=payload.get("usage_complete"),
            latency_ms=payload.get("latency_ms"),
            first_token_latency_ms=payload.get("first_token_latency_ms"),
            pressure=_payload_pressure(started) if started else None,
            budget_version=_payload_budget_version(started) if started else None,
            budget_notice_sha256=canonical_digest(notice) if notice else None,
            compaction_events=compaction_events,
            compaction_count=(_payload_compaction_count(started) if started is not None else 0),
            context_limit_tokens=_payload_context_limit(started) if started else None,
            reserved_output_tokens=_payload_reserved_output(started) if started else None,
            context_window_source=_payload_window_source(started) if started else None,
            request_evidence=payload.get("request_evidence"),
            journal_usage_simulated=journal_usage_simulated,
            cache_miss_tokens=usage.get("cache_miss_tokens") if usage else None,
            provider_usage=raw_provider_usage,
            stage=stage,
            business_domain=business_domain,
            message_digests=message_digests,
            context_segment_hashes=segments,
            **prefix_fields,
        )
        records.append(record)
        previous_call_id = call_id
        previous_messages = list(messages)
        previous_segments = segments
    return tuple(records)


def compare_deterministic_records(
    left: Sequence[CallRecord], right: Sequence[CallRecord]
) -> tuple[bool, list[str]]:
    """Return ``(equal, differences)`` for two samples of the same logical run."""

    if len(left) != len(right):
        return False, [f"call count differs: {len(left)} != {len(right)}"]
    differences: list[str] = []
    for index, (first, second) in enumerate(zip(left, right, strict=True)):
        first_payload = first.deterministic_payload()
        second_payload = second.deterministic_payload()
        if first_payload != second_payload:
            for key in sorted(set(first_payload) | set(second_payload)):
                if first_payload.get(key) != second_payload.get(key):
                    differences.append(f"call[{index}].{key} differs")
    return not differences, differences


def records_by_turn(records: Iterable[CallRecord]) -> dict[int, list[CallRecord]]:
    grouped: dict[int, list[CallRecord]] = {}
    for record in records:
        grouped.setdefault(record.turn_index, []).append(record)
    for bucket in grouped.values():
        bucket.sort(key=lambda record: record.call_index)
    return grouped


def record_request_hashes(records: Iterable[CallRecord]) -> tuple[str, ...]:
    return tuple(record.request_sha256 for record in records)


def tool_definition_components(record: CallRecord) -> tuple[dict[str, Any], ...]:
    return tuple(
        component
        for component in record.components
        if component.get("source_kind") == "tool_definition"
    )


def replace_record(record: CallRecord, **changes: Any) -> CallRecord:
    return replace(record, **changes)


__all__ = [
    "CALL_RECORD_SCHEMA_VERSION",
    "VOLATILE_RECORD_FIELDS",
    "CallRecord",
    "build_call_records",
    "canonicalize_volatile_identifiers",
    "compare_deterministic_records",
    "context_components",
    "extract_budget_notice",
    "normalized_request_payload",
    "read_call_records",
    "record_request_hashes",
    "records_by_turn",
    "replace_record",
    "request_fingerprints",
    "tool_definition_components",
    "write_call_records",
]
