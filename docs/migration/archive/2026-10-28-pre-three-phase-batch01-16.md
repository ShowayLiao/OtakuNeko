# Harness Core 重建：Batch01–Batch16 完整实施计划

> 执行方式：在当前 Reconstruction Worktree 内按 Batch 顺序实施；使用 executing-plans 技能逐项执行，每批结束审查。未经用户明确要求，不自动进入下一批、不提交 Git、不执行生产切换。
>
> 日期：2026-10-28。状态：计划已编写，所有批次均为 NOT STARTED；本文不是执行结果。

**目标：** 按用户选定架构，从独立 Python Core 建设到现有前端兼容、真实模型与业务服务接入、受控写能力、部署切换和最终交接。

**架构：** Session → Run → Step 组织执行实体；Runtime 独占执行状态，纯 Loop 产生意图。Context、Model Gateway、Registry、Policy/Approval、Executor、Journal、Memory Reader 和 Public Event Projector 分工，通过外部 Adapter 接入技术实现。

**技术方案：** Python 3.12+、asyncio、标准库数据类型；pytest、Ruff、mypy、build 用于质量门禁；JSON Schema 校验使用 jsonschema。Core 不含 Web/ORM/厂商 SDK；应用适配层使用 FastAPI，HTTP 适配器使用 httpx。首发事务存储采用本地 SQLite、单 Worker；SQL 实现位于外部 Adapter。前端保留现有 Next.js/pnpm 工程。依赖在 Batch01 固定并锁定，工具链安装与离线测试执行分开。

---

## 1. 计划依据、优先级与完成定义

本计划以用户提供的架构图及 docs/superpowers/specs/2026-10-28-harness-core-design.md 为依据，替代原 B00–B18 批次安排。原计划归档于 docs/migration/archive/2026-10-28-original-b00-b18.md。

用户要求不再以原始基线约束新设计；Batch01 将 ARCHITECTURE.md、CONTRACTS.md、docs/adr/ADR-0001.md、AGENTS.md 的执行入口与新设计同步，保留历史事实，不声称历史设计已实现。本文中的 SQLite、首个模型协议、Session 忙碌处理等为本轮计划的具体实现提案。

“重建交付完成”必须同时满足：
- 独立 Core 可安装，禁止依赖检查通过，离线 Fake 全链路可重复。
- 单 Worker 持久化、重启恢复、审批、幂等和未知结果核对有实际测试证据。
- 实际业务服务的隔离实例接入通过，动漫、收藏、日历、设置对应范围的旧 API 兼容矩阵无未解释缺口。
- 现有前端源码保持不变，在新 API Adapter 上通过浏览器主要流程；普通业务 API 继续可用。
- 至少一个真实模型 Adapter 通过合同测试，并有授权的真实端点烟雾验证。
- 同一 Run 始终由唯一 owner 执行；切换与回滚演练通过；部署和运维材料可交接。

“生产切换完成”另外要求用户明确授权目标环境变更，并在该环境完成 canary 与验收。没有真实服务、模型凭据或部署授权时，对应项目标记 NOT RUN，相关批次不得凭 Fake 结果宣称集成或上线完成。继续完成不依赖这些条件的实现与离线验证。

范围不包含新前端设计、多 Agent Scheduler、分布式 Worker、插件市场、Workflow DSL、向量数据库或业务模型重写。

## 2. 仓库结构与文件职责

以下是目标路径；只在对应批次创建有实际消费者的文件，不预建空模块。

| 路径 | 职责 / 首次引入 |
|---|---|
| pyproject.toml、uv.lock、README.md | 独立安装、锁定依赖、开发与运行入口 / Batch01 |
| src/harness_core/contracts/ | 版本化 Execution、Context、Memory 数据契约 / Batch01 |
| src/harness_core/ports/ | 本轮消费者需要的模型、工具、记忆、Journal 接口 / Batch01 |
| src/harness_core/runtime/ | Run/Step 控制、预算、取消、命令、恢复协调 / Batch02 |
| src/harness_core/loop/ | 纯循环状态与意图 / Batch02 |
| src/harness_core/context/ | Snapshot、选择、预算，随后 compaction / Batch02、08 |
| src/harness_core/tools/ | Registry、工具 schema 与统一 Executor / Batch02 |
| src/harness_core/policy/ | 默认拒绝授权与审批 / Batch02、06 |
| src/harness_core/events/ | Observation 与安全公开事件的转换 / Batch02 |
| src/harness_core/state/ | Journal 提交语义、Checkpoint 和恢复验证 / Batch04、05 |
| src/harness_core/observability/ | 安全观测投影 / Batch14 |
| src/harness_adapters/fakes/ | 两种模型、工具及 Memory Fakes / Batch01 |
| src/harness_adapters/state/ | InMemory Journal，再增加 SQLite / Batch01、04 |
| src/harness_adapters/model/ | Chat Completions 协议模型适配器 / Batch10 |
| src/harness_adapters/business/ | OtakuNeko HTTP 工具适配器 / Batch11、13 |
| src/harness_adapters/memory/ | 外部 Memory Service 客户端 / Batch09 |
| src/harness_application/ | 会话、可信身份装配、API/SSE、普通业务 API 兼容转发 / Batch03、12 |
| src/harness_memory/ | 独立可运行的 Query-first Memory Service / Batch09 |
| tests/harness/{unit,contracts,security,architecture,acceptance,integration}/ | 新代码的独立测试范围 / Batch01 起 |
| tests/harness/fixtures/ | 合成模型、协议、数据和故障场景 / 各批 |
| tools/harness-ui-e2e/ | 独立 Playwright 工程，不修改 frontend 源码 / Batch12 |
| scripts/check.py、scripts/batches.json | 通用门禁与各批必需测试清单 / Batch01 |
| scripts/check_release.py | 发布证据完整性检查 / Batch16 |
| docs/reports/、docs/runbooks/、docs/compatibility/ | 实际验收、运维与旧新协议映射 / 对应批次 |
| deploy/harness/ | 单 Worker 部署、路由与配置示例 / Batch15 |

