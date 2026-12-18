from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("probe_source", ["harness_probe", "backend_gate_probe"])
def test_wheel_import_probe_keeps_backend_venv_site_packages(
    tmp_path: Path, probe_source: str
) -> None:
    backend_root = Path(__file__).resolve().parents[3]
    repository_root = backend_root.parent
    install_root = tmp_path / "installed-wheel"
    synthetic_module = install_root / "synthetic_probe_module"
    synthetic_module.mkdir(parents=True)
    (synthetic_module / "__init__.py").write_text("import starlette\n", encoding="utf-8")
    outside_venv_python = tmp_path / "outside-venv" / "bin" / "python3"
    outside_venv_python.parent.mkdir(parents=True)
    outside_venv_python.write_bytes(b"")
    runner = tmp_path / "run_wheel_probe.py"
    runner.write_text(
        """
import sys

from scripts import check_backend
from tests.backend.acceptance.test_standalone import HARNESS_BLOCKED_ENTRY_PROBE

probe_source, install_root, repository_root, outside_venv_python = sys.argv[1:5]
probe = (
    HARNESS_BLOCKED_ENTRY_PROBE
    if probe_source == "harness_probe"
    else check_backend._WHEEL_ENTRY_IMPORT_PROBE
)
sys.executable = outside_venv_python
namespace = {"__name__": "wheel_import_probe"}
exec(compile(probe, "<wheel_import_probe>", "exec"), namespace)
raise SystemExit(
    namespace["main"](
        ["probe", install_root, repository_root, "synthetic_probe_module"]
    )
)
""",
        encoding="utf-8",
    )
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    python_path = env.get("PYTHONPATH")
    env["PYTHONPATH"] = (
        str(backend_root) if not python_path else os.pathsep.join((str(backend_root), python_path))
    )

    completed = subprocess.run(
        [
            sys.executable,
            str(runner),
            probe_source,
            str(install_root),
            str(repository_root),
            str(outside_venv_python),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=60,
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "ENTRY IMPORT CHECK PASS" in completed.stdout
