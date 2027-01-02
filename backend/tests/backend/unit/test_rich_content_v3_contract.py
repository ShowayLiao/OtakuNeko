"""Unit & contract tests for Rich Content v3 (ADR-0052, OQ-1–OQ-8).

Covers:
* canonical schema JSON parity & frozen v2 immutability;
* full differential corpus (`docs/contracts/rich-content-v3.corpus.json`);
* Navigate 6 targets, 14 settings.section allowlist, forbidden targets/URLs/IDs;
* ScheduleTimeline bounds, real calendar dates, spoofed serverVerified rejection,
  and fail-closed receipt provenance binding (cross-tenant/user/session/run);
* all 8 extended analytics nodes + OQ-6 extensions + NaN/Infinity/budget guards;
* PeriodicReport direct & indirect anti-nesting;
* deterministic history summarization, OQ-7 redaction, ui_selection, prompt
  instruction component, and BackendConfig OTAKUNEKO_GENUI_V3_ENABLED env parsing.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_core.contracts.context import InstructionComponentKind
from harness_core.contracts.events import EventDurability, EventEnvelope, EventType
from harness_core.contracts.execution import RunBudget, RunState, RunStatus
from harness_core.contracts.journal import JournalCommit
from harness_core.contracts.rich_output import RichErrorCode
from harness_core.contracts.rich_output_v3 import (
    GENUI_V3_SUPPORTED_SPEC_VERSIONS,
    RICH_V3_ANALYTICS_EXAMPLE_LINE,
    RICH_V3_COLLECTION_CATEGORIES,
    RICH_V3_INSTRUCTION_COMPONENT_ID,
    RICH_V3_MAX_LINE_BYTES,
    RICH_V3_NAVIGATE_EXAMPLE_LINE,
    RICH_V3_NAVIGATE_TARGETS,
    RICH_V3_NODE_TYPES,
    RICH_V3_OUTPUT_PREFIX,
    RICH_V3_PERIODIC_REPORT_FORBIDDEN_TYPES,
    RICH_V3_REDACTED_PLACEHOLDER,
    RICH_V3_SCHEDULE_EXAMPLE_LINE,
    RICH_V3_SETTINGS_SECTIONS,
    RICH_V3_SPEC_VERSION,
    build_rich_v3_instruction,
    encode_rich_v3_document,
    genui_v3_run_option_for,
    parse_rich_v3_lines,
    project_rich_v3_history_content,
    resolve_rich_v3_selection,
    rich_v3_instruction_component,
    summarize_rich_v3_block,
    supported_genui_v3_spec_version,
    validate_rich_v3_line,
    validate_rich_v3_root,
)
from harness_core.contracts.tools import (
    ToolErrorCategory,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.rich_content_v3_provenance import (
    ScheduleOperationReceipt,
    collect_schedule_receipts_from_journal,
    redact_personal_rich_v3_entry,
    verify_schedule_timeline_provenance,
    verify_v3_answer_schedule_provenance,
)

REPO_ROOT = Path(__file__).resolve().parents[4]
V3_SCHEMA_PATH = REPO_ROOT / "docs" / "contracts" / "rich-content-v3.schema.json"
V3_CORPUS_PATH = REPO_ROOT / "docs" / "contracts" / "rich-content-v3.corpus.json"
V2_SCHEMA_PATH = REPO_ROOT / "docs" / "contracts" / "rich-content-v2.schema.json"


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# 1. Schema & Corpus Parity
# ---------------------------------------------------------------------------


def test_v3_schema_matches_python_constants_and_v2_stays_frozen() -> None:
    v3_schema = _load_json(V3_SCHEMA_PATH)
    v2_schema = _load_json(V2_SCHEMA_PATH)

    # Frozen v2 remains specVersion 2 with [1, 2]
    assert v2_schema["protocol"]["specVersion"] == 2
    assert v2_schema["protocol"]["supportedSpecVersions"] == [1, 2]

    # v3 schema parity
    assert v3_schema["protocol"]["prefix"] == RICH_V3_OUTPUT_PREFIX
    assert v3_schema["protocol"]["specVersion"] == RICH_V3_SPEC_VERSION == 3
    assert tuple(v3_schema["protocol"]["supportedSpecVersions"]) == GENUI_V3_SUPPORTED_SPEC_VERSIONS
    assert v3_schema["protocol"]["instructionComponentId"] == RICH_V3_INSTRUCTION_COMPONENT_ID
    assert v3_schema["limits"]["lineBytes"] == RICH_V3_MAX_LINE_BYTES == 49152

    schema_node_types = {node["type"] for node in v3_schema["nodes"]}
    assert schema_node_types == RICH_V3_NODE_TYPES
    assert set(v3_schema["enums"]["navigateTargets"]) == RICH_V3_NAVIGATE_TARGETS
    assert set(v3_schema["enums"]["navigateSettingsSections"]) == RICH_V3_SETTINGS_SECTIONS
    assert len(RICH_V3_SETTINGS_SECTIONS) == 14
    assert set(v3_schema["enums"]["navigateCollectionCategories"]) == RICH_V3_COLLECTION_CATEGORIES
    assert (
        set(v3_schema["enums"]["periodicReportForbiddenTypes"])
        == RICH_V3_PERIODIC_REPORT_FORBIDDEN_TYPES
    )


def test_v3_differential_corpus_cases_all_match() -> None:
    corpus = _load_json(V3_CORPUS_PATH)
    cases = corpus["cases"]
    assert len(cases) >= 30

    for case in cases:
        name = case["name"]
        payload = case["payload"]
        expect = case["expect"]
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        line = RICH_V3_OUTPUT_PREFIX + encoded
        result = validate_rich_v3_line(line)
        if expect["ok"]:
            assert result.ok, f"case {name!r} failed unexpectedly: {result.error} ({result.reason})"
            if "root" in expect:
                assert result.document is not None
                assert result.document.root == expect["root"], f"case {name!r} root mismatch"
        else:
            assert not result.ok, f"case {name!r} succeeded unexpectedly"
            assert result.error is not None
            assert result.error.value == expect["error"], (
                f"case {name!r} expected error {expect['error']!r}, got {result.error.value!r}"
            )


# ---------------------------------------------------------------------------
# 2. Navigate allowlist & security invariants (OQ-3 / OQ-4)
# ---------------------------------------------------------------------------


def test_navigate_allows_all_6_targets_and_14_settings_sections() -> None:
    for section in sorted(RICH_V3_SETTINGS_SECTIONS):
        res = validate_rich_v3_root(
            {"type": "Navigate", "target": "settings", "params": {"section": section}}
        )
        assert res.ok, f"allowed section {section!r} rejected: {res.reason}"

    for category in sorted(RICH_V3_COLLECTION_CATEGORIES):
        res = validate_rich_v3_root(
            {"type": "Navigate", "target": "collection", "params": {"category": category}}
        )
        assert res.ok, f"allowed category {category!r} rejected: {res.reason}"

    for modal in ("searchWorks", "addWork", "addSchedule"):
        assert validate_rich_v3_root({"type": "Navigate", "target": modal}).ok
        assert validate_rich_v3_root({"type": "Navigate", "target": modal, "params": {}}).ok

    assert validate_rich_v3_root({"type": "Navigate", "target": "timeline"}).ok
    assert validate_rich_v3_root(
        {"type": "Navigate", "target": "timeline", "params": {"date": "1970-01-01"}}
    ).ok
    assert validate_rich_v3_root(
        {"type": "Navigate", "target": "timeline", "params": {"date": "2100-12-31"}}
    ).ok


@pytest.mark.parametrize(
    ("bad_node", "expected_code"),
    [
        # Generic id forbidden on Navigate (OQ-3)
        ({"type": "Navigate", "id": "nav_1", "target": "settings"}, RichErrorCode.FIELD_UNKNOWN),
        # Arbitrary URL / redirect / custom label forbidden
        (
            {"type": "Navigate", "target": "settings", "url": "https://example.com"},
            RichErrorCode.FIELD_UNKNOWN,
        ),
        (
            {"type": "Navigate", "target": "settings", "params": {"url": "javascript:alert(1)"}},
            RichErrorCode.FIELD_UNKNOWN,
        ),
        # Excluded destructive/credential/unavailable settings sections
        (
            {"type": "Navigate", "target": "settings", "params": {"section": "account.delete"}},
            RichErrorCode.FIELD_INVALID,
        ),
        (
            {"type": "Navigate", "target": "settings", "params": {"section": "account.clear_data"}},
            RichErrorCode.FIELD_INVALID,
        ),
        (
            {"type": "Navigate", "target": "settings", "params": {"section": "extensions.skills"}},
            RichErrorCode.FIELD_INVALID,
        ),
        (
            {"type": "Navigate", "target": "settings", "params": {"section": "data.storage"}},
            RichErrorCode.FIELD_INVALID,
        ),
        (
            {"type": "Navigate", "target": "settings", "params": {"section": "ai.models.provider"}},
            RichErrorCode.FIELD_INVALID,
        ),
        # Invalid targets
        ({"type": "Navigate", "target": "deleteAccount"}, RichErrorCode.FIELD_INVALID),
        ({"type": "Navigate", "target": "https://example.com"}, RichErrorCode.FIELD_INVALID),
        # Invalid dates (rollover / out-of-range)
        (
            {"type": "Navigate", "target": "timeline", "params": {"date": "2026-02-29"}},
            RichErrorCode.FIELD_INVALID,
        ),
        (
            {"type": "Navigate", "target": "timeline", "params": {"date": "1969-12-31"}},
            RichErrorCode.FIELD_INVALID,
        ),
        (
            {"type": "Navigate", "target": "timeline", "params": {"date": "2101-01-01"}},
            RichErrorCode.FIELD_INVALID,
        ),
        # Modal extra params
        (
            {"type": "Navigate", "target": "addSchedule", "params": {"date": "2026-12-26"}},
            RichErrorCode.FIELD_UNKNOWN,
        ),
        # Prototype pollution keys
        (
            {"type": "Navigate", "target": "settings", "__proto__": {"polluted": True}},
            RichErrorCode.FIELD_UNKNOWN,
        ),
        (
            {"type": "Navigate", "target": "settings", "params": {"constructor": "x"}},
            RichErrorCode.FIELD_UNKNOWN,
        ),
    ],
)
def test_navigate_rejects_forbidden_payloads(
    bad_node: dict[str, Any], expected_code: RichErrorCode
) -> None:
    result = validate_rich_v3_root(bad_node)
    assert not result.ok
    assert result.error is expected_code


# ---------------------------------------------------------------------------
# 3. ScheduleTimeline bounds & fail-closed provenance receipt binding
# ---------------------------------------------------------------------------


def test_schedule_timeline_enforces_day_item_and_duration_budgets() -> None:
    # 15 days -> limit_exceeded
    too_many_days = {
        "type": "ScheduleTimeline",
        "provenance": "plan_preview",
        "days": [{"date": f"2026-12-{day:02d}", "items": []} for day in range(1, 16)],
    }
    res = validate_rich_v3_root(too_many_days)
    assert not res.ok and res.error is RichErrorCode.LIMIT_EXCEEDED

    # 21 items in a single day -> limit_exceeded
    too_many_in_day = {
        "type": "ScheduleTimeline",
        "provenance": "plan_preview",
        "days": [
            {
                "date": "2026-12-26",
                "items": [{"title": f"项 {i}"} for i in range(21)],
            }
        ],
    }
    res = validate_rich_v3_root(too_many_in_day)
    assert not res.ok and res.error is RichErrorCode.LIMIT_EXCEEDED

    # 61 total items across 4 days (16+15+15+15) -> limit_exceeded
    too_many_total = {
        "type": "ScheduleTimeline",
        "provenance": "plan_preview",
        "days": [
            {
                "date": f"2026-12-{20 + idx:02d}",
                "items": [{"title": f"项 {idx}-{i}"} for i in range(count)],
            }
            for idx, count in enumerate((16, 15, 15, 15))
        ],
    }
    res = validate_rich_v3_root(too_many_total)
    assert not res.ok and res.error is RichErrorCode.LIMIT_EXCEEDED

    # durationMinutes bounds (1..1440)
    bad_duration = {
        "type": "ScheduleTimeline",
        "provenance": "plan_preview",
        "days": [{"date": "2026-12-26", "items": [{"title": "测试", "durationMinutes": 1441}]}],
    }
    res = validate_rich_v3_root(bad_duration)
    assert not res.ok and res.error is RichErrorCode.FIELD_INVALID


def test_schedule_provenance_verifier_is_fail_closed_and_scope_bound() -> None:
    committed_node: dict[str, Any] = {
        "type": "ScheduleTimeline",
        "title": "已安排日程",
        "provenance": "committed",
        "days": [
            {
                "date": "2026-12-26",
                "items": [
                    {"id": "s-1", "title": "芙莉莲", "status": "confirmed"},
                    {"id": "s-2", "title": "迷宫饭", "status": "confirmed"},
                ],
            }
        ],
    }

    # 1. No receipt -> fail-closed downgrade to plan_preview, items confirmed -> unconfirmed
    no_receipt = verify_schedule_timeline_provenance(
        committed_node,
        expected_tenant_id="tenant-a",
        expected_user_id="user-1",
        expected_session_id="sess-1",
        expected_run_id="run-1",
        receipts=(),
    )
    assert no_receipt.effective_provenance == "plan_preview"
    assert no_receipt.server_verified is False
    assert no_receipt.downgraded is True
    assert all(item["status"] == "unconfirmed" for item in no_receipt.node["days"][0]["items"])

    # 2. Cross-tenant / cross-user / cross-session / cross-run receipts are REJECTED
    wrong_receipts = (
        ScheduleOperationReceipt(
            operation_id="op-tenant",
            kind="committed",
            tenant_id="tenant-OTHER",
            user_id="user-1",
            session_id="sess-1",
            run_id="run-1",
            recorded_at="2026-12-28T07:00:00Z",
        ),
        ScheduleOperationReceipt(
            operation_id="op-user",
            kind="committed",
            tenant_id="tenant-a",
            user_id="user-OTHER",
            session_id="sess-1",
            run_id="run-1",
            recorded_at="2026-12-28T07:00:00Z",
        ),
        ScheduleOperationReceipt(
            operation_id="op-session",
            kind="committed",
            tenant_id="tenant-a",
            user_id="user-1",
            session_id="sess-OTHER",
            run_id="run-1",
            recorded_at="2026-12-28T07:00:00Z",
        ),
        ScheduleOperationReceipt(
            operation_id="op-run",
            kind="committed",
            tenant_id="tenant-a",
            user_id="user-1",
            session_id="sess-1",
            run_id="run-OTHER",
            recorded_at="2026-12-28T07:00:00Z",
        ),
        # Query receipt cannot verify committed!
        ScheduleOperationReceipt(
            operation_id="op-query",
            kind="queried",
            tenant_id="tenant-a",
            user_id="user-1",
            session_id="sess-1",
            run_id="run-1",
            recorded_at="2026-12-28T07:00:00Z",
        ),
    )
    cross_scope = verify_schedule_timeline_provenance(
        committed_node,
        expected_tenant_id="tenant-a",
        expected_user_id="user-1",
        expected_session_id="sess-1",
        expected_run_id="run-1",
        receipts=wrong_receipts,
    )
    assert cross_scope.effective_provenance == "plan_preview"
    assert cross_scope.server_verified is False
    assert cross_scope.downgraded is True

    # 3. Exact matching committed receipt with partial-success item reconciliation
    valid_receipt = ScheduleOperationReceipt(
        operation_id="op-valid-1",
        kind="committed",
        tenant_id="tenant-a",
        user_id="user-1",
        session_id="sess-1",
        run_id="run-1",
        recorded_at="2026-12-28T07:05:00Z",
        committed_item_ids=frozenset({"s-1"}),
        failed_item_ids=frozenset({"s-2"}),
    )
    verified = verify_schedule_timeline_provenance(
        committed_node,
        expected_tenant_id="tenant-a",
        expected_user_id="user-1",
        expected_session_id="sess-1",
        expected_run_id="run-1",
        receipts=(valid_receipt,),
    )
    assert verified.effective_provenance == "committed"
    assert verified.server_verified is True
    assert verified.downgraded is False
    assert verified.verified_operation_ids == ("op-valid-1",)
    items = verified.node["days"][0]["items"]
    assert items[0]["status"] == "confirmed"
    assert items[1]["status"] == "failed"

    # 4. Queried provenance uses server timestamp ONLY and strips untrusted model queriedAt
    queried_node = {
        "type": "ScheduleTimeline",
        "provenance": "queried",
        "queriedAt": "FAKE-MODEL-TIME",
        "days": [{"date": "2026-12-26", "items": [{"title": "芙莉莲", "status": "confirmed"}]}],
    }
    queried_ok = verify_schedule_timeline_provenance(
        queried_node,
        expected_tenant_id="tenant-a",
        expected_user_id="user-1",
        expected_session_id="sess-1",
        expected_run_id="run-1",
        receipts=(
            ScheduleOperationReceipt(
                operation_id="op-q-1",
                kind="queried",
                tenant_id="tenant-a",
                user_id="user-1",
                session_id="sess-1",
                run_id="run-1",
                recorded_at="2026-12-28T07:10:00Z",
            ),
        ),
    )
    assert queried_ok.effective_provenance == "queried"
    assert queried_ok.server_verified is True
    assert queried_ok.queried_at == "2026-12-28T07:10:00Z"
    assert queried_ok.node["queriedAt"] == "2026-12-28T07:10:00Z"
    assert queried_ok.node["days"][0]["items"][0]["status"] == "unconfirmed"

    # 5. Model-supplied serverVerified raises ValueError
    with pytest.raises(ValueError, match="serverVerified"):
        verify_schedule_timeline_provenance(
            {**committed_node, "serverVerified": True},
            expected_tenant_id="tenant-a",
            expected_user_id="user-1",
            expected_session_id="sess-1",
            expected_run_id="run-1",
            receipts=(valid_receipt,),
        )


def test_collect_schedule_receipts_from_journal_enforces_identity_and_status() -> None:
    journal = InMemoryRunJournal()
    run_id = "run-sched-1"
    state = RunState(
        run_id=run_id,
        state_version=1,
        status=RunStatus.RUNNING,
        budget_snapshot=RunBudget(max_model_calls=4, max_steps=8, max_tool_calls=8),
        last_durable_sequence=2,
        policy_version="policy-1",
        created_at="2026-12-28T07:00:00Z",
        updated_at="2026-12-28T07:20:00Z",
    )
    succeeded_inv = ToolInvocation(
        invocation_id="inv-commit-1",
        run_id=run_id,
        step_id="step-1",
        model_call_id="mc-1",
        capability_id="otakuneko.personal_schedule_create",
        capability_version="1.0.0",
        action_id="personal.schedule.write",
        arguments={"title": "葬送的芙莉莲"},
        trusted_principal_id="user-1",
        trusted_tenant_id="tenant-a",
        trusted_scopes=frozenset({"personal.schedule.write"}),
        idempotency_key="idem-commit-1",
    )
    succeeded_res = ToolResult(
        invocation_id="inv-commit-1",
        status=ToolStatus.SUCCEEDED,
        output={"schedule_id": "sched-99", "title": "葬送的芙莉莲"},
    )
    failed_inv = ToolInvocation(
        invocation_id="inv-failed-2",
        run_id=run_id,
        step_id="step-2",
        model_call_id="mc-1",
        capability_id="otakuneko.personal_schedule_create",
        capability_version="1.0.0",
        action_id="personal.schedule.write",
        arguments={"title": "失败条目"},
        trusted_principal_id="user-1",
        trusted_tenant_id="tenant-a",
        trusted_scopes=frozenset({"personal.schedule.write"}),
        idempotency_key="idem-failed-2",
    )
    failed_res = ToolResult(
        invocation_id="inv-failed-2",
        status=ToolStatus.FAILED,
        output=None,
        error_category=ToolErrorCategory.INTERNAL,
        error_code="schedule_write_failed",
    )
    commit = JournalCommit(
        run_id=run_id,
        expected_state_version=0,
        new_state=state,
        events=(
            EventEnvelope(
                event_id="evt-1",
                run_id=run_id,
                sequence=1,
                occurred_at="2026-12-28T07:20:00Z",
                event_type=EventType.TOOL_COMPLETED,
                payload_type="tool.completed",
                durability=EventDurability.DURABLE_FACT,
                invocation_id="inv-commit-1",
                payload={"invocation_id": "inv-commit-1"},
            ),
            EventEnvelope(
                event_id="evt-2",
                run_id=run_id,
                sequence=2,
                occurred_at="2026-12-28T07:21:00Z",
                event_type=EventType.TOOL_COMPLETED,
                payload_type="tool.completed",
                durability=EventDurability.DURABLE_FACT,
                invocation_id="inv-failed-2",
                payload={"invocation_id": "inv-failed-2"},
            ),
        ),
        invocation_intents=(succeeded_inv, failed_inv),
        invocation_results=(succeeded_res, failed_res),
    )
    asyncio.run(journal.commit(commit))

    receipts = asyncio.run(
        collect_schedule_receipts_from_journal(
            journal,
            tenant_id="tenant-a",
            user_id="user-1",
            session_id="sess-1",
            run_id=run_id,
        )
    )
    assert len(receipts) == 1
    assert receipts[0].operation_id == "idem-commit-1"
    assert receipts[0].kind == "committed"
    assert "sched-99" in receipts[0].committed_item_ids
    assert "葬送的芙莉莲" in receipts[0].committed_titles

    # Wrong user gets empty receipts (fail-closed)
    wrong_user = asyncio.run(
        collect_schedule_receipts_from_journal(
            journal,
            tenant_id="tenant-a",
            user_id="user-other",
            session_id="sess-1",
            run_id=run_id,
        )
    )
    assert wrong_user == ()

    # Answer-level walk finds ScheduleTimeline nested inside Stack
    answer = encode_rich_v3_document(
        {
            "type": "Stack",
            "children": [
                {
                    "type": "ScheduleTimeline",
                    "provenance": "committed",
                    "days": [
                        {
                            "date": "2026-12-26",
                            "items": [
                                {"id": "sched-99", "title": "葬送的芙莉莲", "status": "confirmed"}
                            ],
                        }
                    ],
                }
            ],
        }
    )
    verified_blocks = verify_v3_answer_schedule_provenance(
        answer,
        expected_tenant_id="tenant-a",
        expected_user_id="user-1",
        expected_session_id="sess-1",
        expected_run_id=run_id,
        receipts=receipts,
    )
    assert len(verified_blocks) == 1
    assert verified_blocks[0].verification.server_verified is True
    assert verified_blocks[0].verification.effective_provenance == "committed"


# ---------------------------------------------------------------------------
# 4. Analytics NaN / Infinity / Oversize / Node-count & Budget Guards
# ---------------------------------------------------------------------------


def test_v3_rejects_nan_infinity_oversize_and_node_limit() -> None:
    # Raw JSON NaN / Infinity rejected as json_invalid
    nan_line = (
        RICH_V3_OUTPUT_PREFIX
        + '{"specVersion":3,"root":{"type":"ScatterChart","xLabel":"X","yLabel":"Y",'
        + '"series":[{"key":"s1","label":"S1","points":[{"x":NaN,"y":1}]}]}}'
    )
    res_nan = validate_rich_v3_line(nan_line)
    assert not res_nan.ok and res_nan.error is RichErrorCode.INVALID_JSON

    inf_line = (
        RICH_V3_OUTPUT_PREFIX
        + '{"specVersion":3,"root":{"type":"TagCloud","tags":[{"label":"科幻","weight":Infinity}]}}'
    )
    res_inf = validate_rich_v3_line(inf_line)
    assert not res_inf.ok and res_inf.error is RichErrorCode.INVALID_JSON

    # Python float NaN rejected as field_invalid
    py_nan = validate_rich_v3_root(
        {
            "type": "ScatterChart",
            "xLabel": "X",
            "yLabel": "Y",
            "series": [{"key": "s1", "label": "S1", "points": [{"x": float("nan"), "y": 1}]}],
        }
    )
    assert not py_nan.ok and py_nan.error is RichErrorCode.FIELD_INVALID

    # ScatterChart > 200 total points rejected as limit_exceeded
    too_many_scatter = {
        "type": "ScatterChart",
        "xLabel": "X",
        "yLabel": "Y",
        "series": [
            {
                "key": f"s{s}",
                "label": f"S{s}",
                "points": [{"x": i, "y": i} for i in range(70)],
            }
            for s in range(3)
        ],
    }
    res_scatter = validate_rich_v3_root(too_many_scatter)
    assert not res_scatter.ok and res_scatter.error is RichErrorCode.LIMIT_EXCEEDED

    # Line exceeding 48 KiB rejected as limit_exceeded
    huge_line = (
        RICH_V3_OUTPUT_PREFIX
        + '{"specVersion":3,"root":{"type":"Text","text":"'
        + ("a" * 50000)
        + '"}}'
    )
    res_huge = validate_rich_v3_line(huge_line)
    assert not res_huge.ok and res_huge.error is RichErrorCode.LIMIT_EXCEEDED

    # Node count > 80 rejected as limit_exceeded (1 root Stack + 8 Stacks * 10 Text = 89 nodes)
    many_nodes = {
        "type": "Stack",
        "children": [
            {
                "type": "Stack",
                "children": [{"type": "Text", "text": f"n{i}-{j}"} for j in range(10)],
            }
            for i in range(8)
        ],
    }
    res_nodes = validate_rich_v3_root(many_nodes)
    assert not res_nodes.ok and res_nodes.error is RichErrorCode.LIMIT_EXCEEDED


# ---------------------------------------------------------------------------
# 5. History summarization, OQ-7 redaction, ui_selection & Prompt instructions
# ---------------------------------------------------------------------------


def test_v3_history_projection_and_oq7_redaction() -> None:
    nav_line = RICH_V3_NAVIGATE_EXAMPLE_LINE
    sched_line = RICH_V3_SCHEDULE_EXAMPLE_LINE
    area_line = RICH_V3_ANALYTICS_EXAMPLE_LINE
    answer = (
        f"以下是你的安排与趋势：\n{nav_line}\n{sched_line}\n{area_line}\n"
        f"```json\n{sched_line}\n```\n继续聊聊。"
    )

    # Summarizer replaces v3 lines outside fences, keeps prose & fenced block intact
    projected = project_rich_v3_history_content(answer)
    assert "Navigate(timeline:date=2026-12-26)" in projected
    assert "ScheduleTimeline《本周末观影安排》(plan_preview，1 天/1 项)" in projected
    assert "AreaChart《季度观看趋势》(动画)" in projected
    assert "以下是你的安排与趋势：" in projected
    assert "继续聊聊。" in projected
    # Fenced line stays untouched inside code fence
    assert f"```json\n{sched_line}\n```" in projected

    # OQ-7 personal-data redaction replaces personal ScheduleTimeline & AreaChart
    # while leaving stateless Navigate untouched (when default personal filter is used)
    redacted = redact_personal_rich_v3_entry(answer)
    assert redacted.redacted_blocks == 2
    assert "葬送的芙莉莲" not in redacted.content.split("```json")[0]
    assert RICH_V3_REDACTED_PLACEHOLDER in redacted.content
    assert nav_line in redacted.content
    # History projection after redaction contains zero cleared personal titles!
    projected_after = project_rich_v3_history_content(redacted.content.split("```json")[0])
    assert "葬送的芙莉莲" not in projected_after
    assert RICH_V3_REDACTED_PLACEHOLDER in projected_after


def test_v3_instruction_component_and_examples_are_valid() -> None:
    component = rich_v3_instruction_component()
    assert component.component_id == RICH_V3_INSTRUCTION_COMPONENT_ID
    assert component.version == "3"
    assert component.kind is InstructionComponentKind.EXTENSION_PROTOCOL
    text = build_rich_v3_instruction()
    assert component.content == text
    assert ":::otaku-ui-v2" not in text
    for rule in (
        "自动决策",
        "MediaItem 必填",
        "tmdb_search",
        "输出前自检",
        "source_name",
        "tags",
        "bins",
        "dimensions",
        "values",
        "completed",
        "xLabel",
        "yLabel",
        "metrics",
        "delta",
        "DataTable 仅允许 title?/columns/rows",
        "KnowledgeCard.source≤24",
    ):
        assert rule in text
    lines = [line for line in text.splitlines() if line.startswith(RICH_V3_OUTPUT_PREFIX)]
    assert len(lines) == 5
    for line in lines:
        assert validate_rich_v3_line(line).ok
    for node in ("MediaCollection", "MediaDetail"):
        assert any(f'"type":"{node}"' in line for line in lines)
    assert RICH_V3_OUTPUT_PREFIX in text
    assert "Navigate" in text
    assert "ScheduleTimeline" in text
    assert "serverVerified" in text
    assert "committed" in text
    assert "PeriodicReport" in text
    assert "null" in text

    for example_line in (
        RICH_V3_NAVIGATE_EXAMPLE_LINE,
        RICH_V3_SCHEDULE_EXAMPLE_LINE,
        RICH_V3_ANALYTICS_EXAMPLE_LINE,
    ):
        res = validate_rich_v3_line(example_line)
        assert res.ok, f"instruction example invalid: {res.error} ({res.reason})"


def test_v3_instruction_documented_node_samples_validate() -> None:
    samples = [
        {
            "type": "Stats",
            "title": "追番统计",
            "source": "本地记录",
            "dateRange": "2026",
            "items": [{"label": "已完成", "value": 12, "unit": "部", "delta": "+2"}],
        },
        {
            "type": "TagCloud",
            "title": "常用标签",
            "source": "Bangumi",
            "tags": [{"label": "奇幻", "weight": 8}, {"label": "冒险", "weight": 5}],
        },
        {
            "type": "RatingDistribution",
            "title": "评分分布",
            "source": "Bangumi",
            "bins": [
                {"range": "8-9", "min": 8, "max": 9, "count": 120},
                {"range": "9-10", "min": 9, "max": 10, "count": 80},
            ],
        },
        {
            "type": "RadarChart",
            "title": "维度评分",
            "source": "抽样评价",
            "max": 10,
            "dimensions": [
                {"key": "art", "label": "作画"},
                {"key": "music", "label": "音乐"},
                {"key": "plot", "label": "剧情"},
            ],
            "series": [
                {"key": "score", "label": "评分", "values": {"art": 9.5, "music": 9.0, "plot": 8.5}}
            ],
        },
        {
            "type": "WatchProgressBar",
            "label": "葬送的芙莉莲",
            "completed": 12,
            "total": 28,
            "source": "本地进度",
        },
        {
            "type": "ScatterChart",
            "xLabel": "集数",
            "yLabel": "评分",
            "xUnit": "集",
            "yUnit": "分",
            "source": "Bangumi",
            "series": [
                {"key": "s1", "label": "系列", "points": [{"x": 28, "y": 9.0, "label": "芙莉莲"}]}
            ],
        },
        {
            "type": "CalendarHeatmap",
            "title": "观看热力",
            "source": "本地记录",
            "days": [
                {"date": "2026-12-26", "count": 2},
                {"date": "2026-12-27", "count": None},
            ],
        },
        {
            "type": "PeriodicReport",
            "period": "month",
            "title": "12 月观影报告",
            "dateRange": "2026-12",
            "source": "本地记录",
            "summary": "本月节奏平稳。",
            "metrics": [{"label": "集数", "value": 18, "unit": "集", "delta": "+4"}],
            "missingRanges": ["2026-12-01..2026-12-03"],
            "children": [
                {"type": "TagCloud", "tags": [{"label": "治愈", "weight": 6}]},
            ],
        },
    ]
    for sample in samples:
        line = encode_rich_v3_document(sample)
        result = validate_rich_v3_line(line)
        assert result.ok, f"{sample['type']} rejected: {result.error} ({result.reason})"

    invalid_datatable = encode_rich_v3_document(
        {
            "type": "DataTable",
            "source": "Bangumi",
            "columns": [{"key": "k", "label": "列"}],
            "rows": [{"cells": ["值"]}],
        }
    )
    assert not validate_rich_v3_line(invalid_datatable).ok


def test_v3_ui_selection_and_negotiation_helpers() -> None:
    line = encode_rich_v3_document(
        {
            "type": "Stack",
            "children": [
                {
                    "type": "ChoiceGroup",
                    "id": "mood",
                    "label": "观影氛围",
                    "multiple": False,
                    "options": [
                        {"value": "chill", "label": "轻松日常"},
                        {"value": "epic", "label": "史诗科幻"},
                    ],
                },
                {
                    "type": "Button",
                    "label": "加入输入框",
                    "action": "addSelectionToComposer",
                    "sources": ["mood"],
                },
            ],
        }
    )
    parsed = parse_rich_v3_lines(f"选一个氛围：\n{line}")
    assert len(parsed.blocks) == 1
    snapshot = resolve_rich_v3_selection(
        f"选一个氛围：\n{line}",
        block_index=0,
        control_id="mood",
        values=["epic"],
    )
    assert snapshot.title == "观影氛围"
    assert snapshot.subtitle == "史诗科幻"
    assert summarize_rich_v3_block(parsed.blocks[0].document.root).startswith("[富内容：")

    # Negotiation helpers
    assert supported_genui_v3_spec_version({}) is None
    assert supported_genui_v3_spec_version({"genui": {"spec_version": 1}}) == 1
    assert supported_genui_v3_spec_version({"genui": {"spec_version": 2}}) == 2
    assert supported_genui_v3_spec_version({"genui": {"spec_version": 3}}) == 3
    assert genui_v3_run_option_for(3) == {"genui": {"spec_version": 3}}
    with pytest.raises(ValueError):
        genui_v3_run_option_for(4)
    with pytest.raises(ValueError):
        supported_genui_v3_spec_version({"genui": {"spec_version": 4}})


def test_backend_config_genui_v3_kill_switch_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("OTAKUNEKO_DB_BACKEND", "sqlite")
    monkeypatch.setenv("OTAKUNEKO_SQLITE_PATH", str(tmp_path / "business.sqlite3"))
    monkeypatch.delenv("OTAKUNEKO_GENUI_ENABLED", raising=False)
    monkeypatch.delenv("OTAKUNEKO_GENUI_V3_ENABLED", raising=False)

    # Default: both v1/v2 and v3 enabled
    cfg_default = BackendConfig.from_env()
    assert cfg_default.genui_enabled is True
    assert cfg_default.genui_v3_enabled is True

    # Independent v3 kill-switch: v1/v2 stay on, v3 off
    monkeypatch.setenv("OTAKUNEKO_GENUI_V3_ENABLED", "false")
    cfg_v3_off = BackendConfig.from_env()
    assert cfg_v3_off.genui_enabled is True
    assert cfg_v3_off.genui_v3_enabled is False

    # Master switch off forces v3 off even if v3 env is true
    monkeypatch.setenv("OTAKUNEKO_GENUI_ENABLED", "false")
    monkeypatch.setenv("OTAKUNEKO_GENUI_V3_ENABLED", "true")
    cfg_all_off = BackendConfig.from_env()
    assert cfg_all_off.genui_enabled is False
    assert cfg_all_off.genui_v3_enabled is False
