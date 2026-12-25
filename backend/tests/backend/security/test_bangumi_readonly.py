from __future__ import annotations

import asyncio
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from otakuneko_infrastructure.providers.bangumi.account_connector import (
    BangumiAccountConnector,
)
from otakuneko_infrastructure.providers.bangumi.lookup import BangumiLookup
from otakuneko_infrastructure.providers.http import BangumiReadonlyHttpClient
from otakuneko_services.account_sync import (
    CollectionPageRequest,
)
from otakuneko_services.provider_contracts import (
    ProviderDetailRequest,
    ProviderEntityRef,
    ProviderError,
    ProviderSearchRequest,
)

SECRET = "oauth-canary-user-secret-82c1"


def _run(awaitable):
    return asyncio.run(awaitable)


def test_bangumi_business_write_request_is_rejected_before_transport():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"ok": True})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    transport = BangumiReadonlyHttpClient(client)
    with pytest.raises(ProviderError, match="unsupported"):
        _run(
            transport.request_json(
                "POST",
                "https://api.bgm.tv/v0/users/alice/collections/101",
                json={"rate": 9},
            )
        )

    assert calls == []
    _run(client.aclose())


def test_bangumi_descriptor_has_no_write_capability():
    descriptor = BangumiAccountConnector(
        base_url="https://api.bgm.tv", user_agent="test"
    ).descriptor()

    assert not hasattr(descriptor, "writable_fields")
    assert descriptor.account_scopes == ("read:collection",)


def test_readonly_transport_allows_semantic_read_post():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"data": []})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    lookup = BangumiLookup(base_url="https://api.bgm.tv", user_agent="test", http_client=client)
    result = _run(lookup.search(ProviderSearchRequest(query="sample")))

    assert result.items == ()
    assert len(calls) == 1
    assert calls[0].method == "POST"
    assert calls[0].url.host == "api.bgm.tv"
    assert calls[0].url.path == "/v0/search/subjects"
    assert SECRET not in str(calls[0].url)
    _run(client.aclose())


def test_readonly_transport_rejects_write_route_and_custom_origin():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(204)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    transport = BangumiReadonlyHttpClient(client)
    with pytest.raises(ProviderError, match="unsupported"):
        _run(
            transport.request_json(
                "PATCH",
                "https://api.bgm.tv/v0/users/alice/collections/101",
                json={"rate": 9},
            )
        )
    with pytest.raises(ProviderError, match="unsupported"):
        _run(transport.request_json("GET", "https://attacker.example/v0/me"))
    with pytest.raises(ProviderError, match="unsupported"):
        _run(transport.request_json("GET", f"https://api.bgm.tv/v0/me?access_token={SECRET}"))

    assert calls == []
    _run(client.aclose())


def test_managed_bounded_source_client_limits_both_origins_and_payload_size():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, content=b"<html>synthetic</html>")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    transport = BangumiReadonlyHttpClient(client)
    response = _run(
        transport.request_bounded(
            "GET",
            "https://bgm.tv/subject/123/comments",
            params={"page": 2, "interest_type": "wishes"},
            headers={"User-Agent": "test", "Accept": "text/html"},
            max_bytes=64,
        )
    )

    assert response.body == b"<html>synthetic</html>"
    assert calls[0].url.host == "bgm.tv"
    assert str(calls[0].url.params) == "page=2&interest_type=wishes"
    assert "authorization" not in calls[0].headers
    assert "cookie" not in calls[0].headers

    oversized = _run(
        transport.request_bounded(
            "GET",
            "https://api.bgm.tv/v0/subjects/123",
            headers={"Accept": "application/json"},
            max_bytes=3,
        )
    )
    assert oversized.body is None

    with pytest.raises(ProviderError, match="unsupported"):
        _run(
            transport.request_bounded(
                "GET",
                "https://api.bgm.tv/v0/subjects/123",
                headers={"Authorization": f"Bearer {SECRET}"},
                max_bytes=64,
            )
        )
    with pytest.raises(ProviderError, match="unsupported"):
        _run(
            transport.request_bounded(
                "POST",
                "https://api.bgm.tv/v0/users/alice/collections/123",
                json={"rate": 9},
                max_bytes=64,
            )
        )
    assert len(calls) == 2
    _run(client.aclose())


