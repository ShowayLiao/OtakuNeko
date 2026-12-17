"""Benchmark error taxonomy.

Errors raised while *scoring* or *executing* a case are captured into the
report instead of aborting the whole run. Only configuration/dataset errors
abort a run before any case executes.
"""

from __future__ import annotations


class BenchmarkError(Exception):
    """Base class for benchmark infrastructure failures."""


class DatasetError(BenchmarkError):
    """A dataset, suite manifest or baseline is missing or malformed."""


class ConfigurationError(BenchmarkError):
    """A run configuration is invalid (CLI flags, budgets, mode)."""


class AdapterError(BenchmarkError):
    """An agent/environment adapter could not execute the requested case."""


class UnsupportedCapability(BenchmarkError):
    """The requested capability is not reachable through the real assembly."""

    def __init__(self, capability: str, detail: str) -> None:
        super().__init__(f"{capability} is not reachable: {detail}")
        self.capability = capability
        self.detail = detail


class BudgetExhaustedError(BenchmarkError):
    """A benchmark-level budget refused the next unit of work."""

    def __init__(self, scope: str, detail: str) -> None:
        super().__init__(f"budget exhausted ({scope}): {detail}")
        self.scope = scope
        self.detail = detail
