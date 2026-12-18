"""Explicit local-only replay capture mapping.

The public benchmark package does not ship ``replay.jsonl`` captures, local
mapping tables, or real local paths.  A local operator may explicitly supply a
JSON mapping file outside the repository when running replay mode; entries are
keyed by baseline id, case id, and repeat suffix so identical case ids from
different baselines cannot collide.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

LOCAL_REPLAY_MAP_SCHEMA_VERSION = "local-replay-map/1"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SUFFIX_RE = re.compile(r"^(?:-r[0-9]+)?$")


class LocalReplayMapError(ValueError):
    """Raised when an explicit local replay mapping is invalid or unusable."""


@dataclass(frozen=True, slots=True)
class LocalReplayMapEntry:
    baseline_id: str
    suite_id: str
    case_id: str
    repeat_suffix: str
    capture_file: Path
    sha256: str
    bytes: int


@dataclass(frozen=True, slots=True)
class LocalReplayMap:
    path: Path
    allowed_roots: tuple[Path, ...]
    entries: Mapping[tuple[str, str, str], LocalReplayMapEntry]


def is_local_replay_map_path(value: str | Path) -> bool:
    """Return whether an explicit replay source path denotes a local map file."""

    return Path(value).suffix.lower() == ".json"


def _resolve_path(raw: str, base_dir: Path) -> Path:
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = base_dir / path
    return path.resolve()


def _entry_label(baseline_id: str, case_id: str, suffix: str) -> str:
    return f"baseline {baseline_id!r}, case {case_id!r}, suffix {suffix!r}"


def _contained_target(target: Path, roots: tuple[Path, ...], label: str) -> Path:
    for root in roots:
        try:
            target.relative_to(root)
            return target
        except ValueError:
            continue
    raise LocalReplayMapError(
        f"local replay map entry for {label} is out of bounds: "
        "mapped capture is outside allowed_roots"
    )


def load_local_replay_map(map_path: str | Path) -> LocalReplayMap:
    """Load and structurally validate an explicit local replay map JSON file."""

    path = Path(map_path).expanduser()
    if not path.is_file():
        raise LocalReplayMapError("local replay map file is missing or unreadable")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise LocalReplayMapError("local replay map file is unreadable or invalid JSON") from exc
    if not isinstance(payload, Mapping):
        raise LocalReplayMapError("local replay map root must be a JSON object")
    if payload.get("schema_version") != LOCAL_REPLAY_MAP_SCHEMA_VERSION:
        raise LocalReplayMapError(
            "unsupported local replay map schema_version; expected "
            f"{LOCAL_REPLAY_MAP_SCHEMA_VERSION!r}"
        )
    base_dir = path.resolve().parent
    raw_roots = payload.get("allowed_roots")
    if not isinstance(raw_roots, list) or not raw_roots:
        raise LocalReplayMapError("local replay map allowed_roots must be a non-empty list")
    roots: list[Path] = []
    for raw_root in raw_roots:
        if not isinstance(raw_root, str) or not raw_root.strip():
            raise LocalReplayMapError(
                "local replay map allowed_roots entries must be non-empty strings"
            )
        root = _resolve_path(raw_root, base_dir)
        if not root.is_dir():
            raise LocalReplayMapError("local replay map allowed root is missing or unreadable")
        roots.append(root)
    root_tuple = tuple(roots)
    raw_entries = payload.get("entries")
    if not isinstance(raw_entries, list) or not raw_entries:
        raise LocalReplayMapError("local replay map entries must be a non-empty list")
    entries: dict[tuple[str, str, str], LocalReplayMapEntry] = {}
    for raw_entry in raw_entries:
        if not isinstance(raw_entry, Mapping):
            raise LocalReplayMapError("local replay map entries must be JSON objects")
        required = (
            "baseline_id",
            "suite_id",
            "case_id",
            "repeat_suffix",
            "capture_file",
            "sha256",
            "bytes",
        )
        for key in required:
            if key not in raw_entry:
                raise LocalReplayMapError(
                    f"local replay map entry is missing required field {key!r}"
                )
        baseline_id = raw_entry["baseline_id"]
        suite_id = raw_entry["suite_id"]
        case_id = raw_entry["case_id"]
        suffix = raw_entry["repeat_suffix"]
        capture_file = raw_entry["capture_file"]
        digest = raw_entry["sha256"]
        size = raw_entry["bytes"]
        if not all(isinstance(v, str) and v.strip() for v in (baseline_id, suite_id, case_id)):
            raise LocalReplayMapError(
                "local replay map baseline_id, suite_id, and case_id must be non-empty strings"
            )
        if not isinstance(suffix, str) or not _SUFFIX_RE.fullmatch(suffix):
            raise LocalReplayMapError(
                f"local replay map entry for baseline {baseline_id!r} has invalid repeat_suffix"
            )
        if not isinstance(capture_file, str) or not capture_file.strip():
            raise LocalReplayMapError("local replay map capture_file must be a non-empty string")
        if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
            raise LocalReplayMapError(
                "local replay map sha256 must be a 64-character lowercase hex digest"
            )
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            raise LocalReplayMapError("local replay map bytes must be a non-negative integer")
        label = _entry_label(baseline_id, case_id, suffix)
        target = _contained_target(_resolve_path(capture_file, base_dir), root_tuple, label)
        key = (baseline_id, case_id, suffix)
        if key in entries:
            raise LocalReplayMapError(f"duplicate local replay map entry for {label}")
        entries[key] = LocalReplayMapEntry(
            baseline_id=baseline_id,
            suite_id=suite_id,
            case_id=case_id,
            repeat_suffix=suffix,
            capture_file=target,
            sha256=digest,
            bytes=size,
        )
    return LocalReplayMap(path=path.resolve(), allowed_roots=root_tuple, entries=entries)


def resolve_local_replay_map(
    map_path: str | Path,
    *,
    baseline_id: str | None,
    suite_id: str,
    case_id: str,
    suffix: str,
    expected_case_dirname: str,
) -> Path:
    """Resolve one case's replay directory through an explicit local map.

    The returned directory is the case capture directory containing the mapped
    ``replay.jsonl``.  Every failure mode raises :class:`LocalReplayMapError`
    with a specific reason so callers can surface an explicit NOT_RUN/skipped
    case instead of silently passing.
    """

    if not isinstance(baseline_id, str) or not baseline_id.strip():
        raise LocalReplayMapError(
            "local replay map requires an explicit baseline id "
            "(--replay-baseline / replay_baseline)"
        )
    replay_map = load_local_replay_map(map_path)
    label = _entry_label(baseline_id, case_id, suffix)
    entry = replay_map.entries.get((baseline_id, case_id, suffix))
    if entry is None:
        raise LocalReplayMapError(f"no local replay mapping for {label}")
    if entry.suite_id != suite_id:
        raise LocalReplayMapError(
            f"local replay map mismatch for {label}: "
            f"mapped suite {entry.suite_id!r} does not match current suite {suite_id!r}"
        )
    target = entry.capture_file
    if target.name != "replay.jsonl":
        raise LocalReplayMapError(
            f"local replay map mismatch for {label}: mapped capture filename must be replay.jsonl"
        )
    if target.parent.name != expected_case_dirname:
        raise LocalReplayMapError(
            f"local replay map mismatch for {label}: mapped capture directory does not match "
            f"expected case directory {expected_case_dirname!r}"
        )
    if not target.is_file():
        raise LocalReplayMapError(f"mapped replay capture is missing or unreadable for {label}")
    try:
        raw = target.read_bytes()
    except OSError as exc:
        raise LocalReplayMapError(
            f"mapped replay capture is missing or unreadable for {label}"
        ) from exc
    if len(raw) != entry.bytes or hashlib.sha256(raw).hexdigest() != entry.sha256:
        raise LocalReplayMapError(
            f"local replay map mismatch for {label}: mapped capture bytes or "
            "sha256 do not match entry"
        )
    return target.parent


__all__ = [
    "LOCAL_REPLAY_MAP_SCHEMA_VERSION",
    "LocalReplayMap",
    "LocalReplayMapEntry",
    "LocalReplayMapError",
    "is_local_replay_map_path",
    "load_local_replay_map",
    "resolve_local_replay_map",
]
