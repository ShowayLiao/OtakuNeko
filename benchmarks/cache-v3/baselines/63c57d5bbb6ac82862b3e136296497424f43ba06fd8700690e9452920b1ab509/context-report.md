# Context-engineering benchmark report

- suite: `cache-v3` profile `full` mode `live`
- generated: 2026-12-15T04:04:54+00:00
- dataset: cache-v3 sha256 08c4d34cb4ba55d8ff8b0b87f5004bed15f6c7f02df53c1c6aaf734166170853
- fixture catalog: fixture-v1
- git: bde3333618d14c3e7185208fc6a38da454cd1b73 (dirty=True, digest=5b1c90cd5c1ed167dc09e64bd6ac9e126eedb2a2d8b64bb46660cc53c94bcddf)
- repeat/seed/warmup/interval: 2/0/1/0

## Summary

| case | status | calls | tools | compactions |
| --- | --- | --- | --- | --- |
| CACHE-IDENTICAL | PASS | 1 | - | 0 |
| CACHE-IDENTICAL | PASS | 1 | - | 0 |
| CACHE-MUTATE-EARLY | PASS | 1 | - | 0 |
| CACHE-MUTATE-USER | PASS | 3 | anime | 0 |
| CACHE-MUTATE-TAIL | PASS | 1 | - | 0 |
| CACHE-APPEND | PASS | 3 | - | 0 |
| CACHE-CROSS-SESSION | PASS | 2 | - | 0 |
| CHAT-01 | PASS | 5 | anime | 0 |
| CHAT-02 | PASS | 6 | anime | 0 |
| CHAT-03 | PASS | 5 | - | 0 |
| MEDIA-01 | PASS | 4 | anime, media_detail, media_search | 0 |
| MEDIA-02 | PASS | 2 | source_bangumi, source_tmdb | 0 |
| REC-01 | PASS | 5 | anime, library_query, media_catalog | 2 |
| REC-02 | PASS | 2 | anime, media_search, memory_search | 0 |
| COLLECTION-01 | PASS | 3 | anime, library_query | 0 |
| COLLECTION-02 | PASS | 4 | anime, library_query | 1 |
| MEMORY-01 | PASS | 2 | anime, memory_search | 0 |
| MEMORY-02 | PASS | 2 | anime, memory_search | 0 |
| MEMORY-03 | PASS | 3 | memory_search | 0 |
| TOOL-01 | PASS | 2 | library_query, media_detail | 0 |
| TOOL-02 | PASS | 5 | anime, library_query, media_detail | 2 |
| TOOL-03 | PASS | 4 | anime, media_detail, source_bangumi, source_tmdb | 0 |
| LONG-01 | PASS | 30 | - | 0 |
| LONG-02 | PASS | 24 | - | 1 |

## Aggregates

- cases: 24 (passed 24, failed 0, not run 0)
- attempts: 120
- input tokens: 111644; cache read: 61440; ratio: 0.5503206621045466
- estimated input tokens: 99149
- latency p50/p95: 616.0 / 1766.0 ms; first token p50/p95: None / None ms
- provider reported calls: 119; provider cache hit ratio: 0.5503206621045466
- usage complete calls: 119; prefix diagnostic calls: 96; compaction events: 6

## Stage aggregates

- measurement: attempts 120, input 111644, cache read 61440, ratio 0.5503206621045466
- warmup: attempts 52, input 64194, cache read 34685, ratio 0.5403152942642615
- total: attempts 172, input 175838, cache read 96125, ratio 0.5466679557319806

## Fixed trajectory

