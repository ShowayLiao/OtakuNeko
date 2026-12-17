# Context Engineering Benchmark（P0–P3）实施计划

> 执行代理按阶段和复选框推进，每阶段留存验证证据。采用 executing-plans 的阶段检查点。仅执行获授权的阶段，提交由项目 Owner 明确要求。

**目标** 建立可复现的上下文评测、聊天实时用量摘要和可比较的版本基线，为后续上下文优化提供量化证据。

**架构** 复用生产 ContextBuilder、Runtime、ModelGateway、Journal 和公开 SSE。Adapter 负责真实请求边界及供应商 Usage，现有 Benchmark Runner 负责数据集、执行、评分和报告，聊天页从同源的安全事件读取用量。

**技术栈** Python、uv、pytest、SQLite Journal、httpx MockTransport、React、TypeScript、Vitest 和 Playwright。

---

## 1. 范围与工作方式

- 顺序为 P0 审计、P1 测量契约和聊天摘要、P2 场景与命令行、P3 基线与比较。保持当前 System Prompt、Tools、Messages、Cache Key、缓存断点、压缩触发与策略、Run 状态机、Session 所有权及既有 Journal 恢复语义。P4 起的策略调整独立立项。
- 工作基线以 P0 启动时的 Git commit、在途相关代码及规范版本为准。读当前工作区，保留用户改动。记录 dirty 源码摘要，正式发布基线优先采用可重新检出的源码状态。
- 读取 [架构](../../../ARCHITECTURE.md)、[契约](../../../CONTRACTS.md)、[ADR-0001](../../adr/ADR-0001.md)、[迁移入口](../../migration/MIGRATION.md) 和 [Batch01–16 计划](2026-10-28-harness-rebuild-batch01-16.md)。再读 [ADR-0033](../../adr/ADR-0033-unified-context-contribution.md)、[Inspector 契约](../../contracts/harness-run-inspector-trace-v1.md)、[Benchmark 实施报告](../../reports/benchmark-implementation-report.md) 和 [前端规则](../../../frontend/AGENTS.md)。
- 评测只使用合成账户、内容与工具结果。Offline／CI 关闭供应商调用，真实 Replay／Live 由 CLI 显式授权并受预算限制。工具执行沿 Registry、Schema、Policy 和 Executor，仅注册场景允许的只读工具。Live 的工具 handler 返回 Fixture。Journal 与 Transcript 使用测试目录。
- 每阶段先写针对性失败用例，再做最小实现，复跑定向测试和阶段门禁。独立记录同步、验证命令、退出码以及 PASS／FAIL／NOT RUN。在 [P0 审计](../../reports/Context-Engineering-Benchmark-P0-Audit.md) 和 [施工报告](../../reports/Context-Engineering-Benchmark.md) 记录结果。报告是本计划的交付项，链接将在执行后可用。

## 2. 文件落点

| 阶段 | 文件 | 职责 |
| --- | --- | --- |
| P0 | `docs/reports/Context-Engineering-Benchmark-P0-Audit.md` | 源码、调用链、供应商与用途覆盖、现有行为及验收缺口 |
| P1 | `CONTRACTS.md`、`docs/contracts/model-call-telemetry-v1.md` | 用量、请求证据、公开投影与兼容契约 |
| P1 | `backend/src/harness_core/contracts/models.py`、`harness_core/contracts/events.py`、`harness_core/events/projector.py`、`harness_core/runtime/{engine,model_calls}.py`、`harness_core/observability/metrics.py` | 通用数据契约、Runtime 终结事实、Journal 编解码及聚合。此表中同组 Python 模块均位于 `backend/src/` |
| P1 | `backend/src/harness_adapters/model/{chat_completions,errors,features}.py`、`backend/src/harness_host/model_injection.py` | 解析供应商协议，在线路序列化边界采集安全证据 |
| P1 | `backend/src/harness_application/assist.py`、`backend/src/harness_adapters/model/approval_reviewer.py`、`backend/src/otakuneko_backend/agent_http_api.py` | 沿现有 owner 暴露对应的安全测量投影 |
| P1 | `frontend/src/lib/agentRunUsage.ts`、`frontend/src/components/chat/index.tsx`、`frontend/src/components/chat/Composer.module.css` | 新增用量归并函数，在输入框下方渲染当前 Run 摘要 |
| P1–P2 | `backend/tests/harness/contracts/test_model_cache_usage.py`、`backend/tests/harness/contracts/test_batch09_model_adapter.py`、`backend/tests/harness/integration/test_model_call_telemetry.py`、`backend/tests/backend/integration/test_http_agent_events.py` | 用量、线路、Journal、API 与隐私回归 |
| P2 | `backend/evals/harness/datasets/context-v1.json`、`backend/evals/harness/suites/context-v1/suite.json` | 固定步骤、条件、预期、版本和 Fixture 身份 |
| P2 | `backend/scripts/evaluate.py`、`backend/benchmark/context_cli.py`、`backend/benchmark/datasets.py`、`backend/benchmark/runner.py`、`backend/benchmark/budget.py`、`backend/benchmark/adapters/{scenario_agent,live,scripted}.py` | 挂接命令行、数据集、隔离执行、准入和真实 Adapter |
| P2–P3 | `backend/benchmark/context_diff.py`、`backend/benchmark/contracts.py`、`backend/benchmark/metrics/aggregate.py`、`backend/benchmark/reporting/{json_report,markdown,compare}.py`、`backend/benchmark/provenance.py` | 逐调用数据、上下文差异、统计、可比性及基线身份 |
| P2–P3 | `backend/tests/harness/benchmark/test_context_benchmark.py`、`frontend/src/lib/agentRunUsage.test.ts`、`frontend/e2e/context-usage.fake.spec.ts`、`frontend/e2e/support/agent_fake_server.py` | 场景回归、SSE 恢复、共享 Fixture 的浏览器验收 |
| P3 | `.github/workflows/harness-offline.yml`、`backend/evals/harness/README.md`、`docs/reports/Context-Engineering-Benchmark.md` | 离线 CI、CLI 手册、基线索引及施工报告 |

