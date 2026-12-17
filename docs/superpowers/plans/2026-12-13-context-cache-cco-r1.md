# CCO-R1｜修复上下文复用的正确性问题

> 给 DeepSeek 的执行任务书。仅实施 CCO-R1，完成代码、测试、文档、门禁和报告后停止。下文 1–4 是同一批的四个工作项。不得进入 CCO-P6、R2、R3，不提交 commit。

## 目标与交付

优先保证授权有效、恢复一致、必要信息可见，再在这些约束内保留已有的追加与压缩复用收益。用独立反例纠正 P2–P5 的四处行为。最终报告保存到 `docs/reports/Context-Cache-Optimization-CCO-R1.md`。不要覆盖旧批次报告及基线。

本任务提供最小契约修订方向。先核对现行规范，写明现行条款、矛盾、最小修订、兼容与回退办法，按仓库决策流程处理后再改运行语义。不得把任务书直接当成已接受的 ADR。若需要额外授权或重大协议选择，说明具体分歧，继续完成不依赖该选择的工作。

## 启动与约束

1. 在当前重建工作树确认 `Get-Location`、`git status --short --branch`、`git rev-parse HEAD`。审查时 HEAD 为 `bde3333`，已有未提交上下文、联网检索和前端改动。HEAD 无法复原 P1 基线。保留现状，不做 reset、stash、clean、整文件回滚或无关格式化。记录本批关键文件改前、改后指纹，避免把别人的改动计入本批。
2. 遵守根目录 `AGENTS.md`。核对并阅读 `ARCHITECTURE.md`（重点 §六）、`CONTRACTS.md`（重点 §2、§7.12–13、§8.4–6）、`docs/adr/ADR-0001.md`、`docs/migration/MIGRATION.md`、`docs/superpowers/plans/2026-12-12-context-cache-optimization.md` 及本任务书。按需核对 `docs/contracts/context-management-v1.md`、ADR-0032、0038、0039、0041、0042、0044 和 P2–P5 报告。新增 ADR 前查实际占号。只改受影响条款。
3. 第一手反例位于 `docs/reports/Context-Cache-Review-2026-12-13.html`。重点看“审查发现”01、02、03、05。需要脚本时仅提取 `<pre id="probes">` 并解码 HTML 实体，阅读后把相关反例转为正式 pytest。无需反复读取整页、CSS 或全量 JSONL。报告内的管道适配仅记录当时环境，禁止加入产品、门禁或测试代码。
4. 每项先写针对性失败测试，再做最小修改，随后定向复跑。若代码已被他人修复，保留证据，避免重复改造。原则上只改下列实有消费者和直接关联契约、测试。无新增服务、数据库、网络请求或费用。不触碰前端、联网检索、真实账号和旧库。
5. 文中源码和测试路径以 `backend/` 为根。所有 Python 验证均须在该目录使用项目 uv 环境。最终统一做一次跨项复核。既有测试与纠正后的契约冲突时，保留反例、先解释原因并补更强的替代断言，禁止只为变绿而删测、跳过或放宽断言。

## 1. Memory 到期前也必须感知纠正和撤销

**入口**　`src/harness_core/runtime/engine.py` 的 `_memory_query_digest`、`_memory_result_valid_until`、`_MemoryQueryReuse` 和独立 Reader 分支。参照 `tests/harness/integration/test_context_refresh_policy.py` 的 FakeModelA、_TrackedMemory。

**最小修订**　修订 ADR-0044 对有效期的解释。`valid_until` 是到期上限，不能单独证明内容未变、权限未撤销或查询未出现新记录。当前 Reader 若没有可复验的权威变更证明，每次需要独立 Memory 的主调用都按当前作用域重查。取消仅凭本地 TTL 跳读的路径及无消费者状态。不要为维持“一次查询”造新 Port 或引入缓存服务。保留按来源身份去重和 Reader / Contributor 互斥。查询失败按现有契约处理，绝不沿用旧结果。检查异步读取返回后及发送边界的有效时间、授权与可见来源。明确已有机制能检测的时间边界，避免声称消除了所有并发竞态。

