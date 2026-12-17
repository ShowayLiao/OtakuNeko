"""End-to-end lifecycle tests for managed attachments over the real HTTP app.

The tests deliberately exercise the application through ``create_app`` so the
authentication, CSRF, migration, service wiring and storage paths are verified
together. Synthetic bytes only: no external files, no network.
"""

from __future__ import annotations

import hashlib
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote, urlsplit

import pytest
from starlette.testclient import TestClient

from otakuneko_backend.config import BackendConfig
from otakuneko_backend.http_api import create_app
from otakuneko_infrastructure.attachment_repository import AttachmentRepository
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_services.attachments import (
    AttachmentLinked,
    AttachmentRecord,
    AttachmentStatus,
)

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _png(payload_size: int) -> bytes:
    assert payload_size > len(PNG_SIGNATURE)
    return PNG_SIGNATURE + b"\x5a" * (payload_size - len(PNG_SIGNATURE))


def _config(
    database_path: Path,
    attachment_dir: Path | None,
    *,
    max_bytes: int = 20 * 1024 * 1024,
    quota_bytes: int = 200 * 1024 * 1024,
) -> BackendConfig:
    return BackendConfig(
        database_backend="sqlite",
        sqlite_path=database_path,
        postgres_dsn=None,
        local_setup_secret="test-only-setup-secret",
        trusted_issuers=frozenset(),
        allow_remote_registration=False,
        http_cursor_secret="test-only-http-cursor-secret-with-32-bytes",
        attachment_data_dir=attachment_dir,
        attachment_max_bytes=max_bytes,
        attachment_quota_bytes=quota_bytes,
    )


def _client(
    app,
    *,
    address: tuple[str, int] = ("127.0.0.1", 43120),
    base_url: str = "http://127.0.0.1",
) -> TestClient:
    parsed = urlsplit(base_url)
    return TestClient(
        app,
        client=address,
        base_url=base_url,
        headers={"Origin": f"{parsed.scheme}://{parsed.netloc}"},
    )


def _setup_owner(client: TestClient) -> dict[str, str]:
    response = client.post(
        "/api/v2/auth/setup",
        headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
        json={"display_name": "Local Owner"},
    )
    assert response.status_code == 201
    me = client.get("/api/v2/me")
    assert me.status_code == 200
    return dict(me.json())


def _upload(
    client: TestClient,
    data: bytes,
    *,
    filename: str | None = "screen.png",
    content_type: str | None = "image/png",
):
    headers: dict[str, str] = {}
    if filename is not None:
        headers["X-OtakuNeko-Filename"] = quote(filename, safe="")
    if content_type is not None:
        headers["Content-Type"] = content_type
    return client.post("/api/v2/attachments", content=data, headers=headers)


def _insert_foreign_record(database_path: Path, **overrides: str) -> str:
    now = datetime.now(UTC)
    defaults = {
        "attachment_id": "att_" + "f" * 32,
        "owner_ref": "someone-else",
        "tenant_id": "tenant-other",
        "filename": "private.png",
        "content_type": "image/png",
        "sha256": "0" * 64,
    }
    values = {**defaults, **overrides}
    record = AttachmentRecord(
        attachment_id=values["attachment_id"],
        owner_ref=values["owner_ref"],
        tenant_id=values["tenant_id"],
        filename=values["filename"],
        content_type=values["content_type"],
        size_bytes=8,
        sha256=values["sha256"],
        status=AttachmentStatus.READY,
        created_at=now,
        updated_at=now,
    )
    AttachmentRepository(SqliteDatabase(database_path)).create(record)
    return record.attachment_id


