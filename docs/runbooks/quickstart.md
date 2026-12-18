# Harness Host Quickstart

Batch10 ships a generic, single-worker Host backed by local SQLite files and deterministic Fake adapters. It does not call a real model, production database, or external service.

## Configure

Create `.harness-host.json` next to the command's working directory:

```json
{
  "data_dir": ".local/harness",
  "port": 8765,
  "principal_id": "local-operator",
  "tenant_id": "local",
  "roles": ["operator"],
  "scopes": ["anime:read", "synthetic:write"],
  "capability_allowlist": ["anime", "synthetic"],
  "policy_version": "local-v1",
  "model_profile": "fake-a",
  "token_env": "HARNESS_CONTROL_TOKEN"
}
```

Set `HARNESS_CONTROL_TOKEN` to a random value with at least 32 characters. The token is read from the environment and is never printed by the CLI. Relative `data_dir` paths are resolved from the configuration file. The HTTP server binds only to `127.0.0.1`.

## Start and run

In PowerShell:

```powershell
$env:HARNESS_CONTROL_TOKEN = "replace-with-a-random-value-at-least-32-chars"
uv run --locked python -m harness_host --config .harness-host.json serve
```

In another shell, use the same token and config:

```powershell
uv run --locked python -m harness_host --config .harness-host.json session create
uv run --locked python -m harness_host --config .harness-host.json run <session_id> "Find one science fiction anime." --request-id find-anime-001
uv run --locked python -m harness_host --config .harness-host.json status <session_id>
uv run --locked python -m harness_host --config .harness-host.json events <session_id> <run_id>
```

The `fake-a` profile uses a read-only Fake search. `fake-b` answers without tools. `fake-write` proposes one synthetic write and waits for the configured approval. The write touches only the local synthetic effect ledger.

The `run` response includes its `client_request_id`. Reuse that ID when retrying the same start request; the CLI generates an ID and prints it when `--request-id` is omitted.

## Local smoke

```powershell
uv run --locked python scripts/core_smoke.py --scenario full --workdir .artifacts/core-smoke
```

The smoke uses a unique child directory, persists a session, closes and reopens the Host, then approves one synthetic write. It never contacts a real provider or business service.
