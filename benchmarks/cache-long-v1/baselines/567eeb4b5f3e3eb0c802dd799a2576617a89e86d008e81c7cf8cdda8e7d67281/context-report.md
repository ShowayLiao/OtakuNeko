# Context-engineering benchmark report

- suite: `cache-long-v1` profile `full` mode `live`
- generated: 2026-12-15T06:03:41+00:00
- dataset: cache-long-v1 sha256 c603ff4d93b4521c44bc4ea33a337d408954205a17f0ceb1fa1c729133718872
- fixture catalog: fixture-v1
- git: bde3333618d14c3e7185208fc6a38da454cd1b73 (dirty=True, digest=831e2aec83ee887fee90b73cef2e5776a823431492824ef09b68f99a0405f059)
- repeat/seed/warmup/interval: 1/0/1/0

## Summary

| case | status | calls | tools | compactions |
| --- | --- | --- | --- | --- |
| LONG-APPEND-01 | PASS | 128 | - | 0 |
| LONG-EPOCH-LEGACY-01 | PASS | 48 | - | 0 |
| LONG-EPOCH-CACHE-01 | PASS | 48 | - | 20 |
| TOOL-LOOP-LEGACY-01 | PASS | 5 | anime, library_query, media_catalog | 3 |
| TOOL-LOOP-GOVERNED-01 | PASS | 5 | anime, library_query, media_catalog | 4 |

## Aggregates

- cases: 5 (passed 5, failed 0, not run 0)
- attempts: 234
- input tokens: 564363; cache read: 508913; ratio: 0.9017476340582214
- estimated input tokens: 960077
- latency p50/p95: 333.0 / 667.0 ms; first token p50/p95: None / None ms
- provider reported calls: 234; provider cache hit ratio: 0.9017476340582214
- usage complete calls: 234; prefix diagnostic calls: 229; compaction events: 27

## Stage aggregates

- measurement: attempts 234, input 564363, cache read 508913, ratio 0.9017476340582214
- warmup: attempts 11, input 15451, cache read 7936, ratio 0.5136237136754903
- total: attempts 245, input 579814, cache read 516849, ratio 0.8914048298247369

## Fixed trajectory

- trajectories: 5; records: 234; statuses: {'captured': 234}
- LONG-APPEND-01: 1 repeat(s); records 128; fingerprints r0=abba22973c640fd59dc832f0015ebadd16493f87fd777b9c4e08eddf6da0b48e
- LONG-EPOCH-LEGACY-01: 1 repeat(s); records 48; fingerprints r0=ad7d431039509c57e5ab4e54cf6a8be9aae12bdac693e7c4b3e14375f6770a50
- LONG-EPOCH-CACHE-01: 1 repeat(s); records 48; fingerprints r0=743b283653da92215c68f1d349c585d1b5944be10330531f9e79ecbb1f0f18f9
- TOOL-LOOP-LEGACY-01: 1 repeat(s); records 5; fingerprints r0=c1cc85b129aa042784b1981c116bb1f344fbd77032238f444767517ca6b100c7
- TOOL-LOOP-GOVERNED-01: 1 repeat(s); records 5; fingerprints r0=a2412d000bc075ec81f13ee42671086ee394402d6a0284d47a41492f881edd06

## Suite assertions

- [PASS] fixture.catalog_digest_matches: fixtures=9; mismatched=[]
- [PASS] trajectory.captured: cases=5; captured=234; missing=[]; unexpected_status={}

## Uncovered

- C07 llm-summary compaction path is NOT COVERED: the Host composition does not expose the context-window/compaction knobs required to drive the proactive summary request in a deterministic offline run
