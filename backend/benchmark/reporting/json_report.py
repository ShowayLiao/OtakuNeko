"""JSON report writing/loading for benchmark runs.

The JSON payload shape is owned by :mod:`benchmark.contracts`; this module is a
thin, stable facade over the contract serializers so callers (CLI, CI, tests)
never re-implement report I/O or version checks.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from benchmark.contracts import BenchmarkReport, load_report, write_report_json

__all__ = [
    "load_json_report",
    "report_schema_version",
    "write_json_report",
]


def write_json_report(path: Path, report: BenchmarkReport) -> None:
    """Write ``report`` as canonical JSON, creating parent directories."""

    path.parent.mkdir(parents=True, exist_ok=True)
    write_report_json(path, report)


def load_json_report(path: Path) -> dict[str, Any]:
    """Load a JSON report payload produced by ``write_json_report``."""

    return load_report(path)


def report_schema_version(payload: Mapping[str, Any]) -> str:
    """Return the report schema version or raise ``ValueError``.

    A missing, empty or non-string version is a malformed report, not an
    unknown version: comparison logic depends on the exact string.
    """

    version = payload.get("schema_version")
    if not isinstance(version, str) or not version.strip():
        raise ValueError(
            "report payload is missing a string 'schema_version' field: "
            f"got {type(version).__name__}"
        )
    return version
