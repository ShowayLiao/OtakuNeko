from __future__ import annotations

import pytest

from harness_adapters.business.definitions import (
    CAPABILITIES_BY_ID,
    WIRE_INPUT_SCHEMAS_BY_CAPABILITY,
)
from harness_adapters.business.identity_mapping import (
    MCPIdentityMappingError,
    map_invocation_identity,
)
from harness_adapters.personal_definitions import (
    PERSONAL_MCP_CAPABILITIES,
    PERSONAL_READ_CAPABILITIES,
    PERSONAL_WRITE_CAPABILITIES,
)
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import ToolInvocation
from harness_core.policy.digests import normalize_arguments
from harness_core.tools.validation import validate_arguments


def test_media_search_schema_exposes_bounded_cursor() -> None:
    capability_id = "otakuneko.media_search"
    core_cursor = CAPABILITIES_BY_ID[capability_id].input_schema["properties"]["cursor"]
    wire_cursor = WIRE_INPUT_SCHEMAS_BY_CAPABILITY[capability_id]["properties"]["cursor"]

    assert dict(core_cursor) == {"type": "string", "maxLength": 512}
    assert wire_cursor["default"] is None
    assert tuple(option["type"] for option in wire_cursor["anyOf"]) == ("string", "null")
    assert wire_cursor["anyOf"][0]["maxLength"] == 512


def test_business_capability_schemas_are_supported_by_harness_core() -> None:
    examples = {
        "otakuneko.media_search": {"query": "anime"},
        "otakuneko.media_get_detail": {"media_id": "media-1"},
        "otakuneko.media_get_relations": {"media_id": "media-1"},
        "otakuneko.media_get_broadcasts": {"media_id": "media-1"},
        "otakuneko.library_list": {},
        "otakuneko.library_query": {},
        "otakuneko.library_stats": {},
        "otakuneko.library_history": {},
        "otakuneko.media_batch_get": {"media_ids": ["media-1"]},
        "otakuneko.progress_get": {"media_id": "media-1"},
        "otakuneko.library_sync_preview": {"request_key": "preview-1"},
        "otakuneko.library_sync_apply": {
            "preview_id": "preview-1",
            "plan_digest": "digest-1",
            "request_key": "apply-1",
        },
        "otakuneko.library_add": {"media_id": "media-1", "request_key": "add-1"},
        "otakuneko.library_collect": {
            "provider": "fake",
            "entity_type": "subject",
            "external_id": "subject-1",
            "request_key": "collect-1",
        },
        "otakuneko.library_update": {"media_id": "media-1", "request_key": "update-1"},
        "otakuneko.library_remove": {"media_id": "media-1", "request_key": "remove-1"},
        "otakuneko.progress_record": {
            "media_id": "media-1",
            "watched_count": 5,
            "request_key": "record-1",
        },
        "otakuneko.progress_set_units": {
            "media_id": "media-1",
            "unit_kind": "episode",
            "units": [{"unit_media_id": "episode-1", "state": "watched"}],
            "request_key": "units-1",
        },
        "otakuneko.progress_delete": {"media_id": "media-1", "request_key": "delete-1"},
        "otakuneko.plan_create": {
            "media_id": "media-1",
            "plan_kind": "schedule",
            "payload": {},
            "request_key": "plan-1",
        },
        "otakuneko.plan_update": {"plan_id": "plan-1", "request_key": "plan-update-1"},
        "otakuneko.plan_delete": {"plan_id": "plan-1", "request_key": "plan-delete-1"},
        "otakuneko.calendar_create": {
            "title": "Watch episode",
            "starts_at": "2026-12-01T20:00:00+08:00",
            "timezone": "Asia/Shanghai",
            "request_key": "event-1",
        },
        "otakuneko.calendar_update": {
            "entry_id": "event-1",
            "request_key": "event-update-1",
        },
        "otakuneko.calendar_cancel": {
            "entry_id": "event-1",
            "request_key": "event-cancel-1",
        },
    }

    for capability_id, definition in CAPABILITIES_BY_ID.items():
        normalize_arguments(definition.input_schema, examples[capability_id])
        validate_arguments(
            definition.output_schema,
            {"ok": True, "data": {}, "error": None},
        )