**必测**　同一 Run 两次模型调用，使用可控时钟。第一个请求已包含 v1 后，在第二次构建前改变 Fake Reader 的权威结果。每个场景都检查实际 FakeModel 请求，不能只检查 warnings 或计数器。

| 变化 | 第二次请求 | 核验 |
| --- | --- | --- |
| 未来 30 分钟到期，v1 不变 | 恰好一份 v1，位置稳定 | 当前无额外证明时共读 2 次，重复接受 0 |
| 到期前纠正为 v2 | 只有 v2，原位置 | 旧内容发送 0 |
| 到期前删除、遗忘或失效 | 无 v1 | 删除后发送 0，摘要、折叠块和续接不能带回旧内容 |
| 新增独立同文记录 | 两个不同身份各一份 | 保留同文不同事实 |
| 读取中到期、权限收缩 | 移除或按契约受控停止 | 不发送失效内容 |
| 注册贡献者或来源被禁用 | 不走独立 Reader | 独立查询 0 |

同时保留无有效期、截断、读取失败的退化路径。旧测试若按未来有效期断言只读一次，应改为证明在来源可变时重查且不重复注入，说明查询由 1 回到 2 的取舍。不得把读取次数折算成模型缓存收益。

## 2. 让运行和恢复接受同一组合法事实变化

**入口**　`src/harness_core/context/builder.py` 的 `_apply_timeline_policy`，`src/harness_core/runtime/engine.py` 的 Journal 清单生成、`_merge_journal_source_versions` 和 `_restore_context_baseline`，相关类型在 `src/harness_core/contracts/context.py`。核对 ADR-0039。

**已复现**　无有效期的 v1→v2、v1→删除均能完成两次模型调用，但用该 Run 实际 Journal 恢复时出现 `accepted context timeline changed during the Run`。旧逻辑把事实身份、位置、内容版本和摘要一起做完整前缀相等判断。

**要求**

- 区分历史接受顺序与当前可见版本。普通追加不得改旧顺序。可更新来源的同身份合法更新保留原位。合法移除后剩余事实相对顺序不变，新事实放尾部。区分来源撤销与临时预算排除。完整清空不能被解释成沿用上一次非空列表。
- 复用现有可信来源版本与 Journal 证据验证变化。若证据不足，先提出并落实最小版本化变更，仅记录可验证的身份、版本、摘要和原因。禁止放宽成仅比较 ID、直接信任最新列表、忽略所有差异、捕获异常后继续或重跑 Hook 猜顺序。工具事实不得用 Memory 的更新规则改写。
- 完整清单与增量恢复遵循同一规则。覆盖 32,768 字节事件上限附近的追加、更新与删除，按最终事件真实大小验证，不静默截断；无法编码时在派发前按契约受控停止。旧版按原协议读取，不能解释的版本拒绝。无新 Journal，无正文、reasoning 或敏感负载入日志。

**验收**　用真实 Runtime 生成的合成事件复现上面两例，并覆盖清空后追加。加入至少一个经现有公开恢复入口的可恢复中断场景，核对继续后的可见事实、顺序和工具副作用次数，避免只对已终态 Run 调用私有函数。无依据重排、同版本篡改、丢失或乱序增量、计数不符、工具组破坏仍须拒绝。旧记录不能凭空获得新语义。

## 3. 避免旧压缩块挤掉必需原文和近期事实

**入口**　`src/harness_core/context/builder.py` 的 `_compaction_carryover`、`_matching_reused_block`、`_plan_with_reuse`、`adopted_turns`、`selected`。测试位于 `tests/harness/context/test_context_management_v1_compaction.py`。核对 ADR-0032、0042。

