# #114 浏览器长会话压缩验证

基线 `a0e4b853252cd2536ee6d394ac3072ed6ed897ed`，分支 `fix/114-context`。本地未提交工作树，合成数据。

## 策略与边界

浏览器默认每 4 轮封段，进程启动前设 `OTAKUNEKO_CACHE_EPOCH_ENABLED=0` 可恢复原策略。仅完整请求超限时尝试，80% 压力本身不触发裁剪或提示。每轮按原始历史重算，不跨用户保存投影。近期至少一轮保留原文，完整段按块保留首尾共最多 40 字符，不能缩小时尝试 20 字符。仍无收益的段不封闭。尾段可临时折叠，预算不足则回到常规选择策略。通用宿主原有显式 Epoch 配置保留原摘录策略。

已有快照或携带尝试优先走原有复用校验。必需历史引用不可折叠，已有摘要不做二次分段，Memory 和动态 Fragment 需要原有来源排序与授权校验。这几种输入都走常规路径。变更内容会重算摘要和原文索引，回读仍经 Session 授权。禁用不改历史。

不改变首次模型调用前的调度契约。最后一次调用留给正式答复。主动 L4 摘要比较同一未裁剪主请求中被替换的消息和包含不可信声明的候选消息，用同一估算器计入消息包装与图像。其他固定项相消，安全余量单调，不把清空 continuation 计为收益。无正收益或超过长度限制沿用无效摘要失败路径，不写入摘要，继续正式答复。该比较不能证明经后续裁剪的最终网络请求一定更短。显式外部摘要请求沿用原策略。

## 24 轮配对回放

在 backend 执行 `uv run --locked python -m pytest -q -s tests/harness/benchmark/test_browser_epoch_replay.py tests/harness/acceptance/test_core_v3_long_run_context.py`，退出 0，7 项通过。

| 策略 | 相同前缀 | 输入 | 未复用后缀 | 约束与近期原文同时可见 | 分段轮次 |
|---|---:|---:|---:|---:|---:|
| 原策略 | 4247 | 101652 | 97407 | 5/24 | 0 |
| 浏览器 Epoch | 22218 | 90191 | 67980 | 24/24 | 19 |
| 仅主动工具压缩 | 7550 | 92168 | 84621 | 8/24 | 0 |

相同工具和历史，窗口 6000，预留 256。对相邻角色与正文序列的最长相同字符前缀、全文及剩余部分分别累计校准 Token 估值，分段取整。首轮按冷启动计。可见性探针检查初始实体约束与最新用户原文，不能代替模型回答正确率。未开启主动工具压缩。长会话验收覆盖早期原文、撤回、会话删除和工具结果回读且不重放。

## 验证

后端定向 pytest 覆盖 Browser Agent 组合入口、Epoch、Context 修复、摘要调度、错误码、授权回读、质量基准和 Q12/Q13，61 项通过。Ruff、mypy src 通过。前端按真实事件与刷新回放区分容量不足、恢复耗尽和摘要失败，两项 L4 估值分别标明来源。5 个 Vitest 文件共 165 项、类型检查通过。以上退出码均为 0。

- `uv run --locked python scripts/check.py --batch CCO-R1.2` 首次退出 1，格式检查失败且 4 项 Inspector 回环请求收到 HTTP 502。格式化后 527 个文件通过检查。仅在测试进程设置 `NO_PROXY=localhost,127.0.0.1,::1` 后，4 项定向检查和完整门禁重跑均退出 0。JUnit 共 2854 项，2850 通过、4 跳过。wheel 打包、业务隔离和仓外导入通过。
- 前端 `pnpm lint`、`pnpm typecheck`、`pnpm test`、`pnpm build` 退出 0，lint 有 9 条警告，145 个测试文件共 1539 项通过。
- `pnpm exec playwright test --config=offline.config.ts --reporter=line --project=fake-backend context-usage.fake.spec.ts agent-retry.fake.spec.ts` 首次未找到 OpenSSL，指定 Git 自带的 OpenSSL 后退出 0，8 项通过。假服务有 ExecutionUnavailable 提示。浏览器测试覆盖用量和重试，新增文案通过组件测试验证。

PostgreSQL 门禁 `uv run --locked python scripts/check_backend.py --work-package Batch11-B --require-postgres` 退出 2，测试 DSN 未配置，数据库验证 NOT RUN。真实 Provider、冷热命中率和模型任务正确率未授权，NOT RUN。
