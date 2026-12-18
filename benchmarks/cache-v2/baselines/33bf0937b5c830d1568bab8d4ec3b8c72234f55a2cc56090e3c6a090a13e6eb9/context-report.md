# Context-engineering benchmark report

- suite: `cache-v2` profile `full` mode `live`
- generated: 2026-12-07T07:45:46+00:00
- dataset: cache-v2 sha256 63c53c8f7b9c563c30a5aaddf6f22df2d6f065ba3e55a7b71d9c9160b2169c3e
- fixture catalog: fixture-v1
- git: ab2a1977e0ad3dbdfc3918b3a74899541e1d1fcf (dirty=True, digest=15635961f75f0d3f71dcbaa3d2f025885813ee0f15e5f734a0df8187cb494541)
- repeat/seed/warmup/interval: 1/0/1/0

## Summary

| case | status | calls | tools | compactions |
| --- | --- | --- | --- | --- |
| CACHE-IDENTICAL | PASS | 1 | - | 0 |
| CACHE-MUTATE-EARLY | PASS | 1 | - | 0 |
| CACHE-MUTATE-USER | PASS | 2 | anime | 0 |
| CACHE-MUTATE-TAIL | PASS | 1 | - | 0 |
| CACHE-APPEND | PASS | 3 | - | 0 |
| CACHE-CROSS-SESSION | PASS | 2 | - | 0 |
| CHAT-01 | PASS | 5 | anime | 0 |
| CHAT-02 | PASS | 4 | - | 0 |
| CHAT-03 | PASS | 5 | - | 0 |
| MEDIA-01 | PASS | 3 | anime, media_detail, media_search | 0 |
| MEDIA-02 | PASS | 3 | media_search, source_bangumi, source_tmdb | 0 |
| REC-01 | PASS | 4 | anime, library_query, media_catalog | 2 |
| REC-02 | PASS | 3 | anime, media_search, memory_search | 0 |
| COLLECTION-01 | PASS | 3 | anime, library_query | 0 |
| COLLECTION-02 | PASS | 4 | anime, library_query, media_detail | 0 |
| MEMORY-01 | PASS | 2 | memory_search | 0 |
| MEMORY-02 | PASS | 3 | memory_search | 0 |
| MEMORY-03 | PASS | 4 | memory_search | 0 |
| TOOL-01 | PASS | 4 | anime, library_query, media_detail, media_search | 0 |
| TOOL-02 | PASS | 2 | library_query, media_detail | 0 |
| TOOL-03 | PASS | 4 | anime, media_detail, source_bangumi, source_tmdb | 0 |
| LONG-01 | PASS | 28 | - | 0 |
| LONG-02 | PASS | 23 | - | 0 |

## Aggregates

- cases: 23 (passed 23, failed 0, not run 0)
- attempts: 114
- input tokens: 85562; cache read: 55552; ratio: 0.6492601855964096
- estimated input tokens: 78120
- latency p50/p95: 1403.0 / 2624.0 ms; first token p50/p95: None / None ms
- provider reported calls: 114; provider cache hit ratio: 0.6492601855964096
- usage complete calls: 114; prefix diagnostic calls: 91; compaction events: 2

## Stage aggregates

- measurement: attempts 114, input 85562, cache read 55552, ratio 0.6492601855964096
- warmup: attempts 50, input 39889, cache read 26240, ratio 0.6578254656672265
- total: attempts 164, input 125451, cache read 81792, ratio 0.6519836430159983

## Suite assertions

- [PASS] fixture.catalog_digest_matches: fixtures=9; mismatched=[]

## Uncovered

- C07 llm-summary compaction path is NOT COVERED: the Host composition does not expose the context-window/compaction knobs required to drive the proactive summary request in a deterministic offline run