**修复原则**　先按本次原始授权来源保护当前输入、必需引用、工具协议组。旧快照仅提供可选表示，不能将所有旧块预置为必选。沿用统一预算和近期优先策略，保证同一输入下 evaluate 与 build 一致。若现有占位符对应本次必需原文，直接取合法原文；预算不足必须明确失败。不能依赖上次可见文本恢复权威原文。不要通过禁用所有复用、扩大窗口、隐去事件或固定消息条数通过测试。

**四组对照**

1. 先用 `_build(1600, history=_history(4,400))`。从实际 `_sniped_blocks(first)` 取引用，确认夹具确实压缩目标。分别将其中 user、assistant 指定为 `required_history_refs`，窗口 6,000、预留 256，传与不传上一快照各跑一次。两种路径均须逐字匹配原文且无 snip 标记。审查时原文长 412、417，错误占位符长 149、154。补必需原文超限测试。
2. 窗口 1,500，预留 256，NoopCompactor，`range(2,11)`，每条填充 400 字符。以每步从原文重建作对照，比较 9 个快照的 8 次转场。当前携带旧快照时旧块保留 16/16，新增轮入选 0/8。修复后，凡无提示对照能选中最新轮的这 8 步，候选也须选中且表示质量不降低。逐步记录原文、片段、占位符、排除，不能将占位符等同原文。单列该夹具为 Builder 人工增长测试，不当作真实跨 Run 基准。
3. 固定历史，同 Run 仅增加合法工具组或贡献。构造有足够余量的受压样本，验证旧合法压缩区间确有沿用，新增事实可见，工具组连续，预算不越界。另设近期必要事实有独特标记的样本，在最终请求里核对标记正文，不能只看 ref。若旧测试无条件要求所有旧块留下，应分成“可容纳时稳定”和“冲突时优先保护信息”两项。
4. 无压力原文对照，重复相同原文不要计入“压缩区间复用”。检查连续至少三次调用后 snip / collapse 的来源追踪及现有 Search / Expand 可用性，撤销后原文不可读。

**报告**　按同一分母对比压缩动作、改写、真实压缩区间复用、普通原文沿用、最新轮入选率、必要事实正文覆盖、工具配对、预算和输入估算。压力样本若为信息质量增加动作，照实列出。不要把 9→1 或 16/16 作为独立放行指标。

## 4. 清除 Profile 裁剪后被错误恢复的全量投影

**入口**　`src/harness_core/runtime/engine.py` 的 `served_history_projection` 与 `_source_manifest`，Builder 最终清单合并，`src/harness_application/sessions/service.py` 的 `_publish_history_projection`。核对 ADR-0041。测试优先扩展 `tests/harness/integration/test_session_projection_reuse.py`。

- 以 6 条合成历史和 `max_history_messages=4` 复现。当前出现 `history_projection_trimmed`，快照含 4 条，清单仍宣称采用 6 条。按已接受的裁剪降级策略，明确丢弃时禁止退回 session 原投影。检查 Builder、Journal 绑定与发布路径。不要把本轮临时裁剪固化为下一轮历史。
- 区分 Profile 裁剪、Builder 预算排除、原始历史游标。正常时游标可以大于可见消息数，不能靠强行改游标修复。
- 单独验证成功、失败、等待、中断时的发布顺序。仅在确认存在错误发布时修复，确保只发布成功提交且实际采用的派生投影。保留来源版本条件写入与冲突处理。SQLite 仅用新建临时库测试关闭重开、旧写拒绝。禁止引入第二套事实存储。

## 验证与交接

先用下列命令核对环境，再按工作项定向跑相关测试。复用已有测试文件。按仓库已有格式在 `backend/scripts/batches.json` 登记 CCO-R1 与对应报告、测试，不覆盖并行新增批次，不降低门禁。新增测试模块须加入定向命令与批次登记。

