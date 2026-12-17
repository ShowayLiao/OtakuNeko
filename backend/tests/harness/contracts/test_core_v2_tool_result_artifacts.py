"""C1 契约：ToolResult 原文 Artifact 的引用、校验、投影与持久化边界。"""

from __future__ import annotations

import json

import pytest

from harness_adapters.state.inmemory import InMemoryToolResultArtifacts
from harness_adapters.state.schema import SCHEMA_VERSION
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_core.contracts.artifacts import (
    ARTIFACT_ERROR_RUN_QUOTA_EXCEEDED,
    ARTIFACT_MEDIA_TYPE_JSON,
    ARTIFACT_REF_PREFIX,
    MAX_ARTIFACT_PREVIEW_CHARS,
    TOOL_RESULT_READ_CAPABILITY_ID,
    ArtifactError,
    ToolResultArtifactDraft,
    artifact_byte_size,
    artifact_digest,
    artifact_ref_for,
    is_artifact_ref,
    make_artifact_preview,
)
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.tools import ToolErrorCategory, ToolResult, ToolStatus
from harness_core.events.observations import Observation, project_tool_result_for_observation

_CONTENT = '{"text":"full original payload"}'


def _draft(
    content: str = _CONTENT,
    *,
    run_id: str = "run-1",
    invocation_id: str = "inv-1",
    tenant_id: str = "tenant-1",
    principal_id: str = "user-1",
    capture_reason: str = "output_too_large",
    created_at: str | None = None,
) -> ToolResultArtifactDraft:
    return ToolResultArtifactDraft(
        artifact_ref=artifact_ref_for(content),
        run_id=run_id,
        invocation_id=invocation_id,
        tenant_id=tenant_id,
        principal_id=principal_id,
        capture_reason=capture_reason,
        media_type=ARTIFACT_MEDIA_TYPE_JSON,
        byte_size=artifact_byte_size(content),
        sha256=artifact_digest(content),
        preview=make_artifact_preview(content),
        content=content,
        created_at=created_at,
    )


def _artifact_result(**overrides: object) -> ToolResult:
    values: dict[str, object] = {
        "invocation_id": "inv-1",
        "status": ToolStatus.SUCCEEDED,
        "output": {"text": "ok"},
        "artifact_ref": artifact_ref_for(_CONTENT),
        "artifact_bytes": artifact_byte_size(_CONTENT),
        "artifact_preview": make_artifact_preview(_CONTENT),
    }
    values.update(overrides)
    return ToolResult(**values)


def test_artifact_reference_is_content_addressed_and_validated() -> None:
    assert artifact_ref_for(_CONTENT) == ARTIFACT_REF_PREFIX + artifact_digest(_CONTENT)
    assert artifact_ref_for(_CONTENT) != artifact_ref_for(_CONTENT + "x")
    assert is_artifact_ref(artifact_ref_for(_CONTENT))
    assert not is_artifact_ref("artifact:sha256:not-a-digest")
    assert not is_artifact_ref(_CONTENT)

    short = "tiny"
    assert make_artifact_preview(short) == short
    long_text = "x" * (MAX_ARTIFACT_PREVIEW_CHARS + 100)
    preview = make_artifact_preview(long_text)
    assert preview.startswith("x" * MAX_ARTIFACT_PREVIEW_CHARS)
    assert preview.endswith("…")
    assert len(preview) == MAX_ARTIFACT_PREVIEW_CHARS + 1

    digest = artifact_digest(_CONTENT)
    with pytest.raises(ContractValidationError):
        ToolResultArtifactDraft(
            artifact_ref="artifact:sha256:bad",
            run_id="run-1",
            invocation_id="inv-1",
            tenant_id="tenant-1",
            principal_id="user-1",
            capture_reason="output_too_large",
            media_type=ARTIFACT_MEDIA_TYPE_JSON,
            byte_size=artifact_byte_size(_CONTENT),
            sha256=digest,
            preview=make_artifact_preview(_CONTENT),
            content=_CONTENT,
        )
    with pytest.raises(ContractValidationError):
        _draft(capture_reason="not_a_capture_reason")


