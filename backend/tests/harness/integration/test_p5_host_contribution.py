"""P5：真实 Host 装配下的动态 Context Contributor 路径测试。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from tests.harness.batch02_support import make_run_request
from tests.harness.support import make_context

from harness_adapters.fakes.models import FakeModelA
from harness_application.profiles import ProfileRegistry
from harness_core.contracts.context import (
    ContextFragment,
    ContextProviderRequest,
    ContextProviderResult,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.profile import Profile, ProfileContextPolicy
from harness_host.composition import HostConfig, build_host


class _Contributor:
    contributor_id = "project-context"
    contributor_version = "1.0"

    def __init__(self, *, content: str = "PROJECT BACKGROUND from the Host") -> None:
        self._content = content
        self.requests: list[ContextProviderRequest] = []

    async def contribute(
        self, request: ContextProviderRequest, context: object
    ) -> ContextProviderResult:
        self.requests.append(request)
        return ContextProviderResult(
            fragments=(
                ContextFragment(
                    source=SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id="provider:project"),
                    trust=TrustLabel.UNTRUSTED_DATA,
                    content=self._content,
                    source_version="v1",
                ),
            )
        )


def _profile_registry() -> ProfileRegistry:
    registry = ProfileRegistry()
    registry.register(
        Profile(
            profile_id="personal",
            version="1.0",
            input_schema={"type": "string"},
            output_schema={"type": "string"},
            system_instruction="Answer using authorized project context.",
            context_policy=ProfileContextPolicy(
                source_allowlist=frozenset({"context_provider"}),
            ),
            required_capabilities=frozenset({"anime"}),
            capability_allowlist=frozenset({"anime"}),
        )
    )
    return registry


def test_host_assembles_contributor_and_the_model_receives_its_fragment(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        contributor = _Contributor()
        model = FakeModelA()
        host = build_host(
            HostConfig(data_dir=tmp_path / "host", control_token="h" * 40),
            model=model,
            profile_registry=_profile_registry(),
            context_contributors=(contributor,),
        )
        try:
            context = make_context(profile_id="personal", profile_version="1.0")
            outcome = await host.runtime.run(make_run_request(), context)

            assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
            sent = "\n".join(
                message.content for request in model.requests for message in request.messages
            )
            assert "PROJECT BACKGROUND from the Host" in sent
            block = next(
                block
                for block in outcome.snapshots[0].blocks
                if block.source.ref_id == "provider:project"
            )
            assert block.trust is TrustLabel.UNTRUSTED_DATA
            manifest = outcome.snapshots[0].source_versions
            assert manifest is not None
            assert dict(manifest.fragment_versions)["provider:project"] == "v1"
            assert len(contributor.requests) == len(model.requests) == 2
        finally:
            host.close()

    asyncio.run(scenario())


def test_host_rejects_an_invalid_contributor_before_creating_durable_state(
    tmp_path: Path,
) -> None:
    class BrokenContributor:
        contributor_id = "broken"
        contributor_version = "1.0"

    data_dir = tmp_path / "host"
    with pytest.raises(ValueError, match="invalid lifecycle extension"):
        build_host(
            HostConfig(data_dir=data_dir, control_token="h" * 40),
            context_contributors=(BrokenContributor(),),
        )
    assert not data_dir.exists()
