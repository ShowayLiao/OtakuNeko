"""Static conformance checks for accepted W0–W4 v2 contract fixtures.

These tests validate the frozen examples; they do not claim that Runtime v2 is
implemented.
"""

from __future__ import annotations

import json
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "contracts"


def _load(name: str) -> dict[str, object]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_runtime_fixture_separates_loop_cursor_from_journal_sequence() -> None:
    fixture = _load("runtime_loop_v2.json")
    assert fixture["contract_version"] == "2.1"

    facts = fixture["accepted_facts"]
    sequences = [fact["fact_sequence"] for fact in facts]
    assert sequences == sorted(set(sequences))

    transition = fixture["transition"]
    assert transition["consumed_fact_sequences"] == sequences
    assert transition["last_consumed_loop_fact_sequence"] == sequences[-1]
    assert (
        transition["last_consumed_loop_fact_sequence"] != fixture["journal_last_durable_sequence"]
    )
    assert {
        "run_state",
        "loop_state",
        "consumed_fact_cursor",
        "budget_reservations",
        "intents",
        "durable_event",
    } <= set(transition["atomic_commit_fields"])


def test_model_completion_is_the_only_terminal_decision_evidence() -> None:
    rules = _load("runtime_loop_v2.json")["model_termination"]
    assert rules["text_delta_is_terminal"] is False
    assert rules["final_requires_model_completed"] is True
    assert rules["decision_shapes"]["final"]["proposal_count"] == 0
    assert rules["decision_shapes"]["invoke"]["minimum_proposals"] == 1
    assert rules["same_call_final_after_proposal"] == "model_protocol_conflict"
    assert rules["stream_failure_is_success"] is False


def test_model_stream_separates_internal_facts_from_safe_public_projection() -> None:
    stream = _load("runtime_loop_v2.json")["model_stream"]
    assert stream["internal_facts"] == [
        "ModelStreamOpened",
        "ProviderToolBlockFinalityUnsupported",
        "ModelTextDelta",
        "ModelToolCallChunk",
        "ModelToolCallBlockClosed",
        "ToolProposalReady",
        "ModelCompleted",
        "ModelStreamFailed",
    ]
    assert stream["chat_completions_tool_finality"] == "response_end"
    assert stream["max_sse_data_frame_bytes"] == 1_048_576
    assert stream["max_stream_buffer_bytes"] == 1_048_576
    assert stream["max_stream_frames"] == 4096
    assert stream["max_tool_proposals_per_response"] == 64
    assert stream["max_public_text_delta_bytes"] == 4096
    assert stream["progress_queue_capacity"] == 32
    assert stream["progress_queue_full_policy"] == "drop_oldest_queued_text_delta"
    assert stream["runtime_terminal_fact"] == "ModelCompleted"
    assert stream["safe_error_codes"] == [
        "model_error",
        "provider_error",
        "provider_request_failed",
        "provider_authentication_failed",
        "provider_rate_limited",
        "provider_timeout",
        "provider_transport_error",
        "provider_unavailable",
        "provider_protocol_error",
        "context_length_exceeded",
    ]
    assert stream["provider_http_status_range"] == [400, 599]
    assert stream["runtime_dispatch_before_model_completed"] is False
    assert stream["public_event_kinds"] == ["text_delta", "completed", "failed"]
    assert stream["public_tool_arguments"] is False
    assert stream["public_reasoning"] is False
    assert stream["public_provider_payload"] is False
    assert stream["public_disconnect_cancels_run"] is False


def test_tool_scheduler_fixture_freezes_trusted_scope_and_fifo_semantics() -> None:
    scheduler = _load("runtime_loop_v2.json")["tool_scheduler"]
    assert scheduler["owner"] == "one_agent_runtime_instance"
    assert scheduler["shared_across_runs_and_sessions"] is True
    assert scheduler["scope_key_source"] == "trusted_execution_context"
    assert scheduler["scope_key_fields"] == ["tenant_id", "scheduler_scope_key"]
    assert scheduler["missing_scope_behavior"] == "global_exclusive_barrier"
    assert scheduler["checkpoint_scope_field"] == "scheduler_scope_key"
    assert scheduler["checkpoint_scope_resume_policy"] == "same_key_or_global_exclusive"
    assert scheduler["shared_lease_eligibility"] == ["READ", "PARALLEL_SAFE"]
    assert scheduler["global_active_tool_limit"] == 4
    assert scheduler["approval_wait_holds_lease"] is False
    assert scheduler["executor_revalidates_authorization_after_lease"] is True
    assert scheduler["queued_cancellation_calls_adapter"] is False
    assert scheduler["queued_cancellation_increments_used_tool_calls"] is False
    assert scheduler["queue_persisted"] is False
    assert scheduler["runtime_result_commit_order"] == "serialized"
    assert scheduler["loop_and_context_result_order"] == "model_call_proposal_invocation"
    assert scheduler["read_results_may_complete_out_of_order"] is True


