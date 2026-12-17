"""Cache-v3 fixed-trajectory dataset (Context Dataset schema ``3.0``)."""

from __future__ import annotations

import copy
import json
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from benchmark.contracts import SuiteKind
from benchmark.datasets import (
    CONTEXT_SCHEMA_VERSION,
    SUPPORTED_CONTEXT_SCHEMA_VERSIONS,
    ContextDataset,
    canonical_digest,
    load_context_dataset,
    load_suite_manifest,
)

REPO_ROOT = Path(__file__).resolve().parents[4]
CACHE_V2_DIR = REPO_ROOT / "benchmarks" / "cache-v2"
CACHE_V3_DIR = REPO_ROOT / "benchmarks" / "cache-v3"
DATASET_PATH = CACHE_V3_DIR / "dataset.json"
SUITE_PATH = CACHE_V3_DIR / "suite.json"
GATE_PATH = CACHE_V3_DIR / "gate.json"

EXPECTED_CASE_IDS = (
    "CACHE-IDENTICAL",
    "CACHE-MUTATE-EARLY",
    "CACHE-MUTATE-USER",
    "CACHE-MUTATE-TAIL",
    "CACHE-APPEND",
    "CACHE-CROSS-SESSION",
    "CHAT-01",
    "CHAT-02",
    "CHAT-03",
    "MEDIA-01",
    "MEDIA-02",
    "REC-01",
    "REC-02",
    "COLLECTION-01",
    "COLLECTION-02",
    "MEMORY-01",
    "MEMORY-02",
    "MEMORY-03",
    "TOOL-01",
    "TOOL-02",
    "TOOL-03",
    "LONG-01",
    "LONG-02",
)
EXPECTED_TRAJECTORY = {
    "schema": "wire-view/1",
    "capture": "probe",
    "compare": "strict",
    "segments": ["stage", "kind", "attempt", "status"],
}
EXPECTED_FIXTURE_KEYS = {
    "fixture_data.user",
    "fixture_data.preferences",
    "fixture_data.media_catalog",
    "fixture_data.collections",
    "fixture_data.reviews",
    "fixture_data.memories",
    "fixture_data.source_bangumi",
    "fixture_data.source_tmdb",
}
# Budgets count admissions, so each profile reserves one extra slot for the
# second ``CACHE-IDENTICAL`` repeat (runner charges ``max_cases`` per repeat).
EXPECTED_PROFILE_MAX_CASES = {
    "smoke": 3,
    "standard": 7,
    "business": 22,
    "full": 24,
    "stress": 60,
}
EXPECTED_SUITE_MAX_CASES = 24


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _absolute_fixture_files(payload: dict[str, Any]) -> None:
    """Point fixture references at cache-v1 so a mutated copy can live elsewhere."""
    payload["fixture_files"] = {
        key: str((CACHE_V3_DIR / reference).resolve())
        for key, reference in payload["fixture_files"].items()
    }


@pytest.fixture()
def scratch() -> Iterator[Path]:
    """Isolated scratch dir.

    ``pytest``'s ``tmp_path`` bases itself under ``backend/pytest-of-<user>`` in
    this environment, whose ACL currently denies access; the system temp dir is
    writable, so mutated datasets are written there.
    """
    with tempfile.TemporaryDirectory(prefix="cache-v3-") as directory:
        yield Path(directory)


def _mutated_dataset(scratch: Path, **changes: Any) -> Path:
    payload = _read(DATASET_PATH)
    for dotted, value in changes.items():
        target = payload
        parts = dotted.split(".")
        for part in parts[:-1]:
            target = target[part]
        target[parts[-1]] = value
    _absolute_fixture_files(payload)
    path = scratch / "dataset.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def v3_dataset() -> ContextDataset:
    return load_context_dataset(DATASET_PATH)