def test_upload_metadata_content_and_restart(tmp_path: Path) -> None:
    database_path = tmp_path / "business.sqlite3"
    attachment_dir = tmp_path / "attachments"
    config = _config(database_path, attachment_dir)
    data = _png(512)

    app = create_app(config=config)
    with _client(app) as client:
        _setup_owner(client)
        response = _upload(client, data)
        assert response.status_code == 201
        metadata = response.json()
        assert metadata["attachment_id"].startswith("att_")
        assert metadata["filename"] == "screen.png"
        assert metadata["content_type"] == "image/png"
        assert metadata["size_bytes"] == len(data)
        assert metadata["sha256"] == hashlib.sha256(data).hexdigest()
        assert metadata["status"] == "ready"
        assert metadata["failure_reason"] is None
        assert response.headers["cache-control"] == "no-store"
        # Only client-safe metadata: owner/tenant and storage keys stay internal.
        assert set(metadata) == {
            "attachment_id",
            "filename",
            "content_type",
            "size_bytes",
            "sha256",
            "status",
            "created_at",
            "updated_at",
            "failure_reason",
        }

        attachment_id = metadata["attachment_id"]
        fetched = client.get(f"/api/v2/attachments/{attachment_id}")
        assert fetched.status_code == 200
        assert fetched.json() == metadata
        assert (attachment_dir / "objects" / attachment_id).is_file()

        content = client.get(f"/api/v2/attachments/{attachment_id}/content")
        assert content.status_code == 200
        assert content.content == data
        assert content.headers["content-type"] == "image/png"
        assert content.headers["x-content-type-options"] == "nosniff"

    # A fresh application process over the same database and storage root must
    # still authorize and serve the already-uploaded object.
    restarted_app = create_app(config=config)
    with _client(restarted_app) as restarted:
        relogin = restarted.post("/api/v2/auth/sessions/local")
        assert relogin.status_code == 200
        again = restarted.get(f"/api/v2/attachments/{attachment_id}")
        assert again.status_code == 200
        assert again.json()["sha256"] == metadata["sha256"]
        restored = restarted.get(f"/api/v2/attachments/{attachment_id}/content")
        assert restored.status_code == 200
        assert restored.content == data


def test_upload_requires_body_filename_and_content_type(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path / "business.sqlite3", tmp_path / "attachments"))
    with _client(app) as client:
        _setup_owner(client)
        assert _upload(client, _png(32), filename=None).status_code == 400
        assert _upload(client, _png(32), content_type=None).status_code == 400
        assert _upload(client, b"").status_code == 400

        missing = client.post(
            "/api/v2/attachments",
            headers={"Content-Type": "image/png"},
            content=b"",
        )
        assert missing.status_code == 400
        assert missing.json() == {"error": {"code": "invalid_request"}}


def test_upload_too_large_is_rejected_and_leaves_no_row(tmp_path: Path) -> None:
    app = create_app(
        config=_config(tmp_path / "business.sqlite3", tmp_path / "attachments", max_bytes=1024)
    )
    with _client(app) as client:
        _setup_owner(client)
        response = _upload(client, _png(4096))
        assert response.status_code == 413
        assert response.json() == {"error": {"code": "attachment_too_large"}}
        objects = tmp_path / "attachments" / "objects"
        assert not any(objects.iterdir()) if objects.is_dir() else True
        temporary = tmp_path / "attachments" / "temporary"
        assert not list(temporary.glob("*.part")) if temporary.is_dir() else True


def test_upload_rejects_mismatched_or_unlisted_content(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path / "business.sqlite3", tmp_path / "attachments"))
    with _client(app) as client:
        _setup_owner(client)
        fake_png = _upload(client, b"this is definitely not a png", content_type="image/png")
        assert fake_png.status_code == 415
        assert fake_png.json() == {"error": {"code": "attachment_unsupported"}}

        disallowed = _upload(client, b"PK\x03\x04zip", content_type="application/zip")
        assert disallowed.status_code == 415
        assert disallowed.json() == {"error": {"code": "attachment_unsupported"}}

        assert _upload(client, b"not utf-8 \xff\xfe", content_type="text/plain").status_code == 415


def test_upload_sanitizes_filename_path_traversal(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path / "business.sqlite3", tmp_path / "attachments"))
    with _client(app) as client:
        _setup_owner(client)
        response = _upload(client, _png(32), filename="../../etc/passwd.png")
        assert response.status_code == 201
        filename = response.json()["filename"]
        assert filename == "passwd.png"
        assert "/" not in filename and "\\" not in filename and ".." not in filename

        # A filename reduced to nothing usable is refused instead of guessed.
        rejected = _upload(client, _png(32), filename="..")
        assert rejected.status_code == 415


def test_cross_owner_and_cross_tenant_reads_are_not_found(tmp_path: Path) -> None:
    database_path = tmp_path / "business.sqlite3"
    app = create_app(config=_config(database_path, tmp_path / "attachments"))
    with _client(app) as client:
        owner = _setup_owner(client)
        other_owner = _insert_foreign_record(
            database_path, owner_ref="someone-else", tenant_id=owner["tenant_id"]
        )
        other_tenant = _insert_foreign_record(
            database_path,
            attachment_id="att_" + "e" * 32,
            owner_ref=owner["user_id"],
            tenant_id="tenant-other",
        )
        for attachment_id in (other_owner, other_tenant):
            fetched = client.get(f"/api/v2/attachments/{attachment_id}")
            assert fetched.status_code == 404
            assert fetched.json() == {"error": {"code": "attachment_not_found"}}
            assert client.get(f"/api/v2/attachments/{attachment_id}/content").status_code == 404
            assert client.delete(f"/api/v2/attachments/{attachment_id}").status_code == 404
        assert client.get("/api/v2/attachments/att_" + "9" * 32).status_code == 404