def execution_context(**overrides) -> ExecutionContext:
    values = {
        "principal_id": "system:harness",
        "principal_kind": "system",
        "tenant_id": "tenant-1",
        "roles": frozenset(),
        "scopes": frozenset({"library.read", "library.write"}),
        "run_id": "run-1",
        "trace_id": "trace-1",
        "session_id": "session-1",
        "capability_allowlist": frozenset({"otakuneko.library_list"}),
        "policy_version": "policy-v1",
        "authorization_subject_ref": "owner-1",
        "delegation_ref": "grant-1",
    }
    values.update(overrides)
    return ExecutionContext(**values)


def invocation(**overrides) -> ToolInvocation:
    values = {
        "invocation_id": "invocation-1",
        "run_id": "run-1",
        "step_id": "step-1",
        "model_call_id": "model-1",
        "capability_id": "otakuneko.library_list",
        "capability_version": "1.0.0",
        "action_id": "read",
        "arguments": {"limit": 5},
        "trusted_principal_id": "system:harness",
        "trusted_principal_kind": "system",
        "trusted_authorization_subject_ref": "owner-1",
        "trusted_delegation_ref": "grant-1",
        "trusted_tenant_id": "tenant-1",
        "trusted_scopes": frozenset({"library.read", "library.write"}),
        "idempotency_key": "invocation-1",
    }
    values.update(overrides)
    return ToolInvocation(**values)


def test_identity_mapping_uses_bound_runtime_refs_and_read_scopes_only() -> None:
    mapped = map_invocation_identity(invocation(), execution_context())

    assert mapped.principal_id == "system:harness"
    assert mapped.principal_kind == "system"
    assert mapped.authorization_subject_ref == "owner-1"
    assert mapped.delegation_ref == "grant-1"
    assert mapped.tenant_id == "tenant-1"
    assert mapped.scopes == frozenset({"library.read"})
    assert mapped.run_id == "run-1"


def test_identity_mismatch_rejects_before_requesting_an_mcp_token() -> None:
    with pytest.raises(MCPIdentityMappingError):
        map_invocation_identity(
            invocation(trusted_authorization_subject_ref="owner-2"), execution_context()
        )


def test_system_actor_without_bound_delegation_is_rejected() -> None:
    with pytest.raises(MCPIdentityMappingError):
        map_invocation_identity(
            invocation(
                trusted_authorization_subject_ref=None,
                trusted_delegation_ref=None,
            ),
            execution_context(
                authorization_subject_ref=None,
                delegation_ref=None,
            ),
        )


def test_identity_mapping_forwards_only_the_invoked_sync_grant() -> None:
    scopes = frozenset(
        {
            "catalog.read",
            "library.read",
            "library.sync.preview",
            "library.sync.apply",
        }
    )
    mapped = map_invocation_identity(
        invocation(
            capability_id="otakuneko.library_sync_preview",
            action_id="read",
            trusted_scopes=scopes,
        ),
        execution_context(
            scopes=scopes,
            capability_allowlist=frozenset({"otakuneko.library_sync_preview"}),
        ),
    )

    assert mapped.scopes == frozenset({"library.sync.preview"})


def test_identity_mapping_requires_the_delegated_sync_grant() -> None:
    scopes = frozenset({"catalog.read", "library.read"})
    with pytest.raises(MCPIdentityMappingError):
        map_invocation_identity(
            invocation(
                capability_id="otakuneko.library_sync_preview",
                action_id="read",
                trusted_scopes=scopes,
            ),
            execution_context(
                scopes=scopes,
                capability_allowlist=frozenset({"otakuneko.library_sync_preview"}),
            ),
        )


def test_identity_mapping_forwards_only_the_invoked_write_grant() -> None:
    scopes = frozenset(
        {
            "catalog.read",
            "library.read",
            "library.write",
            "library.item.write",
            "progress.read",
            "progress.write",
            "progress.record.write",
        }
    )
    mapped = map_invocation_identity(
        invocation(
            capability_id="otakuneko.library_add",
            action_id="write",
            trusted_scopes=scopes,
        ),
        execution_context(
            scopes=scopes,
            capability_allowlist=frozenset({"otakuneko.library_add"}),
        ),
    )

    assert mapped.scopes == frozenset({"library.item.write"})


def test_identity_mapping_requires_the_delegated_write_grant() -> None:
    scopes = frozenset({"catalog.read", "library.read", "library.write"})
    with pytest.raises(MCPIdentityMappingError):
        map_invocation_identity(
            invocation(
                capability_id="otakuneko.library_add",
                action_id="write",
                trusted_scopes=scopes,
            ),
            execution_context(
                scopes=scopes,
                capability_allowlist=frozenset({"otakuneko.library_add"}),
            ),
        )


