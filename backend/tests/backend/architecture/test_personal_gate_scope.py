from __future__ import annotations

from scripts import check_backend


def test_personal_gate_python_paths_stop_at_the_registered_work_package_scope() -> None:
    p2_paths = set(getattr(check_backend, "PERSONAL_P2_GATE_PYTHON_PATHS", ()))
    p3_paths = set(getattr(check_backend, "PERSONAL_P3_GATE_PYTHON_PATHS", ()))

    assert "src/otakuneko_personal/ingestion.py" in p2_paths
    assert "src/otakuneko_personal/memory.py" not in p2_paths
    assert "src/otakuneko_personal/memory.py" in p3_paths
    assert "src/otakuneko_personal/projection.py" in p3_paths
    assert "src/otakuneko_personal/retrieval.py" not in p3_paths
    assert "src/otakuneko_personal_infrastructure/search.py" not in p3_paths
