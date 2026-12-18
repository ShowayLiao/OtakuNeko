"""Version constants shared by the runner, datasets and reports."""

from __future__ import annotations

BENCHMARK_VERSION = "1.0.0"
REPORT_SCHEMA_VERSION = "2.0"
SUITE_MANIFEST_SCHEMA_VERSION = "1.0"
SCENARIO_DATASET_SCHEMA_VERSION = "2.0"
DEFAULT_SEED = 20261028

#: Directory (relative to ``backend/``) that holds suite manifests and datasets.
EVALS_ROOT = "evals/harness"