def test_managed_bounded_source_allows_only_the_public_calendar_get():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=[])

    async def run():
        url = "https://api.bgm.tv/calendar"
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            transport = BangumiReadonlyHttpClient(client)
            response = await transport.request_bounded("GET", url, max_bytes=64)
            assert response.status_code == 200
            assert response.body == b"[]"
            for method, target, options in (
                ("POST", url, {}),
                ("GET", url + "/", {}),
                ("GET", url + "?limit=1", {}),
                ("GET", url, {"params": {"limit": 1}}),
                ("GET", url, {"json": {}}),
                ("GET", url, {"headers": {"Authorization": f"Bearer {SECRET}"}}),
            ):
                with pytest.raises(ProviderError, match="unsupported"):
                    await transport.request_bounded(method, target, max_bytes=64, **options)

    _run(run())
    assert [(request.method, str(request.url)) for request in calls] == [
        ("GET", "https://api.bgm.tv/calendar")
    ]


def test_private_collection_verifies_account_once_per_run_and_reuses_identity():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/v0/me":
            return httpx.Response(200, json={"id": 42, "username": "alice"})
        return httpx.Response(200, json={"data": [], "total": 0})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    connector = BangumiAccountConnector(
        base_url="https://api.bgm.tv", user_agent="test", http_client=client
    )
    account_id = _run(connector.verify_credential(SECRET))
    assert account_id == "42"

    first = _run(
        connector.read_collection_page(
            CollectionPageRequest("binding", SECRET, "42", None, verified_account_id="42")
        )
    )
    second = _run(
        connector.read_collection_page(
            CollectionPageRequest("binding", SECRET, "42", "0", verified_account_id="42")
        )
    )
    assert first.entries == ()
    assert second.entries == ()

    with pytest.raises(ProviderError, match="unauthorized"):
        _run(
            connector.read_collection_page(
                CollectionPageRequest("binding", SECRET, "43", None, verified_account_id="43")
            )
        )

    assert [request.url.path for request in calls] == [
        "/v0/me",
        "/v0/users/alice/collections",
        "/v0/users/alice/collections",
    ]
    assert all(request.headers["Authorization"] == f"Bearer {SECRET}" for request in calls)
    _run(client.aclose())


@pytest.mark.parametrize(
    "collection_response",
    [
        {"data": [None], "total": 0},
        {"data": [{"type": 1}], "total": 1},
        {"data": []},
        {"data": [], "total": "0"},
        {"data": [], "total": True},
        {"data": [], "total": 1},
    ],
)
def test_private_collection_rejects_responses_that_cannot_prove_completeness(
    collection_response,
):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v0/me":
            return httpx.Response(200, json={"id": 42, "username": "alice"})
        return httpx.Response(200, json=collection_response)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    connector = BangumiAccountConnector(
        base_url="https://api.bgm.tv", user_agent="test", http_client=client
    )
    with pytest.raises(ProviderError, match="invalid_response"):
        _run(connector.read_collection_page(CollectionPageRequest("binding", SECRET, "42", None)))
    _run(client.aclose())


