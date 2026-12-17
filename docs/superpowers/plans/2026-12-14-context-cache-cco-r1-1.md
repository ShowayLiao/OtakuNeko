# CCO-R1.1｜连续增长、历史投影与恢复证据收尾

仅执行 CCO-R1.1。沿用 R1，完成下面三个修复、验证、复核和报告后停止。不提交 commit，不进入 R2、R3 或 P6，不调用收费模型。

## 开始前

- 遵循仓库 AGENTS.md，核对并阅读 ARCHITECTURE.md §六、CONTRACTS.md §7.12 和 §8.4–6、docs/adr/ADR-0001.md、docs/migration/MIGRATION.md、docs/adr/ADR-0047-context-timeline-revisions-and-projection-trust.md、docs/contracts/context-management-v1.md §20。重要语义变更先提出最小契约与 ADR 修订，明确版本、旧数据兼容和回退。
- 读 docs/superpowers/plans/2026-12-13-context-cache-cco-r1.md 和 docs/reports/Context-Cache-CCO-R1-Independent-Review-2026-12-14.md。后者包含可直接复现的增长测试。与原报告有出入时，以同一输入的独立复跑为准。保留历史报告、基线和其他工作区改动。记录 HEAD、当前状态和相关文件改前改后指纹。
- 每项先将反例写成正式回归测试，确认旧代码失败原因，然后最小修改、定向回归。禁止以修改夹具、跳过断言、扩大窗口、禁用全部复用或隐去事件来过关。以下代码路径以 backend 为根。

## A. 先保证新一轮有机会入选

检查 src/harness_core/context/builder.py 的 _compaction_carryover、_plan_with_reuse、adopted_turns、pending_turns。当前新轮原文放不下后，旧轮的短占位符先占空间，新轮轮到 snip 时已无法进入。让新轮在同等质量策略下优先于冲突的旧候选，保留原有预算、授权、必需原文与完整工具组约束。不要只改变“隔一跳重建”的频率。

- 在 tests/harness/context/test_context_management_v1_compaction.py 固化独立复审报告的连续增长用例。窗口 1500、预留 256、每条填充 400 字符，n 从 2 到 10。候选必须使用第 n−1 轮实际返回的快照，禁止重建第 n 轮当作前驱。对照每轮从原始历史构建。
- 逐步检查最新 user 与 assistant 两条引用，候选从 4/8 达到对照的 8/8，且表示质量不低于相同预算下的对照。分别列原文、摘要、占位符、排除。另用唯一正文标记验证有空间时关键事实真正进入最终请求。保留同历史可复用正例、必需引用 412/417 字符原文、超限失败及工具配对断言。
- 比较压缩动作、重写、输入与最新信息覆盖。允许为了正确性比旧候选多做压缩，不把动作减少作为单项放行条件。

## B. 预算裁剪后不得声明采用完整投影

按复审报告，用默认 Profile、10 条历史、FakeModelB 复测 1500、2500、4096 三个窗口。原来分别仅有 0、2、4 条历史可见，清单却都声明 10 条。检查 src/harness_core/context/builder.py 计划完成后的最终清单、src/harness_core/runtime/engine.py 和 src/harness_application/sessions/service.py 的普通及恢复路径。

- 除 Profile 预裁剪外，最终预算排除导致原投影不再成立时，丢弃本次不适用的投影并标记 history_projection_trimmed。核对 Snapshot、构建元数据、Journal、实际发布，错误采用和发布均应为 0。无关 Memory 裁剪不得无故使纯历史投影失效。保留完整窗口正常发布的正例。
- 区分摘要合法覆盖、模型可见表示和权威游标，不能按消息数量直接判定覆盖。禁止将临时排除固化进下一轮历史。
- 核对助手消息写入与投影发布时序，并注入提交中断。按契约验证失败、等待、中断、未采用不发布，成功后条件写入，迟到写不能覆盖新版。若现有成功状态和 Transcript 提交边界不同，明确说明两者语义。

## C. 恢复不得接受缺证、数量不符或无依据的变化

检查 src/harness_core/runtime/engine.py 的 _journal_context_versions、_merge_journal_source_versions、_accepted_timeline_append_compatible、_restore_context_baseline 及 src/harness_core/contracts/context.py。

- 使用 FakeModelA + 稳定 Memory 的两条真实 model.started 事件，在内存副本上按独立复审报告构造三项负例。紧凑清单计数 2 改 99、紧凑清单丢失 revision 与序号、同身份同版本摘要改变且无修订证据。三项均须受控拒绝。合法更新、删除、清空后追加、纯追加、旧版合法读取仍通过。
- 独立区分旧格式、完整清单、追加增量、修订增量。不能用缺字段本身推断为可信旧版。如果现有格式无法区分，提出最小版本标识和迁移方案。重放后校验数量、身份顺序、版本与摘要，显式区分空列表和字段缺失。覆盖 32768 字节事件边界，无法无损记录时在派发前受控失败，不截断、不改事件上限。
- 至少一条通过公开恢复入口的中断再继续测试，验证可见内容、顺序和工具副作用次数。私有函数测试只算单元级证据。不得重跑 Hook 猜顺序。

## 验收和交付

在 backend/scripts/batches.json 登记本批，保留其他实有条目与门禁强度。使用 R1 任务书的环境核对、G1–G4 定向、Ruff、Harness 与全 src mypy 命令，加入新增测试。所有 Python 验证先在 backend 明确 Get-Location，执行 uv sync --locked 并核实 sys.executable 位于 backend/.venv，统一用 uv run --locked python。最后执行：

```powershell
uv run --locked python scripts/check.py --batch CCO-R1.1
$dest = ".artifacts/cco-r1-1-$([guid]::NewGuid())"
uv run --locked python scripts/evaluate.py context run --suite ../benchmarks/cache-v3/suite.json --mode offline --profile full --output-dir $dest
```

报告写入 docs/reports/Context-Cache-Optimization-CCO-R1.1.md。列出实测命令、退出码、PASS/FAIL/NOT RUN、文件、契约、功能、安全、依赖、剩余风险。重点附 8 步连续转场明细、三个窗口的投影与发布明细、恢复正反例和公开入口结果。按原七字段逐调用配对，解释差异，不能只看 CLI 总退出码。真实缓存收益保持 NOT RUN。最后只回复结果表、报告路径和阻塞项。

## 后续缓存实验建议，本批不执行

先在 R2 让比较门禁可靠。随后独立比较“每轮滚动”与“触发预算压力时压缩一段合规旧历史、留出增长余量、后续逐轮追加”。用宽窗口、受压长会话、多工具任务三类固定轨迹。测量每轮真实渲染前缀保留、重建原因、必需正文、工具配对、摘要开销及输入量。来源撤销和必要事实始终优先。R3 增量分词只衡量本地开销。待另行授权后才做真实模型对照，以每成功任务未命中 tokens 和总成本为主要结果。
