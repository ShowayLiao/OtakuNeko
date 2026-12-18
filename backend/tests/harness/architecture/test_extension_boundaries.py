"""P9：扩展端口与内核的依赖边界（Hook 不触碰 Runtime/Journal/其他 Run）。"""

from __future__ import annotations

import ast
import dataclasses
from pathlib import Path

from harness_core.contracts.approval_policy import ApprovalPolicyRequest
from harness_core.contracts.completion import CompletionRequest
from harness_core.contracts.pause import PauseHookRequest
from harness_core.lifecycle.kernel import LifecycleKernel

_CORE_ROOT = Path(__file__).resolve().parents[3] / "src" / "harness_core"
_EXTENSION_PORTS = (
    _CORE_ROOT / "ports" / "approval_policy.py",
    _CORE_ROOT / "ports" / "approval_reviewer.py",
    _CORE_ROOT / "ports" / "completion_hook.py",
    _CORE_ROOT / "ports" / "context_contributor.py",
    _CORE_ROOT / "ports" / "pause_hook.py",
    _CORE_ROOT / "ports" / "trace_observer.py",
)
_FORBIDDEN_ROOTS = frozenset(
    {
        "harness_adapters",
        "harness_host",
        "harness_application",
        "sqlite3",
        "harness_core.runtime",
        "harness_core.state",
        "harness_core.events",
        "harness_core.loop",
        "harness_core.tools",
    }
)


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            modules.add(node.module)
    return modules


def _forbidden_hits(path: Path) -> set[str]:
    hits: set[str] = set()
    for module in _imported_modules(path):
        for root in _FORBIDDEN_ROOTS:
            if module == root or module.startswith(f"{root}."):
                hits.add(module)
    return hits


def test_lifecycle_kernel_and_ports_do_not_depend_on_runtime_or_journal() -> None:
    files = [*sorted((_CORE_ROOT / "lifecycle").glob("*.py")), *_EXTENSION_PORTS]
    offenders = {str(path): sorted(_forbidden_hits(path)) for path in files}
    assert {path: hits for path, hits in offenders.items() if hits} == {}


def test_kernel_accepts_only_typed_requests_not_runtime_contexts() -> None:
    import inspect

    for name in (
        "review",
        "decide_policy",
        "contribute_context",
        "suggest_pause",
        "review_completion",
        "observe_event",
    ):
        method = getattr(LifecycleKernel, name)
        parameters = inspect.signature(method).parameters
        assert "session" not in parameters
        assert "journal" not in parameters
        assert "runtime" not in parameters
        assert "run_state" not in parameters


def test_extension_request_contracts_are_immutable_snapshots() -> None:
    for contract in (ApprovalPolicyRequest, CompletionRequest, PauseHookRequest):
        assert dataclasses.is_dataclass(contract)
        assert contract.__dataclass_params__.frozen  # type: ignore[attr-defined]
        field_names = {field.name for field in dataclasses.fields(contract)}
        assert "journal" not in field_names
        assert "run_state" not in field_names