def test_collection_page_captures_fields_titles_and_media_type_once_verified():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/v0/me":
            return httpx.Response(200, json={"id": 42, "username": "alice"})
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "subject_id": 123,
                        "type": 3,
                        "rate": 9,
                        "comment": "great",
                        "tags": ["科幻", {"name": "动画"}, ""],
                        "ep_status": 12,
                        "vol_status": 2,
                        "lasttouch": "2026-11-01T02:03:04Z",
                        "collection_created_at": "2020-01-02T03:04:05Z",
                        "private": True,
                        "subject": {
                            "id": 123,
                            "type": 2,
                            "name": "Cowboy Bebop",
                            "name_cn": "星际牛仔",
                        },
                    }
                ],
                "total": 1,
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    connector = BangumiAccountConnector(
        base_url="https://api.bgm.tv", user_agent="test", http_client=client
    )
    assert _run(connector.verify_credential(SECRET)) == "42"
    page = _run(
        connector.read_collection_page(
            CollectionPageRequest("binding", SECRET, "42", None, verified_account_id="42")
        )
    )

    assert len(page.entries) == 1
    collected = page.entries[0]
    assert collected.ref.external_id == "123"
    assert collected.fields == {
        "status": "in_progress",
        "rating": 9,
        "notes": "great",
        "episode_progress": 12,
        "volume_progress": 2,
        "updated_at": "2026-11-01T02:03:04Z",
        "tags": ["科幻", "动画"],
        "collection_created_at": "2020-01-02T03:04:05Z",
        "private": True,
        "subject_type": 2,
    }
    assert collected.title == "星际牛仔"
    assert collected.media_type == "anime"
    assert collected.remote_version == "2026-11-01T02:03:04Z"
    assert page.next_cursor is None
    assert [request.url.path for request in calls] == [
        "/v0/me",
        "/v0/users/alice/collections",
    ]
    _run(client.aclose())


def test_collection_page_keeps_unavailable_fields_absent():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v0/me":
            return httpx.Response(200, json={"id": 42, "username": "alice"})
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "subject_id": 7,
                        "type": 2,
                        "subject": {"id": 7, "type": 1, "name": "Manga Title"},
                    }
                ],
                "total": 1,
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    connector = BangumiAccountConnector(
        base_url="https://api.bgm.tv", user_agent="test", http_client=client
    )
    assert _run(connector.verify_credential(SECRET)) == "42"
    page = _run(
        connector.read_collection_page(
            CollectionPageRequest("binding", SECRET, "42", None, verified_account_id="42")
        )
    )

    collected = page.entries[0]
    assert collected.fields == {"status": "completed", "subject_type": 1}
    assert collected.title == "Manga Title"
    assert collected.media_type == "book"
    assert collected.remote_version is None
    assert collected.remote_updated_at is None
    _run(client.aclose())


def test_wrong_account_stops_before_collection_read():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"id": 42, "username": "alice"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    connector = BangumiAccountConnector(
        base_url="https://api.bgm.tv", user_agent="test", http_client=client
    )
    with pytest.raises(ProviderError, match="unauthorized"):
        _run(connector.read_collection_page(CollectionPageRequest("binding", SECRET, "43", None)))

    assert [request.url.path for request in calls] == ["/v0/me"]
    _run(client.aclose())


def test_username_is_not_a_stable_identity_fallback():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"username": "alice"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    connector = BangumiAccountConnector(
        base_url="https://api.bgm.tv", user_agent="test", http_client=client
    )
    with pytest.raises(ProviderError, match="invalid_response"):
        _run(connector.verify_credential(SECRET))
    assert len(calls) == 1
    _run(client.aclose())


def test_redirect_is_not_followed_even_with_redirecting_injected_client():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(302, headers={"Location": "https://attacker.example/collect"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True)
    transport = BangumiReadonlyHttpClient(client)
    with pytest.raises(ProviderError):
        _run(transport.request_json("GET", "https://api.bgm.tv/v0/me"))
    assert [str(request.url) for request in calls] == ["https://api.bgm.tv/v0/me"]
    _run(client.aclose())


def test_account_request_redacts_token_from_repr():
    request = CollectionPageRequest("binding", SECRET, "42", None)

    assert SECRET not in repr(request)


def test_bangumi_adapter_rejects_untrusted_configured_origin():
    with pytest.raises(ValueError, match="origin is fixed"):
        BangumiAccountConnector(base_url="https://attacker.example", user_agent="test")


def test_provider_config_redacts_application_credentials():
    from otakuneko_infrastructure.provider_registry import ProviderConfig

    config = ProviderConfig(provider_id="tmdb", api_key=SECRET, access_token="app-token-canary")

    assert SECRET not in repr(config)
    assert "app-token-canary" not in repr(config)


def test_upstream_transport_error_is_safe_and_unchained():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(SECRET, request=request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    transport = BangumiReadonlyHttpClient(client)
    with pytest.raises(ProviderError) as caught:
        _run(transport.request_json("GET", "https://api.bgm.tv/v0/me"))

    assert SECRET not in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    _run(client.aclose())


def test_private_account_and_oauth_credentials_are_not_configuration_repr():
    from otakuneko_backend.config import BackendConfig

    config = BackendConfig(
        database_backend="postgresql",
        sqlite_path=None,
        postgres_dsn=f"postgresql://user:{SECRET}@localhost/db",
        local_setup_secret=SECRET,
        trusted_issuers=frozenset(),
        allow_remote_registration=False,
        bangumi_oauth_client_id="app-id",
        bangumi_oauth_client_secret=SECRET,
        bangumi_oauth_redirect_uri="https://local.example/callback",
    )

    assert SECRET not in repr(config)


def test_bangumi_lookup_does_not_use_shared_user_token_configuration():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"id": 101, "name": "Title", "type": 2})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    lookup = BangumiLookup(base_url="https://api.bgm.tv", user_agent="test", http_client=client)
    _run(lookup.get_entity(ProviderDetailRequest(ProviderEntityRef("bangumi", "subject", "101"))))

    assert calls[0].headers.get("Authorization") is None
    _run(client.aclose())