def test_proposal_digest_precedes_executor_schema_defaults() -> None:
    proposal = _load("runtime_loop_v2.json")["proposal_normalization"]
    assert proposal["adapter_parsed_arguments"] == {"query": "science fiction"}
    assert proposal["executor_normalized_arguments"] == {
        "query": "science fiction",
        "limit": 10,
    }
    assert proposal["proposal_digest_basis"] != proposal["invocation_digest_basis"]
    assert proposal["stable_proposal_key"] == ["model_call_id", "proposal_index"]
    assert proposal["same_key_different_digest"] == "reject_without_second_dispatch"


def test_retry_classes_have_explicit_budget_error_and_replay_rules() -> None:
    cases = _load("runtime_loop_v2.json")["retry_matrix"]
    by_kind = {case["kind"]: case for case in cases}
    assert {
        "duplicate_request",
        "process_recovery",
        "logical_continue",
        "model_request_retry",
        "readonly_tool_retry",
        "unknown_write",
        "provider_adapter_retry",
    } <= set(by_kind)

    for case in cases:
        assert case["budget_accounting"]
        assert case["error_code"]
        assert case["replay_rule"]

    assert by_kind["model_request_retry"]["automatic_retry"] is False
    assert by_kind["unknown_write"]["blind_retry"] is False


def test_missing_provider_usage_stays_unknown_and_estimates_remain_separate() -> None:
    ledger = _load("runtime_loop_v2.json")["missing_usage_example"]
    assert ledger["reported_usage"] == {"input_tokens": None, "output_tokens": None}
    assert ledger["estimated_unknown_input_tokens"] > 0
    assert ledger["estimated_unknown_output_tokens"] > 0
    assert ledger["admission_formula"] == "actual_known + estimated_unknown + reserved"
    assert ledger["over_budget_action"] == "record_actual_and_block_future_model_calls"


def test_budget_fixture_versions_cumulative_usage_and_preserves_legacy_payloads() -> None:
    budget = _load("runtime_loop_v2.json")["budget_ledger"]
    assert budget["implementation_status"] == "implemented_batch205"
    assert budget["schema_version"] == "2.0"
    assert budget["known_usage_fields"] == ["used_input_tokens", "used_output_tokens"]
    assert budget["estimated_unknown_fields"] == [
        "estimated_unknown_input_tokens",
        "estimated_unknown_output_tokens",
    ]
    assert budget["reserved_fields"] == ["reserved_input_tokens", "reserved_output_tokens"]
    assert budget["estimator_version_field"] == "reserved_token_estimator_version"
    assert budget["unknown_settlement"] == "move_reservation_to_estimated_unknown"
    assert budget["overage_rule"] == "record_actual_and_block_future_model_calls"
    assert budget["legacy_checkpoint_version"] == "1.0"
    assert budget["new_checkpoint_version"] == "2.3"


def test_observation_digest_covers_the_persisted_projection() -> None:
    observation = _load("runtime_loop_v2.json")["observation"]
    assert observation["implementation_status"] == "implemented_batch204"
    assert observation["projection_version"] == "observation-projection-v2"
    assert observation["digest_scope"] == "complete_safe_observation_without_digest"
    assert observation["result_version_field"] == "output_projection_version"
    assert observation["result_digest_scope"] == "projected_output"
    assert observation["observation_digest_field"] == "observation_digest"
    assert observation["legacy_missing_version"] == "preserve_v1_projection_and_digest"
    assert observation["raw_output_validation"] == [
        "capability_output_schema",
        "capability_output_bounds",
    ]
    assert observation["projection"] == "recursive_sensitive_key_removal_only"
    assert observation["post_projection_size_limit"] == "MAX_TOOL_OUTPUT_BYTES"
    assert observation["post_projection_schema_rule"] == "do_not_revalidate_capability_schema"
    assert observation["truncates_output"] is False
    assert observation["journal_before_loop"] is True
    assert observation["replay_rule"] == "reuse_stored_projection"
    assert observation["sensitive_key_filter"] == {
        "scope": "recursive_key_names",
        "case_sensitive": False,
        "scans_arbitrary_text": False,
    }


def test_legacy_checkpoint_and_journal_have_non_destructive_recovery_rules() -> None:
    migration = _load("runtime_loop_v2.json")["migration"]
    assert migration["legacy"]["checkpoint_version"] == "1.0"
    assert migration["legacy"]["journal_schemas"] == [3, 4]
    assert migration["v2"]["checkpoint_version"] == "2.3"
    assert migration["v2"]["journal_schema"] == 6
    assert migration["database_upgrade"] == "additive_preserve_existing_facts"
    assert migration["incompatible_legacy_run"] == "refuse_and_preserve_pending_reconciliation"


def test_session_admission_fixture_preserves_phase_and_history_references() -> None:
    fixture = _load("session_admission_v2.json")
    admission = fixture["admission_record"]
    assert fixture["contract_version"] == "2.0"
    assert fixture["implementation_status"] == "implemented_batch202"
    assert fixture["journal_schema"] == 5
    assert fixture["phase_storage_table"] == "session_admissions_v2"
    assert admission["schema_version"] == "2.0"
    assert admission["phase"] == "user_recorded"
    assert admission["user_entry_id"].endswith(":user")
    assert admission["history_snapshot"]["includes_current_user_entry"] is False
    assert "raw_input" not in admission
    assert admission["request_digest"]
    assert set(fixture["phase_rules"]) == {
        "reserved",
        "user_recorded",
        "run_created",
        "admission_failed",
    }
