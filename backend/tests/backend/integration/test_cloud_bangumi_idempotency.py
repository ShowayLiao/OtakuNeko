"""R02: Bangumi personal connect/disconnect honor the caller Idempotency-Key."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace

from tests.backend.integration.test_cloud_bangumi_account_http import (
    ACCOUNT_PATH,
    BOB_TOKEN,
    ROTATED,
    TOKEN,
    _client,
    _connect,
    _disconnect,
    _register,
    _Upstream,
)
from tests.backend.integration.test_cloud_trial_http import _trial_config

from otakuneko_backend.composition import build_services
from otakuneko_backend.http_api import create_app


def test_personal_connect_replays_and_rejects_reused_key_with_different_token(tmp_path) -> None:
    config = replace(_trial_config(tmp_path), bangumi_enabled=True)
    upstream = _Upstream()
    app = create_app(
        config=config, services=build_services(config, provider_http_client=upstream.client())
    )
    with _client(app) as alice, _client(app) as bob:
        _register(alice, "alice_idem")
        _register(bob, "bob_idem")
        key = "browser-generated-connect-key-1"

        # Invalid token never overwrites an existing working binding.
        first = _connect(alice, TOKEN, key=key)
        assert first.status_code == 200, first.text
        binding_id = first.json()["auth"]["binding_id"]
        assert first.json()["auth"]["identity"]["display_name"] == "Alice"

        # Lost response + user retry with the same key/token: one binding, same id.
        replay = _connect(alice, TOKEN, key=key)
        assert replay.status_code == 200, replay.text
        assert replay.json()["auth"]["binding_id"] == binding_id
        bindings = alice.get("/api/v2/account-bindings").json()
        assert len(bindings) == 1 and bindings[0]["status"] == "active"

        # Same key but different credential intent must conflict and not rotate.
        conflict = _connect(alice, ROTATED, key=key)
        assert conflict.status_code == 409, conflict.text
        assert conflict.json()["error"]["code"] == "request_key_reused"
        assert alice.get(ACCOUNT_PATH).json()["auth"]["binding_id"] == binding_id
        assert alice.get(ACCOUNT_PATH).json()["auth"]["identity"]["display_name"] == "Alice"

        # Same key across accounts is isolated by tenant/principal ledger scope.
        bob_ok = _connect(bob, BOB_TOKEN, key=key)
        assert bob_ok.status_code == 200, bob_ok.text
        assert bob_ok.json()["auth"]["binding_id"] != binding_id
        assert bob_ok.json()["auth"]["identity"]["display_name"] == "Bob"

        # An invalid credential cannot replace Alice's still-valid binding.
        bad = _connect(alice, "synthetic-not-a-valid-bangumi-token", key="invalid-attempt-key")
        assert bad.status_code == 400, bad.text
        assert bad.json()["error"]["code"] == "invalid_credential"
        current = alice.get(ACCOUNT_PATH).json()
        assert current["auth"]["status"] == "connected"
        assert current["auth"]["binding_id"] == binding_id
        assert current["auth"]["identity"]["display_name"] == "Alice"

        # Disconnect key replays without additional side effects.
        disconnect_key = "browser-generated-disconnect-key-1"
        off = _disconnect(alice, key=disconnect_key)
        assert off.status_code == 200, off.text
        assert off.json()["auth"]["status"] == "disconnected"
        again = _disconnect(alice, key=disconnect_key)
        assert again.status_code == 200, again.text
        assert again.json()["auth"]["status"] == "disconnected"
        assert bob.get(ACCOUNT_PATH).json()["auth"]["status"] == "connected"

        # Rebind a new active binding; reusing the old disconnect key conflicts
        # instead of revoking this different binding, and leaves it healthy.
        rebound = _connect(alice, ROTATED, key="rebind-new-key")
        assert rebound.status_code == 200, rebound.text
        new_binding = rebound.json()["auth"]["binding_id"]
        assert new_binding != binding_id
        stale_intent = _disconnect(alice, key=disconnect_key)
        assert stale_intent.status_code == 409, stale_intent.text
        assert stale_intent.json()["error"]["code"] == "request_key_reused"
        still_on = alice.get(ACCOUNT_PATH).json()
        assert still_on["auth"]["status"] == "connected"
        assert still_on["auth"]["binding_id"] == new_binding
        assert still_on["auth"]["identity"]["display_name"] == "Alice Renamed"

        for response in (first, replay, bob_ok, off, again, rebound):
            for secret in (TOKEN, ROTATED, BOB_TOKEN):
                assert secret not in response.text


def test_personal_connect_and_disconnect_require_idempotency_key(tmp_path) -> None:
    config = replace(_trial_config(tmp_path), bangumi_enabled=True)
    upstream = _Upstream()
    app = create_app(
        config=config, services=build_services(config, provider_http_client=upstream.client())
    )
    with _client(app) as alice:
        _register(alice, "missing_key")
        for path in ("/connect", "/disconnect"):
            headers = {"x-provider-credential": TOKEN} if path == "/connect" else {}
            response = alice.post(ACCOUNT_PATH + path, json={}, headers=headers)
            assert response.status_code == 400, response.text
            assert response.json()["error"]["code"] == "invalid_request_key"
    assert upstream.requests == []


def test_completed_connect_replays_without_upstream_access_when_provider_is_down(tmp_path) -> None:
    config = replace(_trial_config(tmp_path), bangumi_enabled=True)
    upstream = _Upstream()
    app = create_app(
        config=config, services=build_services(config, provider_http_client=upstream.client())
    )
    key = "synthetic-lost-response-bind-key"
    with _client(app) as alice:
        _register(alice, "alice_replay_outage")
        first = _connect(alice, TOKEN, key=key)
        assert first.status_code == 200, first.text
        binding_id = first.json()["auth"]["binding_id"]
        assert len(upstream.requests) == 1
        assert [request.url.path for request in upstream.requests] == ["/v0/me"]
        assert upstream.requests[0].headers["authorization"] == f"Bearer {TOKEN}"

        # The first response may have been lost. The upstream is now unavailable,
        # yet an identical completed request must replay the durable local result
        # without another read-only verification call.
        upstream.unavailable = True
        replay = _connect(alice, TOKEN, key=key)
        assert replay.status_code == 200, replay.text
        assert replay.json()["auth"]["status"] == "connected"
        assert replay.json()["auth"]["binding_id"] == binding_id
        assert replay.json()["auth"]["identity"]["display_name"] == "Alice"
        assert len(upstream.requests) == 1

        # The completed intent check happens before upstream too: reusing the
        # same key with a different token conflicts without any external call.
        reused = _connect(alice, ROTATED, key=key)
        assert reused.status_code == 409, reused.text
        assert reused.json()["error"]["code"] == "request_key_reused"
        assert len(upstream.requests) == 1

        # A new key is a new intent: it performs the read-only verification,
        # fails while upstream is down, and must not strand the key as claimed.
        new_key = "synthetic-new-reauth-key-during-outage"
        down = _connect(alice, ROTATED, key=new_key)
        assert down.status_code >= 500, down.text
        assert len(upstream.requests) == 2
        bindings = alice.get("/api/v2/account-bindings").json()
        assert len(bindings) == 1
        assert bindings[0]["status"] == "active"
        assert bindings[0]["binding_id"] == binding_id
        assert bindings[0]["profile"]["display_name"] == "Alice"

        upstream.unavailable = False
        recovered = _connect(alice, ROTATED, key=new_key)
        assert recovered.status_code == 200, recovered.text
        assert recovered.json()["auth"]["binding_id"] == binding_id
        assert recovered.json()["auth"]["identity"]["display_name"] == "Alice Renamed"
        assert len(upstream.requests) == 3

        # A subsequent replay of the first completed key still returns the
        # original binding id; it never re-verifies or rotates the newer token.
        final_replay = _connect(alice, TOKEN, key=key)
        assert final_replay.status_code == 200, final_replay.text
        assert final_replay.json()["auth"]["binding_id"] == binding_id
        assert len(upstream.requests) == 3

    database = sqlite3.connect(config.sqlite_path)
    try:
        database.row_factory = sqlite3.Row
        ledger = [dict(row) for row in database.execute("SELECT * FROM idempotency_records")]
        stored = [dict(row) for row in database.execute("SELECT * FROM account_credentials")]
        bindings = [dict(row) for row in database.execute("SELECT * FROM account_bindings")]
        assert any(row["action"] == "account.binding.connect" for row in ledger)
        serialized = json.dumps([ledger, stored, bindings], default=str)
        for secret in (TOKEN, ROTATED, BOB_TOKEN):
            assert secret not in serialized
    finally:
        database.close()
