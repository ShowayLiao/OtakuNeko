"""统一离线门禁。

用法::

    python scripts/check.py --batch Batch01

依次执行：Ruff lint/format、mypy、pytest（JUnit 校验必需测试实际执行且未
被跳过）、构建 wheel、在隔离 venv 中 ``--no-index`` 安装并从仓库外导入。

Ruff/mypy 只检查 Harness 自有包；业务代码由 ``check_backend.py`` 独立门禁。

任何一步 FAIL 都会使总退出码为 1。测试阶段禁止网络（见 tests/harness/
conftest.py）；依赖安装与测试执行分开记录。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
ARTIFACTS = ROOT / ".artifacts"
BATCHES_FILE = ROOT / "scripts" / "batches.json"

# The Harness gate is intentionally limited to Harness-owned packages. Business
# code under src/otakuneko_* has its own independent gate (check_backend.py) so
# a business lint/type failure cannot be reported as a Core failure.
HARNESS_PACKAGES = (
    "src/harness_core",
    "src/harness_adapters",
    "src/harness_application",
    "src/harness_host",
)


@dataclass
class StepResult:
    name: str
    passed: bool
    detail: str = ""


def _run(
    name: str, command: list[str], *, cwd: Path = ROOT, env: dict[str, str] | None = None
) -> StepResult:
    printable = " ".join(command)
    print(f"\n== {name} ==\n$ {printable}", flush=True)
    completed = subprocess.run(command, cwd=cwd, env=env, check=False)
    print(f"exit code: {completed.returncode}", flush=True)
    return StepResult(
        name=name, passed=completed.returncode == 0, detail=f"exit {completed.returncode}"
    )


def _load_batches() -> list[dict[str, Any]]:
    data = json.loads(BATCHES_FILE.read_text(encoding="utf-8"))
    batches = data.get("batches")
    if not isinstance(batches, list) or not batches:
        raise SystemExit("scripts/batches.json has no batches")
    return batches


def _target_batches(all_batches: list[dict[str, Any]], batch_id: str) -> list[dict[str, Any]]:
    ids = [batch["id"] for batch in all_batches]
    if batch_id not in ids:
        raise SystemExit(f"unknown batch {batch_id!r}; known: {', '.join(ids)}")
    index = ids.index(batch_id)
    return all_batches[: index + 1]


def _required_path(relative: str) -> Path:
    # Backend code is backend-relative; root policy/docs stay in the repository root.
    if relative == "CONTRACTS.md" or relative.startswith((".github/", "docs/", "benchmarks/")):
        return REPO_ROOT / relative
    return ROOT / relative


def _check_required_files(batches: list[dict[str, Any]]) -> StepResult:
    missing: list[str] = []
    for batch in batches:
        for relative in batch.get("required_files", []):
            if not _required_path(relative).is_file():
                missing.append(relative)
        for relative in batch.get("required_tests", []):
            if not _required_path(relative).is_file():
                missing.append(relative)
    if missing:
        return StepResult("required files", False, "missing: " + ", ".join(sorted(set(missing))))
    return StepResult("required files", True)


def _module_names(relative_path: str) -> set[str]:
    module = relative_path.removesuffix(".py").replace("/", ".")
    return {module, module.removeprefix("tests.")}


def _check_junit(
    report: Path,
    batches: list[dict[str, Any]],
    *,
    allowed_skips: list[str] | None = None,
) -> StepResult:
    if not report.is_file():
        return StepResult("required tests executed", False, f"missing JUnit report {report}")
    try:
        tree = ET.parse(report)
    except ET.ParseError as error:
        return StepResult("required tests executed", False, f"invalid JUnit report: {error}")
    executed: dict[str, int] = {}
    skipped: dict[str, int] = {}
    skipped_cases: set[str] = set()
    for case in tree.iter("testcase"):
        classname = case.get("classname", "")
        for name in _module_names_for_class(classname):
            if any(child.tag == "skipped" for child in case):
                skipped[name] = skipped.get(name, 0) + 1
                if classname and case.get("name"):
                    skipped_cases.add(f"{classname}::{case.get('name')}")
            else:
                executed[name] = executed.get(name, 0) + 1
    problems: list[str] = []
    required_modules: set[str] = set()
    for batch in batches:
        for relative in batch.get("required_tests", []):
            candidates = _module_names(relative)
            required_modules.update(candidates)
            passed = sum(executed.get(candidate, 0) for candidate in candidates)
            if passed == 0:
                skipped_count = sum(skipped.get(candidate, 0) for candidate in candidates)
                problems.append(f"{relative}: executed={passed}, skipped={skipped_count}")
    allowed = set(allowed_skips or ())
    for test_id in sorted(skipped_cases):
        module = test_id.split("::", maxsplit=1)[0]
        if module in required_modules and test_id not in allowed:
            problems.append(f"unexpected skipped required test: {test_id}")
    for test_id in sorted(allowed - skipped_cases):
        problems.append(f"allowlisted skip not found in JUnit report: {test_id}")
    if problems:
        return StepResult("required tests executed", False, "; ".join(problems))
    return StepResult("required tests executed", True)


def _module_names_for_class(classname: str) -> set[str]:
    if not classname:
        return set()
    parts = classname.split(".")
    if len(parts) >= 2 and parts[-1].startswith("test_"):
        return {".".join(parts[:-1]), classname}
    return {classname}


def _venv_python(venv_dir: Path) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["PYTHONNOUSERSITE"] = "1"
    return env


def _check_clean_install() -> list[StepResult]:
    results: list[StepResult] = []
    dist_dir = ARTIFACTS / "dist"
    build = _run(
        "build wheel",
        [sys.executable, "-m", "build", "--no-isolation", "--outdir", str(dist_dir)],
    )
    results.append(build)
    if not build.passed:
        return results
    wheels = sorted(dist_dir.glob("harness_core-*.whl"))
    if len(wheels) != 1:
        results.append(
            StepResult(
                "locate wheel",
                False,
                f"expected exactly one harness_core wheel, found {len(wheels)}",
            )
        )
        return results
    wheel = wheels[0]
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
    business_roots = {
        "otakuneko_services",
        "otakuneko_infrastructure",
        "otakuneko_backend",
    }
    packaged_business = sorted(name for name in names if name.partition("/")[0] in business_roots)
    excludes_business = StepResult(
        "harness wheel excludes business packages",
        not packaged_business,
        ", ".join(packaged_business[:5]),
    )
    results.append(excludes_business)
    if not excludes_business.passed:
        return results
    venv_dir = ARTIFACTS / "venv-install-check"
    if venv_dir.exists():
        shutil.rmtree(venv_dir)
    create = _run("create isolated venv", [sys.executable, "-m", "venv", str(venv_dir)])
    results.append(create)
    if not create.passed:
        return results
    python = _venv_python(venv_dir)
    install = _run(
        "install wheel without index",
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--no-index",
            "--no-deps",
            "--disable-pip-version-check",
            "--force-reinstall",
            str(wheel),
        ],
        env=_clean_env(),
    )
    results.append(install)
    if not install.passed:
        return results
    import_script = (
        "from importlib.util import find_spec\n"
        "import harness_core, harness_adapters, harness_application, harness_host\n"
        "from harness_core.contracts.execution import ExecutionContext, RunStatus\n"
        "assert find_spec('otakuneko_services') is None\n"
        "assert find_spec('otakuneko_infrastructure') is None\n"
        "assert find_spec('otakuneko_backend') is None\n"
        "print(harness_core.__version__)\n"
    )
    imported = _run(
        "import installed wheel outside repo",
        [str(python), "-I", "-c", import_script],
        cwd=REPO_ROOT.parent,
        env=_clean_env(),
    )
    results.append(imported)
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Harness Core batch gate")
    parser.add_argument("--batch", default="Batch01", help="Batch id, e.g. Batch01")
    args = parser.parse_args()

    batches = _target_batches(_load_batches(), args.batch)
    config = json.loads(BATCHES_FILE.read_text(encoding="utf-8"))
    allowed_skips = config.get("allowed_skips", [])
    if not isinstance(allowed_skips, list) or not all(
        isinstance(test_id, str) for test_id in allowed_skips
    ):
        raise SystemExit("scripts/batches.json allowed_skips must be a list of test ids")
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    junit_dir = ARTIFACTS / "junit"
    junit_dir.mkdir(parents=True, exist_ok=True)
    report = junit_dir / f"{args.batch}.xml"

    results: list[StepResult] = [_check_required_files(batches)]
    if not results[-1].passed:
        _print_summary(results)
        return 1

    results.append(
        _run(
            "ruff check",
            [
                sys.executable,
                "-m",
                "ruff",
                "check",
                *HARNESS_PACKAGES,
                "tests/harness",
                "scripts",
            ],
        )
    )
    results.append(
        _run(
            "ruff format --check",
            [
                sys.executable,
                "-m",
                "ruff",
                "format",
                "--check",
                *HARNESS_PACKAGES,
                "tests/harness",
                "scripts",
            ],
        )
    )
    results.append(_run("mypy", [sys.executable, "-m", "mypy", *HARNESS_PACKAGES]))
    with tempfile.TemporaryDirectory(prefix="pytest-", dir=ARTIFACTS) as pytest_temp:
        results.append(
            _run(
                "pytest",
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    "tests/harness",
                    "-q",
                    "-p",
                    "no:cacheprovider",
                    f"--basetemp={pytest_temp}",
                    f"--junitxml={report}",
                ],
            )
        )
    if results[-1].passed:
        results.append(_check_junit(report, batches, allowed_skips=allowed_skips))
    if any(not result.passed for result in results):
        _print_summary(results)
        return 1

    results.extend(_check_clean_install())
    _print_summary(results)
    return 0 if all(result.passed for result in results) else 1


def _print_summary(results: list[StepResult]) -> None:
    print("\n===== summary =====")
    for result in results:
        status = "PASS" if result.passed else "FAIL"
        detail = f" ({result.detail})" if result.detail else ""
        print(f"[{status}] {result.name}{detail}")
    overall = all(result.passed for result in results)
    print(f"\noverall: {'PASS' if overall else 'FAIL'}")


if __name__ == "__main__":
    raise SystemExit(main())