- trajectories: 24; records: 120; statuses: {'captured': 120}
- CACHE-IDENTICAL: 2 repeat(s); records 2; fingerprints r0=832e07ec06efc8b41aff734fb0011493eafcb06916ce2455588b85972f0245de, r1=6b109cdc20fbd1a956beb034403dc92b15b61683533afe216f9e25013abd8f5d
- CACHE-MUTATE-EARLY: 1 repeat(s); records 1; fingerprints r0=808eb6b02e75ffb129bc1357650a2f0b7eecd4a8c11ed05abaf3df142eb4ce0f
- CACHE-MUTATE-USER: 1 repeat(s); records 3; fingerprints r0=4070293ed7d066dd9a5b5f9ec80df78e395b09d1237a227cc6b11e434c556eeb
- CACHE-MUTATE-TAIL: 1 repeat(s); records 1; fingerprints r0=6680ede55402faa583b60bd1616321fecbacfeb7bd6e11f316da52fdb8c35d4b
- CACHE-APPEND: 1 repeat(s); records 3; fingerprints r0=49ba050551062c649dde3427062b696330c7ffec1b481fde164a9f9cdcc92a26
- CACHE-CROSS-SESSION: 1 repeat(s); records 2; fingerprints r0=b742acc79a50ff21b7c538d9175a76cdbb76d0f7d118d1933782e7cf0e7b0c78
- CHAT-01: 1 repeat(s); records 5; fingerprints r0=5af514d2b5c58ae3311350f82224582b05cd2d904033404b8d5581170e176b20
- CHAT-02: 1 repeat(s); records 6; fingerprints r0=e991e76419f2ac2f35ac7ac06ba6137b23eddae5662f29a1ac509a7f12e05efe
- CHAT-03: 1 repeat(s); records 5; fingerprints r0=fe16cb09d8453174cd9de00206d67efb7b983ee9c922d6e980023af3493ffc68
- MEDIA-01: 1 repeat(s); records 4; fingerprints r0=577c42b689fed22a805131656f396befd48b149a16f19d4753a07439815f9e84
- MEDIA-02: 1 repeat(s); records 2; fingerprints r0=6e958e4fa7b0493d043c1680ce584aa52127fa47acd945de15fa232bcfeab8db
- REC-01: 1 repeat(s); records 5; fingerprints r0=7a3a484e7059a79cf9b634ed480cf23170565da69307deb0ea3a1b98f622cfb8
- REC-02: 1 repeat(s); records 2; fingerprints r0=7558321f649d36af9487716ca7395b93c3443ed9b53a028dac5e27015ef14e66
- COLLECTION-01: 1 repeat(s); records 3; fingerprints r0=2950ea9aeb8369df5bf9e7991c25c523ebbef21baeda8594679e58a94a19b2d4
- COLLECTION-02: 1 repeat(s); records 4; fingerprints r0=0110b6f202d255f6850f1ed047047a77d6821f0f416a9ed0758b0e259091ba74
- MEMORY-01: 1 repeat(s); records 2; fingerprints r0=f768ec9decc5df0e8680752952ad9d029a5108e89afdf53e1a9d75cb1ff1f607
- MEMORY-02: 1 repeat(s); records 2; fingerprints r0=363b16c4f901bbe89cc4a3c6f6ecce11aca7f382588f939d5c93b409a6bdfbbd
- MEMORY-03: 1 repeat(s); records 3; fingerprints r0=259b14c52fe77c0319883588dc9b3a0bc0136f2495aa478ce9ef53ca494a8788
- TOOL-01: 1 repeat(s); records 2; fingerprints r0=3655ecd168c0d9d8699f4ad54b796d81847f937bf6a3d500390ca6a298949eb3
- TOOL-02: 1 repeat(s); records 5; fingerprints r0=5b7a220272da186ad0e9321308d148e02fe045b88cac2ff8f768b67c2c486e79
- TOOL-03: 1 repeat(s); records 4; fingerprints r0=562dc4d598f6970e078d576c21fbbc679943cfa1a9e3c6ea55d7572a93a71a5c
- LONG-01: 1 repeat(s); records 30; fingerprints r0=0cfaa66bcd1c2b1c2fe106be080037efaae9bb10232695d6db9abaecdf22cc98
- LONG-02: 1 repeat(s); records 24; fingerprints r0=ecdd25f884c470609becd5595958e531290ddf2a7381f2afb694a0aa53eb22a4

## Suite assertions

- [PASS] fixture.catalog_digest_matches: fixtures=9; mismatched=[]
- [PASS] trajectory.stability.CACHE-IDENTICAL: trajectories identical across repeats
- [PASS] trajectory.captured: cases=23; captured=120; missing=[]; unexpected_status={}

## Uncovered

- C07 llm-summary compaction path is NOT COVERED: the Host composition does not expose the context-window/compaction knobs required to drive the proactive summary request in a deterministic offline run
