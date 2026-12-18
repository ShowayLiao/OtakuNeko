# Host Observability Runbook

The Host appends two JSON Lines records for each Run outcome written through the control API: a safe trace and bounded metrics. The default file is `<data_dir>/traces.jsonl`.

Trace fields are limited to Run status, event/step/model-call/invocation/approval/correlation IDs, event types, and timestamps. Metrics include model/tool/approval/step counts, known token usage, duration, status, and Run ID. Prompt text, final answer text, reasoning, credentials, and raw provider payloads are not copied into these records.

Public Run events remain available through the authenticated, paginated `events` command. Runtime event contracts apply the sensitive-key checks; a completed Run event may carry the final answer intended for the session owner. Do not forward event pages to general logs.

Trace IDs and metric Run IDs allow records to be joined without including conversation content. If the trace sink cannot write, the control response reports `observability_status: write_failed`; the Run result remains authoritative in the Journal. Keep the SQLite Journal, transcript, synthetic effect ledger, and trace file in the configured data directory, and stop the single Host process before copying those files.

The offline evaluation checks canary prompts against event, trace, and metrics output. It does not claim that arbitrary downstream log aggregation is safe; configure downstream systems to retain only the documented allowlisted projections.

## Operating envelope and performance measurements

Run one Host process for each `data_dir`. A Host owns one Runtime and uses a bounded pool of at most 16 HTTP handler threads, an 8-connection accept backlog, and a 15-second socket timeout. Control requests are limited to 64 KiB, responses to 256 KiB, and event pages to 64 records and at most half the response limit. These bounds do not establish multi-process or multi-worker safety.

For a repeatable performance measurement, record the OS, CPU, Python executable, locked dependency set, Host profile, dataset and data-directory size, warm/cold state, run count, and concurrency. Fake profiles measure local Harness, SQLite, and serialization overhead only; they do not predict provider or business-service throughput. Do not report a general capacity target without measurements from the intended deployment environment.