def test_tool_result_artifact_fields_roundtrip_and_reject_inconsistent_combinations() -> None:
    result = _artifact_result()
    assert ToolResult.from_dict(result.to_dict()) == result
    assert result.to_dict()["artifact_ref"] == result.artifact_ref

    failed = _artifact_result(
        status=ToolStatus.FAILED,
        output=None,
        error_category=ToolErrorCategory.INTERNAL,
        error_code="artifact_store_failed",
        artifact_ref=None,
        artifact_bytes=None,
        artifact_preview=None,
        artifact_error="artifact_store_failed",
    )
    assert ToolResult.from_dict(failed.to_dict()) == failed

    with pytest.raises(ContractValidationError):
        _artifact_result(artifact_bytes=None)
    with pytest.raises(ContractValidationError):
        _artifact_result(artifact_preview=None)
    with pytest.raises(ContractValidationError):
        _artifact_result(artifact_ref=None)
    with pytest.raises(ContractValidationError):
        _artifact_result(artifact_ref="artifact:sha256:bad")
    with pytest.raises(ContractValidationError):
        _artifact_result(artifact_preview="x" * (MAX_ARTIFACT_PREVIEW_CHARS + 2))
    with pytest.raises(ContractValidationError):
        _artifact_result(artifact_error="artifact_unavailable")


def test_observation_content_carries_preview_and_read_hint_not_public_events() -> None:
    result = _artifact_result()
    projected = project_tool_result_for_observation(result)
    assert projected.artifact_ref == result.artifact_ref

    observation = Observation.from_result(
        capability_id="anime.search",
        action_id="search",
        result=result,
    )
    payload = json.loads(observation.content)
    artifact = payload["artifact"]
    assert artifact["ref"] == result.artifact_ref
    assert artifact["bytes"] == result.artifact_bytes
    assert artifact["preview"] == result.artifact_preview
    assert artifact["read_with"] == TOOL_RESULT_READ_CAPABILITY_ID

    unavailable = Observation.from_result(
        capability_id="anime.search",
        action_id="search",
        result=_artifact_result(
            status=ToolStatus.FAILED,
            output=None,
            error_category=ToolErrorCategory.VALIDATION,
            error_code="output_too_large",
            artifact_ref=None,
            artifact_bytes=None,
            artifact_preview=None,
            artifact_error="artifact_store_failed",
        ),
    )
    assert json.loads(unavailable.content)["artifact_error"] == "artifact_store_failed"


def test_sqlite_artifact_store_is_owner_scoped_idempotent_and_bounded(tmp_path) -> None:
    async def scenario() -> None:
        with SQLiteRunJournal(tmp_path / "journal.sqlite3") as journal:
            assert (
                int(journal._connection.execute("PRAGMA user_version").fetchone()[0])
                == SCHEMA_VERSION
            )
            stored = await journal.store(_draft())
            assert stored.artifact_ref == artifact_ref_for(_CONTENT)
            assert stored.content == _CONTENT
            again = await journal.store(_draft())
            assert again.created_at == stored.created_at
            count = journal._connection.execute(
                "SELECT COUNT(*) FROM tool_result_artifacts"
            ).fetchone()[0]
            assert int(count) == 1

            assert (
                await journal.load(
                    stored.artifact_ref,
                    tenant_id="tenant-1",
                    principal_id="user-1",
                )
            ) is not None
            assert (
                await journal.load(
                    stored.artifact_ref,
                    tenant_id="tenant-2",
                    principal_id="user-1",
                )
            ) is None
            assert (
                await journal.load(
                    stored.artifact_ref,
                    tenant_id="tenant-1",
                    principal_id="other-user",
                )
            ) is None

            orphan = _draft(
                '{"text":"orphan"}',
                run_id="orphan-run",
                invocation_id="orphan-inv",
                created_at="2020-01-01T00:00:00Z",
            )
            await journal.store(orphan)
            assert await journal.prune_orphans(older_than_seconds=86_400.0) == 1
            assert (
                await journal.load(
                    orphan.artifact_ref,
                    tenant_id="tenant-1",
                    principal_id="user-1",
                )
                is None
            )

            big = '{"text":"' + "x" * 5_000_000 + '"}'
            await journal.store(_draft(big, run_id="quota-run", invocation_id="quota-1"))
            with pytest.raises(ArtifactError) as raised:
                await journal.store(
                    _draft(
                        '{"text":"' + "y" * 4_000_000 + '"}',
                        run_id="quota-run",
                        invocation_id="quota-2",
                    )
                )
            assert raised.value.code == ARTIFACT_ERROR_RUN_QUOTA_EXCEEDED
            assert await journal.purge_run("quota-run") == 1

            journal._connection.execute(
                "INSERT INTO run_owners (run_id, tenant_id, principal_id, session_id) "
                "VALUES (?, ?, ?, ?)",
                ("session-run", "tenant-1", "user-1", "session-1"),
            )
            await journal.store(
                _draft(
                    '{"text":"session"}',
                    run_id="session-run",
                    invocation_id="session-inv",
                )
            )
            assert (
                await journal.purge_session(
                    tenant_id="tenant-1",
                    principal_id="user-1",
                    session_id="session-1",
                )
                == 1
            )

    import asyncio

    asyncio.run(scenario())


