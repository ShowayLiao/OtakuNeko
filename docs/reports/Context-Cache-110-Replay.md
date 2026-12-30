# #110 聊天前缀回放与注入决策

基线 `a0e4b853252cd2536ee6d394ac3072ed6ed897ed`，分支 `fix/110-context`。按 L2、高风险评估。范围限定为合成回放、回归和注入位置决策。未改变生产代码、契约、权限、存储或模型参数。回退只需撤销本次测试与报告。

## 决策

保留 `browser_agent.py` 的默认动态尾部策略。首次渲染时，Personal 与设置授权都用默认 Fragment 槽，位于本轮输入、引用、已有工具结果之后，控制块之前。后续主调用由 Runtime 传入 `source_versions.accepted_facts`，Builder 的 `_apply_timeline_policy` 在工具交换、记忆和 Fragment 之间恢复首次接受顺序，再追加新事实。单看 `ordered_sequence` 会误判每步都移动。控制块仍可能变化，且不接受为事实。不同 Run 不继承该时间线。

- 基本偏好、临时便签、长期记忆均由必需贡献者按当前授权重查。可用预算按窗口减输出预留，最多 20,000。偏好和便签各取约四分之一（小窗口先满足偏好），长期记忆取余量。各类最多 8、6、12 项，再服从总装配预算。偏好也可修改或撤回。便签可过期，长期检索随关键词变化。各项保留独立身份与版本、非可信数据标签，无静态指令权威。
- 设置授权由可选贡献者按租户、所有者与当前会话读取，最多 8 项，取最早过期时间，版本绑定授权摘要。它只提供数据，不能替代服务端权限校验。当前无专属 token 保留额，按 Fragment 预算竞争。保留动态槽可让首次调用后新出现的授权合法追加。
- 同身份更新在原位替换，删除和到期按当前有效集处理。预算暂时排除不等于删除，已撤回的证据不能复活。静态区要求全局或 Profile 冻结来源。整组改成历史前或用户输入前的非追加规则，在已有事实时遇到新记忆会拒绝回插，Runtime 还会在布局已提交时预先拒绝未知非追加来源。不能靠缓存旧偏好、便签或授权绕过。
- 依据为 `CONTRACTS.md` 的 Run 内接受事实时间线与 CCO-R1 修订，以及 ADR-0038、0039、0047。无需修改协议。保留现有 continuation 降级及历史压缩安全行为。

## 方法与结果

`backend/tests/harness/benchmark/test_chat_prefix_attribution.py` 使用真实 ContextBuilder 和合成的八轮历史、三类记忆与一组设置授权。另用脚本模型跑一次三次主调用的 Runtime，核对工具连续追加期间记忆不移位和授权从无到有再撤回。该路径用合成贡献者，不读取真实账号。历史降级调用 Runtime 的原实现。仅用数字模拟思考回传开销。

下表每格按 `input_tokens / cache_read_tokens / cache_miss_tokens` 顺序列**离线估算**。输入为校准估算器计算的 Snapshot 块成本加 continuation 预算，不含请求固定封装、安全余量和工具定义。命中取相邻两次请求在角色、正文、工具配对、continuation 引用与成本完全相同的最长整块前缀，未命中为差值。首次冷启动计零命中。该近似不模拟供应商分词、块粒度、过期、路由、额外缓存历史或部分块匹配，不含真实 usage。

| 同 Run 条件 | 首次调用 | 追加第 1 组工具结果 | 第 2 组 | 第 3 组 |
| --- | --- | --- | --- | --- |
| 默认时间线 | 4330 / 0 / 4330 | 4461 / 4257 / 204 | 4592 / 4388 / 204 | 4723 / 4519 / 204 |
| 每次重建且不传接受事实的对照 | 同上 | 4461 / 3487 / 974 | 4592 / 3618 / 974 | 4723 / 3749 / 974 |
| 默认时间线，每步新加 2048 思考预算 | 同上 | 6509 / 4257 / 2252 | 8688 / 6436 / 2252 | 10867 / 8615 / 2252 |

保留已接受时间线在本样本每步少 770 未命中。每步新加的 continuation 使未命中增加 2048，旧 continuation 仍能匹配。这个大小是实验输入，不能由此推断线上思考长度。

跨 Run 首次均为 4330 / 0 / 4330。下一轮将上一轮问答加入历史，更新当前问题。前移实验仅移动记忆，设置授权留在默认槽。

| 记忆位置 | 稳定 | 撤回临时便签 |
| --- | --- | --- |
| 默认 | 4427 / 3487 / 940 | 4320 / 3487 / 833 |
| dynamic.before_user_input | 4427 / 3439 / 988 | 4320 / 3439 / 881 |
| semi_static.before_history | 4427 / 4093 / 334 | 4320 / 458 / 3862 |

在历史前放置记忆，稳定时少 606 未命中，便签撤回时多 3029。两种提前规则都在 Run 内新增记忆测试中触发预期拒绝。故不采用整组前移。

另一组固定八轮历史，只改当前问题和指定条件，首步同上。保持历史得到 4330 / 3439 / 891。缺少可用 continuation 触发助手历史降级得到 4458 / 430 / 4028。窗口从 32000 收紧至 3000 并实际触发裁剪得到 2442 / 231 / 2211。此处降级导致的未命中增量最大（3137），压缩虽增加未命中却减少 1888 输入，不能只按命中率评估。各组单独干预，不叠加归因。线上主因仍需按授权信号与真实用量验证。

## 验证

在 `backend/` 的 uv 锁定环境运行。命令前缀为 `uv run --locked python`。

| 命令 | 结果 | 证据 |
| --- | --- | --- |
| `-m pytest -qs --tb=short tests/harness/benchmark/test_chat_prefix_attribution.py` | PASS 0 | 4 项，逐步输出上述估算 |
| `-m pytest -q --tb=short tests/harness/benchmark/test_chat_prefix_attribution.py tests/harness/benchmark/test_context_cache_pipeline.py tests/harness/context/test_context_management_v1_slots.py tests/harness/context/test_cache_epoch_compaction.py tests/harness/integration/test_cache_prefix_serialization.py tests/harness/integration/test_context_review_regressions.py tests/harness/integration/test_context_append_timeline.py tests/harness/integration/test_core_v2_reasoning_flow.py tests/harness/integration/test_personal_memory_reader.py` | PASS 0 | 75 项，包含前述 4 项 |
| `-m ruff check tests/harness/benchmark/test_chat_prefix_attribution.py` 与 `-m ruff format --check tests/harness/benchmark/test_chat_prefix_attribution.py` | PASS 0 | 静态检查 |
| `scripts/check.py --batch CCO-R1.2` 首轮 | FAIL 1 | 2846 通过、4 跳过，4 项 Inspector 本机回环 HTTP 测试失败 |
| `-m pytest -q --tb=short tests/harness/integration/test_inspector_browser_support_app.py` | PASS 0 | 仅在本次命令进程设 `NO_PROXY=localhost,127.0.0.1,::1`，四项全部通过 |
| `scripts/check.py --batch CCO-R1.2` 复跑 | PASS 0 | 同样仅当前进程指定回环 NO_PROXY。2850 通过、4 跳过、1 警告。Ruff、mypy、必需测试、wheel 隔离构建及离线安装导入均通过 |
| 真实 Provider、真实用户数据、线上缓存和浏览器端到端 | NOT RUN | 未获授权，线上收益未测 |
