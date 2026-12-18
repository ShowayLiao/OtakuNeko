"""Run provenance: source snapshot, harness configuration, environment.

The benchmark must make results traceable to the exact code, dataset, model and
configuration that produced them. ``git HEAD`` alone is not enough because this
worktree intentionally carries uncommitted work; a dirty worktree is reported
with the hashes of the modified files inside the benchmark scope.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import platform
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from benchmark.contracts import (
    EnvironmentSnapshot,
    HarnessSnapshot,
    SourceSnapshot,
)

BENCHMARK_VERSION = "2.0.0"

# Files that define benchmark-observable behaviour. The digest covers these
# paths only: unrelated documentation edits should not invalidate a run.
SOURCE_SCOPE = (
    "backend/src/harness_core",
    "backend/src/harness_adapters",
    "backend/src/harness_application",
    "backend/src/harness_host",
    "backend/scripts",
    "backend/benchmark",
    "backend/evals",
    "backend/tests/harness",
    "backend/pyproject.toml",
)


def _run_git(repo_root: Path, *args: str) -> str | None:
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=repo_root,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_status_paths(output: str) -> list[str]:
    paths: list[str] = []
    for entry in output.split("\0"):
        if len(entry) < 4:
            continue
        path = entry[3:]
        if path.startswith("backend/") and not path.startswith(
            (
                "backend/.artifacts/",
                "backend/.pytest_cache/",
                "backend/.venv/",
                "backend/data/",
            )
        ):
            paths.append(path)
    return sorted(set(paths))


def collect_source_snapshot(
    repository_root: Path,
    *,
    runner_version: str = BENCHMARK_VERSION,
) -> SourceSnapshot:
    """Collect git state plus a digest over the modified benchmark sources."""

    commit = _run_git(repository_root, "rev-parse", "HEAD")
    branch = _run_git(repository_root, "rev-parse", "--abbrev-ref", "HEAD")
    status_output = _run_git(
        repository_root,
        "status",
        "--porcelain=v1",
        "-z",
        "--untracked-files=normal",
        "--",
        *SOURCE_SCOPE,
    )
    dirty_paths = () if status_output is None else tuple(_parse_status_paths(status_output))
    entries: list[tuple[str, str]] = []
    for relative in dirty_paths:
        candidate = repository_root / relative
        try:
            if candidate.is_file() and candidate.stat().st_size <= 4 * 1024 * 1024:
                entries.append((relative, _file_digest(candidate)))
        except OSError:
            entries.append((relative, "unreadable"))
    commit_value = None if commit is None else commit.strip()
    branch_value = None if branch is None else branch.strip()
    payload = {
        "git_commit": commit_value,
        "git_branch": branch_value,
        "dirty_paths": [{"path": path, "sha256": digest} for path, digest in entries],
        "runner_version": runner_version,
    }
    digest = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return SourceSnapshot(
        git_commit=commit_value,
        git_branch=branch_value,
        worktree_dirty=None if status_output is None else bool(dirty_paths),
        dirty_paths=tuple(path for path, _ in entries),
        source_digest=digest,
        runner_version=runner_version,
    )


def _package_version(package: str) -> str | None:
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return None


_HARNESS_PACKAGES = (
    "harness-core",
    "harness-adapters",
    "harness-application",
    "harness-host",
)
_DEPENDENCY_PACKAGES = ("httpx", "jsonschema", "pytest", "tzdata")


def collect_environment_snapshot(
    *,
    isolated_data_dir: Path | None,
    network_policy: str = "blocked",
) -> EnvironmentSnapshot:
    return EnvironmentSnapshot(
        python_version=".".join(str(part) for part in sys.version_info[:3]),
        platform=f"{platform.system()} {platform.release()} {platform.machine()}",
        harness_versions={package: _package_version(package) for package in _HARNESS_PACKAGES},
        dependency_versions={
            package: _package_version(package) or "unavailable" for package in _DEPENDENCY_PACKAGES
        },
        isolated_data_dir=None if isolated_data_dir is None else str(isolated_data_dir),
        network_policy=network_policy,
    )


def harness_snapshot(
    *,
    assembly: str,
    model_provider: str | None,
    model_id: str | None,
    model_profile: str | None,
    policy_version: str | None,
    budget_mode: str | None,
    run_budget: Mapping[str, Any] | None,
    context_limit_tokens: int | None,
    compaction_policy: str,
    settings: Mapping[str, str] | None = None,
) -> HarnessSnapshot:
    return HarnessSnapshot(
        assembly=assembly,
        model_provider=model_provider,
        model_id=model_id,
        model_profile=model_profile,
        policy_version=policy_version,
        budget_mode=budget_mode,
        run_budget=dict(run_budget or {}),
        context_limit_tokens=context_limit_tokens,
        compaction_policy=compaction_policy,
        settings=dict(settings or {}),
    )


def describe_source(snapshot: SourceSnapshot) -> str:
    """Short human readable source description for reports."""

    commit = (snapshot.git_commit or "unknown")[:12]
    if snapshot.worktree_dirty is None:
        state = "git-unavailable"
    elif snapshot.worktree_dirty:
        state = f"dirty ({len(snapshot.dirty_paths)} files)"
    else:
        state = "clean"
    return f"{commit} [{state}]"


def summarize_dirty_paths(snapshot: SourceSnapshot, *, limit: int = 40) -> list[str]:
    paths = list(snapshot.dirty_paths)
    if len(paths) <= limit:
        return paths
    remaining = len(paths) - limit
    return [*paths[:limit], f"... and {remaining} more"]


def missing_dependency_names(snapshot: EnvironmentSnapshot, required: Sequence[str]) -> list[str]:
    missing: list[str] = []
    for name in required:
        if snapshot.dependency_versions.get(name) in (None, "unavailable"):
            missing.append(name)
    return missing


__all__ = [
    "BENCHMARK_VERSION",
    "SOURCE_SCOPE",
    "collect_environment_snapshot",
    "collect_source_snapshot",
    "describe_source",
    "harness_snapshot",
    "missing_dependency_names",
    "summarize_dirty_paths",
]
