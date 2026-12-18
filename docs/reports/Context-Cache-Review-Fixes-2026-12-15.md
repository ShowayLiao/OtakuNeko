# 上下文审查修复与验证（2026-12-15）

工作区 HEAD 为 `bde3333`，包含并行未提交改动。范围为 ADR-0039、0041、0047 的追加边界、历史与恢复一致性，以及默认关闭的 Epoch 和工具压缩实验。未提交代码，未修改外部 HTML 副本。

## 交付与边界

- SessionService 保留重试轮的逻辑位置，缺失冻结引用时报错。回答提交后的派生投影写入发生存储异常时只记录错误类型。
- SessionContextProjection 核对有序前缀与内容摘要后增量分词。模型看到的索引绑定到摘要覆盖区间，搜索仍覆盖全部授权条目。跨 Run 复用限于有效摘要、索引和来源绑定，未持久化 Snip、Extractive 或 Collapse 正文。
- Runtime 核对显式空清单与 revision，拒绝原样重现的已移除事实。已提交空动态区也关闭回插。主动摘要评估传入控制提示和位置规则。
- ContextBuilder 的 Epoch 引用包含覆盖身份和原文摘要。按字符阈值主动压缩时继续检查排序靠后的工具。实验默认值保持关闭。
- 新增 `backend/tests/harness/integration/test_context_review_regressions.py` 共 9 项。128 轮回读用例覆盖摘要内和新增条目，检查索引命中和原文逐字相等。未验证模型自主选择回读、长期决策质量或真实费用。

## 验证

从 `backend/` 使用现有锁定 .venv，命令前缀为 `uv run --locked --no-sync python -B`。沙盒拒绝 uv 缓存写入后授权运行。pytest 采用 `-q -p no:cacheprovider --tb=short` 与独立 .artifacts 临时目录。修改文件 Ruff check、format --check 和四个生产模块 mypy 均退出 0。

- 定向回归退出 0，241 passed。覆盖 context、append timeline、refresh、projection、chat retry、cache prefix、compaction runtime/recovery、autocompact、revocation、privacy、expand、cache-v3 和新增用例。
- 两套 `scripts/evaluate.py context run --suite ../benchmarks/<suite>/suite.json --profile full --mode offline --output-dir .artifacts/review-1215/<suite>` 及相应 `context evaluate --report <run-dir> --gate ../benchmarks/<suite>/gate.json` 均退出 0。cache-v3 24/24（20261215T114955Z-1657f1c5），cache-long-v1 5/5（20261215T115004Z-6bfdb5b1）。脚本 usage 不证明真实命中率提升。
- 完整 `pytest tests/harness --maxfail=4` 退出 1，1819 passed、4 skipped，4 项 Inspector 本地 HTTP 失败。设置 NO_PROXY 为 127.0.0.1,localhost,::1 后分段复跑通过 Inspector。Web 外部检索测试文件在运行期间发生并行变更，最终两个 Web 测试模块单独重跑退出 1，4 passed、2 failed。两个冷回放报告均记录 W08 等待审批状态与引用不匹配。未修改 Web 审批逻辑，不能判全套通过。
- 未运行付费模型。仓库内工程报告补充 47 轮配对统计、修正 64 倍数结论。既有真实基线未覆盖本轮新代码。
