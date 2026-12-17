"""Static checks for the manifest-pinned reliability suites.

These checks are deliberately cheap: they validate the suite manifests and that
every pinned node id still points at an existing test file.  The suites
themselves are executed by the pytest-suite adapter in dedicated benchmark
runs, not here.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from benchmark.contracts import ExecutionMode, Reachability, SuiteKind
from benchmark.datasets import BACKEND_ROOT, SUITES_ROOT, load_suite_manifest

_SUITE_IDS = ("contracts-v1", "recovery-v1")
_EXPECTED_KIND_REACHABILITY = {
    "contracts-v1": (SuiteKind.CONTRACTS, Reachability.FAKE_VERIFIED),
    "recovery-v1": (SuiteKind.RECOVERY, Reachability.INTEGRATION_VERIFIED),
}
_FORBIDDEN_NODE_ID_PARTS = ("live", "model_acceptance", "provider_smoke")
_CONTRACTS_ROOTS = ("tests/harness/contracts/", "tests/harness/security/")
_RECOVERY_ROOT = "tests/harness/integration/"


def _manifest_path(suite_id: str) -> Path:
    return SUITES_ROOT / suite_id / "suite.json"


def _load(suite_id: str):
    return load_suite_manifest(_manifest_path(suite_id))


def _node_id_file(node_id: str) -> Path:
    path = Path(node_id.split("::", 1)[0])
    if not path.is_absolute():
        path = BACKEND_ROOT / path
    return path


@pytest.mark.parametrize("suite_id", _SUITE_IDS)
def test_manifests_load_with_expected_identity(suite_id: str) -> None:
    manifest = _load(suite_id)
    expected_kind, expected_reachability = _EXPECTED_KIND_REACHABILITY[suite_id]

    assert manifest.suite_id == suite_id
    assert manifest.kind is expected_kind
    assert manifest.mode is ExecutionMode.FAKE
    assert manifest.requires_live is False
    assert manifest.repeat == 1
    assert manifest.assembly == "pytest.suite"
    assert manifest.reachability is expected_reachability
    assert manifest.description
    assert manifest.version == "1.0.0"
    assert manifest.tags

    identity = manifest.dataset_identity()
    assert identity is not None
    assert identity.case_count == len(manifest.tests)
    assert manifest.case_count == len(manifest.tests)


@pytest.mark.parametrize("suite_id", _SUITE_IDS)
def test_pinned_node_ids_are_unique_existing_and_relative(suite_id: str) -> None:
    manifest = _load(suite_id)

    assert len(manifest.tests) >= 10
    assert len(set(manifest.tests)) == len(manifest.tests)
    for node_id in manifest.tests:
        assert "::" in node_id, node_id
        assert not Path(node_id.split("::", 1)[0]).is_absolute(), node_id
        assert node_id.startswith("tests/harness/"), node_id
        assert _node_id_file(node_id).is_file(), node_id


def test_contracts_suite_is_small_fake_and_off_live_scope() -> None:
    manifest = _load("contracts-v1")

    assert 10 <= len(manifest.tests) <= 18
    for node_id in manifest.tests:
        assert node_id.startswith(_CONTRACTS_ROOTS), node_id
        lowered = node_id.lower()
        for forbidden in _FORBIDDEN_NODE_ID_PARTS:
            assert forbidden not in lowered, node_id


def test_recovery_suite_is_offline_integration_only() -> None:
    manifest = _load("recovery-v1")

    assert len(manifest.tests) <= 25
    for node_id in manifest.tests:
        assert node_id.startswith(_RECOVERY_ROOT), node_id
        lowered = node_id.lower()
        for forbidden in _FORBIDDEN_NODE_ID_PARTS:
            assert forbidden not in lowered, node_id