def test_quota_is_enforced_per_owner(tmp_path: Path) -> None:
    app = create_app(
        config=_config(
            tmp_path / "business.sqlite3",
            tmp_path / "attachments",
            max_bytes=1024,
            quota_bytes=2048,
        )
    )
    with _client(app) as client:
        _setup_owner(client)
        assert _upload(client, _png(900)).status_code == 201
        assert _upload(client, _png(900)).status_code == 201
        over_quota = _upload(client, _png(900))
        assert over_quota.status_code == 429
        assert over_quota.json() == {"error": {"code": "attachment_quota_exceeded"}}


def test_cancel_deletes_unlinked_object_and_is_idempotent(tmp_path: Path) -> None:
    attachment_dir = tmp_path / "attachments"
    app = create_app(config=_config(tmp_path / "business.sqlite3", attachment_dir))
    with _client(app) as client:
        _setup_owner(client)
        uploaded = _upload(client, _png(256)).json()
        attachment_id = uploaded["attachment_id"]
        object_path = attachment_dir / "objects" / attachment_id
        assert object_path.is_file()

        first = client.delete(f"/api/v2/attachments/{attachment_id}")
        assert first.status_code == 204
        assert not object_path.exists()
        assert client.delete(f"/api/v2/attachments/{attachment_id}").status_code == 204
        assert client.get(f"/api/v2/attachments/{attachment_id}").json()["status"] == "cancelled"
        assert client.get(f"/api/v2/attachments/{attachment_id}/content").status_code == 404


def test_link_protects_attachment_from_cancel(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path / "business.sqlite3", tmp_path / "attachments"))
    with _client(app) as client:
        owner = _setup_owner(client)
        second = _upload(client, _png(128)).json()["attachment_id"]

        services = app.state.backend_services
        service = services.attachments
        assert service is not None
        identity = SimpleNamespace(owner_ref=owner["user_id"], tenant_id=owner["tenant_id"])
        service.link_to_message(
            identity,
            attachment_ids=[second],
            run_id="run-1",
            entry_id="entry-1",
        )
        assert service.referenced_attachments(identity, run_ids=["run-1"]) == {"run-1": (second,)}
        assert service.links_for_run(identity, "run-1") == (second,)
        # Re-linking the same message reference is idempotent.
        service.link_to_message(
            identity, attachment_ids=[second], run_id="run-1", entry_id="entry-1"
        )

        blocked = client.delete(f"/api/v2/attachments/{second}")
        assert blocked.status_code == 409
        assert blocked.json() == {"error": {"code": "attachment_linked"}}
        with pytest.raises(AttachmentLinked):
            service.cancel(identity, second)


def test_cleanup_orphans_removes_unlinked_rows_and_stale_temporary_files(
    tmp_path: Path,
) -> None:
    attachment_dir = tmp_path / "attachments"
    app = create_app(config=_config(tmp_path / "business.sqlite3", attachment_dir))
    with _client(app) as client:
        owner = _setup_owner(client)
        orphan = _upload(client, _png(64)).json()["attachment_id"]
        linked = _upload(client, _png(64)).json()["attachment_id"]
        service = app.state.backend_services.attachments
        assert service is not None
        identity = SimpleNamespace(owner_ref=owner["user_id"], tenant_id=owner["tenant_id"])
        service.link_to_message(identity, attachment_ids=[linked], run_id="run-2", entry_id="e2")

        # A crashed upload can only leave a temporary part file behind; cleanup
        # must remove it without requiring a metadata row.
        stale_part = attachment_dir / "temporary" / "crashed.part"
        stale_part.parent.mkdir(parents=True, exist_ok=True)
        stale_part.write_bytes(b"partial")
        old_timestamp = time.time() - 7200
        os.utime(stale_part, (old_timestamp, old_timestamp))

        time.sleep(0.05)
        assert service.cleanup_orphans(older_than_seconds=0) == 1
        assert not (attachment_dir / "objects" / orphan).exists()
        assert not stale_part.exists()
        assert client.get(f"/api/v2/attachments/{orphan}").status_code == 404
        assert client.get(f"/api/v2/attachments/{linked}").status_code == 200
        # The service stays usable after cleanup, including a fresh upload.
        assert _upload(client, _png(64)).status_code == 201


def test_unconfigured_storage_fails_closed(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path / "business.sqlite3", None))
    with _client(app) as client:
        _setup_owner(client)
        response = _upload(client, _png(32))
        assert response.status_code == 503
        assert response.json() == {"error": {"code": "attachment_unavailable"}}
        assert app.state.backend_services.attachments is None