## 3. P0  审计生产链路

- [ ] 读取四份基线与关联规范，记录 Git 状态、已存在的门禁、Harness 与 Browser Agent 装配差异。以 `Runtime → ContextBuilder → ModelGateway → Adapter → Runtime → Journal → SSE／Inspector` 为主线，另追溯独立 Assist、模型审批和 Host 外围调用。
- [ ] 为普通对话、重试、失败、摘要、子 Run、Personal Analysis、Dreaming、独立 Assist、模型审批登记入口、Scope、调用身份、Snapshot、Usage、耗时、失败可见性、恢复来源与缺口。通过实际路由和装配确认用途。ModelGateway 或浏览器产品入口是否活跃以源码及测试为证。
- [ ] 列出已装配的 provider／协议／profile。对照官方协议与合成响应确认 streaming、non-streaming、最终 Usage 帧、TTFT、缓存读写和原始字段。特别核对 Chat Completions 的 DeepSeek 顶层缓存字段、OpenAI 风格嵌套字段及 provider 未提供 Usage 的情况。未知协议标记 unsupported，未授权实测标记 NOT RUN。
- [ ] 核对 Run 作用域 Cache Key、时间／ID 等变化源、实际请求 digest、Snapshot 指纹、Inspector 的授权与保留期限。核实已有 Runner、Fixture、Evaluator、Reporter、预算与前端 SSE 能复用的具体位置。
- [ ] 运行 P0 门禁并写专项审计。每条缺口附源码位置、验证证据、影响和对应的 P1／P2 任务。需要改变契约语义的事项先在 P1 的契约修订中裁定。

P0 定向检查与阶段门禁在 `backend/` 执行。

```powershell
uv run --locked python -m pytest tests/harness/contracts/test_model_cache_usage.py tests/harness/contracts/test_batch09_model_adapter.py tests/harness/benchmark/test_live_adapter.py tests/backend/integration/test_http_agent_events.py -q
uv run --locked python scripts/check.py --batch Batch10
```

## 4. P1  统一调用测量与聊天摘要

### P1.1  用量和线路契约

- [ ] 更新模型使用量契约并编写表驱动测试。保留既有 `input_tokens`、`output_tokens`、`cache_read_tokens`、`cache_write_tokens`、`cache_miss_tokens`、`reasoning_tokens`、`cost_usd_micros`，新增可空 `total_tokens`。原始数值与字段路径放在内部 `provider_usage`，由 Adapter 白名单和长度限制控制。归一化字段区分实报、按已知语义推导、缺失。已上报总量优先，仅在两项实报且协议保证可相加时推导总量。归一化字段缺失保持 `null`，本地估算独立记录。对缓存写入和 miss 重叠的协议按 Adapter 语义生成满足 Core 契约的无重复分量，保留原始数值供核对。
- [ ] 由同一个 Usage decoder 覆盖 stream／non-stream。对 DeepSeek 顶层与嵌套字段做等义映射，重复表示只计一次，冲突或格式错误测试其既有错误分型。使用以下合成断言钉住口径。

