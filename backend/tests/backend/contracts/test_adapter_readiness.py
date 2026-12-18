from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from tests.backend.support.fake_account_sync import (
    FakeConnector,
    RemoteCollectionPage,
    entry,
    setup_account_sync,
)

from harness_application.identity import AuthenticatedIdentity
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.execution import ExecutionContext
from otakuneko_backend.composition import BackendServices, build_services
from otakuneko_backend.config import BackendConfig
from otakuneko_infrastructure.auth import VerifiedExternalIdentity
from otakuneko_services.contracts import ServiceError, ServiceRequestContext, result_json
from otakuneko_services.media_merge import MergeChoice

MCP_TOOL_ARGUMENTS = {
    "library.get": frozenset({"media_id"}),
    "account.snapshot": frozenset({"binding_id", "request_key"}),
    "library.merge.commit": frozenset({"preview_id", "selection_ids", "request_key"}),
}


def test_legacy_execution_context_defaults_to_authenticated_user_scope() -> None:
    legacy_payload = {
        "schema_version": "1.0",
        "principal_id": "user-legacy",
        "tenant_id": "tenant-1",
        "roles": ["user"],
        "scopes": ["anime:read"],
        "run_id": "run-1",
        "trace_id": "trace-1",
        "session_id": "session-1",
        "capability_allowlist": ["anime"],
        "policy_version": "policy-1",
        "deadline": None,
    }

    context = ExecutionContext.from_dict(legacy_payload)

    assert context.principal_kind == "user"
    assert context.authorization_subject_ref == "user-legacy"
    assert context.delegation_ref is None
    assert context.to_dict() == {
        **legacy_payload,
        "principal_kind": "user",
        "authorization_subject_ref": "user-legacy",
        "delegation_ref": None,
        "run_kind": "conversation",
        "task_query_id": None,
    }


@pytest.mark.parametrize(
    ("field", "value"),
    (("authorization_subject_ref", "user-legacy"), ("delegation_ref", "grant-1")),
)
def test_partial_new_identity_fields_without_principal_kind_are_rejected(field, value) -> None:
    payload = {
        "schema_version": "1.0",
        "principal_id": "user-legacy",
        "tenant_id": "tenant-1",
        "roles": ["user"],
        "scopes": ["anime:read"],
        "run_id": "run-1",
        "trace_id": "trace-1",
        "session_id": "session-1",
        "capability_allowlist": ["anime"],
        "policy_version": "policy-1",
        "deadline": None,
        field: value,
    }

    with pytest.raises(ContractValidationError, match="principal_kind"):
        ExecutionContext.from_dict(payload)


def _run(awaitable):
    return asyncio.run(awaitable)


def _build_services(tmp_path: Path, fake_identity_verifier) -> BackendServices:
    return build_services(
        BackendConfig(
            database_backend="sqlite",
            sqlite_path=tmp_path / "stage05.sqlite3",
            postgres_dsn=None,
            local_setup_secret=None,
            trusted_issuers=frozenset({"https://identity.stage05.test"}),
            allow_remote_registration=True,
        ),
        identity_verifier=fake_identity_verifier,
    )


def _register_user(services, verifier, *, credential: str, subject: str, tenant_id: str):
    verifier.add(
        credential,
        VerifiedExternalIdentity("https://identity.stage05.test", subject, "oidc"),
    )
    user = services.identity.register_external_user(
        credential,
        tenant_id=tenant_id,
        display_name=subject,
    )
    session_token = services.identity.issue_session_for_identity(credential)
    return user, session_token, services.identity.context_from_session(session_token)


def _execution_context(context: ServiceRequestContext) -> ExecutionContext:
    authenticated = AuthenticatedIdentity(
        principal_id=context.principal_id,
        principal_kind=context.principal_kind,
        tenant_id=context.tenant_id,
        roles=frozenset(),
        scopes=context.scopes,
        capability_allowlist=frozenset({"otakuneko.library.get", "otakuneko.library.merge.commit"}),
        policy_version="stage05-v1",
        authorization_subject_ref=context.authorization_subject_ref,
        delegation_ref=context.delegation_ref,
    )
    return ExecutionContext.from_dict(
        authenticated.execution_context(
            run_id=str(uuid4()),
            trace_id=str(uuid4()),
            session_id=str(uuid4()),
        ).to_dict()
    )