def test_oauth_state_is_session_bound_one_use_and_keeps_refresh_token_private(
    owner_and_context,
):
    from otakuneko_backend.bangumi_oauth import BangumiOAuthFlow

    _, _, _, context = owner_and_context
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.method == "POST"
        assert request.url.host == "bgm.tv"
        assert request.url.path == "/oauth/access_token"
        assert SECRET.encode() in request.content
        assert SECRET not in str(request.url)
        return httpx.Response(
            200,
            json={
                "access_token": "volatile-access-token",
                "refresh_token": "must-be-discarded",
                "expires_in": 604800,
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    flow = BangumiOAuthFlow(
        client_id="app-id",
        client_secret=SECRET,
        redirect_uri="https://local.example/oauth/bangumi/callback",
        http_client=client,
    )
    started = flow.start(context)
    query = parse_qs(urlsplit(started.authorization_url).query)
    state = query["state"][0]
    assert len(state) >= 40
    assert query["client_id"] == ["app-id"]
    assert "code_challenge" not in query
    assert SECRET not in started.authorization_url

    other_session = replace(context, session_ref="other-session")
    with pytest.raises(Exception, match="invalid_oauth_state"):
        _run(flow.complete(other_session, state=state, code="one-time-code"))
    assert calls == []

    grant = _run(flow.complete(context, state=state, code="one-time-code"))
    assert grant.access_token == "volatile-access-token"
    # The refresh token is retained for the encrypted credential vault, but it must
    # never appear in reprs, logs, or error payloads.
    assert grant.refresh_token == "must-be-discarded"
    assert "must-be-discarded" not in repr(grant)
    assert "volatile-access-token" not in repr(grant)
    with pytest.raises(Exception, match="invalid_oauth_state"):
        _run(flow.complete(context, state=state, code="one-time-code"))
    assert len(calls) == 1
    _run(client.aclose())


def test_provider_egress_reads_the_configured_proxy_explicitly(monkeypatch):
    from otakuneko_infrastructure.providers.http import _upstream_proxy

    monkeypatch.delenv("OTAKUNEKO_PROVIDER_PROXY", raising=False)
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    assert _upstream_proxy() == "http://127.0.0.1:7890"

    # Explicitly empty OTAKUNEKO_PROVIDER_PROXY forces direct egress.
    monkeypatch.setenv("OTAKUNEKO_PROVIDER_PROXY", "")
    assert _upstream_proxy() is None

    # Explicit non-empty value overrides ambient proxy vars.
    monkeypatch.setenv("OTAKUNEKO_PROVIDER_PROXY", "http://127.0.0.1:8899")
    assert _upstream_proxy() == "http://127.0.0.1:8899"

    monkeypatch.delenv("OTAKUNEKO_PROVIDER_PROXY", raising=False)
    for name in (
        "HTTPS_PROXY",
        "https_proxy",
        "HTTP_PROXY",
        "http_proxy",
        "ALL_PROXY",
        "all_proxy",
    ):
        monkeypatch.delenv(name, raising=False)
    assert _upstream_proxy() is None
