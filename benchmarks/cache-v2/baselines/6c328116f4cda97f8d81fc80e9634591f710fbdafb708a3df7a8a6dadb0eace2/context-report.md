# Context-engineering benchmark report

- suite: `cache-v2` profile `full` mode `offline`
- generated: 2026-12-06T07:05:21+00:00
- dataset: cache-v2 sha256 63c53c8f7b9c563c30a5aaddf6f22df2d6f065ba3e55a7b71d9c9160b2169c3e
- fixture catalog: fixture-v1
- git: ab2a1977e0ad3dbdfc3918b3a74899541e1d1fcf (dirty=True, digest=89818fa2a9da73ce40d8745cad7097ff8d86becc39d13af07156dc767f0bf2f8)
- repeat/seed/warmup/interval: 1/0/0/0

## Summary

| case | status | calls | tools | compactions |
| --- | --- | --- | --- | --- |
| CACHE-IDENTICAL | PASS | 1 | - | 0 |
| CACHE-MUTATE-EARLY | PASS | 1 | - | 0 |
| CACHE-MUTATE-USER | PASS | 1 | - | 0 |
| CACHE-MUTATE-TAIL | PASS | 1 | - | 0 |
| CACHE-APPEND | PASS | 3 | - | 0 |
| CACHE-CROSS-SESSION | PASS | 2 | - | 0 |
| CHAT-01 | PASS | 3 | - | 0 |
| CHAT-02 | PASS | 4 | - | 0 |
| CHAT-03 | PASS | 5 | - | 0 |
| MEDIA-01 | PASS | 3 | media_detail, media_search | 0 |
| MEDIA-02 | PASS | 3 | source_bangumi, source_tmdb | 0 |
| REC-01 | PASS | 3 | library_query, media_catalog | 0 |
| REC-02 | PASS | 3 | media_search, memory_search | 0 |
| COLLECTION-01 | PASS | 2 | library_query | 0 |
| COLLECTION-02 | PASS | 3 | library_query, media_detail | 0 |
| MEMORY-01 | PASS | 2 | memory_search | 0 |
| MEMORY-02 | PASS | 2 | memory_search | 0 |
| MEMORY-03 | PASS | 3 | memory_search | 0 |
| TOOL-01 | PASS | 4 | library_query, media_detail, media_search | 0 |
| TOOL-02 | PASS | 2 | library_query, media_detail | 0 |
| TOOL-03 | PASS | 4 | media_detail, source_bangumi, source_tmdb | 0 |
| LONG-01 | PASS | 30 | - | 0 |
| LONG-02 | PASS | 24 | - | 0 |

## Aggregates

- cases: 23 (passed 23, failed 0, not run 0)
- attempts: 109
- input tokens: 165678; cache read: 146500; ratio: 0.8842453433769119
- estimated input tokens: 70529
- latency p50/p95: None / None ms; first token p50/p95: None / None ms
- provider reported calls: 0; provider cache hit ratio: None
- usage complete calls: 109; prefix diagnostic calls: 86; compaction events: 0

## Stage aggregates

- measurement: attempts 109, input 165678, cache read 146500, ratio 0.8842453433769119
- warmup: attempts 7, input 6690, cache read 4672, ratio 0.6983557548579971
- total: attempts 116, input 172368, cache read 151172, ratio 0.8770305393112411

## Suite assertions

- [PASS] fixture.catalog_digest_matches: fixtures=9; mismatched=[]
- [PASS] repeat.determinism: repeat=1: no cross-repeat comparison requested

## Uncovered

- C07 llm-summary compaction path is NOT COVERED: the Host composition does not expose the context-window/compaction knobs required to drive the proactive summary request in a deterministic offline run
- live mode and real-provider replay are NOT RUN: no paid provider authorization is configured for this workspace
- offline scripted responses carry no provider request evidence; request_hash coverage is therefore 0 for offline runs by design
