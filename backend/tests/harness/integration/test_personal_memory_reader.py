from __future__ import annotations

import asyncio
from pathlib import Path

from tests.backend.personal_retrieval_support import _context, _record, _service
from tests.harness.batch02_support import make_run_request
from tests.harness.support import make_context

from harness_adapters.fakes.models import FakeModelB
from harness_adapters.memory.personal_client import (
    PERSONAL_READ_PROTOCOL_VERSION,
    PersonalMemoryClient,
)
from harness_core.contracts.context import (
    ContextProviderRequest,
    SourceKind,
    TrustLabel,
)
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.memory import MemoryQuery
from harness_host.composition import HostConfig, build_host
from otakuneko_backend.personal_context import personal_context_from_execution


def test_core_memory_reader_reads_personal_candidates_as_untrusted_context(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        personal = _context()
        retrieval, _, _, _, _ = _service((_record(),))
        client = PersonalMemoryClient(retrieval, personal_context_from_execution)
        execution = make_context(
            principal_id=personal.subject_ref,
            tenant_id=personal.tenant_id,
            scopes=personal.scopes,
            source_allowlist=frozenset({"memory"}),
        )

        result = await client.query(MemoryQuery(limit=5), execution)

        assert client.protocol_version == PERSONAL_READ_PROTOCOL_VERSION
        assert len(result.records) == 1
        assert result.records[0].memory_id == _record().memory_id
        assert result.records[0].owner_id == personal.subject_ref
        assert result.records[0].source_refs

        provider_result = await client.provide(
            ContextProviderRequest(
                run_id=execution.run_id,
                model_call_id="model-call-1",
                run_kind="conversation",
                model_context_limit=4096,
                reserved_output_tokens=512,
                context_policy_version="context-v1",
                source_allowlist=frozenset({"memory"}),
            ),
            execution,
        )
        assert len(provider_result.fragments) == 1
        assert provider_result.fragments[0].source.kind is SourceKind.MEMORY
        assert provider_result.fragments[0].trust is TrustLabel.UNTRUSTED_DATA

        host = build_host(
            HostConfig(
                data_dir=tmp_path / "host",
                control_token="h" * 40,
                principal_id=personal.subject_ref,
                tenant_id=personal.tenant_id,
                scopes=personal.scopes | frozenset({"anime:read"}),
            ),
            model=FakeModelB(),
            memory_reader=client,
        )
        try:
            outcome = await host.runtime.run(make_run_request(), execution)
            assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
            blocks = [
                block
                for block in outcome.snapshots[0].blocks
                if block.source.ref_id == _record().memory_id
            ]
            assert len(blocks) == 1
            assert blocks[0].trust is TrustLabel.UNTRUSTED_DATA
        finally:
            host.close()

    asyncio.run(scenario())
