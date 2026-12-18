# τ²-bench external adapter protocol

This directory holds the operator-provided τ²-bench input for the opt-in
`external-tau2` suite. **The official τ²-bench dataset, environment and scorer
are NOT bundled with this repository and are never downloaded automatically.**

## Local data requirement

The adapter reads one local tasks JSON file per suite run:

- `data_dir` from `evals/harness/suites/external/tau2/suite.json`; relative paths
  resolve from `backend/`, so the default is
  `backend/evals/harness/external/tau2`.
- `tasks_file` (default `tasks.json`) relative to `data_dir`. The repository
  ships `sample-tasks.json` only as a synthetic structure sample for offline
  adapter tests; replace it with official data in a real run.
- Accepted shape: `{"tasks": [ ... ]}` or a top-level array. Each task must be an
  object with a non-empty string `id` (or `task_id`); `domain` is optional.
- The raw task is preserved verbatim, a canonical SHA-256 is recorded per task,
  and a dataset digest covers the ordered task list.

## Official scorer / runner

The official τ² environment and scorer must be installed separately by the
operator. The adapter probes `official_runner_command` on disk only; it never
executes it, never imports `tau2`, and never calls the network. If the command is
absent (the default), every task is reported `NOT_RUN` with error code
`official_runner_unavailable`, `cost_source="unavailable"`, and
`reachability=NOT_VERIFIED`. A network download is refused outright:
`allow_network_downloads: true` raises `ExternalAdapterError`.

## Recorded provenance

Reports keep, per run: dataset digest, source path, task ids, adapter id,
official availability plus unavailable reason, and the resolved local path. The
suite is opt-in only and is not part of the default benchmark run.