```text
prompt=100, completion=20, total=120, cache_hit=64, cache_miss=36, reasoning=5
=> input=100, output=20, total=120, read=64, miss=36, write=null, reasoning=5
missing usage => usage=null
reported cached_tokens=0 => read=0
```

- [ ] 复用 Part／Tool 序列化后的 payload。以同一份实际交给传输层的字节计算 `request_hash`，按顺序以相同契约版本计算 `system_hash`、`tools_hash`、`messages_hash`。System 取供应商线路中的系统段，Messages 取其余有序消息，Tools 取实际发送的有序定义。记录 provider、model、stream、输出限制、声明与实际发送的缓存参数。Cache Key 若存在只留作用域及摘要。保留 TTFT 定义为首个文本、拒绝或工具增量，非流式 TTFT 为 `null`。Latency 采用 Adapter 的单调时钟，Run 端到端时间另列。
- [ ] 加合成 HTTP 和 SSE 回归，覆盖最终 Usage 空 choices 帧、正常结束无 Usage、截断、取消、HTTP 错误、错误后重试、明确零值、供应商解析及不重复结算。若已收到可信用量后调用失败，将状态和用量完整度分别记录。为确实需要请求最终 Usage 帧的已验证 profile 配置 `include_usage`，把这个测量参数纳入运行条件。

### P1.2  Journal 关联与恢复

- [ ] 以 `model_call_id` 关联 `model.started` 和结算事件。Runtime 从可信 Run／Session／Agent 和 Snapshot 取得身份及来源，明确区分主调用、摘要、子 Run、后台任务和其他用途。可证明重试时记录原调用引用与 attempt，端口外层不可见的重试保留未知。结算随现有 Journal 事实提交，新字段可选，旧事件和 Checkpoint 继续解码。
- [ ] 在成功响应和已有失败载体上传递安全请求元数据。Runtime 走现有失败、取消与恢复分支。已发出但无可信结算的调用显示为未知，保留可证明的开始事实。独立 Assist 用已有 invocation 记录，模型审批沿已有审批关联记录。为这类调用先证明可关联边界，缺少真实 Session、Agent 或 Snapshot 时按既有契约留空。
- [ ] 写定向集成测试，同一个测试 Run 比较 transport bytes digest、Snapshot、SQLite Journal 回读和安全投影。重放同一持久前缀时断言调用无重派、已知值不重记。canary 检查覆盖授权、原始 Provider 使用量外泄、Header、Prompt、reasoning 和错误体。

### P1.3  输入框下方实时摘要

- [ ] 公开 SSE 投影仅开放输入、输出、总量、缓存读取、写入、未命中、TTFT、Latency 和用量完整度等必要字段。保持事件名、序号、游标及访问控制。原始 Usage、请求哈希、缓存键和错误体留在相应内部证据边界。
- [ ] 聊天页以当前 Session 内选中的 Run 为作用域。使用既有 Run 事件读取与 SSE 补齐，按 `model_call_id` 和提交序号归并。每次调用结算后更新摘要。多调用聚合显示输入、输出、缓存读取及总模型耗时，TTFT 显示最近有有效 TTFT 的调用，详情按调用列出。缺值为 `—`，真实零为 `0`，存在已知部分时标注用量不完整。首轮、重连、刷新、会话切换和取消沿现有 Run 事件处理，维持相同计数。
- [ ] Vitest 检查重复和乱序事件、缺失与零、多个调用、Session 切换。安全合同测试检查用户只能读取自己 Run 的投影。P2 再通过实际对话页完成固定流程的浏览器验收。

P1 退出条件为同一条离线真实 Adapter 调用可从 Snapshot 追到 SQLite Journal 和安全 SSE。定向验证后复跑 P0 门禁。

```powershell
uv run --locked python -m pytest tests/harness/contracts/test_model_cache_usage.py tests/harness/contracts/test_batch09_model_adapter.py tests/harness/integration/test_model_call_telemetry.py tests/harness/integration/test_child_run_recovery.py tests/harness/acceptance/test_core_v2_autocompact.py tests/harness/acceptance/test_personal_runtime_e2e.py tests/backend/integration/test_agent_assist_api.py tests/backend/integration/test_http_agent_events.py -q
```

从仓库根目录验证前端。