def _require_arguments(arguments: dict[str, object], tool: str) -> None:
    if not isinstance(arguments, dict) or set(arguments) != MCP_TOOL_ARGUMENTS[tool]:
        raise ServiceError("invalid_arguments")


class FakeHttpAdapter:
    """A test-only HTTP mapping; authentication supplies context outside the body."""

    def __init__(self, services: BackendServices, context: ServiceRequestContext) -> None:
        self.services = services
        self.context = context

    async def get_library_item(self, media_id: str):
        return await self.services.library.get(self.context, media_id)

    async def commit_merge(self, arguments: dict[str, object], *, confirmation_channel: str):
        allowed = {"preview_id", "selection_ids", "request_key"}
        if set(arguments) != allowed:
            raise ServiceError("invalid_arguments")
        return await self.services.media_merge.commit(
            self.context,
            preview_id=str(arguments["preview_id"]),
            selection_ids=tuple(arguments["selection_ids"]),
            confirmation_ref=confirmation_channel,
            request_key=str(arguments["request_key"]),
        )


class FakeMcpAdapter:
    """A test-only MCP mapping with strict args and separate trusted channels."""

    def __init__(self, services: BackendServices, context: ServiceRequestContext) -> None:
        self.services = services
        self.context = context

    async def get_library_item(self, arguments: dict[str, object]):
        _require_arguments(arguments, "library.get")
        return await self.services.library.get(self.context, str(arguments["media_id"]))

    async def read_snapshot(
        self,
        arguments: dict[str, object],
        *,
        credential_channel: str,
    ):
        _require_arguments(arguments, "account.snapshot")
        return await self.services.account_sync.create_remote_snapshot(
            self.context,
            binding_id=str(arguments["binding_id"]),
            credential=credential_channel,
            request_key=str(arguments["request_key"]),
        )

    async def commit_merge(
        self,
        arguments: dict[str, object],
        *,
        confirmation_channel: str,
    ):
        _require_arguments(arguments, "library.merge.commit")
        return await self.services.media_merge.commit(
            self.context,
            preview_id=str(arguments["preview_id"]),
            selection_ids=tuple(arguments["selection_ids"]),
            confirmation_ref=confirmation_channel,
            request_key=str(arguments["request_key"]),
        )


class FakeHarnessAdapter:
    """A test-only Core boundary that checks trusted identity mapping, then reuses Service."""

    def __init__(
        self,
        services: BackendServices,
        context: ServiceRequestContext,
        execution_context: ExecutionContext,
    ) -> None:
        self.services = services
        self.context = context
        self.execution_context = execution_context

    def _require_bound_identity(self, capability_id: str) -> None:
        context = self.context
        execution = self.execution_context
        if not execution.allows_capability(capability_id):
            raise ServiceError("permission_denied")
        if (
            execution.principal_id != context.principal_id
            or execution.principal_kind != context.principal_kind
            or execution.tenant_id != context.tenant_id
            or execution.scopes != context.scopes
            or execution.authorization_subject_ref != context.authorization_subject_ref
            or execution.delegation_ref != context.delegation_ref
        ):
            raise ServiceError("trusted_context_mismatch")

    async def get_library_item(self, arguments: dict[str, object]):
        _require_arguments(arguments, "library.get")
        self._require_bound_identity("otakuneko.library.get")
        return await self.services.library.get(self.context, str(arguments["media_id"]))

    async def commit_merge(
        self,
        arguments: dict[str, object],
        *,
        confirmation_channel: str,
    ):
        _require_arguments(arguments, "library.merge.commit")
        self._require_bound_identity("otakuneko.library.merge.commit")
        return await self.services.media_merge.commit(
            self.context,
            preview_id=str(arguments["preview_id"]),
            selection_ids=tuple(arguments["selection_ids"]),
            confirmation_ref=confirmation_channel,
            request_key=str(arguments["request_key"]),
        )


