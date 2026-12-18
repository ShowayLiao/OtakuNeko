"""架构依赖门禁：Core 只能导入标准库与 ``harness_core`` 自身。

测试同时验证门禁本身有效：在临时目录注入一条禁止依赖，必须被扫描器发现；
真实仓库树不使用任何临时修改。
"""

from __future__ import annotations

import shutil
import tempfile
import uuid
from pathlib import Path

from tests.harness.architecture.import_scan import scan_tree

REPO_ROOT = Path(__file__).resolve().parents[3]
CORE_ROOT = REPO_ROOT / "src" / "harness_core"


def _format(violations: list[object]) -> str:
    return "\n".join(str(violation) for violation in violations)


def test_core_has_no_forbidden_imports() -> None:
    assert CORE_ROOT.is_dir(), f"missing core package: {CORE_ROOT}"
    violations = scan_tree(CORE_ROOT)
    assert not violations, f"core dependency violations:\n{_format(violations)}"


def test_core_contains_no_dynamic_import_of_forbidden_roots() -> None:
    forbidden = (
        'importlib.import_module("fastapi")',
        'import_module("sqlalchemy")',
        '__import__("openai")',
        '__import__("mcp")',
    )
    offenders: list[str] = []
    for path in CORE_ROOT.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for needle in forbidden:
            if needle in text:
                offenders.append(f"{path}: {needle}")
    assert not offenders, "\n".join(offenders)


def test_gate_detects_injected_forbidden_imports() -> None:
    # pytest 的 tmp_path 在 Windows 上以 0o700 建目录；受限令牌沙箱无法重新打开
    # 这种目录。这里用默认权限的临时目录，测试语义不变。
    workdir = Path(tempfile.gettempdir()) / f"harness-import-gate-{uuid.uuid4().hex}"
    workdir.mkdir()
    try:
        package = workdir / "src" / "harness_core"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("from . import helper\n", encoding="utf-8")
        (package / "helper.py").write_text("VALUE = 1\n", encoding="utf-8")
        (package / "good.py").write_text(
            "import json\n"
            "from typing import TYPE_CHECKING\n"
            "from . import helper\n"
            "if TYPE_CHECKING:\n"
            "    from collections.abc import Mapping\n",
            encoding="utf-8",
        )
        (package / "bad_absolute.py").write_text(
            "import fastapi\ndef lazy() -> None:\n    import sqlalchemy\n",
            encoding="utf-8",
        )
        (package / "bad_type_checking.py").write_text(
            "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import anthropic\n",
            encoding="utf-8",
        )
        sub = package / "sub"
        sub.mkdir()
        (sub / "__init__.py").write_text("", encoding="utf-8")
        (sub / "bad_relative.py").write_text(
            "from ...harness_adapters.fakes import models\n",
            encoding="utf-8",
        )
        (sub / "bad_personal.py").write_text(
            "from otakuneko_personal.contracts import Evidence\n",
            encoding="utf-8",
        )

        violations = scan_tree(workdir / "src")
        modules = {violation.module for violation in violations}
        assert "fastapi" in modules
        assert "sqlalchemy" in modules
        assert "anthropic" in modules
        assert "...harness_adapters.fakes" in modules
        assert "otakuneko_personal.contracts" in modules
        assert not any("helper" in module for module in modules)
        assert not any(module == "json" or module == "collections.abc" for module in modules)

        # 临时注入不影响真实仓库：同一扫描器仍报告零违例。
        assert not scan_tree(CORE_ROOT)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
