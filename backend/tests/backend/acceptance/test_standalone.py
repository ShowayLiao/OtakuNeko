from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

import pytest


def _free_loopback_port() -> int:
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        return int(server.getsockname()[1])


HARNESS_BLOCKED_ENTRY_PROBE = '''\
"""Import wheel entry modules with repository sources and HARNESS packages unavailable."""

import importlib
import sys
from pathlib import Path

HARNESS_MODULES = ("harness_core", "harness_application", "harness_adapters", "harness_host")


class HarnessBlocker:
    def find_spec(self, name, path=None, target=None):
        if name == "harness" or name.startswith("harness_"):
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)
        return None


def main(argv):
    install_root = Path(argv[1]).resolve()
    repository_root = Path(argv[2]).resolve()
    venv_root = Path(sys.executable).resolve().parents[1]
    entries = []
    for entry in sys.path:
        if not entry:
            continue
        resolved = Path(entry).resolve()
        if resolved.is_relative_to(repository_root) and not resolved.is_relative_to(venv_root):
            if resolved != install_root:
                continue
        entries.append(entry)
    sys.path = [str(install_root), *entries]
    sys.meta_path.insert(0, HarnessBlocker())
    for module_name in argv[3:]:
        module = importlib.import_module(module_name)
        origin = Path(module.__file__).resolve()
        if not origin.is_relative_to(install_root):
            raise SystemExit(
                f"FAIL: {module_name} was imported from {origin}, not from the installed wheel"
            )
        if any(name in sys.modules for name in HARNESS_MODULES):
            raise SystemExit(f"FAIL: {module_name} imported a HARNESS package")
        print(f"OK {module_name} <- {origin}")
    print("ENTRY IMPORT CHECK PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
'''


def _business_wheel() -> Path:
    wheel_dir = Path(__file__).resolve().parents[3] / ".artifacts" / "business-wheel"
    configured_wheel = os.environ.get("OTAKUNEKO_BUSINESS_WHEEL_PATH")
    if configured_wheel is not None:
        wheels = [Path(configured_wheel)] if configured_wheel else []
        assert wheels and wheels[0].is_file(), "Batch11-E gate did not produce the business wheel"
        return wheels[0]
    wheels = sorted(
        wheel_dir.glob("otakuneko_backend-*.whl"), key=lambda path: path.stat().st_mtime
    )
    if not wheels:
        pytest.skip("Business wheel is built by the Batch11-E independent gate")
    return wheels[-1]


def _install_business_wheel(wheel: Path, tmp_path: Path) -> tuple[Path, dict[str, str]]:
    uv = shutil.which("uv")
    assert uv is not None
    process_env = dict(os.environ)
    for variable in ("TEMP", "TMP", "TMPDIR"):
        process_env[variable] = str(tmp_path)
    install_root = tmp_path / "installed-wheel"
    install = subprocess.run(
        [
            uv,
            "pip",
            "install",
            "--offline",
            "--no-cache",
            "--no-deps",
            "--target",
            str(install_root),
            str(wheel),
        ],
        cwd=tmp_path,
        env=process_env,
        capture_output=True,
        check=False,
    )
    assert install.returncode == 0, f"uv wheel install failed with exit code {install.returncode}"
    return install_root, process_env


def test_installed_business_wheel_launches_outside_repository(tmp_path: Path) -> None:
    wheel = _business_wheel()
    install_root, process_env = _install_business_wheel(wheel, tmp_path)

    env = dict(process_env)
    env.pop("PYTHONPATH", None)
    env.update(
        {
            "PYTHONPATH": str(install_root),
            "OTAKUNEKO_DB_BACKEND": "sqlite",
            "OTAKUNEKO_SQLITE_PATH": str(tmp_path / "standalone.sqlite3"),
            "OTAKUNEKO_LOCAL_SETUP_SECRET": "standalone-test-setup-secret",
            "OTAKUNEKO_HTTP_CURSOR_SECRET": "standalone-test-http-cursor-secret-32-bytes",
            "OTAKUNEKO_HTTP_HOST": "127.0.0.1",
            "OTAKUNEKO_HTTP_PORT": str(_free_loopback_port()),
            "OTAKUNEKO_BANGUMI_ENABLED": "false",
        }
    )
    port = int(env["OTAKUNEKO_HTTP_PORT"])
    process = subprocess.Popen(
        [sys.executable, "-m", "otakuneko_backend.http_api"],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        ready_body = b""
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if process.poll() is not None:
                pytest.fail(f"installed backend exited during startup with {process.returncode}")
            try:
                with urlopen(f"http://127.0.0.1:{port}/readyz", timeout=1) as response:
                    ready_body = response.read()
                break
            except (OSError, URLError):
                time.sleep(0.1)
        assert ready_body, "installed backend did not become ready within 10 seconds"
        assert b'"status":"ready"' in ready_body
        assert b'"bangumi":"disabled"' in ready_body
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def test_installed_business_wheel_imports_entry_points_without_harness_packages(
    tmp_path: Path,
) -> None:
    wheel = _business_wheel()
    install_root, process_env = _install_business_wheel(wheel, tmp_path)
    probe = tmp_path / "wheel_entry_import_probe.py"
    probe.write_text(HARNESS_BLOCKED_ENTRY_PROBE, encoding="utf-8")
    env = dict(process_env)
    env.pop("PYTHONPATH", None)
    completed = subprocess.run(
        [
            sys.executable,
            str(probe),
            str(install_root),
            str(Path(__file__).resolve().parents[4]),
            "otakuneko_backend.http_api",
            "otakuneko_backend.mcp.server",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert completed.returncode == 0, (
        "installed wheel entry points require HARNESS packages or repository sources:\n"
        f"{completed.stdout}{completed.stderr}"
    )
    assert "ENTRY IMPORT CHECK PASS" in completed.stdout