Core 不导入 harness_adapters、harness_application、harness_memory、OtakuNeko 业务包、Web 框架、ORM 或厂商 SDK。部署中可以同进程装配，也可以独立部署；依赖边界保持一致。

当前工作区 backend 文件处于删除状态；不能假定旧业务代码已经可运行。旧 worktree 只读，通过 git worktree list --porcelain 自动发现，并用固定 commit 的 git show/git grep 读取。业务集成使用配置指向的外部服务隔离实例，不通过启动或修改原工作区来绕过只读要求。

## 3. 所有 Batch 的统一执行与证据协议

每批按以下顺序执行：
1. 阅读本批设计、前序报告和实际工作区状态；核实前置门禁，无权限推断或旧实现复制。
2. 先写可观察行为及失败场景测试，运行并确认针对目标行为失败。
3. 实现最少功能，运行针对测试，再运行统一门禁。
4. 自审状态所有权、身份边界、结果未知、隐私、版本和依赖方向。
5. 写 docs/reports/BatchNN.md：文件、命令、退出码、测试统计、PASS/FAIL/NOT RUN、限制及下一批准入条件。报告不得含密钥或原始 reasoning。
6. 停在本批边界，等待用户要求再进入下一批。

统一门禁由 Batch01 的 scripts/check.py 实现：
~~~powershell
python scripts/check.py --batch Batch01
~~~
之后将参数替换为实际批次。脚本依次运行：
~~~powershell
python -m ruff check src tests/harness scripts
python -m ruff format --check src tests/harness scripts
python -m mypy src
python -m pytest tests/harness -q
python -m build --outdir .artifacts/dist
~~~

脚本还必须在隔离环境安装构建 wheel、离开仓库导入包，核实独立安装；检查 scripts/batches.json 中截至本批的必需测试均存在且已运行，缺文件、零测试、关键 skip 均不能计为 PASS。架构扫描递归检查绝对/相对导入，含局部导入与 TYPE_CHECKING，不允许基于已有违例放宽白名单。

功能、合同、安全和架构四类每批必须有实际结果。默认测试不读真实 .env、不调用外部网络；SQLite 临时文件、进程故障注入属于本地隔离测试。HTTP 优先 in-process ASGI / MockTransport；浏览器和真实端点测试使用独立命令及目标白名单，不放开默认外部访问。

所有命令是未来验收命令，本文未执行这些代码门禁。工具链、凭据或服务缺失必须记录限制。

## 4. 批次总览

依赖表示代码与语义前置条件。真实端点或部署条件不足时，可继续编写和验证不依赖该条件的批次代码；该项验收保持 NOT RUN。审批/幂等/核对未通过时禁止开放真实写能力，必需外部验收未完成时禁止声明最终交付完成。

| Batch | 交付目标 | 依赖 |
|---|---|---|
| Batch01 | 工程、最小 Contracts/Ports、Fakes、InMemory Journal、离线门禁 | 用户架构 |
| Batch02 | Runtime + Loop + Context + 工具链 + 公开事件离线闭环 | 01 |
| Batch03 | Session/Transcript、命令幂等、身份归属与并发准入 | 02 |
| Batch04 | SQLite 事务 Journal、持久事件和持久命令去重 | 03 |
| Batch05 | Checkpoint、重启恢复、预算与 owner 恢复验证 | 04 |
| Batch06 | 绑定具体调用的审批和恢复后复验 | 05 |
| Batch07 | 合成副作用、幂等、unknown_outcome 与核对 | 06 |
| Batch08 | Context 选择、Compaction、预算与来源完整性 | 07 |
| Batch09 | 外部 Query-first Memory Service 和读取适配器 | 08 |
| Batch10 | 真实模型协议适配、能力协商和流式归一 | 09 |
| Batch11 | 业务接口清单、只读工具和普通业务 API 保留策略 | 10 |
| Batch12 | HTTP/SSE、旧前端协议兼容和浏览器只读闭环 | 11 |
| Batch13 | 收藏/日历/设置等逐能力写入认证 | 12，且 07 安全门禁通过 |
| Batch14 | 安全观测、离线评估、全链路故障与隐私加固 | 13 |
| Batch15 | 单 Worker 部署、Run owner 路由、canary 和回滚演练 | 14 |
| Batch16 | 干净安装、全矩阵复验、文档和最终交接 | 15 |

## Batch01 — 建立可安装、可验证的组件基础

**交付：** 独立包、必要契约及其实际测试消费者；保留前一轮已解释的 Batch01 范围。

