"""递归 import gate：Core 只能依赖标准库与自身。

覆盖绝对导入、相对导入、函数内导入以及 ``if TYPE_CHECKING:`` 分支；扫描基于
AST，不做字符串前缀白名单放宽。Adapter/业务/Host 包均不在允许集合内。
"""

from __future__ import annotations

import ast
import sys
from dataclasses import dataclass
from pathlib import Path

#: Core 不得导入的第三方/项目内部根模块。标准库由 sys.stdlib_module_names 判定。
FORBIDDEN_IMPORT_ROOTS: frozenset[str] = frozenset(
    {
        "fastapi",
        "flask",
        "django",
        "starlette",
        "sqlalchemy",
        "sqlmodel",
        "pydantic",
        "openai",
        "anthropic",
        "mcp",
        "requests",
        "httpx",
        "aiohttp",
        "harness_adapters",
        "harness_host",
        "harness_application",
        "harness_memory",
        "otakuneko",
        "otakuneko_services",
        "otakuneko_infrastructure",
        "otakuneko_backend",
        "otakuneko_personal",
        "otakuneko_personal_infrastructure",
    }
)

CORE_ROOT_MODULE = "harness_core"


@dataclass(frozen=True, slots=True)
class ImportViolation:
    file: str
    line: int
    module: str
    reason: str


def _module_parts(path: Path, root: Path) -> tuple[tuple[str, ...], bool]:
    relative = path.relative_to(root)
    parts = list(relative.parts)
    is_package = parts[-1] == "__init__.py"
    if is_package:
        parts = parts[:-1]
    else:
        parts[-1] = Path(parts[-1]).stem
    return tuple(parts), is_package


def _resolve_relative(
    package_parts: tuple[str, ...],
    level: int,
    imported: str | None,
) -> tuple[str, ...]:
    climb = level - 1
    if climb > len(package_parts):
        return ()
    base = package_parts[: len(package_parts) - climb]
    if imported:
        base = base + tuple(imported.split("."))
    return base


def _check_module(module: tuple[str, ...], *, allow_root: str) -> str | None:
    if not module:
        return "relative import escapes the package root"
    root = module[0]
    if root == allow_root:
        return None
    if root in sys.stdlib_module_names:
        return None
    return f"forbidden import root {root!r}"


def scan_file(
    path: Path, *, root: Path, allow_root: str = CORE_ROOT_MODULE
) -> list[ImportViolation]:
    module_parts, is_package = _module_parts(path, root)
    package_parts = module_parts if is_package else module_parts[:-1]
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    violations: list[ImportViolation] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported = tuple(alias.name.split("."))
                reason = _check_module(imported, allow_root=allow_root)
                if reason is not None:
                    violations.append(
                        ImportViolation(
                            file=str(path),
                            line=node.lineno,
                            module=alias.name,
                            reason=reason,
                        )
                    )
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                resolved = _resolve_relative(package_parts, node.level, node.module)
            else:
                resolved = tuple((node.module or "").split("."))
            reason = _check_module(resolved, allow_root=allow_root)
            if reason is not None:
                violations.append(
                    ImportViolation(
                        file=str(path),
                        line=node.lineno,
                        module="." * node.level + (node.module or ""),
                        reason=reason,
                    )
                )
    return violations


def scan_tree(root: Path, *, allow_root: str = CORE_ROOT_MODULE) -> list[ImportViolation]:
    # ``root`` may be either the package directory itself (real gate) or a source
    # root that contains it (injected tree in tests). Relative imports resolve
    # against full dotted module paths, so use the parent directory in the first
    # case; otherwise ``from .codec`` would lose the ``harness_core`` prefix.
    module_root = root.parent if root.name == allow_root else root
    violations: list[ImportViolation] = []
    for path in sorted(root.rglob("*.py")):
        violations.extend(scan_file(path, root=module_root, allow_root=allow_root))
    return violations


__all__ = [
    "CORE_ROOT_MODULE",
    "FORBIDDEN_IMPORT_ROOTS",
    "ImportViolation",
    "scan_file",
    "scan_tree",
]