def test_sqlite_artifacts_keep_per_run_ownership_for_identical_content(tmp_path) -> None:
    """相同内容被两个 Run 捕获时是两个 Artifact：互不覆盖、删除一方不影响另一方。"""

    async def scenario() -> None:
        with SQLiteRunJournal(tmp_path / "journal.sqlite3") as journal:
            first = await journal.store(_draft(run_id="run-a", invocation_id="inv-a"))
            second = await journal.store(_draft(run_id="run-b", invocation_id="inv-b"))
            assert second.artifact_ref == first.artifact_ref
            count = journal._connection.execute(
                "SELECT COUNT(*) FROM tool_result_artifacts WHERE artifact_ref = ?",
                (first.artifact_ref,),
            ).fetchone()[0]
            assert int(count) == 2
            loaded_a = await journal.load(
                first.artifact_ref,
                tenant_id="tenant-1",
                principal_id="user-1",
                run_id="run-a",
            )
            loaded_b = await journal.load(
                first.artifact_ref,
                tenant_id="tenant-1",
                principal_id="user-1",
                run_id="run-b",
            )
            assert loaded_a is not None and loaded_a.invocation_id == "inv-a"
            assert loaded_b is not None and loaded_b.invocation_id == "inv-b"
            assert (
                await journal.load(
                    first.artifact_ref,
                    tenant_id="tenant-1",
                    principal_id="user-1",
                    run_id="run-other",
                )
                is None
            )
            assert (
                await journal.load(
                    first.artifact_ref,
                    tenant_id="tenant-2",
                    principal_id="user-1",
                    run_id="run-a",
                )
                is None
            )
            assert await journal.purge_run("run-a") == 1
            assert (
                await journal.load(
                    first.artifact_ref,
                    tenant_id="tenant-1",
                    principal_id="user-1",
                    run_id="run-b",
                )
                is not None
            )

    import asyncio

    asyncio.run(scenario())


def test_inmemory_artifact_store_matches_port_contract() -> None:
    async def scenario() -> None:
        store = InMemoryToolResultArtifacts()
        stored = await store.store(_draft())
        assert (
            await store.load(
                stored.artifact_ref,
                tenant_id="tenant-1",
                principal_id="user-1",
            )
            is not None
        )
        assert (
            await store.load(
                stored.artifact_ref,
                tenant_id="tenant-1",
                principal_id="other",
            )
            is None
        )
        assert await store.store(_draft()) == stored
        other_run = await store.store(_draft(run_id="run-2", invocation_id="inv-2"))
        assert other_run.artifact_ref == stored.artifact_ref
        assert (
            await store.load(
                stored.artifact_ref,
                tenant_id="tenant-1",
                principal_id="user-1",
                run_id="run-2",
            )
            is not None
        )
        assert (
            await store.load(
                stored.artifact_ref,
                tenant_id="tenant-1",
                principal_id="user-1",
                run_id="run-missing",
            )
            is None
        )
        assert await store.purge_run("run-1") == 1
        assert (
            await store.load(
                stored.artifact_ref,
                tenant_id="tenant-1",
                principal_id="user-1",
                run_id="run-2",
            )
            is not None
        )
        assert await store.purge_run("run-2") == 1
        assert await store.prune_orphans() == 0

        store.bind_run("bound-run", session_id="bound-session")
        await store.store(
            _draft(
                '{"text":"bound"}',
                run_id="bound-run",
                invocation_id="bound-inv",
            )
        )
        assert (
            await store.purge_session(
                tenant_id="tenant-1",
                principal_id="user-1",
                session_id="bound-session",
            )
            == 1
        )

    import asyncio

    asyncio.run(scenario())