**文件：**
- pyproject.toml、uv.lock、README.md、.gitignore、.github/workflows/harness-offline.yml。
- src/harness_core/contracts/{execution,context,memory,models,tools,events,journal,codec}.py。
- src/harness_core/ports/{models,tools,memory,journal}.py。
- src/harness_adapters/fakes/{models,tools,memory}.py、src/harness_adapters/state/inmemory.py。
- scripts/{check.py,batches.json}、tests/harness/conftest.py。
- tests/harness/contracts/test_batch01_contracts.py、tests/harness/security/test_batch01_authority.py、tests/harness/architecture/test_core_dependencies.py。
- 同步 ARCHITECTURE.md、CONTRACTS.md、docs/adr/ADR-0001.md、AGENTS.md 的新计划入口及本批实际契约；旧批准事实与当前设计提案分别标注。

**步骤：**
- [ ] 固定首个垂直场景的请求/响应、枚举、限额、错误与 JSON fixtures；区分 SessionRef、RunState、Step、Decision、Observation、PublicEvent；.gitignore 增加 .local/ 和 .artifacts/，README 明确 uv sync --locked 的工具链安装步骤。
- [ ] 实现版本拒绝、JSON-safe 编解码、深层不可变执行身份；验证工具业务字段不能覆盖可信 actor/tenant/scopes，避免把合法资源 ID 一概当身份污染拒绝。
- [ ] 创建两个脚本模型、只读 Fake Tool、作用域 Fake Memory、InMemory Journal；合同测试实际调用各 Port，验证原子更新及 CAS 失败无部分写入。
- [ ] 建立无网络测试和递归 import gate，验证一条注入的禁止依赖确实使门禁失败，然后恢复测试夹具。
- [ ] 运行统一门禁并写 Batch01 报告；安装依赖的网络行为与测试网络隔离分别记录。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch01
~~~
**通过标准：** clean wheel 安装与离开仓库导入成功；round-trip、未知主版本、身份污染、载荷上限、两种 Fake 合同、CAS 和依赖违例检测全部 PASS。此批没有完整 Runtime，不宣称 Agent 已可端到端执行。

## Batch02 — 完成第一个离线 Core 闭环

**交付：** 可从真实 Runtime 入口完成搜索与最终答复；Public Event 与 Observation 分别产生。

**文件：**
- src/harness_core/runtime/{engine,budget,cancellation}.py、src/harness_core/loop/{state,intents,strategy}.py。
- src/harness_core/context/{builder,budget}.py、src/harness_core/tools/{registry,validation,executor}.py。
- src/harness_core/policy/authorization.py、src/harness_core/events/{observations,projector}.py。
- tests/harness/acceptance/test_batch02_vertical_slice.py、tests/harness/security/test_batch02_dispatch.py、tests/harness/contracts/test_batch02_ports.py。

**步骤：**
- [ ] 先以 Fake Model A/B 跑同一 Runtime 测试：model invoke → Fake search → Observation → final；记录每次调用实际输入。
- [ ] 实现纯 Loop，由 Runtime 分配 ID、创建 Step、驱动组件；Loop 不执行 I/O、读时钟或自行创建随机 ID。
- [ ] 实现 Registry → Schema/大小 → 默认拒绝 Policy → Intent → Executor → Result；仅允许只读 Fake，空 allowlist 拒绝所有调用，要求审批的调用明确拒绝为未支持。
- [ ] 每次模型调用生成覆盖全部实际输入的 Snapshot；Runtime 管 Run 预算，Context 管输入容量。
- [ ] 验证取消/超时/预算、非法模型输出、工具失败、结果超限；提交事实后投影安全公开事件，模型使用数据 Observation。
- [ ] 运行统一门禁并写 Batch02 报告。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch02
~~~
**通过标准：** 两个模型替换不改 Loop；所有拒绝路径的 Fake Tool 调用次数为零；终态不可重写；取消后无新调用；每个模型调用均对应 Snapshot；公开事件含工具完成和最终结果且不含 canary secret/reasoning。

## Batch03 — 补齐 Session、历史和命令语义

**交付：** 连续会话、多 Run 隔离、请求去重、可信命令；此批仍使用 InMemory。

**文件：**
- src/harness_application/sessions/{service,transcript}.py、src/harness_application/identity.py。
- src/harness_core/runtime/{admission,commands}.py、src/harness_core/contracts/session.py。
- tests/harness/acceptance/test_batch03_sessions.py、tests/harness/security/test_batch03_ownership.py、tests/harness/contracts/test_batch03_commands.py。

**步骤：**
- [ ] 用两个合成主体、两个租户及多个 Session 定义创建/访问/取消/读取权限矩阵。
- [ ] 由应用服务解析 Session owner，固定每 Run 历史读取边界；将经过校验的身份和会话引用传给 Runtime。
- [ ] 实现 tenant/principal/session/client_request_id 去重；同请求返回已有 Run，同 key 不同规范请求冲突；单 Session 活动 Run 存在时返回明确 busy。
- [ ] 定义 create/cancel 命令 ID 和 expected version；重复取消不创建新 Run/Step，不重置预算。
- [ ] 测试同 Session 跨轮引用、不同 Session 并发隔离、伪造 owner、读取他人事件以及 Snapshot 不随历史后写变化。
- [ ] 写报告，明确本批去重和串行准入仅在本进程有效。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch03
~~~
**通过标准：** Session → Run → Step 关联可查询；同 key 去重和跨 key 隔离通过；业务历史与运行事件分开；跨 owner/tenant 命令和读取全部拒绝。

