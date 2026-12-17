# Context-engineering benchmark report

- suite: `cache-v2` profile `full` mode `live`
- generated: 2026-12-10T13:42:37+00:00
- dataset: cache-v2 sha256 63c53c8f7b9c563c30a5aaddf6f22df2d6f065ba3e55a7b71d9c9160b2169c3e
- fixture catalog: fixture-v1
- git: bde3333618d14c3e7185208fc6a38da454cd1b73 (dirty=True, digest=aa7d90efc55b28459cd48d0d65874da16c61871cb6d29e42910028388822ccca)
- repeat/seed/warmup/interval: 1/0/1/0

## Summary

| case | status | calls | tools | compactions |
| --- | --- | --- | --- | --- |
| CACHE-IDENTICAL | PASS | 1 | - | 0 |
| CACHE-MUTATE-EARLY | PASS | 1 | - | 0 |
| CACHE-MUTATE-USER | PASS | 3 | anime | 0 |
| CACHE-MUTATE-TAIL | PASS | 1 | - | 0 |
| CACHE-APPEND | PASS | 3 | - | 0 |
| CACHE-CROSS-SESSION | PASS | 2 | - | 0 |
| CHAT-01 | PASS | 6 | anime | 0 |
| CHAT-02 | PASS | 6 | anime | 0 |
| CHAT-03 | PASS | 5 | - | 0 |
| MEDIA-01 | PASS | 4 | anime, media_detail, media_search | 0 |
| MEDIA-02 | PASS | 2 | source_bangumi, source_tmdb | 0 |
| REC-01 | PASS | 4 | anime, library_query, media_catalog | 1 |
| REC-02 | PASS | 3 | anime, media_search, memory_search | 0 |
| COLLECTION-01 | PASS | 3 | anime, library_query | 0 |
| COLLECTION-02 | PASS | 3 | anime, library_query | 0 |
| MEMORY-01 | PASS | 2 | anime, memory_search | 0 |
| MEMORY-02 | PASS | 3 | memory_search | 0 |
| MEMORY-03 | PASS | 4 | memory_search | 0 |
| TOOL-01 | PASS | 3 | anime, library_query, media_detail, media_search | 0 |
| TOOL-02 | PASS | 4 | anime, library_query, media_detail | 0 |
| TOOL-03 | PASS | 5 | anime, media_detail, source_bangumi, source_tmdb | 0 |
| LONG-01 | PASS | 30 | - | 29 |
| LONG-02 | PASS | 23 | - | 3 |

## Aggregates

- cases: 23 (passed 23, failed 0, not run 0)
- attempts: 121
- input tokens: 92134; cache read: 58240; ratio: 0.6321227776933597
- estimated input tokens: 81457
- latency p50/p95: 697.0 / 1604.0 ms; first token p50/p95: None / None ms
- provider reported calls: 121; provider cache hit ratio: 0.6321227776933597
- usage complete calls: 121; prefix diagnostic calls: 98; compaction events: 33

## Stage aggregates

- measurement: attempts 121, input 92134, cache read 58240, ratio 0.6321227776933597
- warmup: attempts 50, input 42188, cache read 28032, ratio 0.6644543472077368
- total: attempts 171, input 134322, cache read 86272, ratio 0.6422775122466908

## Suite assertions

- [PASS] fixture.catalog_digest_matches: fixtures=9; mismatched=[]

## Uncovered

- C07 llm-summary compaction path is NOT COVERED: the Host composition does not expose the context-window/compaction knobs required to drive the proactive summary request in a deterministic offline run
