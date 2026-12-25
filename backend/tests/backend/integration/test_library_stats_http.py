from __future__ import annotations

from pathlib import Path

from tests.backend.integration.test_http_media import _client, _config

from otakuneko_backend.http_api import create_app


def test_library_stats_returns_owner_scoped_media_type_counts(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path / "library-stats.sqlite3"))
    with _client(app) as client:
        assert client.get("/api/v2/library/stats").status_code == 401
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Stats Owner"},
        )
        assert setup.status_code == 201, setup.text
        empty = client.get("/api/v2/library/stats")
        assert empty.status_code == 200, empty.text
        assert empty.json()["total"] == 0
        assert set(empty.json()["by_media_type"]) == {
            "anime",
            "book",
            "game",
            "manga",
            "movie",
            "music",
            "other",
            "tv",
        }
        assert all(value == 0 for value in empty.json()["by_media_type"].values())

        for index, media_type in enumerate(("anime", "anime", "book", "game", "movie", "tv")):
            created = client.post(
                "/api/v2/library/media",
                headers={"Idempotency-Key": f"stats-media-{index}"},
                json={
                    "title": f"Synthetic {media_type} {index}",
                    "media_type": media_type,
                    "entity_kind": "work",
                },
            )
            assert created.status_code == 201, created.text
            added = client.post(
                "/api/v2/library/items",
                headers={"Idempotency-Key": f"stats-item-{index}"},
                json={"media_id": created.json()["media_id"], "status": "planned"},
            )
            assert added.status_code == 201, added.text
            item_id = (
                added.json()["item_id"]
                if "item_id" in added.json()
                else added.json()["library_item_id"]
            )

        stats = client.get("/api/v2/library/stats")
        assert stats.status_code == 200, stats.text
        assert stats.headers.get("cache-control") == "no-store"
        payload = stats.json()
        assert payload["total"] == 6
        assert payload["by_media_type"] == {
            "anime": 2,
            "book": 1,
            "game": 1,
            "manga": 0,
            "movie": 1,
            "music": 0,
            "other": 0,
            "tv": 1,
        }
        assert "items" not in payload

        removed = client.request(
            "DELETE",
            f"/api/v2/library/items/{item_id}",
            headers={"Idempotency-Key": "stats-remove-last"},
            json={"expected_revision": added.json()["revision"]},
        )
        assert removed.status_code == 204, removed.text
        after = client.get("/api/v2/library/stats").json()
        assert after["total"] == 5
        assert after["by_media_type"]["tv"] == 0