```powershell
Set-Location -LiteralPath backend
Get-Location
uv sync --locked
uv run --locked python -c "import sys, pathlib; print(sys.executable); assert pathlib.Path(sys.executable).is_relative_to(pathlib.Path.cwd() / '.venv')"

uv run --locked python -m pytest tests/harness/integration/test_context_refresh_policy.py tests/harness/integration/test_hcr010_memory_provenance.py tests/harness/security/test_p5_context_contribution.py tests/harness/security/test_context_revocation.py -q
uv run --locked python -m pytest tests/harness/integration/test_context_append_timeline.py tests/harness/integration/test_provider_continuation_journal.py tests/harness/acceptance/test_core_v3_compaction_recovery.py tests/harness/contracts/test_context_manifest_baseline.py -q
uv run --locked python -m pytest tests/harness/context/test_context_management_v1_compaction.py tests/harness/contracts/test_context_compaction_events.py tests/harness/acceptance/test_core_v3_compaction_runtime.py tests/harness/security/test_context_compaction_retrieval.py tests/harness/security/test_context_compaction_privacy.py -q
uv run --locked python -m pytest tests/harness/integration/test_session_projection_reuse.py tests/harness/integration/test_cache_prefix_serialization.py tests/harness/architecture -q
uv run --locked python -m ruff check src benchmark tests/harness
uv run --locked python -m mypy src/harness_core src/harness_adapters src/harness_application src/harness_host
uv run --locked python -m mypy src
uv run --locked python scripts/check.py --batch CCO-R1
```

最后做一次 cache-v3 全量离线回归。单独输出，不覆盖已有基线。

```powershell
Get-Location
$dest = ".artifacts/cco-r1-$([guid]::NewGuid())"
uv run --locked python scripts/evaluate.py context run --suite ../benchmarks/cache-v3/suite.json --mode offline --profile full --output-dir $dest
```

- 每条命令执行后立即记录真实退出码，保留统一门禁的临时目录机制。环境不符则按仓库规则处理。禁止使用全局 Python、绕过检查、修改门禁来掩盖失败。上次全 src 类型检查有 22 个业务错误，必须重新核对，不预判本轮结果。
- 独立检查结果文件。历史参照为 23 个场景、24 个样本、110 次正式调用、283,849 组件字节、70,719 估算单位。比较成功、失败、缺失调用和首处分歧。配对键为场景、重复号、阶段、轮次、调用类型、轮内序号、尝试号。无法配对必须单列，任何精度或成本变化都说明原因。当前 CLI 可能在 baseline_compare=ERROR 时退出 0，禁止仅据退出码宣称性能通过。
- 最终报告列出实际基线与改动文件、契约修订、失败测试如何转绿、四项前后数据、反例与正例、功能/合同/安全/依赖审查、命令及退出码、PASS/FAIL/NOT RUN、未解决风险和回退方法。若有失败，区分本批新增与可证实的历史问题。真实 Provider、线上命中率、费用、首 token 延迟均 NOT RUN。
- 最后一条回复只需给报告路径、量化结果表、仍然阻塞的事项。不要把数千行日志复制进聊天。完成后停止，不提交。

## 后续候选，仅供边界参考，本次不执行

- **CCO-R2，先让比较门禁可信。** 兼容读取 P1 的 baseline.json，要求的比较 ERROR 或缺失时非零退出。将逐调用对照接入 CLI，修复预热覆盖，验证消息移位、真实工具 ID 关联变化、缺调用均会阻断。保留旧档，区分 A/A 一致性与 A/B 的可解释差异。
- **CCO-R3，减少会话重复处理。** 先量化单次投影的重复读取，再优化无摘要时的索引与追加分词。以 24、30、100 轮分别累计 552、870、9,900 次分词为参照，30 轮纯追加理论目标 58 条。分别测构建耗时和内容一致性。不可将操作次数下降换算成节省模型 token。
- **CCO-P6，综合验收。** 在以上修复完成后再做固定轨迹、质量、回退与性能验收。真实付费对照需要另行明确授权。