## Batch04 — 引入真正的事务 Journal

**交付：** Harness 自有 SQLite 数据库、原子提交、durable sequence 和持久去重；部署声明单 Worker。

**文件：**
- src/harness_adapters/state/{sqlite,schema,migrations}.py、src/harness_core/state/commit.py、src/harness_application/sessions/sqlite_transcript.py。
- docs/adr/ADR-0002-transactional-journal.md。
- tests/harness/contracts/test_batch04_journal.py、tests/harness/integration/test_batch04_atomicity.py、tests/harness/security/test_batch04_store_scope.py。

**步骤：**
- [ ] 用相同 Journal conformance suite 测试 InMemory 与 SQLite；本批数据库仅创建实际需要的 Harness Run/Step/预算/Invocation/Event/命令记录，不访问旧业务表；Checkpoint 与 Approval 表分别随 Batch05、06 的消费者和迁移引入。
- [ ] 创建版本化 schema、唯一键和迁移；SQLite 启用 foreign_keys、WAL 与 synchronous=FULL，验证失败时拒绝以等价持久性启动；事务内完成 CAS、事实写入、事件 append 和命令去重，冲突整体回滚。
- [ ] 持久化 Session 活动 Run 占用，单 Worker 重启后也不能接纳重复活动任务；应用 transcript 存储归应用模块，用单独的表/接口持久保存 Session 归属和原文，与 Harness 表通过引用关联；通过幂等 transcript entry ID 及已提交结果引用修复跨边界写入窗口，不假设两个服务能共享事务。
- [ ] 固定模型/工具预算的 reserved/used 语义；usage 未知不写零，不在重启后重新赠送预算。
- [ ] 注入每个 SQL 写入点失败，验证无半次提交；测试并发 CAS、durable sequence 唯一单调、owner 查询隔离和数据库迁移。
- [ ] 在新临时进程重新打开 DB，读取已提交状态/事件和命令去重结果，写报告。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch04
~~~
**通过标准：** 状态、事件、调用及预算不存在部分提交；重开数据库结果一致；未知 schema 版本拒绝；数据库内无 provider secret/raw reasoning；没有恢复执行测试前不声称可自动恢复。

## Batch05 — Checkpoint 与重启恢复

**交付：** 能在支持的边界安全恢复 Run，明确模型调用与工具调用的不同恢复行为。

**文件：**
- src/harness_core/state/{checkpoint,recovery}.py、src/harness_core/runtime/recovery.py。
- src/harness_adapters/state/checkpoint_codec.py。
- tests/harness/integration/test_batch05_restart.py、tests/harness/fixtures/recovery_worker.py、tests/harness/security/test_batch05_checkpoint.py。
- docs/runbooks/recovery.md。

**步骤：**
- [ ] 定义 Checkpoint 版本、Loop 状态、Journal sequence、pending refs、策略/工具版本与完整性校验；不保存活 SDK、凭据或原始 reasoning。
- [ ] 恢复时重新解析身份与权限，先读取 Journal 较新事实，再恢复控制状态；不信任仅由 checksum 证明的来源。
- [ ] Run deadline 使用持久绝对 UTC 时间，进程内用单调时钟计算；审批等待也消耗原 deadline，恢复不重置。
- [ ] 对模型请求先预留预算；调用已启动但无响应记录时标记本次尝试结果未知，计数不退还。仅在恢复策略明确允许且预算充足时建立新的 model_call_id，不伪称原调用未发生。
- [ ] 通过独立进程 kill/restart 测试创建后、模型完成后、工具 Result 后、终态后等窗口；重复 resume 不执行已完成 Step。
- [ ] 拒绝不兼容版本、无效引用、跨 owner、过期 deadline 和工具定义变化；写支持的恢复窗口报告。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch05
~~~
**通过标准：** 重启后无重复已确认调用、无预算重置、无终态复活；单 Worker 限制可检查。尚无外部写入，未知写结果在 Batch07 验证。

## Batch06 — 审批绑定与复验

**交付：** 可暂停、批准/拒绝/过期/撤销并恢复的审批流程，使用合成工具。

**文件：**
- src/harness_core/policy/{approval,digests}.py、src/harness_core/runtime/approval.py。
- src/harness_core/contracts/approval.py、src/harness_adapters/state/approvals.py。
- tests/harness/acceptance/test_batch06_approval.py、tests/harness/security/test_batch06_tampering.py、tests/harness/contracts/test_batch06_digests.py。

