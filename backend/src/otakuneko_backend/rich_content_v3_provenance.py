"""Server-side Rich Content v3 ScheduleTimeline receipt provenance binder & OQ-7 redactor.

Trust boundary (ADR-0052 / RFC-rich-content-v3 §4.2 & §6.3):

* Model output is ALWAYS untrusted. A ``ScheduleTimeline`` node declaring
  ``provenance: "committed"`` or item ``status: "confirmed"`` MUST NEVER be
  trusted on its own.
* ``verify_schedule_timeline_provenance`` enforces fail-closed binding:
  ``committed`` (and item ``status: "confirmed"``) is downgraded to
  ``plan_preview`` (and ``unconfirmed``) unless backed by verified server-side
  committed schedule operation receipts belonging to the EXACT same
  ``(tenant_id, user_id, session_id, run_id)``.
* ``queried`` requires a verified server-side schedule query receipt for the
  same ``(tenant_id, user_id, session_id, run_id)``, and ``queriedAt`` is
  populated ONLY from the server receipt timestamp (never trusting model text).
* ``redact_personal_rich_v3_entry`` provides OQ-7 in-place personal-data
  redaction, replacing sensitive v3 blocks with the deterministic non-sensitive
  placeholder ``[相关记录已清除，快照不可用]``.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from harness_core.contracts.events import EventType
from harness_core.contracts.rich_output_v3 import (
    RICH_V3_ANALYTICS_NODE_TYPES,
    parse_rich_v3_lines,
    redact_rich_v3_content,
)
from harness_core.contracts.tools import ToolStatus

if TYPE_CHECKING:
    from harness_core.ports.journal import RunJournalPort

SCHEDULE_QUERY_CAPABILITY_IDS: frozenset[str] = frozenset(
    {
        "otakuneko.personal_schedule_list",
        "otakuneko.personal_schedule_get",
        "otakuneko.personal_schedule_upcoming",
    }
)
SCHEDULE_COMMIT_CAPABILITY_IDS: frozenset[str] = frozenset(
    {
        "otakuneko.personal_schedule_create",
        "otakuneko.personal_schedule_update",
        "otakuneko.personal_schedule_cancel",
    }
)

PERSONAL_RICH_V3_NODE_TYPES: frozenset[str] = (
    frozenset({"ScheduleTimeline", "MediaCollection", "MediaDetail", "Stats", "Chart"})
    | RICH_V3_ANALYTICS_NODE_TYPES
)

ScheduleReceiptKind = Literal["queried", "committed"]
ScheduleProvenance = Literal["plan_preview", "queried", "committed"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ScheduleOperationReceipt:
    """Server-owned receipt for one committed schedule query or write tool call."""

    operation_id: str
    kind: ScheduleReceiptKind
    tenant_id: str
    user_id: str
    session_id: str
    run_id: str
    recorded_at: str
    committed_item_ids: frozenset[str] = frozenset()
    committed_titles: frozenset[str] = frozenset()
    failed_item_ids: frozenset[str] = frozenset()
    failed_titles: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True, kw_only=True)
class VerifiedScheduleTimeline:
    """Fail-closed provenance projection for one ``ScheduleTimeline`` node."""

    declared_provenance: str
    effective_provenance: ScheduleProvenance
    server_verified: bool
    queried_at: str | None
    verified_operation_ids: tuple[str, ...]
    downgraded: bool
    node: Mapping[str, Any]

    def to_projection_dict(self) -> dict[str, Any]:
        """Trusted render-layer projection sent alongside transcript metadata."""

        body: dict[str, Any] = {
            "declared_provenance": self.declared_provenance,
            "effective_provenance": self.effective_provenance,
            "server_verified": self.server_verified,
            "downgraded": self.downgraded,
            "verified_operation_ids": list(self.verified_operation_ids),
        }
        if self.queried_at is not None:
            body["queried_at"] = self.queried_at
        return body


@dataclass(frozen=True, slots=True, kw_only=True)
class VerifiedScheduleBlock:
    """Provenance binding for one ``ScheduleTimeline`` occurrence inside a v3 block."""

    block_index: int
    node_path: str
    verification: VerifiedScheduleTimeline

    def to_projection_dict(self) -> dict[str, Any]:
        return {
            "block_index": self.block_index,
            "node_path": self.node_path,
            **self.verification.to_projection_dict(),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class RedactedRichV3Result:
    """Result of OQ-7 in-place personal-data redaction on a persisted v3 entry."""

    content: str
    redacted_blocks: int


ScheduleProvenanceProjector = Callable[
    [str, str, str, str, str], Awaitable[tuple[dict[str, Any], ...]]
]
"""Project (tenant_id, user_id, session_id, run_id, content) -> verified ScheduleTimeline blocks."""


def _matching_receipts(
    receipts: Sequence[ScheduleOperationReceipt],
    *,
    kind: ScheduleReceiptKind,
    expected_tenant_id: str,
    expected_user_id: str,
    expected_session_id: str,
    expected_run_id: str,
) -> tuple[ScheduleOperationReceipt, ...]:
    if not (expected_tenant_id and expected_user_id and expected_session_id and expected_run_id):
        return ()
    matched: list[ScheduleOperationReceipt] = []
    for receipt in receipts:
        if (
            receipt.kind == kind
            and receipt.operation_id.strip()
            and receipt.tenant_id == expected_tenant_id
            and receipt.user_id == expected_user_id
            and receipt.session_id == expected_session_id
            and receipt.run_id == expected_run_id
        ):
            matched.append(receipt)
    return tuple(matched)


def _sanitize_schedule_days(
    days: Any,
    *,
    allow_confirmed: bool,
    committed_item_ids: frozenset[str],
    committed_titles: frozenset[str],
    failed_item_ids: frozenset[str],
    failed_titles: frozenset[str],
) -> list[dict[str, Any]]:
    has_granular_items = bool(
        committed_item_ids or committed_titles or failed_item_ids or failed_titles
    )
    sanitized_days: list[dict[str, Any]] = []
    if not isinstance(days, list):
        return sanitized_days
    for day in days:
        if not isinstance(day, Mapping):
            continue
        new_day = dict(day)
        raw_items = day.get("items")
        new_items: list[dict[str, Any]] = []
        if isinstance(raw_items, list):
            for item in raw_items:
                if not isinstance(item, Mapping):
                    continue
                new_item = dict(item)
                item_id = item.get("id")
                item_title = item.get("title")
                raw_status = item.get("status")
                if not allow_confirmed:
                    if raw_status == "confirmed":
                        new_item["status"] = "unconfirmed"
                elif has_granular_items:
                    is_failed = (isinstance(item_id, str) and item_id in failed_item_ids) or (
                        isinstance(item_title, str) and item_title in failed_titles
                    )
                    is_confirmed = (isinstance(item_id, str) and item_id in committed_item_ids) or (
                        isinstance(item_title, str) and item_title in committed_titles
                    )
                    if is_failed:
                        new_item["status"] = "failed"
                    elif raw_status == "confirmed" and not is_confirmed:
                        new_item["status"] = "unconfirmed"
                    elif is_confirmed and raw_status is None:
                        new_item["status"] = "confirmed"
                new_items.append(new_item)
        new_day["items"] = new_items
        sanitized_days.append(new_day)
    return sanitized_days


def verify_schedule_timeline_provenance(
    node: Mapping[str, Any],
    *,
    expected_tenant_id: str,
    expected_user_id: str,
    expected_session_id: str,
    expected_run_id: str,
    receipts: Sequence[ScheduleOperationReceipt],
) -> VerifiedScheduleTimeline:
    """Fail-closed provenance verification for one ``ScheduleTimeline`` node.

    * Rejects model-supplied ``serverVerified`` (raises ``ValueError``).
    * ``committed`` without a matching committed receipt for the exact
      ``(tenant_id, user_id, session_id, run_id)`` downgrades to
      ``plan_preview`` and rewrites item ``status="confirmed"`` -> ``"unconfirmed"``.
    * ``queried`` without a matching query receipt downgrades to ``plan_preview``
      and strips untrusted ``queriedAt``; with a valid receipt, ``queriedAt`` is
      sourced exclusively from the server receipt timestamp.
    """

    if "serverVerified" in node:
        raise ValueError("model-supplied serverVerified is forbidden on ScheduleTimeline")
    declared = str(node.get("provenance", "plan_preview"))

    committed_matches = _matching_receipts(
        receipts,
        kind="committed",
        expected_tenant_id=expected_tenant_id,
        expected_user_id=expected_user_id,
        expected_session_id=expected_session_id,
        expected_run_id=expected_run_id,
    )
    queried_matches = _matching_receipts(
        receipts,
        kind="queried",
        expected_tenant_id=expected_tenant_id,
        expected_user_id=expected_user_id,
        expected_session_id=expected_session_id,
        expected_run_id=expected_run_id,
    )

    sanitized_node = {k: v for k, v in node.items() if k not in {"serverVerified", "queriedAt"}}

    if declared == "committed" and committed_matches:
        committed_ids = frozenset().union(*(r.committed_item_ids for r in committed_matches))
        committed_titles = frozenset().union(*(r.committed_titles for r in committed_matches))
        failed_ids = frozenset().union(*(r.failed_item_ids for r in committed_matches))
        failed_titles = frozenset().union(*(r.failed_titles for r in committed_matches))
        sanitized_node["provenance"] = "committed"
        sanitized_node["days"] = _sanitize_schedule_days(
            node.get("days"),
            allow_confirmed=True,
            committed_item_ids=committed_ids,
            committed_titles=committed_titles,
            failed_item_ids=failed_ids,
            failed_titles=failed_titles,
        )
        return VerifiedScheduleTimeline(
            declared_provenance=declared,
            effective_provenance="committed",
            server_verified=True,
            queried_at=None,
            verified_operation_ids=tuple(r.operation_id for r in committed_matches),
            downgraded=False,
            node=sanitized_node,
        )

    if declared == "queried" and queried_matches:
        server_queried_at = queried_matches[-1].recorded_at[:40]
        sanitized_node["provenance"] = "queried"
        if server_queried_at:
            sanitized_node["queriedAt"] = server_queried_at
        sanitized_node["days"] = _sanitize_schedule_days(
            node.get("days"),
            allow_confirmed=False,
            committed_item_ids=frozenset(),
            committed_titles=frozenset(),
            failed_item_ids=frozenset(),
            failed_titles=frozenset(),
        )
        return VerifiedScheduleTimeline(
            declared_provenance=declared,
            effective_provenance="queried",
            server_verified=True,
            queried_at=server_queried_at or None,
            verified_operation_ids=tuple(r.operation_id for r in queried_matches),
            downgraded=False,
            node=sanitized_node,
        )

    # Fail-closed fallback: plan_preview, server_verified=False, strip untrusted queriedAt,
    # downgrade any item `confirmed` -> `unconfirmed`.
    sanitized_node["provenance"] = "plan_preview"
    sanitized_node["days"] = _sanitize_schedule_days(
        node.get("days"),
        allow_confirmed=False,
        committed_item_ids=frozenset(),
        committed_titles=frozenset(),
        failed_item_ids=frozenset(),
        failed_titles=frozenset(),
    )
    return VerifiedScheduleTimeline(
        declared_provenance=declared,
        effective_provenance="plan_preview",
        server_verified=False,
        queried_at=None,
        verified_operation_ids=(),
        downgraded=(declared != "plan_preview"),
        node=sanitized_node,
    )


def _walk_schedule_timelines(
    node: Mapping[str, Any], path: str = "root"
) -> list[tuple[str, Mapping[str, Any]]]:
    found: list[tuple[str, Mapping[str, Any]]] = []
    if node.get("type") == "ScheduleTimeline":
        found.append((path, node))
        return found
    children = node.get("children")
    if isinstance(children, list):
        for index, child in enumerate(children):
            if isinstance(child, Mapping):
                found.extend(_walk_schedule_timelines(child, f"{path}.children[{index}]"))
    return found


def verify_v3_answer_schedule_provenance(
    content: str,
    *,
    expected_tenant_id: str,
    expected_user_id: str,
    expected_session_id: str,
    expected_run_id: str,
    receipts: Sequence[ScheduleOperationReceipt],
) -> tuple[VerifiedScheduleBlock, ...]:
    """Verify every ``ScheduleTimeline`` node across all valid v3 blocks in ``content``."""

    verified: list[VerifiedScheduleBlock] = []
    for block in parse_rich_v3_lines(content).blocks:
        for node_path, timeline_node in _walk_schedule_timelines(block.document.root):
            result = verify_schedule_timeline_provenance(
                timeline_node,
                expected_tenant_id=expected_tenant_id,
                expected_user_id=expected_user_id,
                expected_session_id=expected_session_id,
                expected_run_id=expected_run_id,
                receipts=receipts,
            )
            verified.append(
                VerifiedScheduleBlock(
                    block_index=block.index,
                    node_path=node_path,
                    verification=result,
                )
            )
    return tuple(verified)


def _extract_schedule_item_markers(
    output: Mapping[str, Any],
) -> tuple[frozenset[str], frozenset[str], frozenset[str], frozenset[str]]:
    committed_ids: set[str] = set()
    committed_titles: set[str] = set()
    failed_ids: set[str] = set()
    failed_titles: set[str] = set()

    def _collect_one(item: Mapping[str, Any], *, failed: bool = False) -> None:
        item_id = item.get("schedule_id") or item.get("id")
        title = item.get("title")
        if isinstance(item_id, str) and item_id.strip():
            (failed_ids if failed else committed_ids).add(item_id)
        if isinstance(title, str) and title.strip():
            (failed_titles if failed else committed_titles).add(title)

    if isinstance(output.get("schedule"), Mapping):
        _collect_one(output["schedule"])
    elif "schedule_id" in output or "id" in output or "title" in output:
        _collect_one(output)
    for key, is_failed in (("items", False), ("committed", False), ("failed", True)):
        raw_list = output.get(key)
        if isinstance(raw_list, list):
            for entry in raw_list:
                if isinstance(entry, Mapping):
                    _collect_one(entry, failed=is_failed)
    return (
        frozenset(committed_ids),
        frozenset(committed_titles),
        frozenset(failed_ids),
        frozenset(failed_titles),
    )


async def collect_schedule_receipts_from_journal(
    journal: RunJournalPort,
    *,
    tenant_id: str,
    user_id: str,
    session_id: str,
    run_id: str,
) -> tuple[ScheduleOperationReceipt, ...]:
    """Read committed, succeeded schedule tool invocations for one Run from Journal."""

    events = await journal.list_events(run_id)
    seen_invocations: set[str] = set()
    receipts: list[ScheduleOperationReceipt] = []
    for event in events:
        if event.event_type != EventType.TOOL_COMPLETED.value or event.sequence is None:
            continue
        raw_invocation_id = event.invocation_id or event.payload.get("invocation_id")
        if not isinstance(raw_invocation_id, str) or not raw_invocation_id:
            continue
        if raw_invocation_id in seen_invocations:
            continue
        seen_invocations.add(raw_invocation_id)
        invocation = await journal.load_invocation(raw_invocation_id)
        result = await journal.load_result(raw_invocation_id)
        if (
            invocation is None
            or invocation.run_id != run_id
            or invocation.trusted_tenant_id != tenant_id
            or result is None
            or result.status is not ToolStatus.SUCCEEDED
        ):
            continue
        owner = invocation.trusted_authorization_subject_ref or invocation.trusted_principal_id
        if owner != user_id:
            continue
        kind: ScheduleReceiptKind | None = None
        if invocation.capability_id in SCHEDULE_COMMIT_CAPABILITY_IDS:
            kind = "committed"
        elif invocation.capability_id in SCHEDULE_QUERY_CAPABILITY_IDS:
            kind = "queried"
        if kind is None:
            continue
        output = result.output if isinstance(result.output, Mapping) else {}
        c_ids, c_titles, f_ids, f_titles = (
            _extract_schedule_item_markers(output)
            if kind == "committed"
            else (frozenset(), frozenset(), frozenset(), frozenset())
        )
        receipts.append(
            ScheduleOperationReceipt(
                operation_id=invocation.idempotency_key or invocation.invocation_id,
                kind=kind,
                tenant_id=invocation.trusted_tenant_id,
                user_id=owner,
                session_id=session_id,
                run_id=invocation.run_id,
                recorded_at=event.occurred_at,
                committed_item_ids=c_ids,
                committed_titles=c_titles,
                failed_item_ids=f_ids,
                failed_titles=f_titles,
            )
        )
    return tuple(receipts)


def make_schedule_provenance_projector(
    journal_getter: Callable[[], RunJournalPort | None],
) -> ScheduleProvenanceProjector:
    """Lazily bind a Journal-backed ScheduleTimeline provenance projector for HTTP routes."""

    async def project(
        tenant_id: str,
        user_id: str,
        session_id: str,
        run_id: str,
        content: str,
    ) -> tuple[dict[str, Any], ...]:
        if "ScheduleTimeline" not in content:
            return ()
        journal = journal_getter()
        receipts = (
            ()
            if journal is None
            else await collect_schedule_receipts_from_journal(
                journal,
                tenant_id=tenant_id,
                user_id=user_id,
                session_id=session_id,
                run_id=run_id,
            )
        )
        blocks = verify_v3_answer_schedule_provenance(
            content,
            expected_tenant_id=tenant_id,
            expected_user_id=user_id,
            expected_session_id=session_id,
            expected_run_id=run_id,
            receipts=receipts,
        )
        return tuple(block.to_projection_dict() for block in blocks)

    return project


def _tree_contains_any_type(node: Mapping[str, Any], target_types: frozenset[str]) -> bool:
    node_type = node.get("type")
    if isinstance(node_type, str) and node_type in target_types:
        return True
    children = node.get("children")
    if isinstance(children, list):
        for child in children:
            if isinstance(child, Mapping) and _tree_contains_any_type(child, target_types):
                return True
    return False


def redact_personal_rich_v3_entry(
    content: str,
    *,
    target_node_types: frozenset[str] | None = None,
) -> RedactedRichV3Result:
    """OQ-7 in-place personal-data redaction helper for persisted v3 assistant entries.

    When ``target_node_types`` is omitted, redacts every v3 block containing
    personal data (``PERSONAL_RICH_V3_NODE_TYPES``) — or pass ``frozenset()``
    with ``redact_rich_v3_content(..., predicate=None)`` to redact all v3 blocks.
    """

    selected_types = PERSONAL_RICH_V3_NODE_TYPES if target_node_types is None else target_node_types
    predicate = (
        None if not selected_types else (lambda root: _tree_contains_any_type(root, selected_types))
    )
    redacted, count = redact_rich_v3_content(content, predicate=predicate)
    return RedactedRichV3Result(content=redacted, redacted_blocks=count)


__all__ = [
    "PERSONAL_RICH_V3_NODE_TYPES",
    "SCHEDULE_COMMIT_CAPABILITY_IDS",
    "SCHEDULE_QUERY_CAPABILITY_IDS",
    "RedactedRichV3Result",
    "ScheduleOperationReceipt",
    "ScheduleProvenance",
    "ScheduleProvenanceProjector",
    "ScheduleReceiptKind",
    "VerifiedScheduleBlock",
    "VerifiedScheduleTimeline",
    "collect_schedule_receipts_from_journal",
    "make_schedule_provenance_projector",
    "redact_personal_rich_v3_entry",
    "verify_schedule_timeline_provenance",
    "verify_v3_answer_schedule_provenance",
]