def test_cache_v3_dataset_loads(v3_dataset: ContextDataset) -> None:
    assert v3_dataset.schema_version == "3.0"
    assert v3_dataset.dataset_id == "cache-v3"
    assert v3_dataset.version == "1.0.0"
    assert v3_dataset.title
    assert v3_dataset.description
    assert len(v3_dataset.cases) == 23
    assert tuple(case.case_id for case in v3_dataset.cases) == EXPECTED_CASE_IDS


def test_schema_versions_cover_cache_v2_and_v3() -> None:
    assert CONTEXT_SCHEMA_VERSION == "2.1"
    # 4.0 is the additive C5 business-quality revision; legacy 2.1/3.0 stay valid.
    assert SUPPORTED_CONTEXT_SCHEMA_VERSIONS == ("2.1", "3.0", "4.0")


def test_trajectory_block_is_parsed(v3_dataset: ContextDataset) -> None:
    assert dict(v3_dataset.trajectory) == EXPECTED_TRAJECTORY


def test_cases_match_cache_v2_except_identical_repeat() -> None:
    v2_cases = _read(CACHE_V2_DIR / "dataset.json")["cases"]
    v3_cases = _read(DATASET_PATH)["cases"]
    assert len(v3_cases) == len(v2_cases) == len(EXPECTED_CASE_IDS)
    identical = [case for case in v3_cases if case["id"] == "CACHE-IDENTICAL"]
    assert len(identical) == 1
    assert identical[0]["context"]["repeat"] == 2
    restored = copy.deepcopy(v3_cases)
    restored_identical = [case for case in restored if case["id"] == "CACHE-IDENTICAL"][0]
    del restored_identical["context"]["repeat"]
    assert restored == v2_cases


def test_only_identical_case_requires_two_repeats(v3_dataset: ContextDataset) -> None:
    for case in v3_dataset.cases:
        if case.case_id == "CACHE-IDENTICAL":
            assert case.context.repeat == 2
        else:
            assert case.context.repeat is None


def test_fixtures_profiles_and_identity(v3_dataset: ContextDataset) -> None:
    assert set(v3_dataset.fixture_sources) == EXPECTED_FIXTURE_KEYS
    assert v3_dataset.fixture_sources["fixture_data.user"] == "../cache-v1/fixtures/user.json"
    assert len(v3_dataset.fixtures) == len(EXPECTED_FIXTURE_KEYS) + 1
    for key in EXPECTED_FIXTURE_KEYS:
        assert isinstance(v3_dataset.fixtures[key], str)
        assert v3_dataset.fixtures[key].strip()
        assert v3_dataset.fixture_sha256[key]
    for profile in ("smoke", "standard", "business", "full", "stress"):
        budget = v3_dataset.profile_budget(profile)
        assert budget
        assert len(v3_dataset.profile_cases(profile)) <= budget["max_cases"]
    budgets = {
        profile: v3_dataset.profile_budget(profile)["max_cases"]
        for profile in EXPECTED_PROFILE_MAX_CASES
    }
    assert budgets == EXPECTED_PROFILE_MAX_CASES
    assert v3_dataset.profile_budget("smoke")["max_total_tokens"] == 10000
    assert v3_dataset.sha256 == canonical_digest(_read(DATASET_PATH))
    assert v3_dataset.identity().dataset_id == "cache-v3"


def test_profile_budgets_cover_identical_extra_repeat(v3_dataset: ContextDataset) -> None:
    """``CACHE-IDENTICAL`` repeat=2 costs two admissions, so budgets reserve one extra."""
    for profile in EXPECTED_PROFILE_MAX_CASES:
        cases = v3_dataset.profile_cases(profile)
        admissions = len(cases) + (
            1 if any(case.case_id == "CACHE-IDENTICAL" for case in cases) else 0
        )
        assert admissions <= v3_dataset.profile_budget(profile)["max_cases"], profile


