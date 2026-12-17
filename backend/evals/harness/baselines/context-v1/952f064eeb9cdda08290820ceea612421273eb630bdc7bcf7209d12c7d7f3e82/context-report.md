# Context-engineering benchmark report

- suite: `context-v1` profile `full` mode `offline`
- generated: 2026-12-07T14:07:04+00:00
- dataset: context-v1 sha256 c16d3add25262a08cb4b586ed8090b410395db9283b91b623bc561d259fd3492
- fixture catalog: fixture-v1
- git: da5514cd42124bc357ae081a6191e8a286201c67 (dirty=True, digest=681ef746c447b75395884f3624d4faa778d1fea8bea73cf4df15d1a4d12244e3)
- repeat/seed/warmup/interval: 2/0/0/0

## Summary

| case | status | calls | tools | compactions |
| --- | --- | --- | --- | --- |
| C01 | PASS | 1 | - | 0 |
| C01 | PASS | 1 | - | 0 |
| C02 | PASS | 3 | - | 0 |
| C03 | PASS | 4 | library_query, media_search, memory_search | 0 |
| C04a | PASS | 2 | - | 0 |
| C04b | PASS | 2 | - | 0 |
| C05a | PASS | 2 | media_search | 0 |
| C05b | PASS | 2 | media_search | 0 |
| C06a | PASS | 2 | - | 0 |
| C06b | PASS | 2 | media_search | 0 |
| C07 | PASS | 3 | - | 2 |

## Aggregates

- cases: 11 (passed 11, failed 0, not run 0)
- attempts: 24
- input tokens: 2880; cache read: None; ratio: None
- estimated input tokens: 17805
- latency p50/p95: None / None ms; first token p50/p95: None / None ms
- provider reported calls: 0; provider cache hit ratio: None
- usage complete calls: 24; prefix diagnostic calls: 13; compaction events: 2

## Stage aggregates

- measurement: attempts 24, input 2880, cache read None, ratio None
- warmup: attempts 0, input None, cache read None, ratio None
- total: attempts 24, input 2880, cache read None, ratio None

## Suite assertions

- [PASS] fixture.catalog_digest_matches: fixtures=6; mismatched=[]
- [PASS] context.tools_change.C06a: visible tools ['anime', 'memory_search', 'synthetic'] vs partner ['anime', 'library_query', 'media_search', 'memory_search', 'synthetic']; tools hash differ=True
- [PASS] context.tools_change.C06b: visible tools ['anime', 'library_query', 'media_search', 'memory_search', 'synthetic'] vs partner ['anime', 'memory_search', 'synthetic']; tools hash differ=True
- [PASS] repeat.determinism.C01: call records identical across repeats

## Uncovered

- C07 llm-summary compaction path is NOT COVERED: the Host composition does not expose the context-window/compaction knobs required to drive the proactive summary request in a deterministic offline run
- live mode and real-provider replay are NOT RUN: no paid provider authorization is configured for this workspace
- offline scripted responses carry no provider request evidence; request_hash coverage is therefore 0 for offline runs by design