**步骤：**
- [ ] 固定规范 JSON 摘要算法与版本：schema 校验及默认值处理后，拒绝重复键/NaN/任意对象，明确数字、Unicode 和键顺序样例；规范参数持久保存。
- [ ] Approval 绑定 actor、tenant、Run、Invocation、action/version、参数与资源摘要、policy version、expiry；展示内容来自同一份固定参数的安全投影。
- [ ] Runtime 持久记录等待审批，不投递；可信审批命令只能改变对应请求，重复命令幂等。
- [ ] 批准后重新验证当前权限、资源和版本；参数/资源变化、审批过期、跨主体、撤销、重复使用均拒绝。
- [ ] 测试审批等待期间取消、deadline 到期及重启；Event Projector 产生可关联的 approval requested/resolved。
- [ ] 写报告，明确不需要人工审批的授权操作仍需执行时 Policy。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch06
~~~
**通过标准：** 只能执行已批准的对应调用，批准不扩大资源权限；未批准时适配器零调用；恢复后审批与预算不丢失。

## Batch07 — 幂等副作用与 unknown_outcome

**交付：** 使用独立合成效果账本证明副作用控制；真实业务写入仍关闭。

**文件：**
- src/harness_core/tools/{idempotency,reconciliation}.py、src/harness_core/runtime/reconciliation.py。
- src/harness_adapters/fakes/side_effects.py、src/harness_core/contracts/reconciliation.py。
- tests/harness/integration/test_batch07_effect_windows.py、tests/harness/security/test_batch07_key_scope.py、tests/harness/fixtures/effect_worker.py。
- docs/runbooks/reconciliation.md。

**步骤：**
- [ ] 定义服务身份/租户/主体/action/version 范围内的稳定 key，由 Runtime 生成并绑定 Invocation；同 key 改参冲突。
- [ ] 实现查询结果的工具能力声明，以及 confirmed success / confirmed not applied / still unknown 的核对结果；缺少查询能力时提供明确人工核对入口。
- [ ] 在独立效果数据库模拟“效果成功但响应丢失”，Runtime 持久记录 unknown_outcome 并进入 waiting_reconciliation，不新造 key 重做。
- [ ] 对 Intent 前后、外部效果前后、Result 提交前后 kill/restart；同 Invocation/key 的效果计数最多一次。
- [ ] 核对确认未执行后，只有当前授权、预算和 deadline 都允许才可用原 key 重投；未知时保持等待。取消不伪装回滚。
- [ ] 输出故障矩阵及明确保证：不宣称未经证明的跨服务 exactly-once。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch07
~~~
**通过标准：** 所有崩溃窗口不会盲目重复效果；不同参数/主体不能复用 key；人工核对命令有身份校验和审计。此批是 Batch13 的强制准入门禁。

## Batch08 — 完整 Context 选择与 Compaction

**交付：** 多轮长会话可控，Snapshot 可解释、可重建，原历史保留。

**文件：**
- src/harness_core/context/{selection,compaction,provenance,tokens}.py。
- src/harness_application/sessions/history_reader.py。
- tests/harness/acceptance/test_batch08_long_context.py、tests/harness/contracts/test_batch08_snapshot.py、tests/harness/security/test_batch08_injection.py。

**步骤：**
- [ ] 按当前任务、必要约束、最近历史、工具结果和 Memory 候选定义稳定选择顺序；保留完整工具调用/结果关联，不能留下孤立消息。
- [ ] 将工具定义、消息包装和输出预留计入输入容量；token 估算带方法及误差余量，适配器可提供 provider tokenizer。
- [ ] 初版 compactor 用确定性摘要策略与 Fake summarizer 测试；真实模型摘要通过 Runtime 受预算模型调用完成，Context 不偷偷增加模型请求。
- [ ] Snapshot 保存 included/excluded refs、压缩策略版本、原始来源和警告；压缩结果始终是数据，不能提升信任。
- [ ] 验证超长工具结果、用户/Memory/历史注入、约束保留、快照 hash 覆盖全部实际模型输入，以及原 transcript 未改变。
- [ ] 运行统一门禁并写可重复的长会话示例报告。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch08
~~~
**通过标准：** 输入在声明容量内或明确拒绝；无越权来源；compaction 不覆盖原文、不中断必要工具链，隐藏模型调用为零。

## Batch09 — 外部 Query-first Memory Service

**交付：** Core 仅经 Memory Reader 查询；独立服务管理记忆及其生命周期。

**文件：**
- src/harness_memory/{service,repository,query,lifecycle,api}.py、src/harness_memory/worker.py。
- src/harness_adapters/memory/service_reader.py、src/harness_core/contracts/memory.py。
- tests/harness/integration/test_batch09_memory_service.py、tests/harness/security/test_batch09_memory_scope.py、tests/harness/contracts/test_batch09_memory_api.py。
- docs/runbooks/memory.md。

**步骤：**
- [ ] 独立 Memory SQLite 库保存 owner/tenant/scope、来源、explicit/inferred、版本、状态和保留期；通过作用域 SQL + 标签/关键词检索，返回前有界排序；不引入向量依赖。
- [ ] 使用服务认证和可信 scope，查询前限制 owner/tenant；模型不传任意 SQL/过滤表达式。
- [ ] 实现显式记忆写入、查看、纠正、forget 和禁用；来源删除使派生索引/摘要按保留规则失效，查询缓存不得继续返回已删项。
- [ ] 独立 Worker 用幂等任务执行提取/合并，默认禁用自动学习；Fake extractor 证明不阻塞 Run。启用真实提取时遵守用户设置及模型预算。
- [ ] Memory Reader 接到 Runtime/Context 实际消费者；服务超时按显式配置返回警告并继续或失败，不能静默伪造记忆。
- [ ] 验证业务事实仍由业务服务决定，来源矛盾不以旧偏好覆盖现有收藏/日程。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch09
~~~
**通过标准：** 跨 tenant/owner 记录不可检索，删除/纠正可观察，Worker 重放不重复知识；No-op 可替换服务 Adapter，Core 无 SQL 或生命周期 import。

