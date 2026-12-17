"""Isolated environment preparation for benchmark scenario cases.

Every case gets its own temporary directory, SQLite databases, tool state and
Journal. No benchmark case may touch a real user database, credential or
production endpoint. Fixtures are deterministic and intentionally tiny.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness_adapters.fakes.side_effects import SQLiteSideEffectLedger
from harness_core.contracts.tools import ToolInvocation

EMPTY_FIXTURE = "empty"
PRELOADED_EFFECTS_FIXTURE = "preloaded-effects"
KNOWN_FIXTURES = (EMPTY_FIXTURE, PRELOADED_EFFECTS_FIXTURE)
PRELOADED_EFFECT_COUNT = 2


class EnvironmentError(RuntimeError):
    """Invalid fixture or environment preparation failure."""


@dataclass(frozen=True, slots=True)
class CaseEnvironment:
    """Filesystem locations owned by exactly one case sample."""

    root: Path
    data_dir: Path
    fixture: str = EMPTY_FIXTURE


def create_case_environment(
    parent: Path, *, case_id: str, repeat_index: int, fixture: str
) -> CaseEnvironment:
    """Create a fresh directory tree for one case sample.

    The caller owns cleanup; ``discard_case_environment`` removes the tree after
    sanitized evidence has been copied elsewhere.
    """

    if fixture not in KNOWN_FIXTURES:
        raise EnvironmentError(
            f"unknown fixture {fixture!r}; known fixtures: {', '.join(KNOWN_FIXTURES)}"
        )
    safe_case_id = "".join(
        character if character.isalnum() or character in "._-" else "_" for character in case_id
    )
    root = parent / f"{safe_case_id}-r{repeat_index}"
    if root.exists():
        shutil.rmtree(root)
    data_dir = root / "data"
    data_dir.mkdir(parents=True)
    environment = CaseEnvironment(root=root, data_dir=data_dir, fixture=fixture)
    if fixture == PRELOADED_EFFECTS_FIXTURE:
        preload_effects(environment)
    return environment


def preload_effects(environment: CaseEnvironment) -> None:
    """Seed the synthetic side-effect ledger with deterministic rows."""

    ledger = SQLiteSideEffectLedger(environment.data_dir / "synthetic-effects.sqlite3")
    for index in range(1, PRELOADED_EFFECT_COUNT + 1):
        ledger.apply(
            ToolInvocation(
                invocation_id=f"fixture-effect-{index}",
                run_id="fixture-run",
                step_id="fixture-step",
                model_call_id="fixture-model-call",
                capability_id="synthetic",
                capability_version="1.0.0",
                action_id="write",
                arguments={"resource_id": f"fixture-{index}"},
                trusted_principal_id="local-operator",
                trusted_tenant_id="local",
                trusted_scopes=frozenset({"synthetic:write"}),
                idempotency_key=f"fixture-idempotency-{index}",
            )
        )


def discard_case_environment(environment: CaseEnvironment) -> None:
    """Delete the isolated environment after evidence collection."""

    if environment.root.exists():
        shutil.rmtree(environment.root, ignore_errors=True)


def environment_snapshot(environment: CaseEnvironment) -> dict[str, Any]:
    """Small, sanitized description of the fixture used by the case."""

    files = sorted(path.name for path in environment.data_dir.glob("*") if path.is_file())
    return {
        "fixture": environment.fixture,
        "isolated": True,
        "data_dir_name": environment.data_dir.name,
        "files": files,
    }


__all__ = [
    "EMPTY_FIXTURE",
    "KNOWN_FIXTURES",
    "PRELOADED_EFFECTS_FIXTURE",
    "PRELOADED_EFFECT_COUNT",
    "CaseEnvironment",
    "EnvironmentError",
    "create_case_environment",
    "discard_case_environment",
    "environment_snapshot",
    "preload_effects",
]