```powershell
pnpm --dir frontend test src/lib/agentRunUsage.test.ts src/lib/activityTimeline.test.ts
pnpm --dir frontend typecheck
```

## 5. P2  自动化场景、浏览器验收与命令行

### P2.1  固定场景与执行模式

- [ ] 数据集为每个 Case、轮次、工具调用和来源贡献定义稳定 ID。Canonical JSON 计算 Fixture SHA-256，固定用户输入、角色回复、工具 Schema 与顺序、调用 ID、工具结果、可信身份、时间、上下文来源和运行状态变化。工具 Schema 与生产 Registry 投影做契约对照。场景中 provider 产生的实时 ID 留作证据，固定历史取 Fixture ID。跨版本比对按 case／轮次／用途／逻辑调用匹配，实际 ID 和指纹保留在调用行。
- [ ] **Offline** 以 ScriptedModel、固定工具和隔离 Host 走真实 Runtime、ContextBuilder、Journal。需要验证线路时加现有 Adapter 的 mock HTTP／SSE。**Replay** 用场景驱动同一套 Runtime 和 ContextBuilder，由 Benchmark 对 ModelGateway 的包装将生产 `ModelRequest` 委派给真实 Adapter 采集证据，再把脚本响应交还 Runtime。请求准备、模型结算和工具执行约束复用生产链路。Replay 报告从真实 Adapter 的归一化响应和传输证据读取用量，以场景调用引用关联 Snapshot。Runtime Journal 里的脚本响应用量标记为模拟，独立于 Replay 实测汇总。供应商响应失败时保留本次实测失败和可获得用量，仍用固定历史构造后续可执行样本。真实生成的正文、工具提议与摘要不回流到下一轮。供应商要求私有续接时，仅运行能用合法固定历史表达的配置，其余由 doctor 显示不可运行。**Live** 使用真实 Runtime 和真实 Adapter，模型真实决定调用与输出，由 Registry 中只读 handler 返回固定 Fixture，评分按目标、工具边界和任务结果。
- [ ] C01 可重复发送一次生产构建所得的同一请求用于校准，只有实际相同的 `request_hash` 才纳入 C01。C02–C07 每轮按生产路径重新构建 Snapshot。对无法固定的实际注入来源保留记录并报告可比性。

| Case | 固定流程 | 可复现断言 |
| --- | --- | --- |
| C01 相同请求 | 以同一计算所得 ModelRequest、有效作用域和参数重复请求 | 实际 payload hash 相同，分开记录预热与测量，Provider 命中按实际报值 |
| C02 跨 Run | 同 Session 发送三轮，保留固定前两轮历史 | Run 不同，指纹与真实缓存设置可核对。启用 Run 作用域 Cache Key 时记录键变化 |
| C03 工具链 | Memory Search → Media Search → Collection Search（用 `library_query`）→ 最终答复 | Offline／Replay 按顺序和调用 ID 核对。Live 依据任务正确性和允许的工具范围判定 |
| C04 动态内容 | 基准轮后从 MemoryReader 与 `context.contribute` 按固定轮次注入 | Snapshot 来源、信任标签及 Adapter 所见变化准确 |
| C05 预算和备注 | 固定 RunBudget 与调用／工具消费，走 Runtime 更新 | Controller Notes 和预算版本随预定边界变化，原始输入不变 |
| C06 工具变化 | 使用既有权限和能力配置改变两轮可见性 | Registry 授权、实际 schema 和有序 Tools hash 反映变化 |
| C07 压缩 | 固定旧历史、近期历史和受控预算，分别触发裁剪与 LLM 摘要 | 裁剪时间、压缩前后估算、摘要调用实报 Usage、后续调用与缓存恢复可定位 |

Standard 执行 C01–C06。Full 增加 C07 的两条压缩路径。Offline 要求所有选中场景符合版本化断言和预期完成率，真实缓存命中率仅作观测指标。默认 Offline、`repeat=1`、`seed=0`、`warmup=0`、请求间隔为 0。付费运行由命令显式指定采样参数和间隔，profile 不支持的参数由 doctor 报告。Seed 只在实际透传并受支持时声明为供应商采样条件。

### P2.2  入口与预算

