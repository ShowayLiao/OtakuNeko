# Context-engineering benchmark report

- suite: `context-v2` profile `full` mode `offline`
- generated: 2026-12-10T02:09:09+00:00
- dataset: context-v2 sha256 9baf311c87aeb1540ba64b65ca8ae86fcecc567901498771beb9c053bf964e5f
- fixture catalog: fixture-v1
- git: bde3333618d14c3e7185208fc6a38da454cd1b73 (dirty=True, digest=24385eafa4617b46bd51662b37bf54cb68194fb2fcb36b72c994780a630d2ed4)
- repeat/seed/warmup/interval: 2/0/0/0

## Summary

| case | status | calls | tools | compactions |
| --- | --- | --- | --- | --- |
| D01 | PASS | 3 | - | 0 |
| D02 | PASS | 4 | library_query, media_search, memory_search | 0 |
| D03 | PASS | 2 | - | 0 |
| D04 | PASS | 2 | media_search | 0 |
| D05 | PASS | 1 | - | 0 |
| D06 | PASS | 1 | - | 0 |
| D07 | PASS | 8 | - | 3 |
| D08 | PASS | 3 | - | 2 |
| D09 | PASS | 8 | - | 0 |
| D10 | PASS | 2 | - | 0 |
| D11 | PASS | 1 | - | 0 |
| D11 | PASS | 1 | - | 0 |
| D12 | PASS | 1 | - | 0 |
| D12 | PASS | 1 | - | 0 |

## Aggregates

- cases: 14 (passed 14, failed 0, not run 0)
- attempts: 38
- input tokens: 4560; cache read: None; ratio: None
- estimated input tokens: 28008
- latency p50/p95: None / None ms; first token p50/p95: None / None ms
- provider reported calls: 0; provider cache hit ratio: None
- usage complete calls: 38; prefix diagnostic calls: 24; compaction events: 5

## Stage aggregates

- measurement: attempts 38, input 4560, cache read None, ratio None
- warmup: attempts 0, input None, cache read None, ratio None
- total: attempts 38, input 4560, cache read None, ratio None

## Suite assertions

- [PASS] fixture.catalog_digest_matches: fixtures=7; mismatched=[]
- [PASS] repeat.determinism.D11: call records identical across repeats
- [PASS] repeat.determinism.D12: call records identical across repeats

## Uncovered

- C07 llm-summary compaction path is NOT COVERED: the Host composition does not expose the context-window/compaction knobs required to drive the proactive summary request in a deterministic offline run
- live mode and real-provider replay are NOT RUN: no paid provider authorization is configured for this workspace
- offline scripted responses carry no provider request evidence; request_hash coverage is therefore 0 for offline runs by design
