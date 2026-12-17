"""Rich Content v2 canonical schema: generated drift check, differential corpus,
and boundary values shared with the TypeScript validator.

The corpus under ``docs/contracts/rich-content-v2.corpus.json`` is consumed by
both ``test_rich_schema_contract.py`` (Python) and
``frontend/src/components/rich/schema.contract.test.ts`` (TypeScript).  Any
divergence in ok/error/normalized output fails one side.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from harness_core.contracts.rich_output import (
    RICH_ID_PATTERN,
    RICH_OUTPUT_PREFIX,
    validate_rich_line,
)

REPO_ROOT = Path(__file__).resolve().parents[4]
BACKEND_ROOT = Path(__file__).resolve().parents[3]
CORPUS = REPO_ROOT / "docs" / "contracts" / "rich-content-v2.corpus.json"
CASES: list[dict[str, Any]] = json.loads(CORPUS.read_text(encoding="utf-8"))["cases"]


def _line(case: dict[str, Any]) -> str:
    if "payloadText" in case:
        return RICH_OUTPUT_PREFIX + case["payloadText"]
    payload = json.dumps(case["payload"], ensure_ascii=False, separators=(",", ":"))
    return RICH_OUTPUT_PREFIX + payload


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["name"])
def test_differential_corpus(case: dict[str, Any]) -> None:
    result = validate_rich_line(_line(case))
    expect = case["expect"]
    if expect["ok"]:
        assert result.ok, result.reason
        assert result.document is not None
        if "root" in expect:
            assert result.document.root == expect["root"]
    else:
        assert result.ok is False
        assert result.error is not None
        assert result.error.value == expect["error"]


def test_generated_schema_artifacts_are_in_sync() -> None:
    completed = subprocess.run(
        [sys.executable, str(BACKEND_ROOT / "scripts" / "generate_rich_schema.py"), "--check"],
        cwd=BACKEND_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr


def _media(**overrides: Any) -> dict[str, Any]:
    item = {
        "provider": "tmdb",
        "provider_id": "603",
        "media_type": "movie",
        "title": "示例",
        "source_name": "TMDB",
    }
    item.update(overrides)
    return {"type": "MediaDetail", "item": item}


@pytest.mark.parametrize(
    ("name", "root", "error"),
    [
        ("heading_160", {"type": "Heading", "text": "字" * 160}, None),
        ("heading_161", {"type": "Heading", "text": "字" * 161}, "field_invalid"),
        ("overview_1000", _media(overview="长" * 1000), None),
        ("overview_1001", _media(overview="长" * 1001), "field_invalid"),
        ("status_40", _media(status="状" * 40), None),
        ("status_41", _media(status="状" * 41), "field_invalid"),
        (
            "chart_source_80",
            {
                "type": "Chart",
                "kind": "bar",
                "series": [{"label": "A", "value": 1}],
                "source": "来" * 80,
            },
            None,
        ),
        (
            "chart_source_81",
            {
                "type": "Chart",
                "kind": "bar",
                "series": [{"label": "A", "value": 1}],
                "source": "来" * 81,
            },
            "field_invalid",
        ),
        (
            "genre_40",
            {
                "type": "MediaCollection",
                "items": [
                    {
                        "provider": "tmdb",
                        "provider_id": "603",
                        "media_type": "movie",
                        "title": "示例",
                        "genres": ["类" * 40],
                    }
                ],
            },
            None,
        ),
        (
            "genre_41",
            {
                "type": "MediaCollection",
                "items": [
                    {
                        "provider": "tmdb",
                        "provider_id": "603",
                        "media_type": "movie",
                        "title": "示例",
                        "genres": ["类" * 41],
                    }
                ],
            },
            "field_invalid",
        ),
        (
            "cast_10",
            {
                "type": "MediaCollection",
                "items": [
                    {
                        "provider": "tmdb",
                        "provider_id": "603",
                        "media_type": "movie",
                        "title": "示例",
                        "cast": [str(index) for index in range(10)],
                    }
                ],
            },
            None,
        ),
        (
            "cast_11",
            {
                "type": "MediaCollection",
                "items": [
                    {
                        "provider": "tmdb",
                        "provider_id": "603",
                        "media_type": "movie",
                        "title": "示例",
                        "cast": [str(index) for index in range(11)],
                    }
                ],
            },
            "limit_exceeded",
        ),
        (
            "button_variant",
            {
                "type": "Stack",
                "children": [
                    {
                        "type": "ChoiceGroup",
                        "id": "genre",
                        "multiple": False,
                        "options": [{"value": "a", "label": "A"}],
                    },
                    {
                        "type": "Button",
                        "label": "加入",
                        "action": "addSelectionToComposer",
                        "sources": ["genre"],
                        "variant": "primary",
                    },
                ],
            },
            None,
        ),
    ],
)
def test_boundary_values(name: str, root: dict[str, Any], error: str | None) -> None:
    del name
    line = RICH_OUTPUT_PREFIX + json.dumps(
        {"specVersion": 2, "root": root}, ensure_ascii=False, separators=(",", ":")
    )
    result = validate_rich_line(line)
    if error is None:
        assert result.ok, result.reason
    else:
        assert result.error is not None
        assert result.error.value == error


def test_generated_ids_and_patterns_are_single_source() -> None:
    assert RICH_ID_PATTERN.pattern == "^[A-Za-z][A-Za-z0-9_-]{0,63}$"