- [ ] 在现有 `scripts/evaluate.py` 增加 `context` 子命令，接到现有 Runner。兼容旧 CLI。新增 `list`、`doctor`、`run`、`baseline`、`compare`、`evaluate`。List 枚举 Case 和 suite。Doctor 检查版本、Fixture、装配、采集能力、授权和预算。Evaluate 读取报告并运行正确性、完成率及覆盖率门槛，独立于调用执行。
- [ ] `run` 支持 `--case`、`--suite`、`--provider`、`--model`、`--mode`、`--repeat`、`--seed`、`--warmup`、`--request-interval-ms`、`--max-output-tokens`、`--max-total-tokens`、`--max-model-calls`、`--max-cost-usd`、`--output-dir`、`--dry-run` 与 `--allow-paid`。Dry-run 只输出可运行范围、预计调用、含预热和重试的上界及估算 Token／费用，可用估算使用实际构建所需的合成来源，无需联网。Live 调用数为预算上界或估算区间。
- [ ] 扩展现有 `_RecordingBudgetGateway`，在 `infer` 和 `stream_control` 的委派点统一准入。真实调用要求显式付费授权、可确认的模型配置、最大输出、总 Token、最大调用次数和费用上限，以及用于预留的版本化价格。发送前按上下文估算及保守未命中单价预留，预热、摘要和重试计入预算；每次已委派尝试计数。实际用量缺失或结果未知时保留保守预算占用。拒绝时停止调度、保留部分报告并标记未执行项。费用预算是准入估算，最终账单依供应商记录。
- [ ] 给 Run 生成 JSON 报告、每次调用的 JSONL 和 Markdown。请求指纹、上下文分项身份／顺序／安全指纹、实报与估算值、缓存参数、provider、用途、attempt、耗时、结果均可逐轮定位。Context Diff 使用稳定来源 ID 与有序内容 Hash，输出 Added、Removed、Modified、Moved、Unchanged。同一条目同时移动和修改时保留两个事实。同内容重复项按 Fixture 的稳定条目 ID 对齐。记录可疑的首个分歧位置、本地稳定前缀和供应商实际命中量。

### P2.3  用同一脚本验收聊天页

- [ ] Playwright 使用 C03 同源 Fixture，经现有 `fake-backend` 测试 project 打开真实聊天页。后端 pytest 先证明隔离 Runtime／Journal 能从此 Fixture 生成公开事件。浏览器 harness 从测试端服务加载同一脚本及其受控事件序列，通过可控释放时点产生多个模型结算事件。覆盖等待第一个结算、工具前后逐次累加、SSE 重连去重、刷新恢复、切换到另一 Session 后当前摘要归属正确、取消与部分用量、窄屏溢出。浏览器工件标明合成用量。

P2 复跑 P0 门禁与 P1 定向回归，并执行下列命令。验证 Full Offline 七个场景覆盖所有预期步骤，浏览器报告记录实际断言。

```powershell
# 从 backend/ 执行
uv run --locked python -m pytest tests/harness/benchmark -q
uv run --locked python scripts/evaluate.py context run --suite full --output-dir .artifacts/context-benchmark/offline
```

```powershell
# 从仓库根目录执行
pnpm --dir frontend exec playwright test e2e/context-usage.fake.spec.ts --project=fake-backend
```

## 6. P3  基线、比较与发布证据

- [ ] 扩展已有出处记录。Manifest 至少包括 Git commit、dirty 源码摘要、开始结束时间、Benchmark／Fixture 版本和 hash、provider／model、Adapter profile、请求参数、缓存配置、执行模式、repeat、seed、warmup、请求间隔、预算、采样状态及结果文件摘要。每条调用关联 Snapshot、各类请求指纹、原始安全 Usage、失败或未知状态、选定的 cache 和 latency 度量。
- [ ] 以 canonical manifest 和所有结果文件 SHA-256 生成基线 ID。使用同目录 staging 完整写入并校验后发布，最终目录按 ID 写入，碰撞不覆盖。重复发布同内容返回已有 ID，内容异常立即失败。Baseline 默认使用独立目录，普通 Run 不能更改已有基线。基线包含失败与跳过证据，并由 Evaluate 明确给出其可用于哪类比较。
- [ ] 比较器先核对同一供应商／模型、profile、场景版本、模式、样本条数、采样参数、预热、间隔和有效缓存配置。不同条件默认返回不兼容和具体字段差异。显式对照实验须用 `--vary` 声明可变条件并放入报告，可声明的条件限于请求参数或缓存配置。同一比较的供应商／模型和 Fixture 版本始终一致。旧记录缺少任一必需条件时保持不可比。版本比对可更换 Git commit，测量条件保持一致。
- [ ] 报告输入、输出、总量、缓存读写与未命中、加权命中率、绝对与相对提升、未命中降低率、TTFT 和总延迟的样本数及分位数、费用来源与估算、调用次数、正确性和完成率。加权命中率用同一批输入与读取均已知的样本计算 `Σ cache_read / Σ input`。命中率绝对差用百分点，相对变化用差值除以基线值，未命中降低率用基线与候选的未命中 Token 差除以基线未命中量。预热单列并从主指标剔除。覆盖率以实际派发 attempt 为分母，缺值或零分母结果为 `null`。将同一轮跨版本与同一 Case 跨调用的 Context Diff 写入报告。
- [ ] 跑完整离线门禁、Harness 和相关业务测试，归档 Full Offline 基线和与同条件候选比较的报告。离线可重复性比较确定性字段和差异标签，耗时、时间戳和运行 ID 可自然变化。CI 只加入确定性 Offline 场景，禁止自动刷新基线，付费测试靠显式触发。当前授权范围内真实项初始状态为未采集。取得授权和配置后先执行 C01，再执行 Standard 或 Full，分别记录 PASS／FAIL／NOT RUN 和实际花费范围。

