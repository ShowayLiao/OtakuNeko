"""Structured message references across admission, Runtime context, and history.

The lifecycle test uses the real SessionService, SQLite Transcript/Journal and a
Scripted Model; only the business media resolver is faked. It proves that:

* admitted references are authorized, frozen into the Transcript and projected
  into the first model request as untrusted user data blocks;
* history projection summarizes prior references instead of replaying source
  text, and keeps the user's per-reference comments;
* quote references are verified against the stored message version, so stale
  versions and forged selections are rejected before any model call;
* media references re-check read authorization at admission time.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from pathlib import Path

import pytest
from tests.harness.batch02_support import make_runtime

from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.reference_resolution import (
    MessageReferenceRejected,
    ResolvedAttachmentReference,
    ResolvedMediaReference,
    SessionReferenceResolver,
)
from harness_application.sessions.service import SessionService
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_core.contracts.context import FilePart, ImagePart
from harness_core.contracts.execution import (
    RunRequest,
    RunStatus,
    UserInput,
)
from harness_core.contracts.message_input import (
    REFERENCE_ONLY_INPUT_TEXT,
    AttachmentTarget,
    ExternalMediaTarget,
    LocalMediaTarget,
    QuoteTarget,
    ReferenceItem,
    ReferenceType,
)
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ProviderCapabilities,
    UsageAvailability,
)
from otakuneko_backend.message_references import CatalogMediaReferenceResolver
from otakuneko_services.catalog import (
    ExternalRefView,
    MediaDetails,
    MediaSummary,
)
from otakuneko_services.contracts import ServiceError, ServiceRequestContext

_TURN_TEXT = "帮我看看这两部作品"


def _identity() -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id="user-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"user"}),
        scopes=frozenset({"catalog.read", "session:read"}),
        capability_allowlist=frozenset({"catalog"}),
        policy_version="policy-1",
    )


def _scripted(*answers: str) -> ScriptedModel:
    return ScriptedModel(
        provider_id="scripted-structured",
        model_id="structured-model",
        turns=tuple(
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(disposition=Disposition.ANSWERED, content=answer),
                ),
                finish_reason=FinishReason.STOP,
            )
            for answer in answers
        ),
        capabilities=fake_model_capabilities(),
    )


def _scripted_attachment_model(*answers: str) -> ScriptedModel:
    return ScriptedModel(
        provider_id="scripted-attachments",
        model_id="attachment-model",
        turns=tuple(
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(disposition=Disposition.ANSWERED, content=answer),
                ),
                finish_reason=FinishReason.STOP,
            )
            for answer in answers
        ),
        capabilities=ProviderCapabilities(
            supports_tools=True,
            supports_stream=True,
            supports_structured_output=True,
            supports_parallel_tool_calls=False,
            max_context_tokens=8192,
            usage_availability=UsageAvailability.AVAILABLE,
            supports_image_input=True,
            supported_document_mime_types=("application/pdf",),
        ),
    )


def _media_reference(
    reference_id: str,
    media_id: str,
    *,
    annotation: str | None = None,
) -> ReferenceItem:
    return ReferenceItem(
        id=reference_id,
        type=ReferenceType.MEDIA,
        target=LocalMediaTarget(media_id=media_id),
        annotation=annotation,
    )


class _FakeMediaResolver:
    def __init__(self) -> None:
        self.readable: dict[str, ResolvedMediaReference] = {
            "media-a": ResolvedMediaReference(
                title="作品 A",
                subtitle="tv · 2020",
                text="Referenced media A: 一名剑客的旅途。",
                cover_url="https://cdn.example.test/covers/media-a.jpg",
            ),
            "media-b": ResolvedMediaReference(
                title="作品 B",
                subtitle="movie · 2021",
                text="Referenced media B: 海边的夏天。",
            ),
        }
        self.calls: list[tuple[str, str, object]] = []

    async def resolve_media(
        self,
        *,
        identity: AuthenticatedIdentity,
        session_id: str,
        target: LocalMediaTarget | ExternalMediaTarget,
    ) -> ResolvedMediaReference | None:
        self.calls.append((identity.principal_id, session_id, target))
        if isinstance(target, LocalMediaTarget):
            return self.readable.get(target.media_id)
        return None


class _FakeAttachmentResolver:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, object]] = []

    async def resolve_attachment(
        self,
        *,
        identity: AuthenticatedIdentity,
        session_id: str,
        target: AttachmentTarget,
    ) -> ResolvedAttachmentReference | None:
        self.calls.append((identity.principal_id, session_id, target))
        if target.attachment_id == "att-image":
            return ResolvedAttachmentReference(
                title="角色设定.png",
                subtitle="image/png · 128 KiB",
                projected_text=(
                    "Referenced image attachment: 角色设定.png (image/png, 131072 bytes)."
                ),
                parts=(ImagePart(attachment_id="att-image", mime_type="image/png"),),
            )
        if target.attachment_id == "att-doc":
            return ResolvedAttachmentReference(
                title="设定集.pdf",
                subtitle="application/pdf · 2 KiB",
                projected_text="Referenced document attachment: 设定集.pdf\n\n主角是一名剑客。",
                parts=(
                    FilePart(
                        attachment_id="att-doc",
                        mime_type="application/pdf",
                        filename="设定集.pdf",
                    ),
                ),
            )
        return None


class _Service:
    def __init__(
        self,
        model: ScriptedModel,
        tmp_path: Path,
        *,
        attachment_resolver: _FakeAttachmentResolver | None = None,
    ) -> None:
        self.journal = SQLiteRunJournal(tmp_path / "journal.db")
        self.transcript = SQLiteTranscript(tmp_path / "transcript.db")
        self.harness = make_runtime(model=model, journal=self.journal)
        self.media = _FakeMediaResolver()
        self.attachments = attachment_resolver
        self.model = model
        counters = {"session": 0, "run": 0}

        def id_factory(prefix: str) -> str:
            counters[prefix] = counters.get(prefix, 0) + 1
            return f"{prefix}-{counters[prefix]}"

        self.service = SessionService(
            runtime=self.harness.runtime,
            journal=self.journal,
            transcript=self.transcript,
            id_factory=id_factory,
            reference_resolver=SessionReferenceResolver(
                self.transcript,
                media_resolver=self.media,
                attachment_resolver=attachment_resolver,
            ),
        )
        self.session_id = self.service.create_session(_identity()).session_id

    def request(
        self,
        *,
        key: str,
        text: str,
        references: Sequence[ReferenceItem] = (),
    ) -> RunRequest:
        return RunRequest(
            session_id=self.session_id,
            input=UserInput(text=text, references=tuple(references)),
            agent_profile_ref="anime-assistant-v1",
            client_request_id=key,
        )

    def entries(self) -> tuple:
        return self.transcript.snapshot(self.session_id)

    def entry_for(self, run_id: str, role: str):
        for entry in self.entries():
            if entry.run_id == run_id and entry.role.value == role:
                return entry
        raise AssertionError(f"missing {role} entry for {run_id}")


def _block_starting_with(contents: list[str], prefix: str) -> int:
    for index, content in enumerate(contents):
        if content.startswith(prefix):
            return index
    raise AssertionError(f"no model message starts with {prefix!r}: {contents!r}")


def test_media_references_reach_the_first_model_request_as_untrusted_blocks(
    tmp_path: Path,
) -> None:
    setup = _Service(_scripted("已经分析完两部作品的引用。"), tmp_path)

    async def scenario() -> None:
        view = await setup.service.run(
            _identity(),
            setup.request(
                key="key-1",
                text=_TURN_TEXT,
                references=(
                    _media_reference(
                        "ref-1",
                        "media-a",
                        annotation="重点分析镜头语言。",
                    ),
                    _media_reference("ref-2", "media-b"),
                ),
            ),
        )

        assert view.state.status is RunStatus.SUCCEEDED
        # The business resolver is called under the trusted caller identity and
        # inside the owned Session; local media ids never reach the model directly.
        assert [call[:2] for call in setup.media.calls] == [
            ("user-1", setup.session_id),
            ("user-1", setup.session_id),
        ]

        contents = [message.content for message in setup.model.requests[0].messages]
        current = contents.index(_TURN_TEXT)
        first = _block_starting_with(contents, "[referenced media: ref-1] 作品 A")
        second = _block_starting_with(contents, "[referenced media: ref-2] 作品 B")
        assert current < first < second
        assert "Referenced media A" in contents[first]
        assert "重点分析镜头语言。" in contents[first]
        assert "Referenced media B" in contents[second]

        (user_entry,) = tuple(entry for entry in setup.entries() if entry.entry_id == "run-1:user")
        assert user_entry.content == _TURN_TEXT
        assert [reference.id for reference in user_entry.references] == ["ref-1", "ref-2"]
        assert [reference.annotation for reference in user_entry.references] == [
            "重点分析镜头语言。",
            None,
        ]
        assert [display.title for display in user_entry.display] == ["作品 A", "作品 B"]
        assert [display.cover_url for display in user_entry.display] == [
            "https://cdn.example.test/covers/media-a.jpg",
            None,
        ]
        assert user_entry.history_content.startswith(_TURN_TEXT)
        assert "[referenced media: ref-1] 作品 A" in user_entry.history_content
        assert "user comment: 重点分析镜头语言。" in user_entry.history_content
        # The frozen display snapshot, not the resolved source text, is what
        # history can obsess over; source text must be re-read through tools.
        assert "Referenced media A" not in user_entry.history_content

    asyncio.run(scenario())


def test_history_projection_summarizes_prior_references_without_source_text(
    tmp_path: Path,
) -> None:
    setup = _Service(_scripted("第一轮完成。", "第二轮完成。"), tmp_path)

    async def scenario() -> None:
        await setup.service.run(
            _identity(),
            setup.request(
                key="key-1",
                text=_TURN_TEXT,
                references=(_media_reference("ref-1", "media-a", annotation="注意分镜。"),),
            ),
        )
        second = await setup.service.run(
            _identity(),
            setup.request(key="key-2", text="继续说说"),
        )

        assert second.state.status is RunStatus.SUCCEEDED
        history = [message.content for message in setup.model.requests[1].messages]
        assert any(
            content.startswith(f"{_TURN_TEXT}\n[referenced media: ref-1] 作品 A")
            for content in history
        )
        assert any("user comment: 注意分镜。" in content for content in history)
        assert not any("Referenced media A" in content for content in history)
        assert "第一轮完成。" in history

    asyncio.run(scenario())


def test_quote_reference_verifies_the_stored_message_version_and_selection(
    tmp_path: Path,
) -> None:
    setup = _Service(_scripted("这是一段会被引用的回答内容", "引用后继续回答"), tmp_path)

    async def scenario() -> None:
        await setup.service.run(
            _identity(),
            setup.request(key="key-1", text="请记住这段"),
        )
        assistant_entry = setup.entry_for("run-1", "assistant")
        assert assistant_entry.role.value == "assistant"
        source = assistant_entry.content
        selected = source[2:9]

        quote = ReferenceItem(
            id="q-1",
            type=ReferenceType.QUOTE,
            target=QuoteTarget(
                message_id="run-1:assistant",
                revision_id=assistant_entry.source_version,
                selected_text=selected,
                start=2,
                end=9,
            ),
            annotation="这段怎么理解？",
        )
        view = await setup.service.run(
            _identity(),
            setup.request(key="key-2", text="", references=(quote,)),
        )
        assert view.state.status is RunStatus.SUCCEEDED

        contents = [message.content for message in setup.model.requests[1].messages]
        quote_block = contents[_block_starting_with(contents, "[referenced quote: q-1]")]
        assert selected in quote_block
        assert "这段怎么理解？" in quote_block

        stale_quote = ReferenceItem(
            id="q-2",
            type=ReferenceType.QUOTE,
            target=QuoteTarget(
                message_id="run-1:assistant",
                revision_id="sha256:stale",
                selected_text=selected,
                start=2,
                end=9,
            ),
        )
        with pytest.raises(MessageReferenceRejected) as stale:
            await setup.service.run(
                _identity(),
                setup.request(key="key-3", text="", references=(stale_quote,)),
            )
        assert stale.value.reason == "reference_stale"
        assert stale.value.status.value == "unavailable"

        forged_quote = ReferenceItem(
            id="q-3",
            type=ReferenceType.QUOTE,
            target=QuoteTarget(
                message_id="run-1:assistant",
                revision_id=assistant_entry.source_version,
                selected_text="伪造的选区",
                start=2,
                end=7,
            ),
        )
        with pytest.raises(MessageReferenceRejected) as forged:
            await setup.service.run(
                _identity(),
                setup.request(key="key-4", text="", references=(forged_quote,)),
            )
        assert forged.value.reason == "reference_selection_invalid"
        assert forged.value.status.value == "invalid"

        # Rejected references never reach the model and never append entries.
        assert len(setup.model.requests) == 2
        assert [entry.entry_id for entry in setup.entries()] == [
            "run-1:user",
            "run-1:assistant",
            "run-2:user",
            "run-2:assistant",
        ]

    asyncio.run(scenario())


def test_attachment_references_project_image_and_document_parts_to_the_model(
    tmp_path: Path,
) -> None:
    attachments = _FakeAttachmentResolver()
    setup = _Service(
        _scripted_attachment_model("已经查看附件。"),
        tmp_path,
        attachment_resolver=attachments,
    )

    async def scenario() -> None:
        view = await setup.service.run(
            _identity(),
            setup.request(
                key="key-1",
                text="",
                references=(
                    ReferenceItem(
                        id="ref-1",
                        type=ReferenceType.IMAGE,
                        target=AttachmentTarget(attachment_id="att-image"),
                        annotation="看这张表情",
                    ),
                    ReferenceItem(
                        id="ref-2",
                        type=ReferenceType.FILE,
                        target=AttachmentTarget(attachment_id="att-doc"),
                    ),
                ),
            ),
        )

        assert view.state.status is RunStatus.SUCCEEDED
        assert [(call[0], call[1]) for call in attachments.calls] == [
            ("user-1", setup.session_id),
            ("user-1", setup.session_id),
        ]

        request = setup.model.requests[0]
        assert {"image_input", "document_input"} <= set(request.required_provider_features)
        contents = [message.content for message in request.messages]
        current = contents.index(REFERENCE_ONLY_INPUT_TEXT)
        block = request.messages[current]
        assert isinstance(block.parts[0], ImagePart)
        assert block.parts[0].attachment_id == "att-image"
        assert isinstance(block.parts[1], FilePart)
        assert block.parts[1].filename == "设定集.pdf"
        image_block = _block_starting_with(contents, "[referenced image: ref-1] 角色设定.png")
        document_block = _block_starting_with(contents, "[referenced file: ref-2] 设定集.pdf")
        assert current < image_block < document_block
        assert "Referenced image attachment" in contents[image_block]
        assert "User comment on this reference:\n看这张表情" in contents[image_block]
        assert "主角是一名剑客。" in contents[document_block]

        (user_entry,) = tuple(entry for entry in setup.entries() if entry.entry_id == "run-1:user")
        assert user_entry.content == ""
        assert [reference.id for reference in user_entry.references] == ["ref-1", "ref-2"]
        assert [display.title for display in user_entry.display] == ["角色设定.png", "设定集.pdf"]
        assert [display.type for display in user_entry.display] == [
            ReferenceType.IMAGE,
            ReferenceType.FILE,
        ]
        assert "[referenced image: ref-1] 角色设定.png" in user_entry.history_content
        # Attachment bytes and extracted document text are re-read through the
        # authorized tool pipeline, never replayed from history.
        assert "Referenced image attachment" not in user_entry.history_content
        assert "主角是一名剑客。" not in user_entry.history_content

    asyncio.run(scenario())


def test_media_reference_is_rejected_when_read_access_is_revoked(
    tmp_path: Path,
) -> None:
    setup = _Service(_scripted("不会被执行"), tmp_path)
    setup.media.readable.pop("media-a")

    async def scenario() -> None:
        with pytest.raises(MessageReferenceRejected) as rejected:
            await setup.service.run(
                _identity(),
                setup.request(
                    key="key-1",
                    text="",
                    references=(_media_reference("ref-1", "media-a"),),
                ),
            )
        assert rejected.value.reason == "reference_unavailable"
        assert rejected.value.status.value == "unavailable"
        assert setup.model.requests == ()
        assert setup.entries() == ()

    asyncio.run(scenario())


def _catalog_details(*, media_id: str = "media-a") -> MediaDetails:
    return MediaDetails(
        media=MediaSummary(
            media_id=media_id,
            media_type="tv",
            entity_kind="work",
            title="作品 A",
            release_year=2020,
        ),
        titles=(),
        external_refs=(
            ExternalRefView(provider="bangumi", entity_type="subject", external_id="42"),
        ),
        source_values=(),
        ratings=(),
        images=(),
        relations=(),
        cover_url="https://cdn.example.test/covers/media-a.jpg",
    )


class _FakeCatalog:
    def __init__(self) -> None:
        self.contexts: list[ServiceRequestContext] = []
        self.external_refs: list[object] = []

    async def get_media(self, context: ServiceRequestContext, media_id: str) -> MediaDetails:
        self.contexts.append(context)
        if media_id != "media-a":
            raise ServiceError("not_found")
        return _catalog_details()

    async def resolve_external_ref(self, context: ServiceRequestContext, ref: object) -> object:
        self.contexts.append(context)
        self.external_refs.append(ref)
        return _catalog_details().media


def test_catalog_media_resolver_uses_the_catalog_read_acl_context() -> None:
    catalog = _FakeCatalog()
    resolver = CatalogMediaReferenceResolver(catalog)  # type: ignore[arg-type]

    async def scenario() -> None:
        resolved = await resolver.resolve_media(
            identity=_identity(),
            session_id="session-1",
            target=LocalMediaTarget(media_id="media-a"),
        )
        assert resolved is not None
        assert resolved.title == "作品 A"
        assert resolved.subtitle == "tv · 2020"
        assert resolved.cover_url == "https://cdn.example.test/covers/media-a.jpg"
        assert "media_id: media-a" in resolved.text
        assert "bangumi/subject/42" in resolved.text
        context = catalog.contexts[0]
        assert context.principal_id == "user-1"
        assert context.tenant_id == "tenant-1"
        assert context.auth_method == "internal_harness"
        assert context.request_id == "agent-reference:session-1"
        assert "catalog.read" in context.scopes

        missing = await resolver.resolve_media(
            identity=_identity(),
            session_id="session-1",
            target=LocalMediaTarget(media_id="media-missing"),
        )
        assert missing is None

        external = await resolver.resolve_media(
            identity=_identity(),
            session_id="session-1",
            target=ExternalMediaTarget(
                provider="bangumi",
                entity_type="subject",
                external_id="42",
            ),
        )
        assert external is not None
        assert external.title == "作品 A"
        assert external.cover_url == "https://cdn.example.test/covers/media-a.jpg"
        ref = catalog.external_refs[0]
        assert (ref.provider, ref.entity_type, ref.external_id) == (
            "bangumi",
            "subject",
            "42",
        )

    asyncio.run(scenario())


def test_resolved_media_reference_cover_url_is_optional_and_validated() -> None:
    assert ResolvedMediaReference(title="作品 A", text="正文").cover_url is None
    assert (
        ResolvedMediaReference(
            title="作品 A",
            text="正文",
            cover_url="https://img.example.test/covers/a.jpg",
        ).cover_url
        == "https://img.example.test/covers/a.jpg"
    )
    for invalid in ("", "   ", "x" * 2049, "https://img.test/\x00", "https://img.test/\x01"):
        with pytest.raises(ValueError, match="cover_url"):
            ResolvedMediaReference(title="作品 A", text="正文", cover_url=invalid)