## Batch10 — 接入真实模型协议适配器

**交付：** 首个 Chat Completions 协议 HTTP Adapter；厂商差异由显式 feature profile 表达。

**文件：**
- src/harness_adapters/model/{chat_completions,features,streaming,errors}.py。
- tests/harness/contracts/test_batch10_model_adapter.py、tests/harness/integration/test_batch10_streaming.py、tests/harness/security/test_batch10_provider_payload.py。
- tests/harness/fixtures/model_protocol/、scripts/provider_smoke.py、docs/runbooks/models.md。

**步骤：**
- [ ] 读取目标服务官方协议文档，记录服务名、接口版本和日期，建立合成请求/响应 fixtures；HTTP Adapter 接收 endpoint/model 配置和可信 feature profile，不假设所有兼容端点功能一致。
- [ ] 用 MockTransport 覆盖普通答复、工具提议、拒答、截断、限流、超时、断流、usage 缺失及不支持的必需特性。
- [ ] 流式工具参数完整组装并校验后才生成调用提议；非终态文本增量与最终回答分开，不将未确认中间文本伪装成最终事实。
- [ ] provider reasoning 不进入标准公开流；确有协议回传要求的私有状态只在 Adapter 的受限范围管理，凭据由服务端注入。
- [ ] 默认不自动 HTTP 重试，避免与 Runtime 双计数；错误分类、未知 usage 和预算结算走标准契约。
- [ ] 获授权后执行一个无工具、一个 Fake 只读工具场景的真实端点烟雾测试，严格限额；无凭据则 NOT RUN，保留该批集成验收未完成状态。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch10
python scripts/provider_smoke.py --config .local/harness-provider.json --max-model-calls 3 --max-output-tokens 256
~~~
**通过标准：** Mock 与 Fake conformance PASS，真实端点 smoke 有脱敏证据；.local 配置不纳入 Git，密钥使用环境注入且不打印。

## Batch11 — 业务只读工具与业务 API 清单

**交付：** 真实业务服务边界可验证；确定性业务 API 有明确保留和兼容策略。

**文件：**
- src/harness_adapters/business/{client,identity,anime,collections_read,calendar_read,settings_read}.py。
- docs/compatibility/{business-api-inventory,frontend-protocol}.md。
- tests/harness/contracts/test_batch11_business_read.py、tests/harness/integration/test_batch11_service_identity.py、tests/harness/security/test_batch11_resources.py。
- tests/harness/fixtures/business_protocol/、scripts/business_smoke.py。

**步骤：**
- [ ] 自动发现旧 worktree，用固定 commit 读取旧 API、前端调用点及测试，建立动漫/收藏/日历/设置等真实接口清单，列路径、认证、参数、响应、错误、前端消费者及 read/write 分类；源码不可读则明确阻塞相关兼容验收。
- [ ] Core 定义业务无关工具 Contract；动漫等具体工具定义与实现放在外部业务 Adapter，核心 acceptance 中的动漫 Fake 只是合成用例。
- [ ] HTTP 调用传递受限服务身份与用户委托；目标业务服务独立校验资源权限，不把模型参数当 user_id/tenant。
- [ ] 使用协议 Stub 先测；再连接配置的业务服务隔离实例与合成用户，验证搜索/详情、收藏读取、日历读取、设置读取。
- [ ] 对普通业务 CRUD 固定 API Adapter 到原 Business Services 的路由策略，不把确定性 UI 操作强制变成模型 Run。
- [ ] 为不具备服务认证、资源 ACL 或稳定错误语义的接口列出具体外部前置修复；当前工作区不能通过 import 旧 ORM 规避，未修复接口不得标记支持。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch11
python scripts/business_smoke.py --config .local/harness-business.json --mode read-only
~~~
**通过标准：** API 清单有实际源码版本和消费者依据；Stub 与隔离实际服务均通过；跨用户资源和服务身份伪造拒绝；Core 不 import 业务类型。

## Batch12 — Application/API、SSE 与现有前端兼容

**交付：** 前端源码不改，能通过新入口完成登录会话、只读 Agent 任务、历史、取消和重连。

**文件：**
- src/harness_application/{composition,config,app}.py。
- src/harness_application/api/{runs,sessions,events,approvals,business_proxy}.py。
- src/harness_application/compat/{requests,responses,sse}.py、tools/harness-ui-e2e/{package.json,playwright.config.ts,tests/read-only.spec.ts}。
- tests/harness/integration/test_batch12_http_sse.py、tests/harness/security/test_batch12_api_scope.py、tests/harness/contracts/test_batch12_legacy_projection.py。

