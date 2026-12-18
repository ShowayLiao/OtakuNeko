"""W1 / Batch203：Loop 无 I/O 依赖，Runtime 是唯一转换提交者。"""

from __future__ import annotations

import ast
from pathlib import Path

_SRC = Path(__file__).resolve().parents[3] / "src"
_LOOP = _SRC / "harness_core" / "loop"

_FORBIDDEN_LOOP_MODULES = (
    "harness_core.ports",
    "harness_core.runtime",
    "harness_core.context",
    "harness_core.state",
    "harness_core.tools",
    "harness_core.memory",
    "harness_adapters",
    "harness_application",
    "harness_host",
)
_FORBIDDEN_LOOP_STDLIB = frozenset({"asyncio", "sqlite3", "subprocess", "socket", "time", "uuid"})
_MUTATING_LOOP_APIS = frozenset(
    {"LoopEngine", "record_model_response", "record_observation", "record_rejected_observation"}
)


def _imported_modules(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            modules.append(node.module)
    return modules


def test_loop_package_depends_only_on_contracts_and_its_own_state() -> None:
    for path in sorted(_LOOP.glob("*.py")):
        for module in _imported_modules(path):
            root = module.split(".")[0]
            assert root not in _FORBIDDEN_LOOP_STDLIB, f"{path.name} imports {module}"
            assert not any(
                module == prefix or module.startswith(prefix + ".")
                for prefix in _FORBIDDEN_LOOP_MODULES
            ), f"{path.name} imports {module}"


def test_only_runtime_mutates_loop_state_from_committed_facts() -> None:
    offenders: list[str] = []
    for package in ("harness_core", "harness_application"):
        for path in sorted((_SRC / package).rglob("*.py")):
            modules = _imported_modules(path)
            if not any(
                module == "harness_core.loop.facts" or module == "harness_core.loop.state"
                for module in modules
            ):
                continue
            if "runtime" in path.parts or "loop" in path.parts:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            imported_names = {
                alias.name
                for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom)
                for alias in node.names
            }
            if imported_names & _MUTATING_LOOP_APIS:
                offenders.append(str(path.relative_to(_SRC)))
    assert offenders == []
