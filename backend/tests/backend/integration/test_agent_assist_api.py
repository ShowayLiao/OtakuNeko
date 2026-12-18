"""HTTP: single-shot Agent inference (``媒体点评``) with a metadata-only call log.

The assist entry point is deliberately outside the chat transcript and the Run
Journal: one request performs at most one provider inference, returns the final
answer directly, and records only invocation metadata in ``agent-assist.sqlite3``.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from tests.backend.integration.test_browser_agent_media_tools import _seed_public_media
from tests.backend.integration.test_browser_agent_tools import (
    _MODEL_CREDENTIAL,
    _MODEL_TARGET,
    _agent_config,
    _client,
    _final_turn,
    _proposal_turn,
    _setup_owner,
)

from harness_adapters.fakes.models import ScriptedModel, fake_model_capabilities
from harness_application.assist import (
    ASSIST_SCHEMA_VERSION,
    AssistError,
    AssistInferenceService,
    AssistInvocationRecord,
)
from harness_application.identity import AuthenticatedIdentity
from harness_core.context.budget import ContextBudgetExceeded
from harness_core.context.builder import ContextBuilder
from harness_core.contracts.context import (
    ContextFragment,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.models import ToolProposal
from harness_core.contracts.reasoning import ReasoningMode, ReasoningSelection
from otakuneko_backend.assist_purposes import (
    MEDIA_DESCRIPTION_TRANSLATE,
    MEDIA_PREFERENCES_ANALYZE,
    MEDIA_REVIEW_GENERATE,
    MEDIA_SUMMARY_GATHER,
    looks_chinese,
)
from otakuneko_backend.http_api import create_app

_INFER_PATH = "/api/v2/agent/infer"
_TASKS_PATH = "/api/v2/agent/tasks"
_MODEL_NAME = "fixture-model"


def _app(tmp_path: Path, model: ScriptedModel) -> Any:
    return create_app(config=_agent_config(tmp_path), agent_model=model)


def _model(*turns: Any) -> ScriptedModel:
    return ScriptedModel(
        provider_id="fixture-provider",
        model_id=_MODEL_NAME,
        turns=turns,
        capabilities=fake_model_capabilities(),
    )


def _infer_body(
    media_id: str,
    *,
    style: str | None = None,
    purpose: str = MEDIA_REVIEW_GENERATE.purpose_id,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "schema_version": ASSIST_SCHEMA_VERSION,
        "purpose": purpose,
        "input": {"media_id": media_id},
        "model": _MODEL_TARGET,
    }
    if style is not None:
        body["input"]["style"] = style
    return body


def _assist_database(tmp_path: Path) -> Path:
    return tmp_path / "browser-agent" / "agent-assist.sqlite3"


def _invocation_rows(tmp_path: Path) -> list[dict[str, Any]]:
    with sqlite3.connect(_assist_database(tmp_path)) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute("SELECT * FROM assist_invocations ORDER BY created_at").fetchall()
    return [dict(row) for row in rows]


def _seed_description(services: Any, media_id: str, description: str) -> None:
    """Attach one provider-provided description source value to a seeded media."""

    from otakuneko_services.contracts import utc_now

    with services.repositories.transaction() as tx:
        tx.upsert_source_value(
            media_id,
            f"fixture-source-{uuid4()}",
            "summary",
            description,
            "string",
            provider="fixture-provider",
            fetched_at=utc_now().isoformat(),
            source_updated_at=None,
            storage_policy_ref="fixture-storage-policy",
            completeness="complete",
        )


def _seed_library_item(
    services: Any,
    *,
    tenant_id: str,
    user_id: str,
    media_id: str,
    status: str,
    rating: int | None,
    notes: str | None,
) -> None:
    from otakuneko_services.contracts import utc_now

    with services.repositories.transaction() as tx:
        tx.create_library_item(
            str(uuid4()),
            tenant_id,
            user_id,
            media_id,
            status,
            rating,
            notes,
            "local",
            utc_now().isoformat(),
        )


def test_infer_returns_one_review_and_records_metadata_only(tmp_path: Path) -> None:
    media_id = str(uuid4())
    style = "写一段克制的书评。"
    model = _model(_final_turn('{"review": "一本安静而精确的书。"}'))
    app = _app(tmp_path, model)

    with _client(app) as client:
        assert _setup_owner(client)
        _seed_public_media(app.state.backend_services, media_id)

        response = client.post(
            _INFER_PATH,
            headers={"Idempotency-Key": "assist-infer-success"},
            json=_infer_body(media_id, style=style),
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["schema_version"] == ASSIST_SCHEMA_VERSION
        invocation_id = body["invocation_id"]
        assert invocation_id.startswith("assist-")
        assert body["output"] == {"review": "一本安静而精确的书。"}

        # exactly one provider inference, no tool projection, non-streaming
        assert len(model.requests) == 1
        request = model.requests[0]
        assert request.run_id == f"assist:{invocation_id}"
        assert request.model_call_id == f"assist-call:{invocation_id}"
        assert request.tool_definitions == ()
        assert request.stream is False
        assert request.reasoning.mode is ReasoningMode.DISABLED
        assert request.output_reserve_tokens == MEDIA_REVIEW_GENERATE.max_output_tokens
        assert request.response_schema["type"] == "object"
        assert request.response_schema["properties"] == {"review": {"type": "string"}}
        assert list(request.response_schema["required"]) == ["review"]
        assert request.response_schema["additionalProperties"] is False

        # provenance: server instruction / untrusted style / authorized media data
        messages = request.messages
        assert messages[0].role is MessageRole.SYSTEM
        assert messages[0].trust is TrustLabel.TRUSTED_INSTRUCTION
        assert messages[0].source.kind is SourceKind.INSTRUCTION
        assert MEDIA_REVIEW_GENERATE.instruction in messages[0].content
        user_messages = [m for m in messages if m.source.ref_id == f"assist-style:{invocation_id}"]
        assert len(user_messages) == 1
        assert user_messages[0].role is MessageRole.USER
        assert user_messages[0].trust is TrustLabel.UNTRUSTED_DATA
        assert style in user_messages[0].content
        media_messages = [m for m in messages if m.source.ref_id == f"media:{media_id}"]
        assert len(media_messages) == 1
        assert media_messages[0].trust is TrustLabel.AUTHORIZED_DATA
        assert media_messages[0].source.kind is SourceKind.CONTEXT_PROVIDER
        assert "Media Synthetic Book" in media_messages[0].content

        # a single inference creates neither a Run nor a chat transcript
        sessions = client.get("/api/v2/agent/sessions")
        assert sessions.status_code == 200
        assert sessions.json()["items"] == []

    with sqlite3.connect(tmp_path / "browser-agent" / "run-journal.sqlite3") as connection:
        assert connection.execute("SELECT count(*) FROM runs").fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM task_queries").fetchone()[0] == 0

    rows = _invocation_rows(tmp_path)
    assert len(rows) == 1
    row = rows[0]
    assert row["invocation_id"] == invocation_id
    assert row["status"] == "succeeded"
    assert row["purpose_id"] == MEDIA_REVIEW_GENERATE.purpose_id
    assert row["purpose_version"] == MEDIA_REVIEW_GENERATE.version
    assert row["model_name"] == _MODEL_NAME
    assert json.loads(row["output_json"]) == {"review": "一本安静而精确的书。"}
    assert row["safe_error_code"] is None
    assert isinstance(row["latency_ms"], int)

    # credentials, prompt text and reasoning never enter the call log
    raw = _assist_database(tmp_path).read_bytes()
    assert _MODEL_CREDENTIAL.encode("utf-8") not in raw
    assert style.encode("utf-8") not in raw
    assert MEDIA_REVIEW_GENERATE.instruction[:24].encode("utf-8") not in raw


def test_infer_requests_generic_json_when_provider_declares_json_object_mode(
    tmp_path: Path,
) -> None:
    media_id = str(uuid4())
    model = ScriptedModel(
        provider_id="fixture-provider",
        model_id=_MODEL_NAME,
        turns=(_final_turn('{"review": "一本安静而精确的书。"}'),),
        capabilities=replace(fake_model_capabilities(), structured_output_mode="json_object"),
    )
    app = _app(tmp_path, model)

    with _client(app) as client:
        assert _setup_owner(client)
        _seed_public_media(app.state.backend_services, media_id)
        response = client.post(
            _INFER_PATH,
            headers={"Idempotency-Key": "assist-infer-json-object"},
            json=_infer_body(media_id),
        )
        assert response.status_code == 200, response.text
        assert response.json()["output"] == {"review": "一本安静而精确的书。"}

    assert len(model.requests) == 1
    request = model.requests[0]
    assert request.response_schema is None
    assert request.required_provider_features == frozenset({"structured_output"})


def test_infer_rejects_bad_requests_before_any_provider_call(tmp_path: Path) -> None:
    media_id = str(uuid4())
    model = _model(_final_turn('{"review": "unused"}'))
    app = _app(tmp_path, model)

    with _client(app) as client:
        # no login yet
        anonymous = client.post(
            _INFER_PATH,
            headers={"Idempotency-Key": "assist-anonymous"},
            json=_infer_body(media_id),
        )
        assert anonymous.status_code == 401
        assert anonymous.json() == {"error": {"code": "unauthenticated"}}

        assert _setup_owner(client)
        _seed_public_media(app.state.backend_services, media_id)

        identity_fields = _infer_body(media_id)
        identity_fields["principal_id"] = "attacker"
        unregistered = _infer_body(media_id)
        unregistered["model"] = {"name": _MODEL_NAME, "endpoint": "https://evil.example/v1"}
        tool_fields = _infer_body(media_id)
        tool_fields["tool_capability_ids"] = ["otakuneko.media_get_detail"]
        wrong_purpose = _infer_body(media_id, purpose=MEDIA_SUMMARY_GATHER.purpose_id)
        too_long_style = _infer_body(media_id, style="x" * 201)
        bad_media_id = _infer_body("x" * 129)

        cases = [
            (identity_fields, 400, "invalid_request"),
            (unregistered, 400, "model_target_unauthorized"),
            (tool_fields, 400, "invalid_request"),
            (wrong_purpose, 400, "invalid_request"),
            (too_long_style, 400, "invalid_request"),
            (bad_media_id, 400, "invalid_request"),
        ]
        for payload, status, code in cases:
            response = client.post(
                _INFER_PATH,
                headers={"Idempotency-Key": f"assist-invalid-{code}-{len(payload)}"},
                json=payload,
            )
            assert response.status_code == status, (payload, response.text)
            assert response.json()["error"]["code"] == code

        missing_key = client.post(_INFER_PATH, json=_infer_body(media_id))
        assert missing_key.status_code == 400

        missing_credential = client.post(
            _INFER_PATH,
            headers={"Idempotency-Key": "assist-missing-credential", "X-Model-Credential": ""},
            json=_infer_body(media_id),
        )
        assert missing_credential.status_code == 401
        assert missing_credential.json() == {"error": {"code": "authentication_required"}}

        unknown_media = client.post(
            _INFER_PATH,
            headers={"Idempotency-Key": "assist-unknown-media"},
            json=_infer_body(str(uuid4())),
        )
        assert unknown_media.status_code == 404
        assert unknown_media.json()["error"]["code"] == "media_not_found"

    assert model.requests == ()


def test_infer_idempotency_key_replays_and_rejects_conflicts(tmp_path: Path) -> None:
    media_id = str(uuid4())
    model = _model(_final_turn('{"review": "只调用一次。"}'))
    app = _app(tmp_path, model)

    with _client(app) as client:
        assert _setup_owner(client)
        _seed_public_media(app.state.backend_services, media_id)
        first = client.post(
            _INFER_PATH,
            headers={"Idempotency-Key": "assist-idempotent"},
            json=_infer_body(media_id, style="简短。"),
        )
        assert first.status_code == 200, first.text
        invocation_id = first.json()["invocation_id"]

        # A lost response is replayed from the persisted record, not re-billed.
        replay = client.post(
            _INFER_PATH,
            headers={"Idempotency-Key": "assist-idempotent"},
            json=_infer_body(media_id, style="简短。"),
        )
        assert replay.status_code == 200, replay.text
        assert replay.json()["invocation_id"] == invocation_id
        assert replay.json()["output"] == first.json()["output"]

        conflict = client.post(
            _INFER_PATH,
            headers={"Idempotency-Key": "assist-idempotent"},
            json=_infer_body(media_id, style="另一个要求。"),
        )
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "idempotency_conflict"

    assert len(model.requests) == 1


class _ExistingInvocationStore:
    """Minimal store that always reports the same-scope invocation as existing."""

    def __init__(self, record: AssistInvocationRecord) -> None:
        self.record = record
        self.reserve_calls = 0

    async def reserve(
        self,
        *,
        invocation_id: str,
        scope_key: str,
        purpose_id: str,
        purpose_version: str,
        request_digest: str,
        model_name: str,
        model_endpoint: str,
        now: str,
    ) -> tuple[AssistInvocationRecord, bool]:
        from dataclasses import replace

        self.reserve_calls += 1
        # Report the same scope with the caller's digest, as a real store would.
        self.record = replace(self.record, request_digest=request_digest)
        return self.record, False

    async def complete(
        self,
        invocation_id: str,
        *,
        status: str,
        safe_error_code: str | None = None,
        output: Any | None = None,
        usage: Any | None = None,
        latency_ms: int | None = None,
        now: str,
    ) -> AssistInvocationRecord:
        return self.record

    async def get_by_scope(self, scope_key: str) -> AssistInvocationRecord | None:
        return self.record

    async def mark_unfinished_interrupted(self, *, now: str) -> int:
        return 0


def _replay_error(record: AssistInvocationRecord) -> AssistError:
    import asyncio

    identity = AuthenticatedIdentity(
        principal_id="owner",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset(),
        scopes=frozenset(),
        capability_allowlist=frozenset(),
        policy_version="backend-browser-agent-v1",
    )
    service = AssistInferenceService(
        model=_model(_final_turn('{"review": "must not be called"}')),
        store=_ExistingInvocationStore(record),
    )

    async def _unused_sources(*_args: Any) -> tuple[ContextFragment, ...]:
        raise AssertionError("a replayed invocation must not read sources")

    with pytest.raises(AssistError) as caught:
        asyncio.run(
            service.infer(
                identity=identity,
                purpose=MEDIA_REVIEW_GENERATE,
                media_id="media-1",
                style=None,
                model_name=_MODEL_NAME,
                model_endpoint="https://provider.example/v1/chat/completions",
                reasoning=ReasoningSelection.AUTO,
                idempotency_key="assist-replay",
                source_loader=_unused_sources,
            )
        )
    return caught.value


def test_infer_reports_in_progress_and_recorded_failures() -> None:
    base = {
        "invocation_id": "assist-existing",
        "scope_key": "scope",
        "purpose_id": MEDIA_REVIEW_GENERATE.purpose_id,
        "purpose_version": MEDIA_REVIEW_GENERATE.version,
        "request_digest": "0" * 64,
        "model_name": _MODEL_NAME,
        "model_endpoint": "https://provider.example/v1/chat/completions",
    }

    in_progress = _replay_error(AssistInvocationRecord(**base, status="dispatching"))
    assert in_progress.code == "idempotency_in_progress"
    assert in_progress.status_code == 409
    assert in_progress.invocation_id == "assist-existing"

    failed = _replay_error(
        AssistInvocationRecord(
            **base,
            status="failed",
            safe_error_code="model_output_invalid",
        )
    )
    assert failed.code == "model_output_invalid"
    assert failed.status_code == 502
    assert failed.invocation_id == "assist-existing"


def test_infer_translates_description_with_dynamic_budget(tmp_path: Path) -> None:
    media_id = str(uuid4())
    description = "A quiet and precise novel about a translator living by the sea."
    model = _model(_final_turn('{"translation": "一个安静而精确的故事。"}'))
    app = _app(tmp_path, model)

    with _client(app) as client:
        assert _setup_owner(client)
        _seed_public_media(app.state.backend_services, media_id)
        _seed_description(app.state.backend_services, media_id, description)

        response = client.post(
            _INFER_PATH,
            headers={"Idempotency-Key": "assist-translate"},
            json=_infer_body(media_id, purpose=MEDIA_DESCRIPTION_TRANSLATE.purpose_id),
        )
        assert response.status_code == 200, response.text
        assert response.json()["output"] == {"translation": "一个安静而精确的故事。"}

        # Translation does not accept a user style and does not flag truncation here.
        styled = client.post(
            _INFER_PATH,
            headers={"Idempotency-Key": "assist-translate-styled"},
            json=_infer_body(
                media_id,
                purpose=MEDIA_DESCRIPTION_TRANSLATE.purpose_id,
                style="更文学化。",
            ),
        )
        assert styled.status_code == 400
        assert styled.json()["error"]["code"] == "invalid_request"

    assert len(model.requests) == 1
    request = model.requests[0]
    assert MEDIA_DESCRIPTION_TRANSLATE.instruction in request.messages[0].content
    media_blocks = [m for m in request.messages if m.source.ref_id == f"media:{media_id}"]
    assert len(media_blocks) == 1
    assert media_blocks[0].trust is TrustLabel.AUTHORIZED_DATA
    assert description[:32] in media_blocks[0].content
    # Dynamic output budget: bounded by the purpose cap but not the full cap for
    # a short description.
    assert 256 <= request.output_reserve_tokens < MEDIA_DESCRIPTION_TRANSLATE.max_output_tokens
    user_blocks = [m for m in request.messages if m.role is MessageRole.USER]
    assert len(user_blocks) == 2  # purpose request + one retrieved data fragment
    assert any(m.source.ref_id.startswith("assist-request:") for m in request.messages)
    assert not any(m.source.ref_id.startswith("assist-style:") for m in request.messages)

    rows = _invocation_rows(tmp_path)
    assert len(rows) == 1
    assert rows[0]["purpose_id"] == MEDIA_DESCRIPTION_TRANSLATE.purpose_id
    assert rows[0]["latency_ms"] is not None


def test_infer_flags_truncated_translation_source(tmp_path: Path) -> None:
    media_id = str(uuid4())
    model = _model(_final_turn('{"translation": "截断后的译文。"}'))
    app = _app(tmp_path, model)

    with _client(app) as client:
        assert _setup_owner(client)
        _seed_public_media(app.state.backend_services, media_id)
        _seed_description(app.state.backend_services, media_id, "word " * 1200)
        response = client.post(
            _INFER_PATH,
            headers={"Idempotency-Key": "assist-translate-truncated"},
            json=_infer_body(media_id, purpose=MEDIA_DESCRIPTION_TRANSLATE.purpose_id),
        )
        assert response.status_code == 200, response.text
        assert response.json()["output"]["truncated"] is True


def test_infer_preference_analysis_uses_structured_evidence(tmp_path: Path) -> None:
    media_id = str(uuid4())
    model = _model(
        _final_turn(
            json.dumps(
                {
                    "summary": "与你的偏好比较接近。",
                    "match_level": "medium",
                    "matched_preferences": ["喜欢安静叙事"],
                    "potential_mismatches": ["很少阅读翻译文学"],
                    "evidence_sufficiency": "sufficient",
                }
            )
        )
    )
    app = _app(tmp_path, model)

    with _client(app) as client:
        assert _setup_owner(client)
        services = app.state.backend_services
        _seed_public_media(services, media_id)
        _seed_description(services, media_id, "A quiet and precise novel.")
        other_media_id = str(uuid4())
        _seed_public_media(services, other_media_id)
        me = client.get("/api/v2/me").json()
        _seed_library_item(
            services,
            tenant_id=me["tenant_id"],
            user_id=me["user_id"],
            media_id=media_id,
            status="in_progress",
            rating=6,
            notes=None,
        )
        _seed_library_item(
            services,
            tenant_id=me["tenant_id"],
            user_id=me["user_id"],
            media_id=other_media_id,
            status="completed",
            rating=9,
            notes="非常喜欢这本书。",
        )

        response = client.post(
            _INFER_PATH,
            headers={"Idempotency-Key": "assist-preferences"},
            json=_infer_body(media_id, purpose=MEDIA_PREFERENCES_ANALYZE.purpose_id),
        )
        assert response.status_code == 200, response.text
        output = response.json()["output"]
        assert output["match_level"] == "medium"
        assert output["evidence_sufficiency"] == "sufficient"
        assert output["matched_preferences"] == ["喜欢安静叙事"]
        assert output["potential_mismatches"] == ["很少阅读翻译文学"]
        assert "percent" not in json.dumps(output)

    request = model.requests[0]
    assert MEDIA_PREFERENCES_ANALYZE.instruction in request.messages[0].content
    refs = {message.source.ref_id for message in request.messages}
    assert f"media:{media_id}" in refs
    assert "personal:preferences" in refs
    assert "library:samples" in refs
    assert "library:stats" in refs
    assert "library:reviews" in refs
    assert request.response_schema["properties"]["match_level"]["enum"] == (
        "high",
        "medium",
        "low",
    )
    samples = next(
        message for message in request.messages if message.source.ref_id == "library:samples"
    )
    assert samples.trust is TrustLabel.UNTRUSTED_DATA
    assert "rating" in samples.content
    assert "completed" in samples.content
    reviews = next(
        message for message in request.messages if message.source.ref_id == "library:reviews"
    )
    assert reviews.trust is TrustLabel.UNTRUSTED_DATA
    assert "非常喜欢" in reviews.content


def test_infer_preference_analysis_rejects_unstructured_output(tmp_path: Path) -> None:
    media_id = str(uuid4())
    model = _model(_final_turn('{"summary": "missing the rest"}'))
    app = _app(tmp_path, model)

    with _client(app) as client:
        assert _setup_owner(client)
        _seed_public_media(app.state.backend_services, media_id)
        response = client.post(
            _INFER_PATH,
            headers={"Idempotency-Key": "assist-preferences-invalid"},
            json=_infer_body(media_id, purpose=MEDIA_PREFERENCES_ANALYZE.purpose_id),
        )
        assert response.status_code == 502, response.text
        assert response.json()["error"]["code"] == "model_output_invalid"


def test_looks_chinese_heuristic_separates_languages() -> None:
    assert looks_chinese("这是一段用于判断是否为中文的测试文本，包含足够的中文字符。")
    assert looks_chinese("この作品は静かで正確な物語です。とても静かな小説です。") is False
    assert looks_chinese("A quiet and precise novel about a translator by the sea.") is False
    assert looks_chinese("短文本") is False


def test_infer_maps_invalid_model_output_to_safe_errors(tmp_path: Path) -> None:
    invalid_media = str(uuid4())
    proposal_media = str(uuid4())
    proposal = ToolProposal(
        proposal_id="assist-proposal",
        capability_id="otakuneko.media_get_detail",
        capability_version="1.0.0",
        action_id="read",
        arguments={"media_id": proposal_media},
    )

    invalid_app = _app(tmp_path / "invalid", _model(_final_turn("not json")))
    with _client(invalid_app) as client:
        assert _setup_owner(client)
        _seed_public_media(invalid_app.state.backend_services, invalid_media)
        response = client.post(
            _INFER_PATH,
            headers={"Idempotency-Key": "assist-invalid-output"},
            json=_infer_body(invalid_media),
        )
        assert response.status_code == 502, response.text
        assert response.json()["error"]["code"] == "model_output_invalid"

    proposal_app = _app(tmp_path / "proposal", _model(_proposal_turn(proposal)))
    with _client(proposal_app) as client:
        assert _setup_owner(client)
        _seed_public_media(proposal_app.state.backend_services, proposal_media)
        response = client.post(
            _INFER_PATH,
            headers={"Idempotency-Key": "assist-tool-proposal"},
            json=_infer_body(proposal_media),
        )
        assert response.status_code == 502, response.text
        assert response.json()["error"]["code"] == "unexpected_tool_proposal"
    rows = _invocation_rows(tmp_path / "invalid")
    assert rows and rows[0]["status"] == "failed"
    assert rows[0]["safe_error_code"] == "model_output_invalid"


def test_startup_marks_unfinished_inferences_interrupted(tmp_path: Path) -> None:
    app = _app(tmp_path, _model(_final_turn('{"review": "未使用。"}')))
    with _client(app):
        pass

    database = _assist_database(tmp_path)
    database.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            INSERT INTO assist_invocations (
                invocation_id, scope_key, purpose_id, purpose_version, request_digest,
                model_name, model_endpoint, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'dispatching', ?, ?)
            """,
            (
                "assist-invocation-stale",
                "stale-scope-key",
                MEDIA_REVIEW_GENERATE.purpose_id,
                MEDIA_REVIEW_GENERATE.version,
                "0" * 64,
                _MODEL_NAME,
                "https://provider.example/v1/chat/completions",
                "2026-01-01T00:00:00Z",
                "2026-01-01T00:00:00Z",
            ),
        )

    restarted = _app(tmp_path, _model(_final_turn('{"review": "未使用。"}')))
    with _client(restarted):
        pass

    with sqlite3.connect(database) as connection:
        status = connection.execute(
            "SELECT status FROM assist_invocations WHERE invocation_id = ?",
            ("assist-invocation-stale",),
        ).fetchone()[0]
    assert status == "interrupted"