**步骤：**
- [ ] API 认证后构造可信执行身份，create/cancel/approve/resume 只调用 Runtime；事件和历史读取同样检查 owner/tenant。
- [ ] 依据 Batch11 实际清单映射旧路径/响应和 SSE 名称/游标；Projector 输出安全通用事件，compat 层编码为旧前端格式。
- [ ] 分开 Observation 与公开工具结果：工具完成卡片用经过允许的结构化字段，避免仅有进度却无前端需要的数据。
- [ ] 实现 after-sequence/Last-Event-ID、事件去重、断线后查询终态；SSE 订阅生命周期不控制 Run 生命周期。
- [ ] 为普通业务 API 做精确路由转发，保持认证和错误契约；目标 endpoint 来自可信配置，不接受用户指定转发地址，不把模型密钥泄给业务服务。
- [ ] 使用外部 E2E 工程启动未修改的 frontend 和新 API，在合成服务下测试搜索推荐、历史、取消、重连及普通业务列表；与隔离实际服务复验。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch12
pnpm --dir tools/harness-ui-e2e exec playwright test tests/read-only.spec.ts
pnpm --dir frontend typecheck
pnpm --dir frontend build
git diff --exit-code -- frontend
~~~
**通过标准：** 旧协议矩阵逐项有结果；浏览器无业务回归；断线不重复建 Run/执行工具；不可兼容的旧 raw reasoning 返回安全的明确协议表示，不复制泄漏路径，前端终态仍正常。

## Batch13 — 逐能力开放业务写操作

**交付：** 收藏、日历、设置等清单内写能力逐个认证，Agent 写入与普通 UI 写入保持各自清晰路径。

**文件：**
- src/harness_adapters/business/{collections_write,calendar_write,settings_write,reconciliation}.py。
- tests/harness/contracts/test_batch13_write_catalog.py、tests/harness/integration/test_batch13_effect_recovery.py、tests/harness/security/test_batch13_write_approval.py。
- tools/harness-ui-e2e/tests/writes.spec.ts、docs/compatibility/write-capabilities.md。

**步骤：**
- [ ] 按 Batch11 写接口清单建立能力表，逐项列 effect/risk、权限、审批规则、参数/资源绑定、幂等传递、结果查询或人工核对策略；不具备这些语义的 Agent 写工具保持关闭。
- [ ] 依次认证收藏、日历、设置；每种操作先用合成服务，再在业务服务隔离实例验证，完成一种才开放下一种。
- [ ] 验证端到端 stable key 到达业务服务；服务已执行但返回丢失时等待核对，不由 HTTP 客户端自动重投。
- [ ] 前端显式普通 CRUD 仍走业务 API；Agent 代操作经过 Executor/Policy。相同请求不能被这两条路重复投递。
- [ ] 如果旧 UI 没有审批交互，提供独立应用层审批入口与链接，不修改现有前端源码；需要审批的能力在有效交互可用前保持关闭。
- [ ] 浏览器覆盖普通收藏/日历/设置，以及可用 Agent 写入、拒绝、审批过期、取消和重连，输出逐能力 PASS 表。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch13
python scripts/business_smoke.py --config .local/harness-business.json --mode isolated-write
pnpm --dir tools/harness-ui-e2e exec playwright test tests/writes.spec.ts
git diff --exit-code -- frontend
~~~
**通过标准：** 每个开放写工具都通过授权/幂等/故障/核对及 UI 测试；没有用“存在幂等键”代替实际效果计数验证。合成实例结果不能替代实际服务认证。

## Batch14 — 安全观测、评估与全链路加固

**交付：** 运维可定位问题，评估可重复，公开输出与持久载荷符合隐私边界。

**文件：**
- src/harness_core/observability/{projection,metrics}.py、src/harness_adapters/observability/sinks.py。
- evals/harness/{datasets,baselines}/、scripts/evaluate.py。
- tests/harness/security/test_batch14_privacy_sinks.py、tests/harness/acceptance/test_batch14_regressions.py、tests/harness/integration/test_batch14_fault_matrix.py。
- docs/runbooks/{observability,privacy}.md。

**步骤：**
- [ ] 用 Run/Step/model_call/invocation/approval ID 关联 Trace 和指标；unknown usage/cost 明确保留未知，Trace 不写控制状态。
- [ ] 在模型响应、工具、记忆、异常中埋入 secret/reasoning/PII canary，检查 Event、SSE、日志、Trace、Eval、Checkpoint 和导出报告。
- [ ] 固定离线数据集：正常回答、搜索、拒绝、非法工具、注入、预算、取消、审批、未知结果及恢复；从实际 Runtime 入口运行。
- [ ] 重跑数据库锁定/磁盘写失败、慢订阅者、断流、超大结果、服务不可用和重复命令；限制队列/载荷，慢 SSE 不能无限堆积。
- [ ] 记录合成负载的并发、延迟、内存和错误率；基于测量发布单 Worker 支持范围，不把未测上限写成保证。
- [ ] 真实模型质量/成本评估独立于基本正确性门禁，需明确授权与预算，结果单列。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch14
python scripts/evaluate.py --suite offline --output .artifacts/evals/offline
~~~
**通过标准：** 离线回归和所有输出 sink canary PASS；故障矩阵无未解释的数据不一致或重复效果；性能边界有实际测量条件。

## Batch15 — 部署、Run owner 切换与回滚演练

**交付：** 可操作的单 Worker 部署方案，在隔离环境验证只读 canary、写入门禁和回滚。

