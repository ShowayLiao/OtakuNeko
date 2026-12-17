import json
from dataclasses import replace
from pathlib import Path
from tests.backend.integration.test_http_media import _client, _config
from otakuneko_backend.composition import build_services
from otakuneko_backend.http_api import create_app

tmp = Path(".artifacts/p6probe"); tmp.mkdir(parents=True, exist_ok=True)
config = replace(_config(tmp / "probe.sqlite3"), bangumi_enabled=True)
services = build_services(config)
app = create_app(config=config, services=services)
with _client(app) as client:
    client.post("/api/v2/auth/setup", headers={"X-Local-Setup-Secret": "test-only-setup-secret"}, json={"display_name": "P"})
    views = {i["id"]: i for i in client.get("/api/v2/catalog/providers").json()["items"]}
    print("views:", json.dumps(views, indent=1)[:1200])
    body = client.get("/api/v2/catalog/search", params={"query": "X", "limit": 3}).json()
    print("search keys:", sorted(body))
    print("queried:", body["queried_sources"], "skipped:", body["skipped_sources"], "providers:", body["providers"])
    client.post("/api/v2/catalog/providers/bangumi/actions/disable", json={"expected_revision": views["bangumi"]["revision"]})
    v2 = {i["id"]: i for i in client.get("/api/v2/catalog/providers").json()["items"]}
    print("after disable api:", v2["bangumi"]["enabled"], v2["bangumi.archive"]["enabled"], v2["bangumi"]["availability"], v2["bangumi.archive"]["availability"])
    body2 = client.get("/api/v2/catalog/search", params={"query": "X", "limit": 3}).json()
    print("2 queried:", body2["queried_sources"], "skipped:", body2["skipped_sources"], "providers:", body2["providers"], "partial:", body2["partial"])