def test_build_inference_labels_sources_and_enforces_budget() -> None:
    builder = ContextBuilder(
        system_instruction="Server-owned instruction for media review.",
        model_context_limit=4096,
        reserved_output_tokens=512,
    )
    fragment = ContextFragment(
        source=SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id="media:fixture"),
        trust=TrustLabel.AUTHORIZED_DATA,
        content='{"title": "Media Synthetic Book"}',
        source_version="media-detail-v1",
    )

    snapshot = builder.build_inference(
        invocation_id="assist-invocation-unit",
        model_call_id="assist-call:assist-invocation-unit",
        user_text="写一段书评。",
        user_ref="assist-style:assist-invocation-unit",
        fragments=(fragment,),
    )

    assert snapshot.run_id == "assist:assist-invocation-unit"
    assert snapshot.model_call_id == "assist-call:assist-invocation-unit"
    assert snapshot.projected_tool_definitions == ()
    assert snapshot.blocks[0].trust is TrustLabel.TRUSTED_INSTRUCTION
    assert snapshot.blocks[0].source.kind is SourceKind.INSTRUCTION
    user_blocks = [
        block
        for block in snapshot.blocks
        if block.source.ref_id == "assist-style:assist-invocation-unit"
    ]
    assert [block.trust for block in user_blocks] == [TrustLabel.UNTRUSTED_DATA]
    fragment_blocks = [block for block in snapshot.blocks if block.source.ref_id == "media:fixture"]
    assert [block.trust for block in fragment_blocks] == [TrustLabel.AUTHORIZED_DATA]

    with pytest.raises(ContextBudgetExceeded):
        builder.build_inference(
            invocation_id="assist-invocation-over-budget",
            model_call_id="assist-call:assist-invocation-over-budget",
            user_text="x" * 8192,
            user_ref="assist-style:assist-invocation-over-budget",
        )


