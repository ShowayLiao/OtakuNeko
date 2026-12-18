# Context-engineering benchmark report

- suite: `cache-v3` profile `full` mode `offline`
- generated: 2026-12-14T10:19:47+00:00
- dataset: cache-v3 sha256 08c4d34cb4ba55d8ff8b0b87f5004bed15f6c7f02df53c1c6aaf734166170853
- fixture catalog: fixture-v1
- git: bde3333618d14c3e7185208fc6a38da454cd1b73 (dirty=True, digest=a9bfee1c2181a71b39edbf99647f3ad73e192c1e58c5dbfd077122f3883b6698)
- repeat/seed/warmup/interval: 2/0/0/0

## Summary

| case | status | calls | tools | compactions |
| --- | --- | --- | --- | --- |
| CACHE-IDENTICAL | PASS | 1 | - | 0 |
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
| LONG-01 | PASS | 30 | - | 1 |
| LONG-02 | PASS | 24 | - | 0 |

## Aggregates

- cases: 24 (passed 24, failed 0, not run 0)
- attempts: 110
- input tokens: 166578; cache read: 147012; ratio: 0.8825415120844289
- estimated input tokens: 70719
- latency p50/p95: None / None ms; first token p50/p95: None / None ms
- provider reported calls: 0; provider cache hit ratio: None
- usage complete calls: 110; prefix diagnostic calls: 86; compaction events: 1

## Stage aggregates

- measurement: attempts 110, input 166578, cache read 147012, ratio 0.8825415120844289
- warmup: attempts 8, input 7590, cache read 5184, ratio 0.68300395256917
- total: attempts 118, input 174168, cache read 152196, ratio 0.873845941849249

## Fixed trajectory

- trajectories: 24; records: 110; statuses: {'captured': 110}
- CACHE-IDENTICAL: 2 repeat(s); records 2; fingerprints r0=832e07ec06efc8b41aff734fb0011493eafcb06916ce2455588b85972f0245de, r1=6b109cdc20fbd1a956beb034403dc92b15b61683533afe216f9e25013abd8f5d
- CACHE-MUTATE-EARLY: 1 repeat(s); records 1; fingerprints r0=808eb6b02e75ffb129bc1357650a2f0b7eecd4a8c11ed05abaf3df142eb4ce0f
- CACHE-MUTATE-USER: 1 repeat(s); records 1; fingerprints r0=f23cdd42621466a71f9beb91e80d657302d15e47933fef1fce719b376eb912d4
- CACHE-MUTATE-TAIL: 1 repeat(s); records 1; fingerprints r0=6680ede55402faa583b60bd1616321fecbacfeb7bd6e11f316da52fdb8c35d4b
- CACHE-APPEND: 1 repeat(s); records 3; fingerprints r0=89fac9157448a1406f733a80842ca683a737a62bae5930f6bfae9a4258a04ca4
- CACHE-CROSS-SESSION: 1 repeat(s); records 2; fingerprints r0=10abcf53079166bb9deed6d6bb38df0510689a3c876d2eb75e1328fc40885374
- CHAT-01: 1 repeat(s); records 3; fingerprints r0=4443230f5ce039a31c9b2d850cd89c0dd99559573211a9f90defe5b7ee3b8c1a
- CHAT-02: 1 repeat(s); records 4; fingerprints r0=559199ff2c02f19cf05bf69f4c1deff6d3bc441307e472bef122e0988e8fc6b7
- CHAT-03: 1 repeat(s); records 5; fingerprints r0=786ca2e6534565591721e0c3f88d8af408cbdb0e3123629d912078113330ca7b
- MEDIA-01: 1 repeat(s); records 3; fingerprints r0=5a41425f24901ccd76e422d246dedf7e77d0f4717fa35a4494623b0bdc24f205
- MEDIA-02: 1 repeat(s); records 3; fingerprints r0=d9c7a861a2775585fdb6722cbb9f48c5802af5bf95fc081c92fc1382c0c07b7f
- REC-01: 1 repeat(s); records 3; fingerprints r0=f42c7924e1f35bcde14191e4493f2f509cda8343b611b8e168312652286eebf2
- REC-02: 1 repeat(s); records 3; fingerprints r0=10b4342678539b4313c02c372a6962321aa2354d4747d9bdaede115597a3b67b
- COLLECTION-01: 1 repeat(s); records 2; fingerprints r0=10343b74a9e07e90ba2296930c608e4a88e0d879a21098dea94bc2a72faa6920
- COLLECTION-02: 1 repeat(s); records 3; fingerprints r0=d4357b8df501d4460c9a782f3f298ab12ba0f970cfa269f2199706e9c6085852
- MEMORY-01: 1 repeat(s); records 2; fingerprints r0=0f5e694d9d79e7eef30d481daaaa88f65438ac645ba001cc88c48f5f8a5709ed
- MEMORY-02: 1 repeat(s); records 2; fingerprints r0=d6d42dca7dd5274af7a38a5bf0be583c7c446c7634112a68ecc4d28cfeb10857
- MEMORY-03: 1 repeat(s); records 3; fingerprints r0=b8b7246d8741d88ae91a4cc7e057680cf5d0b0f326e4fad7372f186ad00a0bc5
- TOOL-01: 1 repeat(s); records 4; fingerprints r0=f8b9e82438c5ba967efcde96cc7b690e0a11f44d0d5c62ea7f5eef782396666f
- TOOL-02: 1 repeat(s); records 2; fingerprints r0=1fa0320c2603b0ddb6a63569c0059505350bf7e33ee70763dbfaf89c33a0cd1e
- TOOL-03: 1 repeat(s); records 4; fingerprints r0=bbaa389f65ff8830458f949e5a80fc5e85120f43de7ad5fe0d47159873e746d9
- LONG-01: 1 repeat(s); records 30; fingerprints r0=7e4e6c9ea792a2c79834f1dd84c590cfb2ebc890ce01b8560aa44dcdc9fdc87c
- LONG-02: 1 repeat(s); records 24; fingerprints r0=be18a122d8209b9c5e41f2da38f768ac4ed930a46fbe380f808d4e263f121ef2

## Suite assertions

- [PASS] fixture.catalog_digest_matches: fixtures=9; mismatched=[]
- [PASS] repeat.determinism.CACHE-IDENTICAL: call records identical across repeats
- [PASS] trajectory.stability.CACHE-IDENTICAL: trajectories identical across repeats
- [PASS] trajectory.captured: cases=23; captured=110; missing=[]; unexpected_status={}

## Uncovered

- C07 llm-summary compaction path is NOT COVERED: the Host composition does not expose the context-window/compaction knobs required to drive the proactive summary request in a deterministic offline run
- live mode and real-provider replay are NOT RUN: no paid provider authorization is configured for this workspace
- offline scripted responses carry no provider request evidence; request_hash coverage is therefore 0 for offline runs by design