def test_dataset_loading_is_deterministic() -> None:
    first = load_context_dataset(DATASET_PATH)
    second = load_context_dataset(DATASET_PATH)
    assert first.sha256 == second.sha256
    assert first.fixture_digests() == second.fixture_digests()
    assert tuple(case.case_id for case in first.cases) == tuple(
        case.case_id for case in second.cases
    )


def test_suite_manifest_resolves_v3_dataset() -> None:
    manifest = load_suite_manifest(SUITE_PATH)
    assert manifest.suite_id == "cache-v3"
    assert manifest.kind is SuiteKind.CONTEXT
    assert manifest.repeat == 1
    assert manifest.assembly == "host.control_api"
    assert manifest.context_dataset is not None
    assert manifest.context_dataset.schema_version == "3.0"
    assert manifest.case_count == 23
    assert _read(SUITE_PATH)["budget"] == {"max_cases": EXPECTED_SUITE_MAX_CASES}


def test_gate_declares_cache_v3_and_trajectory_block() -> None:
    # ``context evaluate --gate`` reads only ``gates.*``/top-level thresholds and
    # ignores unknown top-level keys, so the ``trajectory`` block is accepted.
    payload = _read(GATE_PATH)
    assert payload["schema"] == "cache-benchmark-gate/1.0"
    assert payload["suite_id"] == "cache-v3"
    assert payload["trajectory"] == {"require_identical": True, "baseline_dir": "baselines"}
    assert payload["gates"]["offline_deterministic"]["min_pass_rate"] == 1.0
    assert payload["gates"]["baseline_compare"]["max_cache_hit_drop"] == 0.05


def test_live_gate_budget_covers_full_profile_admissions(v3_dataset: ContextDataset) -> None:
    """The live launcher passes gate.live.* explicitly; it must admit every repeat."""

    live = _read(GATE_PATH)["live"]
    full = v3_dataset.profile_budget("full")
    assert live["max_cases"] == EXPECTED_SUITE_MAX_CASES == full["max_cases"]
    assert live["max_total_tokens"] == full["max_total_tokens"]


def test_cache_v2_still_loads_without_trajectory() -> None:
    dataset = load_context_dataset(CACHE_V2_DIR / "dataset.json")
    assert dataset.schema_version == CONTEXT_SCHEMA_VERSION == "2.1"
    assert dict(dataset.trajectory) == {}
    assert len(dataset.cases) == 23


def test_optional_trajectory_block_may_be_absent(scratch: Path) -> None:
    payload = _read(DATASET_PATH)
    payload.pop("trajectory")
    _absolute_fixture_files(payload)
    path = scratch / "dataset.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    dataset = load_context_dataset(path)
    assert dataset.schema_version == "3.0"
    assert dict(dataset.trajectory) == {}


def test_trajectory_requires_schema(scratch: Path) -> None:
    with pytest.raises(ValueError, match=r"trajectory\.schema"):
        load_context_dataset(_mutated_dataset(scratch, trajectory={"capture": "probe"}))


def test_trajectory_segments_must_be_known_shape(scratch: Path) -> None:
    with pytest.raises(ValueError, match=r"trajectory\.segments"):
        load_context_dataset(
            _mutated_dataset(
                scratch,
                trajectory={"schema": "wire-view/1", "segments": []},
            )
        )
    with pytest.raises(ValueError, match=r"duplicate segment"):
        load_context_dataset(
            _mutated_dataset(
                scratch,
                trajectory={"schema": "wire-view/1", "segments": ["kind", "kind"]},
            )
        )


def test_unsupported_schema_version_rejected(scratch: Path) -> None:
    with pytest.raises(ValueError, match="unsupported version"):
        load_context_dataset(_mutated_dataset(scratch, schema_version="9.9"))


def test_unknown_top_level_key_rejected(scratch: Path) -> None:
    with pytest.raises(ValueError, match="unknown field"):
        load_context_dataset(_mutated_dataset(scratch, trajectory_v2={"schema": "x"}))
