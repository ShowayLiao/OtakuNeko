from __future__ import annotations

import json

import pytest

from harness_adapters.business.manifest import (
    MAX_MANIFEST_BYTES,
    MAX_RESOURCE_ITEMS,
    PAGE_MANIFEST_URI,
    PageManifestError,
    parse_page_manifest,
    parse_resource_list,
)

_VALID_MANIFEST = {
    "schema_version": 1,
    "icon": "/icons/media-mcp.svg",
    "sections": [
        {
            "id": "sources",
            "title": "数据源",
            "type": "resource_list",
            "resource_uri": "otakuneko://media/providers",
        },
        {"id": "tools", "title": "工具", "type": "mcp_tools"},
        {"id": "settings", "title": "设置", "type": "connection_settings"},
    ],
}


def _manifest_error(payload: object) -> str:
    with pytest.raises(PageManifestError) as raised:
        parse_page_manifest(json.dumps(payload, ensure_ascii=False))
    return raised.value.code


def test_manifest_uri_is_the_conventional_extension_resource() -> None:
    assert PAGE_MANIFEST_URI == "otakuneko://ui/manifest"


def test_valid_manifest_keeps_declared_sections_in_order() -> None:
    manifest = parse_page_manifest(json.dumps(_VALID_MANIFEST, ensure_ascii=False))

    assert manifest.schema_version == 1
    assert manifest.icon == "/icons/media-mcp.svg"
    assert [section.id for section in manifest.sections] == ["sources", "tools", "settings"]
    assert [section.type for section in manifest.sections] == [
        "resource_list",
        "mcp_tools",
        "connection_settings",
    ]
    assert manifest.sections[0].resource_uri == "otakuneko://media/providers"
    assert manifest.sections[1].resource_uri is None


def test_manifest_without_sections_is_invalid() -> None:
    assert _manifest_error({"schema_version": 1, "sections": []}) == "manifest_invalid"


def test_manifest_rejects_unknown_fields() -> None:
    payload = json.loads(json.dumps(_VALID_MANIFEST))
    payload["html"] = "<script>alert(1)</script>"

    assert _manifest_error(payload) == "manifest_invalid"


def test_manifest_rejects_unsupported_schema_version() -> None:
    payload = json.loads(json.dumps(_VALID_MANIFEST))
    payload["schema_version"] = 2

    assert _manifest_error(payload) == "manifest_invalid"


def test_manifest_rejects_duplicate_section_ids() -> None:
    payload = json.loads(json.dumps(_VALID_MANIFEST))
    payload["sections"].append({"id": "tools", "title": "重复", "type": "mcp_tools"})

    assert _manifest_error(payload) == "manifest_invalid"


def test_resource_list_section_requires_a_resource_uri() -> None:
    payload = json.loads(json.dumps(_VALID_MANIFEST))
    del payload["sections"][0]["resource_uri"]

    assert _manifest_error(payload) == "manifest_invalid"


def test_non_resource_sections_must_not_declare_a_resource_uri() -> None:
    payload = json.loads(json.dumps(_VALID_MANIFEST))
    payload["sections"][1]["resource_uri"] = "otakuneko://media/providers"

    assert _manifest_error(payload) == "manifest_invalid"


def test_manifest_rejects_external_or_script_icons() -> None:
    for icon in (
        "javascript:alert(1)",
        "//evil.example/icon.svg",
        "/../icon.svg",
        "data:image/svg",
    ):
        payload = json.loads(json.dumps(_VALID_MANIFEST))
        payload["icon"] = icon
        assert _manifest_error(payload) == "manifest_invalid", icon


def test_manifest_rejects_unknown_section_types() -> None:
    payload = json.loads(json.dumps(_VALID_MANIFEST))
    payload["sections"][1]["type"] = "arbitrary_react_component"

    assert _manifest_error(payload) == "manifest_invalid"


def test_oversized_manifest_is_reported_as_too_large() -> None:
    payload = "{" + " " * (MAX_MANIFEST_BYTES + 1) + "}"

    with pytest.raises(PageManifestError) as raised:
        parse_page_manifest(payload)
    assert raised.value.code == "manifest_too_large"


def test_valid_resource_list_payload_is_parsed() -> None:
    payload = {
        "schema_version": 1,
        "items": [
            {
                "id": "bangumi",
                "title": "Bangumi",
                "description": "动画目录与收藏数据。",
                "status": "enabled",
                "href": "/console/integrations/mcp/media/providers/bangumi",
                "details": [{"label": "版本", "value": "1"}],
            }
        ],
    }

    parsed = parse_resource_list(json.dumps(payload, ensure_ascii=False))

    assert parsed.schema_version == 1
    assert parsed.items[0].id == "bangumi"
    assert parsed.items[0].details[0].label == "版本"


@pytest.mark.parametrize(
    "payload",
    [
        {"schema_version": 1, "items": [{"id": "bad id", "title": "x"}]},
        {"schema_version": 1, "items": [{"id": "ok", "title": ""}]},
        {"schema_version": 1, "items": [{"id": "ok", "title": "x", "href": "https://example.com"}]},
        {"schema_version": 2, "items": []},
        [{"id": str(index), "title": "x"} for index in range(MAX_RESOURCE_ITEMS + 1)],
    ],
)
def test_invalid_resource_list_payloads_are_rejected(payload: object) -> None:
    with pytest.raises(PageManifestError) as raised:
        parse_resource_list(json.dumps(payload))
    assert raised.value.code == "resource_invalid"


def test_oversized_resource_payload_is_rejected() -> None:
    with pytest.raises(PageManifestError) as raised:
        parse_resource_list("{" + " " * (65 * 1024) + "}")
    assert raised.value.code == "resource_invalid"


def test_media_mcp_manifest_is_valid_and_matches_the_backend_uri() -> None:
    from otakuneko_backend.mcp.descriptor import PAGE_MANIFEST_URI as BACKEND_URI
    from otakuneko_backend.mcp.descriptor import media_mcp_manifest

    manifest = parse_page_manifest(json.dumps(media_mcp_manifest(), ensure_ascii=False))

    assert PAGE_MANIFEST_URI == BACKEND_URI
    assert manifest.icon == "/icons/media-mcp.svg"
    # Data source management lives in the console settings, not on the Media MCP
    # page; the server keeps the read-only providers resource for agents only.
    assert [section.id for section in manifest.sections] == ["tools", "settings"]