def test_infer_purposes_carry_length_limits_and_review_budget() -> None:
    """Truncated drafts raised budgets; hidden reasoning tokens count toward them."""

    assert MEDIA_REVIEW_GENERATE.max_output_tokens == 1536
    assert MEDIA_REVIEW_GENERATE.max_output_tokens <= 2048
    assert MEDIA_DESCRIPTION_TRANSLATE.max_output_tokens == 2048
    assert MEDIA_PREFERENCES_ANALYZE.max_output_tokens == 2048
    assert MEDIA_REVIEW_GENERATE.reasoning_default is ReasoningSelection.OFF
    assert MEDIA_DESCRIPTION_TRANSLATE.reasoning_default is ReasoningSelection.OFF
    assert MEDIA_PREFERENCES_ANALYZE.reasoning_default is ReasoningSelection.OFF
    assert "不要输出思考过程" in MEDIA_REVIEW_GENERATE.instruction
    assert "不要输出思考过程" in MEDIA_PREFERENCES_ANALYZE.instruction
    assert AssistInferenceService._output_reserve(MEDIA_DESCRIPTION_TRANSLATE, 10) >= 512
    assert "不超过 400 字" in MEDIA_REVIEW_GENERATE.instruction
    assert "与原文长度相当" in MEDIA_DESCRIPTION_TRANSLATE.instruction
    assert "不超过 4000 字" in MEDIA_DESCRIPTION_TRANSLATE.instruction
    assert "不超过 300 字" in MEDIA_PREFERENCES_ANALYZE.instruction
    assert "各不超过 5 条" in MEDIA_PREFERENCES_ANALYZE.instruction