### 命令行验收

从 `backend/` 执行。示例中的价格预算、模型及调用上限仅用于说明 CLI 形状，执行真实模式需项目 Owner 提供获授权的目标和预算。

```powershell
# 列场景、检查装配、预演
uv run --locked python scripts/evaluate.py context list
uv run --locked python scripts/evaluate.py context doctor --mode offline
uv run --locked python scripts/evaluate.py context run --suite full --dry-run

# 完整离线 Benchmark
uv run --locked python scripts/evaluate.py context run --suite full --output-dir .artifacts/context-benchmark/offline

# 指定真实模型的 C01 校准
uv run --locked python scripts/evaluate.py context run --case C01 --mode replay --provider deepseek --model deepseek-flash --repeat 3 --warmup 1 --request-interval-ms 2000 --max-output-tokens 128 --max-total-tokens 16000 --max-model-calls 4 --max-cost-usd 1 --allow-paid --output-dir .artifacts/context-benchmark/calibration

# 建立基线并输出基线目录，以及与候选比较、评价单份报告
uv run --locked python scripts/evaluate.py context baseline --suite full --mode offline --output-dir .artifacts/context-benchmark/baselines
uv run --locked python scripts/evaluate.py context compare --baseline $ContextBaselineDir --candidate .artifacts/context-benchmark/offline/report.json --output-dir .artifacts/context-benchmark/comparison
uv run --locked python scripts/evaluate.py context evaluate --report .artifacts/context-benchmark/offline/report.json
```

`$ContextBaselineDir` 取 baseline 命令打印的完整内容寻址目录。真实 Standard 或 Full 使用相同的 run 入口，将 `--case C01` 换为选择的 suite，并使用获批的调用和费用预算。指定 `--mode live` 验证真实自主执行。

## 7. 验证环境与退出条件

每阶段在 `backend/` 显式核对工作目录和解释器。uv 同步结果与离线验证结果分别记录。若遇项目已知沙盒 DLL 或 uv 缓存错误，按仓库规则复跑相同命令。复用现有门禁对 pytest 临时目录的管理。

```powershell
Set-Location -LiteralPath 'backend'
Get-Location
uv sync --locked
uv run --locked python -c "import sys; from pathlib import Path; p = Path(sys.executable); print(p); assert (Path.cwd() / '.venv').resolve() in p.resolve().parents"
uv run --locked python scripts/check.py --batch Batch10
uv run --locked python -m pytest tests/harness tests/backend -q
```

- [ ] **P0** 有只读审计、源码链接、真实调用链、复用清单和明确的覆盖缺口。
- [ ] **P1** 用量和线路证据能关联到 Run 或既有 invocation。供应商差异、失败、重试、序列化、恢复、权限和隐私测试均有记录。输入框下方随逐次模型结算更新。
- [ ] **P2** 一条命令列出 C01–C07、一条命令完成 Full Offline，显式授权可运行指定真实模型。固定历史、三模式、逐调用输出、Context Diff 与浏览器验收都有测试证据。
- [ ] **P3** 一条命令建立不可覆盖的基线，一条命令对比候选与历史，完成报告标明实测边界。真实基线缺授权时标明未采集。普通 CI 只执行离线。
- [ ] **施工报告** 包含各阶段实现、改动清单、契约、真实供应商支持矩阵、CLI、命令及退出码、基线可验证范围、已知缺口和每项验收状态。记录 P4–P8 可复用的前缀／动态来源／工具 Schema／压缩开销／缓存与任务正确性测量。