def test_schema_v14_database_migrates_to_current_version_without_backfill(tmp_path) -> None:
    """旧 Journal（schema v14）就地升级到当前版本。

    新增 Artifact / 事件 Outbox 结构，不回填旧结果。
    """

    import sqlite3

    from harness_adapters.state import schema as schema_module

    path = tmp_path / "legacy-journal.sqlite3"
    connection = sqlite3.connect(str(path))
    try:
        for version in range(1, 15):
            for statement in getattr(schema_module, f"SCHEMA_V{version}"):
                connection.execute(statement)
        connection.execute("PRAGMA user_version = 14")
        connection.commit()
    finally:
        connection.close()

    with SQLiteRunJournal(path) as journal:
        assert (
            int(journal._connection.execute("PRAGMA user_version").fetchone()[0]) == SCHEMA_VERSION
        )
        tables = {
            str(row[0])
            for row in journal._connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert "tool_result_artifacts" in tables
        assert (
            int(
                journal._connection.execute(
                    "SELECT COUNT(*) FROM tool_result_artifacts"
                ).fetchone()[0]
            )
            == 0
        )
        # 旧 Journal 表保持不变，升级不要求回填已有 invocation_results。
        assert (
            int(
                journal._connection.execute("SELECT COUNT(*) FROM invocation_results").fetchone()[0]
            )
            == 0
        )


def test_schema_v16_database_migrates_to_v17_and_keeps_artifact_ownership(tmp_path) -> None:
    """v16 已有 Artifact 行迁移到 (run_id, artifact_ref) 主键后仍按原 Run 可读。"""

    import asyncio
    import sqlite3
    from datetime import UTC, datetime

    from harness_adapters.state import schema as schema_module

    path = tmp_path / "v16-journal.sqlite3"
    connection = sqlite3.connect(str(path))
    try:
        for version in range(1, 17):
            for statement in getattr(schema_module, f"SCHEMA_V{version}"):
                connection.execute(statement)
        connection.execute("PRAGMA user_version = 16")
        legacy_content = '{"text":"legacy artifact"}'
        legacy_ref = artifact_ref_for(legacy_content)
        connection.execute(
            """INSERT INTO tool_result_artifacts (
                   artifact_ref, run_id, invocation_id, tenant_id, principal_id,
                   capture_reason, media_type, byte_size, sha256, preview,
                   content, created_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                legacy_ref,
                "legacy-run",
                "legacy-inv",
                "tenant-1",
                "user-1",
                "output_too_large",
                ARTIFACT_MEDIA_TYPE_JSON,
                artifact_byte_size(legacy_content),
                artifact_digest(legacy_content),
                make_artifact_preview(legacy_content),
                legacy_content,
                datetime.now(UTC).isoformat(),
            ),
        )
        connection.commit()
    finally:
        connection.close()

    async def scenario() -> None:
        with SQLiteRunJournal(path) as journal:
            assert (
                int(journal._connection.execute("PRAGMA user_version").fetchone()[0])
                == SCHEMA_VERSION
            )
            legacy = await journal.load(
                legacy_ref,
                tenant_id="tenant-1",
                principal_id="user-1",
                run_id="legacy-run",
            )
            assert legacy is not None and legacy.content == legacy_content
            # 同一内容被新 Run 捕获时写入独立行，不再复用旧 Run 的归属。
            new = await journal.store(
                _draft(legacy_content, run_id="new-run", invocation_id="new-inv")
            )
            assert new.artifact_ref == legacy_ref
            assert (
                await journal.load(
                    legacy_ref,
                    tenant_id="tenant-1",
                    principal_id="user-1",
                    run_id="new-run",
                )
            ) is not None
            assert await journal.purge_run("legacy-run") == 1
            assert (
                await journal.load(
                    legacy_ref,
                    tenant_id="tenant-1",
                    principal_id="user-1",
                    run_id="new-run",
                )
            ) is not None

    asyncio.run(scenario())
