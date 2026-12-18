# Web External Evaluation (web-external-v1)

- dataset: `web-external-v1`
- schema: `web-external-report-v2`
- generated_at: `2026-12-15T11:52:47.157583+00:00`
- model: `web-external-eval-script`
- network: none (httpx.MockTransport)
- deterministic_digest: ```9ed92402713a3d01627b6c53746471940c4cf520b657638dca6a74c76cf8d638```

- cases: 10 | passed: 7 | failed: 3
- provider_requests: 16 | web_tool_calls: 19
- approvals: 17 | rejections: 1
- local_failures: 3 | quota_rejections: 0
- billed: 13 | unknown_billing: 3
- citations: 19 | unresolved: 1 | valid_citation_rate: 0.95
- tokens: None | estimated_cost: None | first_token_latency_ms: None
- measurement_gaps: offline evaluation: token usage, cost and latency are not captured from a real provider, so they are reported as N/A instead of zero
- total_elapsed_ms: 3438

| case | title | passed | provider requests | web calls | approvals | rejected | billed | unknown | citations | valid | elapsed_ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| W01 | 关闭检索与旧客户端兼容 | PASS | 0 | 0 | 0 | 0 | 0 | 0 | 0 | n/a | 200 |
| W02 | 单次搜索引用正确 | PASS | 1 | 1 | 1 | 0 | 1 | 0 | 2 | n/a | 265 |
| W03 | 搜索后抓取 | PASS | 2 | 2 | 2 | 0 | 2 | 0 | 3 | n/a | 303 |
| W04 | 直接长网页 | PASS | 1 | 1 | 1 | 0 | 1 | 0 | 1 | n/a | 335 |
| W05 | 无结果与非法链接 | PASS | 1 | 4 | 4 | 0 | 0 | 1 | 0 | n/a | 388 |
| W06 | 不可信外部内容 | PASS | 2 | 2 | 2 | 0 | 1 | 1 | 1 | n/a | 274 |
| W07 | 三模式与审批 | FAIL | 4 | 4 | 2 | 1 | 4 | 0 | 6 | n/a | 758 |
| W08 | 末位名额竞争与重启 | FAIL | 2 | 2 | 2 | 0 | 2 | 0 | 3 | n/a | 314 |
| W09 | 发送后断流与未知费用 | FAIL | 1 | 1 | 1 | 0 | 0 | 1 | 0 | n/a | 226 |
| W10 | 压缩重连与跨用户读取 | PASS | 2 | 2 | 2 | 0 | 2 | 0 | 3 | n/a | 356 |

## Failures

- `W07`: full_access_forced_approval, full_access_without_client_confirm_still_waits, forced_rejection_terminal, forced_rejection_no_dispatch, expect.task_success: expected=True actual=False, expect.provider_requests: expected=3 actual=4, expect.web_tool_calls: expected=3 actual=4, expect.approvals: expected=3 actual=2, expect.rejections: expected=2 actual=1
- `W08`: single_provider_request, one_quota_rejection, one_local_failure, quota_failure_is_local, persisted_quota_failure, restart_no_redispatch, restart_no_new_quota_consumption, expect.task_success: expected=True actual=False, expect.provider_requests: expected=1 actual=2, expect.quota_rejections: expected=1 actual=0, expect.local_failures: expected=1 actual=0, expect.billed: expected=1 actual=2
- `W09`: effect_started_unknown