def test_identity_mapping_forwards_only_the_invoked_collect_grant() -> None:
    scopes = frozenset({"library.read", "library.write", "library.collect"})
    mapped = map_invocation_identity(
        invocation(
            capability_id="otakuneko.library_collect",
            action_id="write",
            trusted_scopes=scopes,
        ),
        execution_context(
            scopes=scopes,
            capability_allowlist=frozenset({"otakuneko.library_collect"}),
        ),
    )

    assert mapped.scopes == frozenset({"library.collect"})


def test_identity_mapping_requires_the_delegated_collect_grant() -> None:
    scopes = frozenset({"library.read", "library.write"})
    with pytest.raises(MCPIdentityMappingError):
        map_invocation_identity(
            invocation(
                capability_id="otakuneko.library_collect",
                action_id="write",
                trusted_scopes=scopes,
            ),
            execution_context(
                scopes=scopes,
                capability_allowlist=frozenset({"otakuneko.library_collect"}),
            ),
        )


def test_identity_mapping_forwards_only_the_invoked_personal_read_scope() -> None:
    all_scopes = frozenset(
        {
            "catalog.read",
            "library.read",
            "progress.read",
            "personal.goal.read",
            "personal.goal.write",
            "personal.schedule.read",
            "personal.schedule.write",
        }
    )
    for definition in PERSONAL_READ_CAPABILITIES:
        expected = frozenset(definition.permission_requirements)
        mapped = map_invocation_identity(
            invocation(
                capability_id=definition.capability_id,
                action_id=definition.action_id,
                trusted_scopes=all_scopes,
            ),
            execution_context(
                scopes=all_scopes,
                capability_allowlist=frozenset({definition.capability_id}),
            ),
        )
        assert mapped.scopes == expected

        missing = all_scopes - expected
        with pytest.raises(MCPIdentityMappingError):
            map_invocation_identity(
                invocation(
                    capability_id=definition.capability_id,
                    action_id=definition.action_id,
                    trusted_scopes=missing,
                ),
                execution_context(
                    scopes=missing,
                    capability_allowlist=frozenset({definition.capability_id}),
                ),
            )


def test_identity_mapping_forwards_only_the_invoked_personal_write_scope() -> None:
    all_scopes = frozenset(
        {
            "catalog.read",
            "library.read",
            "progress.read",
            "personal.goal.read",
            "personal.goal.write",
            "personal.schedule.read",
            "personal.schedule.write",
        }
    )
    for definition in PERSONAL_WRITE_CAPABILITIES:
        expected = frozenset(definition.permission_requirements)
        mapped = map_invocation_identity(
            invocation(
                capability_id=definition.capability_id,
                action_id=definition.action_id,
                trusted_scopes=all_scopes,
            ),
            execution_context(
                scopes=all_scopes,
                capability_allowlist=frozenset({definition.capability_id}),
            ),
        )
        assert mapped.scopes == expected

        missing = all_scopes - expected
        with pytest.raises(MCPIdentityMappingError):
            map_invocation_identity(
                invocation(
                    capability_id=definition.capability_id,
                    action_id=definition.action_id,
                    trusted_scopes=missing,
                ),
                execution_context(
                    scopes=missing,
                    capability_allowlist=frozenset({definition.capability_id}),
                ),
            )


def test_business_read_does_not_receive_personal_scopes() -> None:
    scopes = frozenset(
        {
            "catalog.read",
            "library.read",
            "personal.goal.read",
            "personal.schedule.read",
            "personal.goal.write",
            "personal.schedule.write",
        }
    )
    mapped = map_invocation_identity(
        invocation(trusted_scopes=scopes),
        execution_context(scopes=scopes),
    )
    assert mapped.scopes == frozenset({"catalog.read", "library.read"})


def test_every_personal_capability_is_mapped_to_its_exact_permission_requirement() -> None:
    assert len(PERSONAL_MCP_CAPABILITIES) == 11
    for definition in PERSONAL_MCP_CAPABILITIES:
        required = frozenset(definition.permission_requirements)
        assert len(required) == 1
        mapped = map_invocation_identity(
            invocation(
                capability_id=definition.capability_id,
                action_id=definition.action_id,
                trusted_scopes=required,
            ),
            execution_context(
                scopes=required,
                capability_allowlist=frozenset({definition.capability_id}),
            ),
        )
        assert mapped.scopes == required