**文件：**
- deploy/harness/{Dockerfile,compose.yaml,config.example.toml}。
- src/harness_application/routing/{owner_index,cutover}.py、scripts/cutover_smoke.py。
- tests/harness/integration/test_batch15_owner_routing.py、tests/harness/security/test_batch15_routing.py。
- docs/runbooks/{deployment,cutover,rollback,backup-restore}.md。

**步骤：**
- [ ] 部署将 Harness DB、Memory DB、外部业务服务地址及模型配置分开；持久卷、schema 迁移、健康检查、单 Worker 约束可验证。
- [ ] SQLite 使用本机持久磁盘，进程级独占启动锁阻止第二 Worker；不宣称多主机/网络文件系统或分布式恢复支持。
- [ ] 创建 Run 时固定 legacy/new owner，cancel/resume/events/reconciliation 全程路由原 owner；Owner Index 是路由元数据，不直接改 RunState。
- [ ] 隔离环境只读 shadow 不复制真实用户历史到额外日志；写调用禁止双执行，canary 分配只影响新 Run。
- [ ] 回滚停止分配新 Run 给新 Runtime，既有新 Run 继续由新 owner 完成/取消/核对，不能搬 ID 给旧 Runtime 恢复。
- [ ] 实际演练进程重启、DB 备份恢复、未完成审批/未知副作用期间回滚；SQLite 使用受支持的备份 API，含 WAL 的活动数据库不能直接只复制主文件。恢复后以外部幂等记录核对 pending 调用，不能把恢复旧备份当作业务效果回滚；生产变更单独等待用户授权。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch15
python scripts/cutover_smoke.py --config .local/harness-staging.json --scenario full-rollback
~~~
**通过标准：** 没有双 owner、双效果或控制命令错路由；备份恢复包含 pending invocation/approval；SQLite 与单 Worker 限制写入部署文档并由启动检查执行。

## Batch16 — 最终验收与重建交接

**交付：** 可安装/部署的重建版本、完整证据、明确支持范围和交接手册。

**文件：**
- scripts/check_release.py、docs/reports/REBUILD-ACCEPTANCE.md。
- docs/runbooks/{quickstart,troubleshooting,release-checklist}.md、README.md。
- docs/compatibility/{business-api-inventory,frontend-protocol,write-capabilities}.md。
- tests/harness/acceptance/test_batch16_release.py。

**步骤：**
- [ ] 在全新虚拟环境安装 wheel；离开源码目录启动 API、Worker 和 Memory Service，验证配置不依赖原 worktree 路径。
- [ ] 对已固定版本的包、现有 frontend 和隔离实际业务实例重跑全矩阵：模型、只读/写能力、Session、审批、取消、恢复、事件、隐私、依赖和路由。
- [ ] 运行现有 frontend 的 typecheck/build 与外部浏览器 E2E；既有前端失败须记录原基线结果与关联证据，影响承诺范围的问题不能归为无关后忽略。
- [ ] check_release 校验 Batch01–16 报告、命令退出码、支持能力矩阵、真实端点 smoke、故障演练、未改 frontend 以及遗留风险；必需证据 NOT RUN 即发布验收失败。
- [ ] 对照用户架构图逐组件确认实际实现与消费者；清理仅限本次新建且确无使用者的抽象，禁止破坏性清理旧目录或用户改动。
- [ ] 输出最终清单：交付版本/文件、部署规模、可用能力、已通过的保证、明确不支持项、备份恢复/核对/回滚步骤；不自动 commit、merge 或部署生产。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch16
python scripts/check_release.py --reports docs/reports
pnpm --dir tools/harness-ui-e2e exec playwright test
pnpm --dir frontend typecheck
pnpm --dir frontend build
git diff --exit-code -- frontend
~~~
**通过标准：** 第 1 节重建完成条件全部有证据；没有关键 FAIL/NOT RUN；部署与生产切换状态分别报告。只有此时才能声明“本轮范围内的 Harness 重建交付完成”。

## 5. 关键准入门禁

| 门禁 | 最早批次 | 未通过时的限制 |
|---|---|---|
| 工程/版本/身份/依赖 | Batch01 | 不接真实服务 |
| 确定性 Runtime 闭环 | Batch02 | 不宣称可执行 Core 完成 |
| Session 与命令隔离 | Batch03 | 不接多用户应用入口 |
| 原子持久化与恢复 | Batch04–05 | 不宣称跨进程恢复 |
| 审批、幂等与未知结果核对 | Batch06–07 | 不开放真实 Agent 写能力 |
| Context/Memory 来源与 scope | Batch08–09 | 不读取真实长期记忆 |
| 实际模型/业务实例 | Batch10–11 | 不宣称真实集成完成 |
| 旧前端兼容 | Batch12 | 不替换现有前端入口 |
| 逐写能力认证 | Batch13 | 未认证能力保持关闭 |
| 隐私、故障、部署与回滚 | Batch14–15 | 不进入生产 canary |
| 完整证据与交接 | Batch16 | 不宣称重建交付完成 |

## 6. 当前执行账本

| 批次 | 实现状态 | 验收 |
|---|---|---|
| Batch01–Batch16 | NOT STARTED | NOT RUN |

本次仅编写计划并核对文档内容。没有运行功能、合同、安全、架构、浏览器、真实模型或业务服务测试，没有修改前端或原工作区，没有执行生产操作。