def _adapters(services, context):
    return (
        FakeHttpAdapter(services, context),
        FakeMcpAdapter(services, context),
        FakeHarnessAdapter(services, context, _execution_context(context)),
    )


def test_http_mcp_and_harness_fakes_share_service_and_preserve_acl(
    tmp_path, fake_identity_verifier
):
    services = _build_services(tmp_path, fake_identity_verifier)
    owner, _, owner_context = _register_user(
        services,
        fake_identity_verifier,
        credential="stage05-owner",
        subject="stage05-owner",
        tenant_id="stage05-tenant",
    )
    delegate, delegate_token, delegate_context = _register_user(
        services,
        fake_identity_verifier,
        credential="stage05-delegate",
        subject="stage05-delegate",
        tenant_id=owner.tenant_id,
    )
    owner_item_media = _run(
        services.library.create_local_media(
            owner_context,
            title="Adapter readiness work",
            media_type="other",
            entity_kind="work",
            request_key="stage05-local-media",
        )
    )
    _run(
        services.library.add(
            owner_context,
            owner_item_media.media_id,
            request_key="stage05-library-add",
        )
    )

    owner_adapters = _adapters(services, owner_context)
    assert owner_adapters[0].services is owner_adapters[1].services is owner_adapters[2].services
    http_item = _run(owner_adapters[0].get_library_item(owner_item_media.media_id))
    mcp_item = _run(owner_adapters[1].get_library_item({"media_id": owner_item_media.media_id}))
    harness_item = _run(owner_adapters[2].get_library_item({"media_id": owner_item_media.media_id}))
    assert http_item == mcp_item == harness_item

    with pytest.raises(ServiceError, match="invalid_arguments"):
        _run(owner_adapters[1].get_library_item({}))

    with pytest.raises(ServiceError, match="invalid_arguments"):
        _run(
            owner_adapters[1].get_library_item(
                {"media_id": owner_item_media.media_id, "authorization_subject_ref": owner.user_id}
            )
        )

    for adapter in _adapters(services, delegate_context):
        with pytest.raises(ServiceError, match="not_found"):
            if isinstance(adapter, FakeHttpAdapter):
                _run(adapter.get_library_item(owner_item_media.media_id))
            else:
                _run(adapter.get_library_item({"media_id": owner_item_media.media_id}))

    grant = services.identity.grant_delegation(
        owner_context,
        delegate_principal_id=delegate.user_id,
        scopes={"library.read"},
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    delegated_context = services.identity.context_from_session(
        delegate_token,
        delegation_ref=grant.delegation_id,
    )
    delegated_harness = _adapters(services, delegated_context)[2]
    assert delegated_harness.execution_context.authorization_subject_ref == owner.user_id
    assert delegated_harness.execution_context.delegation_ref == grant.delegation_id
    assert (
        _run(delegated_harness.get_library_item({"media_id": owner_item_media.media_id}))
        == http_item
    )


def test_mcp_credential_and_merge_confirmation_use_separate_trusted_channels(
    tmp_path, fake_identity_verifier
):
    services = _build_services(tmp_path, fake_identity_verifier)
    _, _, context = _register_user(
        services,
        fake_identity_verifier,
        credential="stage05-merge-owner",
        subject="stage05-merge-owner",
        tenant_id="stage05-merge-tenant",
    )
    connector = FakeConnector(
        pages=[RemoteCollectionPage((entry("stage05-subject", rating=8, status="completed"),))]
    )
    account_sync, test_catalog = setup_account_sync(services.repositories, connector)
    services = replace(
        services,
        account_sync=account_sync,
        catalog=test_catalog.catalog,
    )
    mcp = FakeMcpAdapter(services, context)
    _run(test_catalog.import_public(context, "stage05-subject", title="Stage05 Media"))
    with services.repositories.transaction() as tx:
        media_row = tx.execute(
            "SELECT media_id FROM media_external_refs WHERE provider='fake' "
            "AND entity_type='subject' AND external_id=?",
            ("stage05-subject",),
        ).fetchone()
    assert media_row is not None
    media_id = str(media_row["media_id"])
    local_item = _run(
        services.library.add(
            context,
            media_id,
            status="planned",
            rating=2,
            notes="local note",
            request_key="stage05-local-library-item",
        )
    )
    binding = _run(
        services.account_sync.register_binding(
            context,
            provider="fake",
            credential="stage05-provider-token",
            request_key="f2-test_adapter_readiness-384-register_binding",
        )
    )
    snapshot_arguments = {"binding_id": binding.binding_id, "request_key": "stage05-snapshot"}
    snapshot = _run(
        mcp.read_snapshot(
            snapshot_arguments,
            credential_channel="stage05-provider-token",
        )
    )
    assert connector.read_requests[0].credential == "stage05-provider-token"
    assert "stage05-provider-token" not in result_json(snapshot)
    assert set(MCP_TOOL_ARGUMENTS["account.snapshot"]) == {"binding_id", "request_key"}
    with pytest.raises(ServiceError, match="invalid_arguments"):
        _run(
            mcp.read_snapshot(
                {**snapshot_arguments, "credential": "stage05-provider-token"},
                credential_channel="stage05-provider-token",
            )
        )

    preview = _run(
        services.media_merge.create_preview(
            context,
            snapshot.snapshot_id,
            request_key="f2-test_adapter_readiness-408-create_preview",
        )
    )
    rating_field = next(
        field
        for field in preview.fields
        if field.external_id == "stage05-subject" and field.field == "rating"
    )
    selections = _run(
        services.media_merge.save_selection(
            context,
            preview_id=preview.preview_id,
            choices=(MergeChoice(rating_field.item_id, "rating", "use_remote"),),
            request_key="stage05-selection",
        )
    )
    request_key = "stage05-merge-commit"
    selection_ids = tuple(item.selection_id for item in selections)
    with pytest.raises(ServiceError, match="invalid_arguments"):
        _run(
            services.media_merge.commit(
                context,
                preview_id=preview.preview_id,
                selection_ids=selection_ids,
                confirmation_ref="",
                request_key=request_key,
            )
        )
    with pytest.raises(ServiceError, match="invalid_confirmation"):
        _run(
            services.media_merge.commit(
                context,
                preview_id=preview.preview_id,
                selection_ids=selection_ids,
                confirmation_ref="forged-run-approval-is-not-a-domain-confirmation",
                request_key=request_key,
            )
        )
    confirmation = _run(
        services.media_merge.issue_confirmation(
            context,
            preview_id=preview.preview_id,
            selection_ids=selection_ids,
            operation_key=request_key,
        )
    )
    arguments: dict[str, object] = {
        "preview_id": preview.preview_id,
        "selection_ids": [item.selection_id for item in selections],
        "request_key": request_key,
    }
    with pytest.raises(ServiceError, match="invalid_arguments"):
        _run(
            mcp.commit_merge(
                {**arguments, "confirmation_ref": confirmation},
                confirmation_channel=confirmation,
            )
        )
    with pytest.raises(ServiceError, match="invalid_arguments"):
        _run(
            mcp.commit_merge(
                {**arguments, "approved": True},
                confirmation_channel=confirmation,
            )
        )

    http, _, harness = _adapters(services, context)
    http_receipt = _run(http.commit_merge(arguments, confirmation_channel=confirmation))
    mcp_receipt = _run(mcp.commit_merge(arguments, confirmation_channel=confirmation))
    harness_receipt = _run(harness.commit_merge(arguments, confirmation_channel=confirmation))
    assert http_receipt == mcp_receipt == harness_receipt
    assert http_receipt.status == "completed"
    assert _run(services.library.get(context, media_id)).rating == 8
    assert local_item.rating == 2
