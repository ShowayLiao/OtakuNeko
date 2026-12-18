# Harness 重建三阶段实施计划：Batch01–Batch16

> 执行方式：在当前 Reconstruction Worktree 内使用 executing-plans 技能，按用户指定 Batch 逐项实施并报告。未经明确要求，不自动进入下一批、不提交 Git、不执行生产切换。
>
> 日期：2026-10-28；2026-10-30 修订。本文是滚动计划，不是执行证据；批次状态以各自 `docs/reports/` 为准。旧 Batch01–09 报告和既有实现状态不得因本次架构修订改写。

**目标：** 第一阶段交付完整可运行且不依赖实际业务的 Harness；第二阶段把原后端整理成 Service / Infrastructure，并通过 HTTP / MCP 接入；第三阶段对接现有前端，完成切换和交接。

**架构：** Session → Run → Step 组织执行实体；Runtime 独占状态，纯 Loop 产生意图。Core 定义模型、工具、Journal 和 Memory Reader 等边界，外部 Adapter 提供技术实现。业务 Service 被 HTTP/MCP 两种入口复用，业务基础设施不进入 Core。

**2026-10-29 排期修订：** 用户确认业务迁移与 MCP 可以依据文档契约独立于 Core 进度推进。第一、二阶段按各自依赖并行开发；三阶段交付范围与完整集成门禁保留。业务 MCP 面向标准 SDK 与各 MCP 客户端；Batch12 实际客户端验收要求 Claude Code，Cursor/Codex 实测可选，未实测不作兼容声明。Harness 是后续集成客户端。接口约定见 [mcp-contract.md](../../compatibility/mcp-contract.md)，不引入 Core 私有 wire protocol。

**2026-10-30 Backend/Identity 修订：** 统一本地 User/Auth、actor/subject/delegation、SQLite/PostgreSQL 双正式支持、一次性指定快照 importer、SourceAiring/UserMediaPlan/CalendarEvent/ConsumptionActivity 分离，以及前端直接迁移新 API。当前已知旧 worktree/数据库仍是测试数据，不打开或导入；不做运行时双写/永久 crosswalk/Legacy API Adapter。权威依据为 ADR-0003、ADR-0005–0010、CONTRACTS A.9 与 [Backend 执行规范](../../migration/backend-migration.md)。Harness Core 仅新增通用可信上下文语义，不引入业务字段或 DB 依赖。

**技术方案：** Python 3.12+、asyncio、标准库数据类型；pytest、Ruff、mypy、build、jsonschema；模型 HTTP Adapter 使用 httpx。Harness 首发本地 SQLite 事务 Journal、单 Worker，存储实现在 Core 外。通用运行 Host 与应用层可使用 FastAPI，Core 不导入 Web/ORM/模型/MCP SDK。业务 Infrastructure 正式支持 SQLite 与 PostgreSQL，按配置单选、各自迁移和真实 DB Contract Suite；Harness Journal 不随之改变。Importer 为独立维护命令，不是运行时 API。Batch14 修改前端 Auth/Media/Calendar/Agent 数据模型与 API 调用；保持 Next.js/pnpm 工程，不保持旧源码不变。

---

## 1. 计划依据与三个阶段的完成标准

依据：
- 用户给定架构图及 [设计说明](../specs/2026-10-28-harness-core-design.md)。
- 用户确认：“第一阶段构建完整可运行、不依赖实际业务的 Harness Core；第二阶段接入原后端，将后端整理成 Service / Infrastructure，作为 MCP 接入；第三阶段对接前端。”
- 本计划替代原 B00–B18，以及此前未按三阶段划分的 Batch01–16；两份旧计划归档于 docs/migration/archive/。

Batch01 会同步 ARCHITECTURE.md、CONTRACTS.md、ADR 和 AGENTS.md 的旧入口及对应语义。历史文档不能覆盖本轮用户确定的方向，也不能据计划存在声称功能已经完成。

### 第一阶段：独立 Harness，Batch01–Batch10

完成 Runtime、Loop、Session 及历史装配、完整 Context、模型适配、工具/授权/审批、持久化/恢复、幂等/未知结果核对、公开事件、观测和通用运行入口。

“完整”指本次单 Agent / 单 Worker 范围内的能力全部可运行、可测试；合成写工具必须覆盖真实副作用会遇到的失败窗口。阶段验收不要求 OtakuNeko、业务数据库、业务登录服务、MCP 业务服务器或前端存在。至少一种真实模型适配器有合同测试及授权的端点烟雾验证。

Core 仅定义 Memory Reader，使用 Fake / No-op 验证 scope、注入及故障语义；完整 Memory Service 生命周期不作为本阶段前置条件。Core 与配套 Host、Model/State/Fake Adapter 分包，通用 Host 不承担旧前端兼容。

**退出门禁 G1：** 在只安装 Harness 包、通用 Host 和必要 Adapter 的干净环境，运行 CLI/API 合成任务，验证读写、审批、取消、恢复、Observation、公开事件、隐私和持久化。禁止依赖 OtakuNeko 源码、业务数据或服务。Batch10 通过才可声明第一阶段完成。

### 第二阶段：业务 Service / Infrastructure 与 MCP，Batch11–Batch13

将原后端行为在当前重建工作区整理为业务 Service 和 Infrastructure：
- Identity/User Service 拥有本地 User、ExternalIdentity、Auth Session 与 Profile；其他 Service 拥有 Media Catalog、Media Library、Progress、Calendar、Settings、Memory 的业务规则及资源授权；逻辑边界清晰，可按复杂度合并实现。
- Infrastructure 承担数据库、Repository、缓存、外部客户端、认证基础设施和任务执行。
- HTTP API 与 MCP Server 均调用同一 Service；不复制两套业务逻辑，不直接暴露数据库/Repository。
- Harness 的 MCP Tool Adapter 位于 Core 外；调用仍经过 Registry、Schema、Policy/Approval、Executor 和 Journal。
- 普通业务 CRUD 的 HTTP 入口保留，第三阶段前端可以直接调用。

MediaCatalogService 使用稳定内部 media_id、多来源三元组外部引用、类型/粒度和关系；MediaLibraryService 拥有独立本地状态，ProgressService 拥有类型化进度，Account Connector 拥有外部镜像与字段级同步。首批 Bangumi Archive+API、TMDB 在线、Open Library 在线按各自策略实现，其他来源预留/需核实状态见 ADR-0006。方案 C 保持镜像、本地状态和授权选择性同步分离；公共目录不是 Memory，来源故障不使本地媒体库失效。

当前已知旧 worktree/数据库全部为测试数据，不读取、不导入、不修改、不删除。另由 Batch11-F 保留针对 Owner 单独指定并核实的真实旧数据快照的一次性 importer；临时 crosswalk/quarantine 仅在受限 staging，运行时无旧库映射/双写/长期 API Adapter。新库具备 SQLite/PostgreSQL 各自的初始化、Schema Migration、备份恢复。新增 Provider/媒体类型不改变 Core，不强制新增 Provider 专用 MCP 工具。

业务依赖 Core 之外的服务身份/资源授权契约；MCP 会话、工具提示和模型提供的参数均不能授予权限。工具目录由可信配置筛选并固定版本，不因远端发现新工具自动扩大权限。

**退出门禁 G2：** 无前端情况下，直接 HTTP 客户端和 MCP 客户端均能调用同一 Service；Harness 经 MCP 完成只读和受控写入，实际服务隔离实例的授权、幂等、审批、未知结果核对及重启测试通过。Batch13 通过才可声明第二阶段完成。

G2 分为两组证据：**G2-S** 为业务 Service/Infrastructure/HTTP/MCP 独立验收，标准客户端可直接使用，无需安装、启动或导入 Core；**G2-H** 为 Harness MCP Adapter、Memory Reader 与通用 Host 的集成验收，在 G1 与 G2-S 就绪后进行。G2-S 可独立交付且不等待 G1；完整 G2 = G2-S + G2-H，第三阶段组合应用仍需完整 G2。协议约定、SDK 测试和真实客户端互操作分别记录，不能相互替代。

### 第三阶段：前端直接迁移、切换与交接，Batch14–Batch16

新后端 Auth/Media/Calendar API 契约稳定后即可用合成或隔离数据开发并验证前端 API client、TypeScript 数据模型与 UI flow；生产切换前须完成有来源的历史数据导入核对，或记录经 Owner 确认的“无指定快照/不导入”决定。工作范围包括登录/Session、身份管理、设置、Library/Progress/MediaPlan/Calendar、Agent SSE/会话、审批入口、浏览器回归、owner 切换和回滚演练。不保留旧前端 DTO 的长期转换层。

两条路径明确：
~~~text
普通 UI 操作 → HTTP API → Business Service → Infrastructure
Agent 任务 → API Adapter → Harness → MCP Adapter → MCP Server → Business Service → Infrastructure
~~~

**退出门禁 G3：** 前端已迁移到新 API；Local/Remote Auth、主要媒体读写、计划/日历、聊天、历史、取消、审批和断线重连流程通过；双数据库选择、迁移及历史数据处置有证据（若 Owner 指定真实快照，Batch11-F 导入核对必须 PASS；若未指定，记录不导入的决定且不得声称历史数据已迁移）；无双 owner/双写/长期 Legacy API Adapter；干净部署、备份恢复、回滚及全套证据可交接。Batch16 通过才可声明本轮重建交付完成。

“生产切换完成”另需明确授权并完成目标环境验收。缺少真实模型凭据、服务实例或部署条件时，该验收保持 NOT RUN；继续完成独立开发，不以 Fake 代替真实集成证据。阶段门禁未通过时不能声称该阶段完成，也不能开放未经认证的真实写能力。

不包含：新前端设计、多 Agent Scheduler、分布式 Worker、插件市场、Workflow DSL、向量数据库或无需求依据的业务功能重写。

## 2. 仓库结构与依赖方向

只在对应批次创建有实际消费者的文件，不预建空模块。

| 路径 | 职责 / 首次引入 |
|---|---|
| backend/pyproject.toml、backend/uv.lock、backend/README.md | 分包安装、锁定依赖、通用运行说明 / Batch01 |
| backend/src/harness_core/{contracts,ports}/ | 版本化协议和本轮实际需要的接口 / Batch01 |
| backend/src/harness_core/{runtime,loop,context,tools,policy,events}/ | 通用执行内核 / Batch02 起 |
| backend/src/harness_core/state/ | Journal、Checkpoint、恢复验证 / Batch04–05 |
| backend/src/harness_core/observability/ | 安全观测投影 / Batch10 |
| backend/src/harness_adapters/fakes/ | 两种模型、合成读写工具、Fake Memory / Batch01、07 |
| backend/src/harness_adapters/state/ | InMemory / SQLite Journal / Batch01、04 |
| backend/src/harness_adapters/model/ | 真实模型协议适配器 / Batch09 |
| backend/src/harness_adapters/observability/ | 通用观测 sink / Batch10 |
| backend/src/harness_host/ | 通用 CLI/控制 API、装配和可信身份配置 / Batch10 |
| backend/src/harness_application/sessions/ | 通用 Session、Transcript 和身份装配，不含 OtakuNeko 认证 / Batch03 |
| backend/src/otakuneko_services/ | Media Catalog/Library/Progress/Calendar/Users/Settings/Memory 与 Provider 契约、规则、ACL / Batch11-A 起 |
| backend/src/otakuneko_infrastructure/ | 全新 DB/Repository、Provider Registry/Adapter/来源策略、缓存/索引、镜像与同步操作 / Batch11-B–D |
| backend/src/otakuneko_backend/ | 业务 HTTP/MCP 入口和组合根 / Batch11–12 |
| backend/src/harness_adapters/mcp/ | 通用 MCP Tool Adapter 与可信目录映射 / Batch12 |
| backend/src/harness_adapters/business/ | 业务工具定义、版本、审批/核对映射 / Batch12–13 |
| backend/src/harness_adapters/memory/ | 业务 Memory Service 的 scope-aware Reader / Batch13 |
| backend/src/harness_application/api/ | 新 HTTP/SSE、认证命令与公开事件 / Batch14；不创建 Legacy compat 子层 |
| backend/src/harness_application/routing/ | Run owner、canary 和回滚路由 / Batch15 |
| backend/tests/harness/ | 单元、合同、安全、架构、集成和验收测试 / Batch01 起 |
| backend/tests/backend/ | 业务独立功能/合同/安全/架构及隔离集成测试，不导入 Core / Batch11-B 起 |
| tools/harness-ui-e2e/ | 外部 Playwright E2E；会验证 Batch14 修改后的 frontend / Batch14 |
| backend/scripts/{check.py,batches.json} | 各批统一门禁 / Batch01 |
| backend/scripts/check_backend.py | 未来业务工作包独立门禁，不以 Core 完成度作为准入 / Batch11-B 引入 |
| backend/scripts/check_phase.py | 阶段验收入口 / Batch10，12–16 扩展 |
| backend/scripts/check_release.py | 最终发布证据检查 / Batch16 |
| docs/{reports,runbooks,compatibility}/ | 实际结果、运行手册和接口映射 |
| deploy/harness/ | 单 Worker 及 Service/MCP 部署 / Batch15 |

Core 不导入 harness_host、harness_application、harness_adapters、otakuneko_services、otakuneko_infrastructure、otakuneko_backend、Web 框架、ORM、厂商或 MCP Transport SDK。业务 Service 不依赖 Harness Runtime/Loop/ExecutionContext；边界适配器负责映射受限服务上下文。Service 通过业务内的 Repository/外部客户端接口使用基础设施，Infrastructure 不反向依赖 HTTP/MCP handler。

不预留旧 app/ 整包迁入位置；旧代码只读参考行为/API/权限，不读取旧库、不继承旧 ORM。必要临时 API Adapter 在新 Infrastructure 中按契约改写，有消费者和退出条件，不引入旧应用启动依赖。稳定内部 media_id 与外部三元组已确定；A 只裁决具体编码/Schema/关系/类型策略，不再考虑 Provider ID 作业务主键。

当前工作区旧 backend 业务文件处于删除状态，不能假设旧后端已经可运行；Harness Core 工程位于 `backend/`。读取旧代码时先运行 git worktree list --porcelain，固定参考 commit；原 worktree 始终只读。只在当前重建 worktree 按业务行为迁移和实现，不在原目录启动可能写入 DB/日志的服务，不复制旧 Harness 架构。

## 3. 统一执行和验收协议

每批：
1. 阅读当前设计、对应 Batch 和实际依赖工作包的报告，核实工作区与前置条件；跨线不按 Batch 数字推定全局串行。
2. 先写目标行为及失败场景测试并运行，确认失败原因符合预期，再做最小实现。
3. 运行针对测试及统一门禁；自审功能、合同、安全、依赖、状态所有权、隐私和结果未知语义。
4. 写 docs/reports/BatchNN.md，记录修改文件、命令、退出码、统计、PASS/FAIL/NOT RUN、限制和下一批准入条件。
5. 停在用户指定批次；未经明确要求不自动推进、commit、合并或部署生产。

统一命令（以下命令在 `backend/` 目录内执行；`src`、`tests/harness`、`scripts` 均相对 `backend/`）：
~~~powershell
python scripts/check.py --batch Batch01
~~~

参数替换为实际批次。Batch01 实现门禁：
~~~powershell
python -m ruff check src tests/harness scripts
python -m ruff format --check src tests/harness scripts
python -m mypy src
python -m pytest tests/harness -q
python -m build --outdir .artifacts/dist
~~~

另在隔离环境安装 wheel，离开仓库导入并运行。按 backend/scripts/batches.json 验证截至本批必需测试存在且实际运行；缺文件、零测试、关键 skip 不能计为 PASS。功能、合同、安全、架构每批分别有实际结果。

默认测试不读真实 .env、不访问外网；本地临时 DB、合成工具和故障注入可离线运行。阶段一的独立安装测试不能暗中安装 OtakuNeko 包，打包 extras 必须验证隔离。浏览器仅第三阶段引入，实际模型/MCP/业务 smoke 使用显式配置、隔离数据、目标白名单及单独命令。

阶段门禁的依赖以对应实现和验收为准；外部条件不足时继续不受影响的代码及离线测试，相关真实验证保持 NOT RUN。所有下列命令均为未来验收入口，本文未执行代码门禁或真实服务调用。

并行业务线实施时，需提供只安装业务/MCP 依赖的独立验收入口，覆盖功能、合同、安全及架构检查，并验证无需 Core 可启动和调用服务；不能用滚动的全量 `check.py --batch` 充当唯一准入，也不能删掉 Core 必需检查来使业务验收通过。本文不假定现有脚本已支持独立子目标；完整 Batch12/13 门禁及 G2-H 的缺项仍如实记录 FAIL/NOT RUN。Python 同步与验证一律按 AGENTS.md 使用 backend 的 uv 锁定项目环境。

Batch11-A 是既有设计记录，历史报告 `docs/reports/Batch11-A.md` 保持原样；A2 负责身份、双数据库和导入边界的补充准入，分别产出 `docs/reports/Batch11-A2.md`、B–F 各自报告及 Batch11 汇总。当前架构修订报告不替代 A2 的实际验收报告。A/A2 设计与契约审查不把运行测试记作 PASS；B–E 执行各自功能、合同、安全、架构与双方言 DB 检查；F 仅在另行指定、授权的真实快照上运行 importer。Batch11 整体只汇总实际证据，G2-S 汇总全部承诺的业务/MCP/Memory 能力。[迁移规范 `7](../../migration/backend-migration.md#7-测试分配与证据)为各包分配检查。

## 4. 阶段与批次总览

| 阶段 | Batch | 交付目标 | 依赖 |
|---|---|---|---|
| 第一阶段：独立 Harness | Batch01 | 工程、最小 Contracts/Ports、Fakes、离线门禁 | 用户架构 |
| 第一阶段：独立 Harness | Batch02 | Runtime/Loop/Context/工具/公开事件离线闭环 | 01 |
| 第一阶段：独立 Harness | Batch03 | 通用 Session/Transcript、命令幂等、身份及并发隔离 | 02 |
| 第一阶段：独立 Harness | Batch04 | SQLite 事务 Journal、持久事件和去重 | 03 |
| 第一阶段：独立 Harness | Batch05 | Checkpoint、跨进程恢复、预算及版本验证 | 04 |
| 第一阶段：独立 Harness | Batch06 | 审批绑定、暂停恢复和执行时复验 | 05 |
| 第一阶段：独立 Harness | Batch07 | 合成写工具、幂等和未知结果核对 | 06 |
| 第一阶段：独立 Harness | Batch08 | 完整 Context、预算、Compaction、来源 | 07 |
| 第一阶段：独立 Harness | Batch09 | 真实模型 Adapter、能力协商、流式归一 | 08 |
| 第一阶段：独立 Harness | Batch10 | 通用 Host/CLI、安全观测、独立发布与 G1 | 09 |
| 第二阶段：业务与 MCP | Batch11-A | 多媒体身份/关系、Provider/Connector、Library/Progress 与全新 Schema 契约 | 已有设计记录；不能代替 A2 身份/DB/迁移准入 |
| 第二阶段：业务与 MCP | Batch11-A2 | 统一 Identity/Auth/委托、双数据库、一次性导入和计划/日历契约 | A + 四份基线 + ADR-0008–0010；不等待 G1 |
| 第二阶段：业务与 MCP | Batch11-B | Identity、Library/Progress/Plan/Activity/Calendar 与双 DB Repository | 11-A2 PASS；Fake Catalog，可与 C 并行 |
| 第二阶段：业务与 MCP | Batch11-C | Media Catalog、Registry/能力路由、首批三来源与双方言存储策略 | 11-A2 PASS；不等待 B 全包或用户收藏 |
| 第二阶段：业务与 MCP | Batch11-D（历史） | 当时 Bangumi Connection/镜像/同步实现与测试；外部写入语义已被 ADR-0012 取代 | 只作历史范围记录，不作为现行 E 准入 |
| 第二阶段：业务与 MCP | Pre-Batch11-E 01–05 | 只读可信边界、本地 Merge、第二 Provider/双方言证据、共享入口准备 | 五 Gate 与累计验收全部 PASS 后才能开始 E |
| 第二阶段：业务与 MCP | Batch11-E | 独立 HTTP/认证/只读导入与本地 Merge 闭环、双方言部署/恢复验收 | Pre-Batch11-E Gate 01–05 + 累计验收 PASS |
| 第二阶段：业务与 MCP | Batch11-F | 指定真实快照的一次性 importer 与数据核对 | A2 + B/C/E；真实执行另需 Owner 指定/授权 |
| 第二阶段：业务与 MCP | Batch12 | 标准 MCP Server 与只读认证；Harness Adapter 单列集成 | 服务端按 11-A2 后稳定 Identity/ServiceContext 接入；Harness 全链需 G1 |
| 第二阶段：业务与 MCP | Batch12-L | 本地单用户安装、SQLite 首次初始化、MCP 授权及 Claude Code/Codex 接入 | Batch12 PASS；遵循 ADR-0008 Local Single User；本机单用户，不承诺跨设备同步 |
| 第二阶段：业务与 MCP | Batch13 | 业务写入/Memory 独立交付 G2-S；Reader/写入集成 G2-H | 复用统一 actor/subject/delegation；G2-H 依赖 G1、G2-S 及 06–07 |
| 第三阶段：前端与交付 | Batch14 | 前端直接迁移新 Auth/Media/Calendar API 与 HTTP/SSE | A2/E 与相关 12/13 API 契约；Agent 全链需 G1+G2；生产切换需 F PASS 或经 Owner 确认无需导入 |
| 第三阶段：前端与交付 | Batch15 | 部署、Run owner、canary 和回滚 | 14 |
| 第三阶段：前端与交付 | Batch16 | 全矩阵验收、G3 和最终交接 | 15 |

## 第一阶段 — 完整可运行且业务无关的 Harness

## Batch01 — 建立可安装、可验证的组件基础

**交付：** 独立包、必要契约及其实际测试消费者；保留前一轮已解释的 Batch01 范围。

**文件：**
- backend/pyproject.toml、backend/uv.lock、backend/README.md、.gitignore、.github/workflows/harness-offline.yml。
- backend/src/harness_core/contracts/{execution,context,memory,models,tools,events,journal,codec}.py。
- backend/src/harness_core/ports/{models,tools,memory,journal}.py。
- backend/src/harness_adapters/fakes/{models,tools,memory}.py、backend/src/harness_adapters/state/inmemory.py。
- backend/scripts/{check.py,batches.json}、backend/tests/harness/conftest.py。
- backend/tests/harness/contracts/test_batch01_contracts.py、backend/tests/harness/security/test_batch01_authority.py、backend/tests/harness/architecture/test_core_dependencies.py。
- 同步 ARCHITECTURE.md、CONTRACTS.md、docs/adr/ADR-0001.md、AGENTS.md 的新计划入口及本批实际契约；旧批准事实与当前设计提案分别标注。

**步骤：**
- [x] 固定首个垂直场景的请求/响应、枚举、限额、错误与 JSON fixtures；区分 SessionRef、RunState、Step、Decision、Observation、PublicEvent；.gitignore 增加 .local/ 和 .artifacts/，README 明确 uv sync --locked 的工具链安装步骤。
- [x] 实现版本拒绝、JSON-safe 编解码、深层不可变执行身份；验证工具业务字段不能覆盖可信 actor/tenant/scopes，避免把合法资源 ID 一概当身份污染拒绝。
- [x] 创建两个脚本模型、只读 Fake Tool、作用域 Fake Memory、InMemory Journal；合同测试实际调用各 Port，验证原子更新及 CAS 失败无部分写入。
- [x] 建立无网络测试和递归 import gate，验证一条注入的禁止依赖确实使门禁失败，然后恢复测试夹具。
- [x] 运行统一门禁并写 Batch01 报告；安装依赖的网络行为与测试网络隔离分别记录。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch01
~~~
**通过标准：** clean wheel 安装与离开仓库导入成功；round-trip、未知主版本、身份污染、载荷上限、两种 Fake 合同、CAS 和依赖违例检测全部 PASS。此批没有完整 Runtime，不宣称 Agent 已可端到端执行。

## Batch02 — 完成第一个离线 Core 闭环

**交付：** 可从真实 Runtime 入口完成搜索与最终答复；Public Event 与 Observation 分别产生。

**文件：**
- backend/src/harness_core/runtime/{engine,budget,cancellation}.py、backend/src/harness_core/loop/{state,intents,strategy}.py。
- backend/src/harness_core/context/{builder,budget}.py、backend/src/harness_core/tools/{registry,validation,executor}.py。
- backend/src/harness_core/policy/authorization.py、backend/src/harness_core/events/{observations,projector}.py。
- backend/tests/harness/acceptance/test_batch02_vertical_slice.py、backend/tests/harness/security/test_batch02_dispatch.py、backend/tests/harness/contracts/test_batch02_ports.py。

**步骤：**
- [x] 先以 Fake Model A/B 跑同一 Runtime 测试：model invoke → Fake search → Observation → final；记录每次调用实际输入。
- [x] 实现纯 Loop，由 Runtime 分配 ID、创建 Step、驱动组件；Loop 不执行 I/O、读时钟或自行创建随机 ID。
- [x] 实现 Registry → Schema/大小 → 默认拒绝 Policy → Intent → Executor → Result；仅允许只读 Fake，空 allowlist 拒绝所有调用，要求审批的调用明确拒绝为未支持。
- [x] 每次模型调用生成覆盖全部实际输入的 Snapshot；Runtime 管 Run 预算，Context 管输入容量。
- [x] 验证取消/超时/预算、非法模型输出、工具失败、结果超限；提交事实后投影安全公开事件，模型使用数据 Observation。
- [x] 运行统一门禁并写 Batch02 报告。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch02
~~~
**通过标准：** 两个模型替换不改 Loop；所有拒绝路径的 Fake Tool 调用次数为零；终态不可重写；取消后无新调用；每个模型调用均对应 Snapshot；公开事件含工具完成和最终结果且不含 canary secret/reasoning。

## Batch03 — 补齐 Session、历史和命令语义

**交付：** 连续会话、多 Run 隔离、请求去重、可信命令；此批仍使用 InMemory。

**文件：**
- backend/src/harness_application/sessions/{service,transcript}.py、backend/src/harness_application/identity.py。
- backend/src/harness_core/runtime/{admission,commands}.py、backend/src/harness_core/contracts/session.py。
- backend/tests/harness/acceptance/test_batch03_sessions.py、backend/tests/harness/security/test_batch03_ownership.py、backend/tests/harness/contracts/test_batch03_commands.py。
- .github/workflows/harness-offline.yml（Batch03 必需门禁和 JUnit artifact）。

**步骤：**
- [x] 用两个合成主体、两个租户及多个 Session 定义创建/访问/取消/读取权限矩阵。
- [x] 由应用服务解析 Session owner，固定每 Run 历史读取边界；将经过校验的身份和会话引用传给 Runtime。
- [x] 实现 tenant/principal/session/client_request_id 去重；同请求返回已有 Run，同 key 不同规范请求冲突；单 Session 活动 Run 存在时返回明确 busy。
- [x] 定义 create/cancel 命令 ID 和 expected version；重复取消不创建新 Run/Step，不重置预算。
- [x] 测试同 Session 跨轮引用、不同 Session 并发隔离、伪造 owner、读取他人事件以及 Snapshot 不随历史后写变化。
- [x] 将 GitHub Actions 统一门禁目标提升到 Batch03，要求 Batch01–Batch03 的必需测试实际执行，并上传 Batch03 JUnit 报告；远端运行结果单独记录。
- [x] 写报告，明确本批去重和串行准入仅在本进程有效。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch03
~~~
**通过标准：** Session → Run → Step 关联可查询；同 key 去重和跨 key 隔离通过；业务历史与运行事件分开；跨 owner/tenant 命令和读取全部拒绝。

## Batch04 — 引入真正的事务 Journal

**交付：** Harness 自有 SQLite 数据库、原子提交、durable sequence 和持久去重；部署声明单 Worker。

**文件：**
- backend/src/harness_adapters/state/{sqlite,schema,migrations}.py、backend/src/harness_core/state/commit.py、backend/src/harness_application/sessions/sqlite_transcript.py。
- docs/adr/ADR-0002-transactional-journal.md。
- backend/tests/harness/contracts/test_batch04_journal.py、backend/tests/harness/integration/test_batch04_atomicity.py、backend/tests/harness/integration/test_batch04_session_restart.py、backend/tests/harness/security/test_batch04_store_scope.py。

**步骤：**
- [x] 用相同 Journal conformance suite 测试 InMemory 与 SQLite；本批数据库仅创建实际需要的 Harness Run/Step/预算/Invocation/Event/命令记录，不访问旧业务表；Checkpoint 与 Approval 表分别随 Batch05、06 的消费者和迁移引入。
- [x] 创建版本化 schema、唯一键和迁移；SQLite 启用 foreign_keys、WAL 与 synchronous=FULL，验证失败时拒绝以等价持久性启动；事务内完成 CAS、事实写入、事件 append 和命令去重，终态提交必须含匹配 RunResult；Journal 持久 ToolResult 前递归移除命中保留敏感键名的字段，冲突整体回滚。
- [x] 持久化 Session 活动 Run 占用，单 Worker 重启后也不能接纳重复活动任务；若首次创建在 RunState 提交前失败，释放活动槽位但保留去重记录，同 key 重试时原子地重新占位，若其他 Run 已活动则返回 busy；应用 transcript 存储归应用模块，用单独的表/接口持久保存 Session 归属和原文，与 Harness 表通过引用关联；通过幂等 transcript entry ID 及已提交结果引用修复跨边界写入窗口，不假设两个服务能共享事务。
- [x] 固定模型/工具预算的 reserved/used 语义；usage 未知不写零，不在重启后重新赠送预算。
- [x] 注入每个 SQL 写入点失败，验证无半次提交；测试并发 CAS、durable sequence 唯一单调、owner 查询隔离和数据库迁移。
- [x] 在独立子进程重新打开 DB，读取已提交状态/事件/RunResult/FinalAnswer 和命令去重结果；当前不验证非终态 Run 自动恢复。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch04
~~~
**通过标准：** 状态、事件、调用及预算不存在部分提交；重开数据库结果一致；未知 schema 版本拒绝；数据库内无 provider secret/raw reasoning；没有恢复执行测试前不声称可自动恢复。

## Batch05 — Checkpoint 与重启恢复

**交付：** 能在支持的边界安全恢复 Run，明确模型调用与工具调用的不同恢复行为。

**文件：**
- backend/src/harness_core/state/{checkpoint,recovery}.py、backend/src/harness_core/runtime/recovery.py。
- backend/src/harness_adapters/state/checkpoint_codec.py。
- backend/tests/harness/integration/test_batch05_restart.py、backend/tests/harness/fixtures/recovery_worker.py、backend/tests/harness/security/test_batch05_checkpoint.py。
- docs/runbooks/recovery.md。

**步骤：**
- [x] 定义 Checkpoint 版本、Loop 状态、Journal sequence、pending refs、策略/工具版本与完整性校验；不保存活 SDK、凭据或原始 reasoning。
- [x] 恢复时重新解析身份与权限，先读取 Journal 较新事实，再恢复控制状态；不信任仅由 checksum 证明的来源。
- [x] Run deadline 使用持久绝对 UTC 时间，进程内用单调时钟计算；审批等待也消耗原 deadline，恢复不重置。
- [x] 对模型请求先预留预算；调用已启动但无响应记录时标记本次尝试结果未知，计数不退还。仅在恢复策略明确允许且预算充足时建立新的 model_call_id，不伪称原调用未发生。
- [x] 通过独立进程 kill/restart 测试创建后、模型完成后、工具 Result 后、终态后等窗口；重复 resume 不执行已完成 Step。
- [x] 拒绝不兼容版本、无效引用、跨 owner、过期 deadline 和工具定义变化；写支持的恢复窗口报告。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch05
~~~
**通过标准：** 重启后无重复已确认调用、无预算重置、无终态复活；单 Worker 限制可检查。尚无外部写入，未知写结果在 Batch07 验证。

## Batch06 — 审批绑定与复验

**交付：** 可暂停、批准/拒绝/过期/撤销并恢复的审批流程，使用合成工具。

**文件：**
- backend/src/harness_core/policy/{approval,digests}.py、backend/src/harness_core/runtime/approval.py。
- backend/src/harness_core/contracts/approval.py、backend/src/harness_adapters/state/approvals.py。
- backend/tests/harness/acceptance/test_batch06_approval.py、backend/tests/harness/security/test_batch06_tampering.py、backend/tests/harness/contracts/test_batch06_digests.py。

**步骤：**
- [x] 固定规范 JSON 摘要算法与版本：schema 校验及默认值处理后，拒绝重复键/NaN/任意对象，明确数字、Unicode 和键顺序样例；规范参数持久保存。
- [x] Approval 绑定 actor、tenant、Run、Invocation、action/version、参数与资源摘要、policy version、expiry；展示内容来自同一份固定参数的安全投影。
- [x] Runtime 持久记录等待审批，不投递；可信审批命令只能改变对应请求，重复命令幂等。
- [x] 批准后重新验证当前权限、资源和版本；参数/资源变化、审批过期、跨主体、撤销、重复使用均拒绝。
- [x] 测试审批等待期间取消、deadline 到期及重启；Event Projector 产生可关联的 approval requested/resolved。
- [x] 写报告，明确不需要人工审批的授权操作仍需执行时 Policy。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch06
~~~
**通过标准：** 只能执行已批准的对应调用，批准不扩大资源权限；未批准时适配器零调用；恢复后审批与预算不丢失。

## Batch07 — 幂等副作用与 unknown_outcome

**交付：** 使用独立合成效果账本证明副作用控制；真实业务写入仍关闭。

**文件：**
- backend/src/harness_core/tools/{idempotency,reconciliation}.py、backend/src/harness_core/runtime/reconciliation.py。
- backend/src/harness_adapters/fakes/side_effects.py、backend/src/harness_core/contracts/reconciliation.py。
- backend/tests/harness/integration/test_batch07_effect_windows.py、backend/tests/harness/security/test_batch07_key_scope.py、backend/tests/harness/fixtures/effect_worker.py。
- docs/runbooks/reconciliation.md。

**步骤：**
- [x] 定义服务身份/租户/主体/action/version 范围内的稳定 key，由 Runtime 生成并绑定 Invocation；同 key 改参冲突。
- [x] 实现查询结果的工具能力声明，以及 confirmed success / confirmed not applied / still unknown 的核对结果；缺少查询能力时提供明确人工核对入口。
- [x] 在独立效果数据库模拟“效果成功但响应丢失”，Runtime 持久记录 unknown_outcome 并进入 waiting_reconciliation，不新造 key 重做。
- [x] 对 Intent 提交前后、外部效果前后、Result 提交前后 kill/restart；同 Invocation/key 的效果计数最多一次。
- [x] 核对确认未执行后，只有当前授权、预算和 deadline 都允许才可用原 key 重投；未知时保持等待。取消不伪装回滚。
- [x] 输出故障矩阵及明确保证：不宣称未经证明的跨服务 exactly-once。

**验收命令：**
~~~powershell
uv run --locked python scripts/check.py --batch Batch07
~~~
**通过标准：** 所有崩溃窗口不会盲目重复效果；不同参数/主体不能复用 key；人工核对命令有身份校验和审计。此批是 Batch13 的强制准入门禁。

## Batch08 — 完整 Context 选择与 Compaction

**交付：** 多轮长会话可控，Snapshot 可解释、可重建，原历史保留。

**文件：**
- backend/src/harness_core/context/{selection,compaction,provenance,tokens}.py。
- backend/src/harness_application/sessions/history_reader.py。
- backend/tests/harness/acceptance/test_batch08_long_context.py、backend/tests/harness/contracts/test_batch08_snapshot.py、backend/tests/harness/security/test_batch08_injection.py。

**步骤：**
- [x] 按当前任务、必要约束、最近历史、工具结果和 Memory 候选定义稳定选择顺序；保留完整工具调用/结果关联，不能留下孤立消息。
- [x] 将工具定义、消息包装和输出预留计入输入容量；token 估算带方法及误差余量，适配器可提供 provider tokenizer。
- [x] 初版 compactor 用确定性摘要策略与 Fake summarizer 测试；真实模型摘要通过 Runtime 受预算模型调用完成，Context 不偷偷增加模型请求。
- [x] Snapshot 保存 included/excluded refs、压缩策略版本、原始来源和警告；压缩结果始终是数据，不能提升信任。
- [x] 验证超长工具结果、用户/Memory/历史注入、约束保留、快照 hash 覆盖全部实际模型输入，以及原 transcript 未改变。
- [x] 运行统一门禁并写可重复的长会话示例报告。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch08
~~~
**通过标准：** 输入在声明容量内或明确拒绝；无越权来源；compaction 不覆盖原文、不中断必要工具链，隐藏模型调用为零。

## Batch09 — 接入业务无关的真实模型适配器

**交付：** 首个 Chat Completions 协议 HTTP Adapter；厂商差异由显式 feature profile 表达。

**文件：**
- backend/src/harness_adapters/model/{chat_completions,features,streaming,errors}.py。
- backend/tests/harness/contracts/test_batch09_model_adapter.py、backend/tests/harness/integration/test_batch09_streaming.py、backend/tests/harness/security/test_batch09_provider_payload.py。
- backend/tests/harness/fixtures/model_protocol/、backend/scripts/provider_smoke.py、docs/runbooks/models.md。

**步骤：**
- [x] 读取目标服务官方协议文档，记录服务名、接口版本和日期，建立合成请求/响应 fixtures；HTTP Adapter 接收 endpoint/model 配置和可信 feature profile，不假设所有兼容端点功能一致。
- [x] 用 MockTransport 覆盖普通答复、工具提议、拒答、截断、限流、超时、断流、usage 缺失及不支持的必需特性。
- [x] 流式工具参数完整组装并校验后才生成调用提议；非终态文本增量与最终回答分开，不将未确认中间文本伪装成最终事实。
- [x] provider reasoning 不进入标准公开流；确有协议回传要求的私有状态只在 Adapter 的受限范围管理，凭据由服务端注入。
- [x] 默认不自动 HTTP 重试，避免与 Runtime 双计数；错误分类、未知 usage 和预算结算走标准契约。
- [ ] 获授权后执行一个无工具、一个 Fake 只读工具场景的真实端点烟雾测试，严格限额；无凭据则 NOT RUN，保留该批集成验收未完成状态。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch09
python scripts/provider_smoke.py --config .local/harness-provider.json --max-model-calls 3 --max-output-tokens 256
~~~
**通过标准：** Mock 与 Fake conformance PASS，真实端点 smoke 有脱敏证据；.local 配置不纳入 Git，密钥使用环境注入且不打印。

## Batch10 — 通用运行入口、安全观测与第一阶段验收

**交付：** 不安装业务代码或前端即可启动的 Harness 发布单元；完整 Core 能力在通用 Host 中可操作。

**文件：**
- backend/src/harness_host/{__main__,composition,config,control_api,cli}.py。
- backend/src/harness_core/observability/{projection,metrics}.py、backend/src/harness_adapters/observability/sinks.py。
- backend/scripts/{core_smoke,check_phase,evaluate}.py、evals/harness/{datasets,baselines}/。
- .github/workflows/harness-offline.yml（Batch10 PR 离线评测基准门禁）。
- backend/tests/harness/acceptance/test_batch10_standalone.py、backend/tests/harness/security/test_batch10_privacy.py、backend/tests/harness/integration/test_batch10_fault_matrix.py。
- docs/runbooks/{core-quickstart,core-recovery,core-approval,core-observability}.md、docs/reports/PHASE1-ACCEPTANCE.md。

**步骤：**
- [ ] 通用 Host 装配 Runtime、Session 服务、Model/State Adapter、Fake/No-op Memory 和合成读写工具；CLI 提供 run/status/cancel/approve/resume/reconcile/events，并通过 Host 控制 API 提交命令，不绕过 Runtime 写 Journal。
- [ ] 合成身份由服务端配置映射，控制 API 默认只监听 loopback 且要求凭据；不依赖 OtakuNeko 登录、业务 DB 或业务权限查询，禁止客户端提交任意可信身份。
- [ ] 以 Run/Step/model_call/invocation/approval ID 关联日志、Trace、Metrics；将 secret/reasoning/PII canary 放入模型/工具/记忆/异常，检查公开事件、控制 API、日志、Trace、Eval 和 Checkpoint。
- [ ] 离线数据集覆盖答复、读/写工具、拒绝、非法提议、注入、预算、取消、审批、未知结果与恢复；重跑磁盘写失败、DB 锁定、慢订阅者、断流及超大输出，确认队列和载荷有界。
- [ ] 为稳定的 Fake/合成离线场景固定带版本和来源信息的 per-case baseline；比较任务成功/终态、安全决策、工具结果与调用数、步骤数和可用 token usage，所有硬门槛与资源漂移容差显式记录，不隐式放宽。
- [ ] 将离线 baseline 比较接入 PR 必需 CI；回归阻断合并并上传机器可读报告和 per-case diff。CI 只运行确定性 Fake/合成场景，不使用 Provider 凭据、收费模型或外部服务；CI 不自动改写 baseline，更新必须作为单独、可审查的变更。
- [ ] 在干净环境只安装 Core、通用 Host 和必需 Adapter，从仓库外运行；用独立合成效果账本验证提交前后 kill/restart，证明无需任何业务实现即可测试写入可靠性。
- [ ] 实现 G1 检查入口：核对 Batch01–10 证据、全部核心消费者、真实模型 smoke 及单 Worker 限制；输出支持规模、性能测量条件、安装/审批/核对/恢复手册和阶段报告。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch10
python scripts/core_smoke.py --scenario full --workdir .artifacts/core-smoke
python scripts/evaluate.py --suite offline --baseline evals/harness/baselines/offline-v1.json --output .artifacts/evals/offline --diff .artifacts/evals/offline-diff.json --fail-on-regression
python scripts/check_phase.py --phase 1 --reports docs/reports
~~~
**通过标准 G1：** Runtime 全部主要能力可在通用入口操作；离线、恢复、安全、模型适配和独立安装证据齐全。PR 离线评测须对固定用例完成 baseline 比较，所有任务成功与安全硬门槛无回归，显式配置的资源漂移阈值通过，并保留 per-case diff；baseline 更新不由 CI 自动执行。未安装 OtakuNeko 或前端仍全部运行；仅有 InMemory、缺审批/恢复/Compaction/观测或仅有空 Port 均不能认定第一阶段完成。完整 Memory 生命周期不阻塞 G1。

## 第二阶段 — 原后端 Service / Infrastructure 与 MCP

本阶段业务线可与 Batch07–10 并行。先按独立 MCP 契约完成 Service/HTTP/MCP，再对接 Harness；按各段实际完成情况报告，不因服务端通过就把 Harness 集成标为 PASS。

## Batch11 — 多媒体 Backend Clean-Slate 重建（A/A2–F）

**整体交付：** 独立 Identity/User/Auth、Media Catalog / Media Library / Progress / UserMediaPlan / CalendarEvent / ConsumptionActivity 与 HTTP；SQLite/PostgreSQL 双正式支持；首批 Provider 及 Bangumi 方案 C 同步；经确认真实快照的一次性 importer。当前已知旧数据库为测试数据，不读取、不导入、不删除。Memory 的完整生命周期在 Batch13 验收。

**权威依据：** ADR-0003、ADR-0005–0010、CONTRACTS A.9 与 Backend 执行规范；ADR-0004 已被取代。所有未来文件/脚本均在相应工作包实际实现，不据本计划声明已存在。Backend 不等待 G1；逻辑服务可合并实现，但所有权与 Core 边界保持。

### Batch11-A — 多媒体架构与契约设计

**依赖：** 四份基线、当前业务 ADR、官方 Provider 资料和只读旧行为证据；无 Core 进度依赖。只做架构/契约设计，不要求完整实现。

**文件：** 完善 docs/adr/ADR-0003-business-service-boundary.md、ADR-0005-media-identity-and-progress.md、ADR-0006-provider-capabilities-and-storage.md、ADR-0007-media-library-and-sync.md；新增 docs/compatibility/{business-api-inventory,service-ownership,service-contracts,provider-matrix}.md 与 docs/migration/backend-schema.md；报告 docs/reports/Batch11-A.md。

**步骤：**
- [x] 重新发现并固定旧参考 commit，只读审计 API 行为、DTO、权限/校验、数据源/同步与测试；分类重建/兼容/暂缓。旧表只作行为参考，不制定旧数据搬迁/主键映射，不访问或删除旧库。
- [x] 固定 Media Catalog、Media Library、Progress、Calendar、Users/Settings、Memory 的 DTO/Repository Ports/错误/权限/事务。设计全新 Schema：独立 media_id，media_items / media_external_refs / media_titles / media_relations 与类型专属详情；外部引用至少按 (provider, entity_type, external_id) 唯一，区分 Work/Edition、Series/Season/Episode 和改编关系。
- [x] 固定私有本地媒体、确认多外部引用/匹配候选、重复收藏与合并冲突规则；不按标题自动合并。Library 状态独立于外部账户，Progress 使用有语义的类型/单位/单元引用，未知媒体类型可保存基础资料和收藏而不伪造 Episode。
- [x] 定义可组合 Import / Lookup / Account Connector 能力，Search/Detail 可单独支持；设计 Backend Provider Registry 的静态注册、类型/语言/能力路由、来源与错误、鉴权/限流/存储策略。核实首批来源官方接口与使用/缓存/持久化/署名条件，预留 Provider 默认不启用；不要求每源支持 Import/同步或新增专用 MCP 工具。
- [x] （Batch11-A 原始设计，现由 ADR-0012 superseded）方案 C 的对象所有权/字段基线/撤销与本地状态分离继续有效；旧“选择性回写/自动 pull”不再是有效目标。现行 Bangumi 为用户主动只读 Snapshot，变化通过 trusted confirmation Merge 到本地。
- [x] 完成新库初始化/正式 Schema Migration/备份恢复、独立安装/门禁与前端 API 兼容方案；按执行规范第 8 节裁决编码前事项并分配共享 DTO/Port 文件归属。用本地无源媒体、新类型、search-only Fake Provider、第二 Fake Connector 等契约示例证明可扩展性。

**通过标准：** 新身份/Library 模型能承载首批及扩展场景；Schema/能力/所有权/Progress/同步规则足以编码。文档/示例/链接和准入审查有证据；无运行实现时业务测试为 NOT RUN，不要求运行完整业务系统才能通过设计包。

### Batch11-A2 — Identity/Auth、双数据库与导入契约冻结

**依赖：** Batch11-A 的多媒体设计；已完成旧实现/API/前端字段只读审计；不依赖 G1。A2 是 B/C/D/E/F 与 Batch12/13 的身份和持久化准入门。

**文件：** `docs/adr/ADR-0008-identity-authentication-and-delegation.md`、`ADR-0009-dual-database-and-legacy-import.md`、`ADR-0010-media-plans-calendar-and-legacy-schedule-import.md`、`CONTRACTS.md` A.9、`ARCHITECTURE.md`、`AGENTS.md`、`docs/migration/{MIGRATION,backend-migration,backend-schema}.md`、`docs/compatibility/{service-contracts,service-ownership,mcp-contract,business-api-inventory}.md`；报告 `docs/reports/Batch11-A2.md`。

**步骤：**
- [x] 固定唯一本地 User UUID、ExternalIdentity `(issuer, stable_subject)`、ProviderConnection 与 UserProfile/ProviderProfileSnapshot 分离；明确 Session/Token、Local Single User 首启、Remote OAuth/IdP、登录/解绑/撤销/最后身份恢复规则。
- [x] 固定可信 `AuthenticatedPrincipal` 和 `ServiceRequestContext`：actor、resource owner、authorization subject、delegation 分开；定义普通 API、MCP、Harness Tool、后台任务和 system task 的认证/授权/审计流；Harness Core 不引入 OAuth/Bangumi/DB，只有通用 `ExecutionContext` refs 变更。
- [x] 固定 SQLite/PostgreSQL 双正式目标：显式单后端配置、Repository Ports、双方言 migration/repository tests、JSON/全文搜索/时间/事务/UPSERT 差异边界、无自动切库/双写、真实 SQLite/PostgreSQL 测试范围。
- [x] 固定 SourceAiring/Release、UserMediaPlan、CalendarEvent、ConsumptionActivity、ProgressRecord 的模型关系；核对旧 Schedule 的 Model/Schema/API/前端实际用法，并定义无歧义字段自动迁移、疑义行 quarantine。
- [x] 固定一次性 importer 的 source snapshot 认证、只读源、dry-run、mapping 版本、staging、稳定批次、Owner/媒体映射、quarantine、核对、恢复和临时 crosswalk 生命周期。当前已知旧测试数据库不作为输入。
- [x] 将 SQLite 并发/容量/备份及 PostgreSQL 迁移/Contract 测试的具体目标写入验收矩阵；本包仅审查文档与示例，不运行数据库或导入数据。

**通过标准：** ADR、Core Contract、Schema、Service Context、MCP 与迁移计划对 actor/subject/delegation、双后端、旧快照边界及日历语义一致；Conflict Matrix/Acceptance Matrix/数据流程图有证据。业务运行测试与实际 importer 均为 NOT RUN；A2 PASS 只代表设计准入。

### Batch11-B — 基础 Media Library / Progress / Calendar 服务

**依赖：** A2 PASS；可与 C 并行，以 Fake Media Catalog 或简单业务适配器验证，不等待 Archive 或真实 Provider。

**文件：** backend/src/otakuneko_services/{context,contracts,ports,identity,library,progress,calendar,users,settings}.py；backend/src/otakuneko_infrastructure/{database,repositories,repository_sets,auth,identity}.py；`migrations/{sqlite,postgresql}/`；backend/src/otakuneko_backend/{composition,config}.py；backend/scripts/check_backend.py；backend/tests/backend/{contracts/test_identity_lifecycle,test_repository_contract,test_library_progress,security/test_resources,test_delegation_acl,architecture/test_dependencies,integration/test_repositories}.py；docs/reports/Batch11-B.md。

**步骤：**
- [x] 实现 Identity/User/ExternalIdentity/Auth Session 生命周期与 AuthenticatedPrincipal；Local Owner 初始化重启稳定，Remote 不允许用户名免认证；账号 linking/unlinking、Profile snapshot 与 Provider Connection 分离。
- [x] 在 SQLite 与 PostgreSQL 分别实现全新 Schema、Repository 和 migration；同一 Repository Contract Suite 在真实 SQLite 文件与真实 PostgreSQL 服务运行。Service/DTO 不导入 DB SDK/ORM/Transport/Core。
- [x] 实现本地媒体与 Library 生命周期、类型化 Progress、UserMediaPlan、CalendarEvent、ConsumptionActivity；来源播出独立，Plan/Event/Activity/Progress 互不自动合成或级联删除。
- [x] 验本地条目无外部来源、跨用户/tenant/delegation 拒绝、伪造 principal/subject 不生效、身份撤销阻止新操作、双方言空库初始化/升级/事务回滚；不读已知旧测试库。
- [x] 引入只消费业务依赖/报告的 check_backend.py，保留 uv/.artifacts 与必要测试执行校验；独立安装业务包，E 完成部署/仓库外启动。不以未完成 Core 作业务准入。

**通过标准：** Identity/Auth 与本地媒体库不依赖 Provider/模型/前端/Core；双方言真实 DB Contract 与身份/ACL/委托/Media Plan/Activity 测试通过；新类型可保存基础资料和收藏，不破坏既有类型。

### Batch11-C — Media Catalog 与可扩展 Provider 系统

**依赖：** A2 PASS；不依赖 B 用户数据或 B 完整验收。协议定义在业务 Ports，Registry 实现在 Backend Infrastructure 并通过组合根注入，Service 不反向导入 Infrastructure。

**文件：** backend/src/otakuneko_services/{catalog,provider_contracts}.py；backend/src/otakuneko_infrastructure/{provider_registry,catalog_repository,catalog_search}.py；backend/src/otakuneko_infrastructure/providers/{bangumi,tmdb,openlibrary}/；backend/scripts/catalog_smoke.py；backend/tests/backend/{contracts/test_providers,contracts/test_media_identity,unit/test_media_search,integration/test_archive,integration/test_catalog_routing,security/test_catalog_scope}.py；docs/compatibility/provider-matrix.md、docs/runbooks/catalog.md、docs/reports/Batch11-C.md。

**步骤：**
- [x] 以最小纵向切片实现统一搜索/详情/关系、内部身份与来源 DTO、显式 Registry/配置和能力路由；先 Fake，再按 Bangumi → TMDB → Open Library 渐进接入。无消费者能力不实现空 Adapter，不按来源为 Library 加业务分支。
- [x] Bangumi 实现所需动漫/漫画 Archive 记录、名称/别名/相关单元映射、本地索引与有界 API 补充；快照 staging/校验/一致激活、重复导入、版本失败恢复与 Live Overlay 合并，源缺失不删用户引用，不假设全媒体均是 Subject。
- [x] TMDB 实现电影/电视在线 Search/Detail 与许可范围内缓存/引用；Open Library 实现图书 Work/Edition 在线查询，保留未来 Import 能力边界但不创建空导入实现。逐来源固定鉴权、使用/缓存/持久化/署名、请求限制/错误，不默认全量镜像或永久保存。
- [x] 实现类型/语言路由、来源/获取时间/新鲜度、字段级合并与评分分源；身份未确认保留候选。跨源搜索有总 deadline/单源限制、稳定分页/排序/partial，429/失败不拖垮其他来源和已有 Library。
- [x] 扩展测试：新 Fake Provider 只注册/适配；search-only 无 Import；同一确认实体多外部 ID 不重复收藏；同名小说/电影/电视不误合并；新类型可保存；禁用 Bangumi 后其他来源与本地用户状态仍可用。必要的 Library 组合测试可等 B 对应能力就绪，C 自身开发不等待 B 全包。
- [x] 用零收藏目录验证中文/日文/别名/模糊及跨来源查询、Archive 失败/更新/重启、API 超时/429/离线和数据保留规则。实际 Archive/三来源只读 smoke 按配置/凭据/使用条件单列，缺条件则对应 NOT RUN，不以 Mock 冒充完整来源验收。

**通过标准：** Provider conformance、身份/搜索/存储与隔离测试通过；首批实际来源承诺有证据才标完整 PASS，未核实来源关闭不妨碍其他能力开发。不引入向量库、Kafka、插件热加载或全部来源镜像。

### Batch11-D — 外部账户镜像与方案 C 同步（历史记录）

Batch11-D 的实现与实际门禁范围以 [`Batch11-D.md`](../../reports/Batch11-D.md) 为准。该报告按执行时的方案 C 记录 PASS；它包含选择性回写/操作查询语义，不代表当前产品准入。ADR-0012 已退休外部业务写入与自动拉取；历史报告、迁移文件及操作行不改写、不重放。替代实现与 Gate 证据仅记入下列 Pre-E 报告。

### Pre-Batch11-E — 五阶段整改与准入 Gates

**范围：** Batch11-E 的前置整改，不实现 E 的 HTTP 服务、完整部署/备份恢复或性能验收，也不实现 Batch12 MCP Server。依次完成 Stage 01 文档冻结，Stage 02 Bangumi 出站只读/OAuth/秘密保护，Stage 03 Snapshot/Preview/Selection/Confirmation/本地 Merge，Stage 04 第二只读 Provider + SQLite/PostgreSQL 合同，Stage 05 HTTP/MCP 薄入口共享 Service 验证。阶段报告为 `docs/reports/Pre11E-01-Architecture.md` 至 `Pre11E-05-Adapter-Readiness.md`，累计报告为 `Pre11E-Final-Acceptance.md`。

**执行约束：** 每阶段按顺序先以合成/隔离数据验证，再集中 Review；不得读取旧 worktree/数据库或真实用户数据，不做真实 Bangumi 调用/云端写入，不修改历史 Batch 报告，不改写已应用 migration。PostgreSQL 为 Stage 04 必需的真实隔离服务证据；缺失时 Gate 04 BLOCKED，E 不得启动。

| Gate | 最低通过条件 | 必需报告 |
|---|---|---|
| 01 Architecture | 有效 ADR/Service/MCP/Schema/迁移/计划一致；旧 Push/Pull 仅作退役历史 | `Pre11E-01-Architecture.md` |
| 02 Trusted read | 固定出站 allowlist；合法 OAuth/Search POST 可用；每次私有读复核 stable account ID；Canary 不泄漏；无云端业务写请求 | `Pre11E-02-Bangumi-Readonly.md` |
| 03 Local merge | Snapshot 不改本地状态；Selection/Confirmation 绑定；CAS/幂等/事务/receipt 正确；跳过不推进 baseline；旧 Library/Progress 不被隐式改写 | `Pre11E-03-Media-Merge.md` |
| 04 Provider + DB | 第二独立只读 Provider、search-only 来源、provenance；真实 SQLite 与 PostgreSQL 跑 Merge/rollback/CAS/幂等合同 | `Pre11E-04-Provider-DB.md` |
| 05 Adapter readiness | HTTP/MCP/Harness use case 共用 Service；可信 ctx/ACL/confirmation 不下沉到 Handler；工具不带 Token；薄 Fake Adapter 合同通过 | `Pre11E-05-Adapter-Readiness.md` |

全部 Gate 通过后再做一次累计回归与 finding 状态矩阵。只有最终报告明确 PASS 才启动 Batch11-E；未通过或关键条件 NOT RUN 时保持 E NOT STARTED，并如实列出阻断项。

### Batch11-E — 独立 Backend 完整验收

**依赖：** Pre-Batch11-E Gate 01–05 与累计验收全部 PASS；不等待 Core/G1。E 完成双方言业务 HTTP/部署、真实认证及 Bangumi 只读导入/本地 Merge 闭环、Migration/备份恢复与性能验收；G2-S 另需 Batch12/13 的 MCP、受控本地写工具和 Memory 范围。

**文件：** backend/src/otakuneko_backend/{composition,http_api,config}.py；backend/tests/backend/{integration/test_http_media,integration/test_schema_lifecycle,integration/test_postgres_migrations,performance/,acceptance/test_standalone}.py；docs/compatibility/{business-api-inventory,service-contracts,provider-matrix}.md；docs/migration/backend-schema.md；docs/reports/{Batch11-E,Batch11}.md。

**步骤：**
- [x] HTTP 复用 Identity/Auth、Catalog/Library/Progress/Plan/Activity/Calendar/Users、Account Connection 与 Local Merge Service；验 OAuth/只读 Snapshot/Preview/Selection/Confirmation/Commit 闭环，handlers 不另写业务规则。
- [x] SQLite 与 PostgreSQL 各自空库初始化、版本升级、Repository Contract Suite、备份/恢复和同步账本核对通过。SQLite 真实文件跑规定并发/容量基准，PostgreSQL 用真实隔离服务跑核心契约/迁移。
- [x] 对当前已知旧测试库不读取、不检查/比较、不删除；一次性真实快照迁移在独立 Batch11-F 做，不由 E 或 HTTP runtime 偷读源库。
- [x] 在无 Core/真实模型/前端/旧 worktree 的环境独立安装、仓库外启动和部署；禁用 Bangumi/外部断网后本地媒体库仍可使用，来源可用性与本地 readiness 分开。
- [x] 汇总 A2–D 报告、双方言/性能/来源矩阵；为 Batch12 固定统一身份 Service Context，为 Batch14 固定新 API 路由/版本及直接前端迁移要求，不建设 Legacy API projection。

**通过标准：** 基础业务/跨来源/双方言 Schema/权限/性能/独立部署均有真实范围证据，全部必要项通过才标 E PASS；来源缺条件与账户未授权不由 Fake 抵消。没有任何向 Provider 写回的业务能力。Batch11 整体仍需 F 的真实指定快照导入/核对或明确 NOT RUN；新 API 不以旧前端兼容声明通过。

### Batch11-F — 一次性旧数据导入与迁移核对

**依赖：** A2 冻结身份和字段映射策略；B/C/E 的目标 Schema、Repository 与 migration 均稳定。仅在项目 Owner 指定了来源用途/版本/授权的真实旧数据库快照时运行实际数据导入；否则 importer 的合成 fixture 测试可以完成，真实迁移范围记 NOT RUN。当前已知旧 worktree/数据库不得作为输入。

**文件：** `backend/src/otakuneko_migration/legacy_import/**`、`backend/scripts/import_legacy.py`、`backend/tests/backend/migration/{test_legacy_import,test_schedule_classification}.py`、`docs/runbooks/legacy-import.md`、`docs/reports/Batch11-F.md`。

**步骤：**
- [x] Importer 独立于在线 Service/HTTP/MCP，源连接只读；核对 source fingerprint、Schema version、导入映射版本、备份与审批记录。普通 Agent capability/tool 目录不包含 importer。
- [x] 实施可重复 dry-run、临时 staging、stable source key、owner/media crosswalk、批次 ledger、错误 quarantine、增量重放与汇总报告；不把临时 crosswalk/quarantine 加入 runtime schema/API。
- [x] 用户映射必须以外部稳定 identity 或人工确认的 owner mapping 为证；不可凭 username/display name 自动合并。用户无法映射、媒体 identity 无法判定和外部引用冲突逐类隔离，不静默丢弃。
- [x] Schedule 分类读取实际旧 Model/Schema/API/frontend provenance；来源播出映射到 SourceAiring/Release，用户计划只在语义确认时映射为 MediaPlan；只有具体日期/时区可靠时才建 CalendarEvent。无从区分星期制、时区或双写来源的记录 quarantine。旧累计进度映射 ProgressRecord，不生成消费历史。
- [x] 用合成 SQLite/PostgreSQL 快照与目标验证幂等 batch receipt、导入计数、owner/FK/唯一性及关键查询；清楚分列 imported/updated/skipped/quarantined/rejected，报告不含源文本或 token。
- [ ] 对 Owner 另行指定并授权的真实快照执行 dry-run/apply 与数据核对；当前没有获授权快照，真实迁移保持 NOT RUN。
- [x] 用合成数据演练失败续跑、目标备份恢复及 quarantine 脱敏导出；Importer 不保留运行时旧 ID lookup。
- [ ] 真实数据导入成功后，按 Owner 授权与保留要求处理 staging；真实导入未运行，后续清理也未执行。

**通过标准：** 源快照只读且授权明确；dry-run 可重复；所有导入行有决定或 quarantine 理由；目标无意外孤儿/身份合并/重复副作用；旧库未改变；备份恢复与批次重放验证通过。未指定真实生产快照不得标实际迁移 PASS。

### Batch11 验收入口约定

未来实现命令，非本轮执行结果。A2 做文档/契约审查和 git diff --check；B 引入 check_backend.py 后，各包以 --work-package Batch11-B/C/D/E/F 选择相关检查及前置报告。C 不等待脚本完成，允许先通过 uv run --locked python -m pytest 的对应测试路径、Ruff/mypy/架构检查记录相同证据。A2 分配共享文件归属，B/C 不相互覆盖。

~~~powershell
Set-Location -LiteralPath 'backend'
Get-Location
uv sync --locked
uv run --locked python -c "import sys; print(sys.executable)"
uv run --locked python scripts/check_backend.py --work-package Batch11-B
~~~

A2–F 必要证据齐全后再以 uv run --locked python scripts/check.py --batch Batch11 汇总；另分别记录 SQLite、PostgreSQL 与真实 legacy snapshot 前置条件。不改变 Core 检查语义，不以未完成 G1 阻塞业务独立验收。功能/合同/安全/架构按包执行，实际外部验证、独立部署和 Fake/Mock 分别记录 PASS/FAIL/NOT RUN。

## Batch12 — MCP 服务端、Harness Adapter 与只读接入

**交付：** 独立标准 MCP 服务端提供统一 Media Service 能力；Harness Adapter 单列集成。Batch12 以标准 SDK 合同测试和 Claude Code 实际调用作为客户端验收；Cursor/Codex 可选，未测试不作兼容声明。新增 Provider 不强制新增工具或修改 Core。

**依赖：** 服务端按 Batch11-A2 固定的 Identity/Auth、Service Context 与 Repository Contracts 逐能力开发，不等待 G1；完整服务端验收需要 Batch11-E 与全部承诺的只读能力。MCP 接口按 [mcp-contract.md](../../compatibility/mcp-contract.md)维护。Harness Adapter 只映射可信 actor/subject/delegation refs，不重复认证；完整 Host 联调在 G1 与服务端验收就绪后执行。

**文件：**
- backend/src/otakuneko_backend/mcp/{server,catalog,identity,tools}.py。
- backend/src/harness_adapters/mcp/{client,catalog,executor,errors}.py。
- backend/src/harness_adapters/business/{definitions,identity_mapping}.py。
- backend/scripts/mcp_smoke.py、docs/runbooks/mcp.md、docs/compatibility/{mcp-contract,mcp-capabilities}.md。
- backend/tests/harness/contracts/test_batch12_mcp.py、backend/tests/harness/security/test_batch12_delegation.py、backend/tests/harness/integration/test_batch12_mcp_read.py。
- 独立服务端测试置于 backend/tests/backend/{contracts/test_mcp_mapping,security/test_mcp_delegation,integration/test_mcp_read}.py，不导入 Core；上述 harness 测试仅承担后续 Harness 集成。

**步骤：**
- [x] **独立服务端：** 以文档约定的 MCP 2025-11-25 为参考基线，复核官方文档并锁定 SDK/依赖与实测协议版本；实现标准初始化、能力协商、经认证的 Streamable HTTP，不要求任何 Core ID/类型或专属客户端扩展。用 SDK Client/Server 和隔离 loopback 实例做协议测试，不将 SDK 类型带入 Core。
- [x] MCP handler 只映射请求/响应并调用 Batch11 Service；按实际消费者固定有界目录。本批固定四个只读工具：media_search、media_get_detail、library_list、progress_get；关系、日历、设置及账户同步工具仍是候选，不纳入本批目录。
- [x] 四个已开放工具分别映射到 MediaCatalogService、LibraryService、ProgressService；登记其 Tool Schema ↔ DTO/错误/分页/内部媒体引用映射，保持 HTTP/MCP 业务语义一致，不直读 Provider、Archive、Repository/DB。账户同步未加入 Batch12 目录。
- [x] 统一结果携带来源/新鲜度/部分数据/分源评分，不把 stale/partial 当完整实时结果；Provider 选择可作为受校验的查询筛选，Provider 内部 API/原始 payload 不成为调用协议。全局导入、索引激活/重建、凭据及管理任务不列入普通 Agent 工具目录。
- [x] MCP 认证结果解析为本地 Identity/User Service 的 actor；若代表用户，Application 只在有效 DelegationGrant 下传递 subject/delegation refs 与 scope 交集。Service 仍从资源行读取 owner 并复验 tenant/owner/grant。参数、远端说明和 annotations 不能提升权限；客户端确认不替代业务授权。
- [x] 在不安装/导入 Core 的环境，用标准 SDK Client 完成工具发现、分页、调用、Schema、错误、安全及断流/过期/超时/输出上限测试；结构化结果提供 text JSON 兼容表示。提供 Claude Code 配置文档，并按固定版本记录 Claude Code 的实际认证、发现和只读调用证据。Cursor/Codex 客户端实测可选；未运行记为 NOT RUN，不阻塞 Batch12，也不作兼容声明。
- [x] **Harness 集成：** 在 Core 外把明确允许的 MCP 工具映射到固定的 capability/version/schema/effect 元数据；远端 tools/list 增加或改 Schema 时拒绝未批准漂移，不自动加入 allowlist。
- [x] Harness 完整链路保持 Registry → Schema → Policy/Approval → Journal Intent → Executor → MCP Adapter → MCP Server → Service；HTTP 与 MCP 使用同一资源权限及错误语义，不要求业务服务反向依赖 Core。
- [x] G1 与服务端就绪后，使用通用 Host/CLI 跑隔离合成服务；`media_search`、`media_get_detail`、`library_list`、`progress_get` 均分别记录直接 MCP CLI 与 Harness Host 结果，验证 Core 代码无需修改。证据见 `docs/reports/Batch12.md`。

**验收命令：**
~~~powershell
uv run --locked python scripts/check_backend.py --work-package Batch12-server
uv run --locked python scripts/mcp_smoke.py --config .local/otakuneko-mcp.json --mode read-only
uv run --locked python scripts/check.py --batch Batch12
~~~
沿用 Batch11 的 backend 工作目录、uv 同步及解释器检查；check_backend 子目标在对应实施时新增，完整 check.py 留到集成证据齐全再汇总。直接服务端验收不因尚无 G1 而阻塞。
**通过标准：** 服务端证据覆盖 SDK 协议、实际隔离 HTTP/MCP 服务、Claude Code 实际认证/发现/只读调用及 actor/subject/delegation 伪造、跨用户 owner 和授权撤销拒绝。Cursor/Codex 未测试不阻塞通过，也不据此声称兼容。Harness 集成另覆盖未知 server/目录漂移拒绝、可信 refs 绑定、内部 Observation 与安全公开事件，并为每个工具记录直接 MCP 与 Harness 结果。上述证据均通过才将完整 Batch12 标为 PASS；服务端可先独立验收交付。MCP SDK 仅在 Adapter/业务入口依赖中出现。

## Batch12-L — 本地单用户安装、初始化与 MCP 客户端接入

**目标：** 把 Batch12 的 MCP 服务变成本机用户可从源码启动和授权的安装路径：Windows 用户下载源码后双击启动入口，初始化本机 SQLite 与唯一 Owner，自动打开本机授权向导；用户只需选择并确认 Claude Code/Codex，不手填或复制 OAuth client secret、API key、bearer token。数据留在本机；本批不承诺跨设备同步。

**状态：** 计划新增，NOT STARTED。Batch12-L 不改写 Batch12 已完成状态，也不代表功能已实现。

**依赖与边界：** Batch12 已 PASS；身份遵循 [ADR-0008](../../adr/ADR-0008-identity-authentication-and-delegation.md) 的 Local Single User。业务服务按现有配置选择 SQLite；本批安装路径固定使用本机 SQLite。启动器默认只监听 loopback，不需要外部 IdP、OAuth 服务或公网。Batch12-L 只暴露 Batch12 已验收的四个只读工具；Batch13 另行实现写入和 Memory。不得读取/导入已知旧 worktree 或数据库，不做跨设备/云同步，不验收 Cursor。

**契约与安全决策：** 当前 MCP 服务的生产入口要求 OAuth introspection 配置，因此不能直接满足无外部 OAuth 的首次本地使用。本批实现前先修订 ADR-0008 与 [MCP 契约](../../compatibility/mcp-contract.md)，明确 local-only MCP 的认证方式、一次性 Owner 初始化、撤销、loopback 限制及升级行为。推荐采用由本机显式配对签发、按客户端区分、可撤销的本地 MCP 凭据；服务端只保存凭据摘要，并映射至已初始化的稳定 Owner。具体协议及 Claude Code/Codex 的秘密注入方式须先由契约冻结。不得把浏览器 Session、Provider 凭据或模型参数当作 MCP 身份；不得接受调用方提供的 Owner/actor/scope。非 loopback 远程模式继续要求现有 OAuth 与 TLS。

**步骤：**
- [ ] 冻结本地授权契约：区分远程 OAuth 与 Local Single User MCP；定义一次性初始化/配对、凭据轮换和撤销、最小权限、错误处理与审计字段；确认凭据不会进入仓库、项目级示例配置、日志或工具参数。
- [ ] 提供 Windows 10/11 源码启动入口。双击可检查或准备锁定的运行环境、初始化本地配置与 SQLite、启动 loopback MCP 服务，并以普通用户权限运行；已有数据库时不重置、不覆盖。首次依赖准备需要网络时给出明确状态和可恢复错误，不要求用户手工输入 Python/uv 命令。
- [ ] SQLite 默认置于当前 Windows 用户的数据目录而非源码 checkout；说明实际路径、备份/恢复和安全重置流程。首次初始化原子创建唯一稳定 Owner，不能被第二次或远程请求重新认领。
- [ ] 为本机 MCP 签发独立且可撤销的客户端授权；默认仅允许 Batch12 的只读能力。凭据由本机用户级受保护配置/客户端安全机制持有，源码示例仅放占位符。启动器提供查看状态、停止服务和撤销客户端授权的可理解操作。
- [ ] 提供 Claude Code 与 Codex 的用户级配置示例及逐步连接说明；不写入项目共享配置，不要求安装 Cursor。示例和命令按实施时官方客户端文档及实际版本核对。
- [ ] 验证服务通过正式 Business Service 访问新建的持久 SQLite 数据，而不是只通过临时 Fake/内存数据；用正常本地业务入口建立验收记录后，通过 `library_list` 等只读 MCP 工具读取，并确认服务重启后数据仍在。不得直接操作旧数据库或导入未经 Owner 授权的数据。
- [ ] 分别在实际 Claude Code 和 Codex 中完成 MCP 发现与至少一次只读工具调用；记录客户端版本、配置范围、调用结果和授权撤销结果。再验证停止/重启、重复初始化、无效/已撤销凭据、非 loopback 明文绑定拒绝及无外部 OAuth 时的本机使用。
- [ ] 编写 `docs/runbooks/local-mcp.md` 与 `docs/reports/Batch12-L.md`；报告明确本机持久数据、合成/验收数据、真实外部账号流程和跨设备同步的范围差异。建立独立 `Batch12-local` 后端门禁；完整报告 Python 验证仍遵循 backend uv 环境、解释器检查与项目临时目录规则。

**验收命令：**
~~~powershell
uv sync --locked --extra business-mcp
uv run --locked --extra business-mcp python -c "import sys; print(sys.executable)"
uv run --locked --extra business-mcp python scripts/check_backend.py --work-package Batch12-local
uv run --locked --extra business-mcp python scripts/check.py --batch Batch12
~~~
另记录启动器在干净 Windows 用户数据目录中的实际双击启动证据，以及 Claude Code 和 Codex 的版本、发现/调用、停止重启与撤销验收。文档/合成门禁不能代替实际客户端调用证据。

**通过标准：** 在 Windows 10/11 的全新本机数据目录上，普通用户可从源码双击启动，完成 SQLite/Owner 初始化并在无外部 OAuth 服务下授权本机 MCP；Claude Code 和 Codex 均能发现并调用真实服务的只读工具；数据经正式服务写入 SQLite、重启后仍可读；凭据可撤销且不能从网络远程认领 Owner；无旧数据库导入、云写入或跨设备同步声明。任何一项未实测均如实记为 NOT RUN，Batch12-L 不标 PASS。

## Batch13 — 业务写入、Memory 接入与第二阶段验收

**交付：** 本地业务写入与 Memory Service 的独立验收 G2-S；Harness 经 MCP 的受控本地业务读写、Memory Reader 及集成验收 G2-H。不依赖前端；所有外部 Provider 业务数据仍只读。

**依赖：** 业务端开发和 G2-S 不等待 Core/G1，使用 Batch11-A2 的统一 Identity/Auth、actor/subject/delegation Service Context、独立 MCP 约定与标准客户端。G2-H 等待 G1、G2-S，并要求 Batch06–07 写入安全门禁；未通过时 Harness 真实业务写能力保持关闭。

业务端按已验收的 Identity/User、Library/Progress/MediaPlan/Calendar/ConsumptionActivity/Account Connection/Local Merge/Memory 与 MCP 能力推进；后台任务持有可撤销 grant ref，不能只持久化 user_id 冒充授权。完整 G2-S 需要 E、12 服务端与全部承诺范围，不因编号跳过真实依赖。仅本地写入按业务授权开放；不存在外部回写能力。

**文件：**
- backend/src/otakuneko_services/{idempotency,reconciliation,memory}.py。
- backend/src/otakuneko_infrastructure/{idempotency,memory_repository,memory_worker}.py。
- backend/src/otakuneko_backend/mcp/{write_tools,reconciliation}.py。
- backend/src/harness_adapters/business/{write_definitions,reconciliation}.py、backend/src/harness_adapters/memory/service_reader.py。
- backend/scripts/{business_smoke,check_phase}.py、docs/compatibility/write-capabilities.md。
- backend/tests/harness/contracts/test_batch13_write_catalog.py、backend/tests/harness/security/test_batch13_scope.py、backend/tests/harness/integration/test_batch13_effect_recovery.py、docs/reports/PHASE2-ACCEPTANCE.md。
- 独立业务验证置于 backend/tests/backend/{contracts/test_write_catalog,security/test_memory_scope,integration/test_write_recovery,integration/test_memory_lifecycle}.py；G2-S 与 G2-H 在阶段报告中分别列命令、状态和证据。

**步骤：**
- [ ] **业务独立验收：** 按清单逐个认证本地 Library/Progress/Calendar/Settings 写入和远端只读 Snapshot + 用户确认的本地 Merge。固定资源 ACL、确认绑定、摘要、稳定 key 与 Receipt 核对方式；不开放 Provider 写入；不要求外部客户端使用 Core Approval，客户端确认不替代业务批准。
- [ ] 业务 Service 独立执行 actor/scope + subject/delegation + resource owner/tenant ACL，本地效果与 actor/subject/delegation-bound 幂等结果原子提交；Merge 的本地未知结果通过同一 operation key 查询 Receipt，不查询或重投远端写操作。公共 Catalog 维护不进普通 Agent 写目录，公共评分/本地个人评分/远端只读观察/Memory 分开。
- [ ] 实际 Service 在业务效果可共享事务时原子提交效果与幂等结果，跨外部系统时使用受支持的结果查询/核对；业务 `request_key` 经 MCP 到达执行边界，同 key 不同参数冲突，跨主体不能复用。用直接 SDK Client 注入响应丢失、服务重启和隔离效果提交窗口，验证 unknown_outcome、安全查询及不盲目重试，不启动 Harness。
- [ ] **Harness 集成验收：** 只有完整满足 Batch06–07 语义的 Harness 业务写工具才能开放；Adapter 将可信稳定 key 映射为业务 request_key，模型不能替换，并将未知结果映射为 Core unknown_outcome。
- [ ] 注入 MCP 响应丢失、服务重启、业务效果后 Harness 崩溃；CLI 发起/批准/取消/恢复/核对，验证 unknown_outcome 不被普通错误吞掉，MCP cancellation 不被当作业务回滚。
- [ ] Memory 置于外部 Service/Infrastructure，实现 scope-first SQL/标签/关键词查询、显式写入、查看/纠正/forget/禁用及保留期；Reader 只返回有界候选。后续目标按 [ADR-0018](../../adr/ADR-0018-personal-memory-continuous-learning.md)、[Memory v2 Contract](../../contracts/personal-memory-learning-v2.md) 与[设计变更报告](../specs/2026-11-12-personal-agent-memory-design-revision.md)分阶段实施通用记忆、受信运行时类型注册、三种独立学习设置、增量任务/共享证据进度和 Outcome/Receipt 闭环。事件摄取只登记来源，确定性规则可在有效增量授权下生成任务并经同一 Harness Runtime 分析；Dreaming 单独授权，普通对话不因后台分析阻塞。本计划项不表示这些能力已实现。
- [ ] Memory 来源删除/更正反映到派生索引与缓存；偏好不覆盖业务事实。使用 No-op 替换 Memory Service 后 Core 仍能运行，业务系统与记忆的授权分别测试。
- [ ] Memory 只记录授权 subject 的用户偏好或允许的记忆，引用内部媒体 ID 并独立检查 scope；Harness `MemoryReader` scope 从 trusted authorization subject 派生。无委托 system task 不能读写用户 Memory；不作为公共媒体事实、Library 或外部镜像数据库。当前旧 Memory 测试数据不导入，按全新 Schema 实现生命周期与必要缓存/索引。
- [ ] 实现 G2-S：业务/Memory Service 无 Core/前端独立安装与启动，直接 HTTP/MCP 客户端验证全部已开放能力；输出接口/读写/权限/核对矩阵及标准客户端兼容资料，不把协议测试等同于实际 Agent 客户端测试。
- [ ] 实现 G2-H：G1 与 G2-S 就绪后，Harness 通用 Host 验证 MCP 读写与 Memory Reader 的审批/幂等/核对/恢复、安全投影及替换 No-op。完整 G2 需两组证据；记录独立业务交付状态与集成状态。

**验收命令：**
~~~powershell
uv run --locked python scripts/check_backend.py --work-package Batch13-services
uv run --locked python scripts/business_smoke.py --config .local/harness-business.json --transport http --mode isolated-write
uv run --locked python scripts/mcp_smoke.py --config .local/otakuneko-mcp.json --mode isolated-write
uv run --locked python scripts/check.py --batch Batch13
uv run --locked python scripts/check_phase.py --phase 2 --reports docs/reports
~~~
沿用 backend 工作目录、uv 同步和解释器验证。business_smoke 的直接 HTTP 模式使用业务身份/数据源配置，不要求 harness 配置或 Core 导入；文件名不是依赖边界。独立子目标在实施时加入，业务 smoke 与 G2-H Host smoke 分别留证，完整阶段入口不能以 G2-S 代替 G2-H。
**通过标准 G2：** G2-S 独立证明 Service/Infrastructure、HTTP/MCP 共用逻辑、标准客户端兼容和所有开放读写能力的实际隔离实例证据，Memory 无越权；G2-H 证明 Harness 经 MCP 的审批/幂等/核对/恢复及 Reader 接入。G2-S 可先独立交付，G2-H 未运行则完整 Batch13/G2 不标 PASS。业务不需要 Core 或前端，Core 不需要业务代码，集成时 CLI 审批可完成，尚不要求旧前端提供交互。

**2026-11-12 设计修订说明：** ADR-0018 的完整 Personal Agent 持续学习目标包含 Batch13 基础 Memory 之外的 Conversation Outbox、通用子/内部 Run、持久 AnalysisTask、三个设置及 UI/评估工作。实施时须拆成独立可验收工作包，先交付 Memory Service 合同与受信类型注册，再交付 Harness 通用执行扩展，最后联调事件、授权、任务进度和 Outcome Handler。不得因为本计划列出目标，就把现有 Batch13 或 G2 的报告改成该完整能力的 PASS；每个新增能力需要单独报告。

## 第三阶段 — 对接前端、部署切换与交接

## Batch14 — 前端直接迁移新 API 与完整读写验收

**交付：** 修改现有前端 API client、数据模型、认证和 UI 流程，直接使用 Batch11–13 新 API；装配 Harness Application/SSE。没有长期 Legacy API Adapter，也不让新 Domain Model 兼容旧 DTO。

**依赖：** Batch11-A2/B/E 的 Auth/Service/API Contract 稳定；Harness/Agent 组合 E2E 依赖 G1 + G2。前端开发与合成/隔离数据 E2E 不等待真实旧快照；生产切换若存在 Owner 指定快照，必须先有 Batch11-F 实际导入/核对 PASS；若没有指定快照，须在报告中记录 Owner 的不导入决定，且不得声称完成历史数据迁移。

**文件：**
- backend/src/harness_application/{composition,config,app}.py。
- backend/src/harness_application/api/{runs,sessions,events,approvals}.py（无 `compat/` 子层、无业务 Repository 直连）。
- frontend/src/services/**、frontend/src/types/**、frontend/src/app/** 中实际认证、媒体、收藏、进度、日历、设置与 Agent 调用点。
- docs/compatibility/frontend-protocol.md、docs/runbooks/api-deprecation.md。
- tools/harness-ui-e2e/{package.json,playwright.config.ts,tests/auth-local.spec.ts,tests/auth-remote.spec.ts,tests/library.spec.ts,tests/calendar.spec.ts,tests/agent.spec.ts}。
- backend/tests/harness/integration/test_batch14_http_sse.py、backend/tests/harness/security/test_batch14_api_scope.py；独立业务 API/Auth E2E 不导入 Core。

**步骤：**
- [ ] 为前端 API client/types 直接定义新 Auth/Session、Media、Library、Progress、MediaPlan、CalendarEvent、ConsumptionActivity、Settings 与 Agent contracts；删掉旧 `schedule` DTO、任意用户名登录、localStorage bearer 和硬编码 localhost API 地址。
- [ ] Local Single User 接受受保护的本地初始化/Session Cookie；Remote 模式走可信 Provider redirect/callback；前端提供 session 状态/登出/身份管理，不提交 `user_id`、owner、subject 或 scope 作为授权输入。
- [ ] 媒体请求使用内部 opaque `media_id` 和明确的 external identity link；收藏与进度走独立 Service；媒体计划、Calendar Event、消费活动分开呈现/编辑，不把源 Airing 当用户事件。
- [ ] Browser 请求覆盖 HttpOnly/SameSite/Secure Cookie、精确 Origin/Host、CSRF、反向代理 allowlist；测试本地 setup 只能成功一次且 loopback/setup token/无 Owner 三条件满足。不得提供旧 `/auth/login` fallback。
- [ ] Agent 请求进入 Harness，Application 从已认证 Principal/可选有效 DelegationGrant 构造 ExecutionContext；每次 Run/Session/Event/Approval/Resume 按 authorization subject 检查归属。经 MCP 的 ToolInvocation 保留 actor/subject/delegation，Service 再核验 Owner/ACL。
- [ ] 普通 UI CRUD 直接 HTTP 调 Service；Agent 任务由 Harness/MCP 调用 Service。两条路径共用 Identity/ACL/业务效果/幂等规则，不对同一用户动作双执行。所有写请求携带 Idempotency-Key。
- [ ] Projector 只输出公开安全事件；实现 SSE cursor/Last-Event-ID/去重/终态读取。断线不取消 Run、不重建任务、不重执行工具；有界缓存和审批 UI/授权未就绪前关闭对应 UI Agent 写能力。
- [ ] 外部 E2E 分别选择 SQLite 与 PostgreSQL 配置启动真实后端；验证 Local/Remote Auth、身份 linking/unlinking、会话撤销、搜索/收藏/进度/计划/日历/设置、Agent chat/history/approval/cancel/resume/reconnect，并注入 secret/reasoning canary。
- [ ] API deprecation：新前端 Release Candidate 中标注旧 `/auth/login`、旧 `/schedules`、旧 collection/subject DTO 与旧 SSE 消费契约 deprecated；首个完成 E2E 的新 API cutover release 同时移除这些旧路由/投影，无延长期 Legacy API 窗口。维护 `api-deprecation.md` 记录实际 release/build、下线端点、迁移公告和验收时间；不能在未知日历日期上伪造时间承诺。
- [ ] 生产切换前核实 Batch11-F 源 fingerprint、身份映射、导入计数、quarantine 审核、目标数据库完整性、备份与恢复方案；无真实快照时只报告 staging/synthetic E2E，不宣称生产切换通过。

**验收命令：**
~~~powershell
uv run --locked python scripts/check.py --batch Batch14
pnpm --dir tools/harness-ui-e2e exec playwright test
pnpm --dir frontend typecheck
pnpm --dir frontend build
~~~

使用 backend 的 uv 项目环境并按 Batch11 规则检查解释器；Playwright/API E2E 对 SQLite、PostgreSQL 分别记结果。不得再要求 `git diff --exit-code -- frontend`。

**通过标准：** 新 API/Auth/身份/日历业务闭环在两个数据库目标与浏览器均有证据；actor/subject/delegation 不可由参数伪造；写请求幂等；旧端点按新 API cutover release 下线；无兼容 Adapter、无双写/重复效果。生产数据未指定/导入时生产切换保持 NOT RUN，合成 E2E 可独立 PASS。

## Batch15 — 部署、Run owner 切换与回滚演练

**交付：** 可操作的单 Worker 部署方案，在隔离环境验证只读 canary、写入门禁和回滚。

**文件：**
- deploy/harness/{Dockerfile,compose.yaml,config.example.toml}。
- backend/src/harness_application/routing/{owner_index,cutover}.py、backend/scripts/cutover_smoke.py。
- backend/tests/harness/integration/test_batch15_owner_routing.py、backend/tests/harness/security/test_batch15_routing.py。
- docs/runbooks/{deployment,cutover,rollback,backup-restore,api-deprecation,legacy-import}.md。

**步骤：**
- [ ] 部署配置明确分开 Harness Journal DB 与 Business DB。Harness Journal 当前 SQLite/单 Worker 约束不变；业务 DB 以 `OTAKUNEKO_DB_BACKEND` 显式选 SQLite 或 PostgreSQL，并分别应用 schema migration、持久卷/连接池/健康检查。
- [ ] 分别配置 Provider 缓存策略、Bangumi 快照/Overlay/索引、BYOK 前端凭据边界（无服务端密钥库/无共享 key 回退）、新业务双方言 Schema/备份、一次性 importer 批次收据与账户镜像/操作账本。演练空库/正式升级/双方言备份恢复、来源禁用、同步中断与 unknown 核对。当前旧测试库不迁移；经 Owner 指定真实快照的 importer 依 `11-F 单次执行，不双写。公共快照回退不删私有状态，本地恢复不冒充远端效果回滚或 Harness owner 回滚。
- [ ] Harness Journal SQLite 使用本机持久磁盘并由进程锁阻止第二个 Harness Worker；这不限制单独 Business Service 在 PostgreSQL 后端的并发能力。SQLite Business DB 遵守其本地文件/并发验收和部署边界。
- [ ] 创建 Run 时固定 legacy/new owner，cancel/resume/events/reconciliation 全程路由原 owner；Owner Index 是路由元数据，不直接改 RunState。
- [ ] 隔离环境只读 shadow 不复制真实用户历史到额外日志；写调用禁止双执行，canary 分配只影响新 Run。
- [ ] 回滚停止分配新 Run 给新 Runtime，既有新 Run 继续由新 owner 完成/取消/核对，不能搬 ID 给旧 Runtime 恢复。
- [ ] Business API cutover 只在新前端 E2E 与 Batch11-F 数据核对通过后切换；旧 `/auth/login`/旧 schedule API 不作为新后端回滚目标。若新系统已写入，切回需维护窗口、目标备份恢复或前向修复，不能依赖新旧双写。
- [ ] 实际演练进程重启、DB 备份恢复、未完成审批/未知副作用期间回滚；SQLite 使用受支持的备份 API，含 WAL 的活动数据库不能直接只复制主文件。恢复后以外部幂等记录核对 pending 调用，不能把恢复旧备份当作业务效果回滚；生产变更单独等待用户授权。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch15
python scripts/cutover_smoke.py --config .local/harness-staging.json --scenario full-rollback
~~~
**通过标准：** 没有双 owner、双效果或控制命令错路由；备份恢复包含 pending invocation/approval；Harness SQLite 单 Worker 与 Business DB 双方言限制分别写入部署文档并由启动检查执行；一次性 importer 与 API deprecation/rollback 证据可审计。

## Batch16 — 三阶段最终验收与重建交接

**交付：** 三个阶段分别有独立可运行成果，组合系统经过最终复验，可按声明范围交接。

**文件：**
- backend/scripts/check_release.py、backend/scripts/check_phase.py、docs/reports/REBUILD-ACCEPTANCE.md、docs/reports/PHASE3-ACCEPTANCE.md。
- docs/runbooks/{quickstart,troubleshooting,release-checklist}.md、README.md。
- docs/compatibility/{business-api-inventory,frontend-protocol,write-capabilities,mcp-capabilities}.md。
- backend/tests/harness/acceptance/test_batch16_release.py。

**步骤：**
- [ ] 分别干净安装并启动三种目标：独立 Harness/通用 Host；独立 Service/Infrastructure/HTTP/MCP；完整前端应用。任何一种不能暗中依赖原 worktree 路径。
- [ ] 对固定版本的包和隔离实际服务重跑模型/Session/Context/记忆/工具/审批/取消/恢复/事件/隐私/MCP/业务 API/owner 路由矩阵。
- [ ] 核对 A/A2–F、12/13 与 G2-S/G2-H 报告；双方言初始化/升级/Repository/备份、身份/委托 ACL、经授权旧快照导入及 quarantine、首批 Provider 范围、Plan/Calendar/Activity/Progress、前端新 API 与下线证据。当前已知测试库不作为迁移证据；不改写既有 Core/历史事实。
- [ ] 运行已迁移 frontend typecheck/build 与 SQLite/PostgreSQL 浏览器/API E2E；已有失败比较迁移分支基线并记录，影响承诺范围的缺口必须解决。
- [ ] check_release 核对 Batch01–16 报告、G1/G2/G3、命令退出码、真实模型和实际业务/MCP smoke、故障及回滚演练；必需证据 FAIL/NOT RUN 均不能发布验收通过。
- [ ] 对照用户架构图与三阶段要求确认所有主要组件有实际消费者；清理仅限本轮新建且无消费者的抽象，不破坏旧目录或用户改动。
- [ ] 交接支持能力、部署规模、明确保证与不支持项、安装配置、备份恢复、未知结果核对、审批和回滚手册；生产切换状态单列，不自动 commit/merge/部署。

**验收命令：**
~~~powershell
python scripts/check.py --batch Batch16
python scripts/check_phase.py --phase 1 --reports docs/reports
python scripts/check_phase.py --phase 2 --reports docs/reports
python scripts/check_phase.py --phase 3 --reports docs/reports
python scripts/check_release.py --reports docs/reports
pnpm --dir tools/harness-ui-e2e exec playwright test
pnpm --dir frontend typecheck
pnpm --dir frontend build
git diff --exit-code -- frontend
~~~
**通过标准 G3：** 三阶段完成条件均有实际证据，核心验收无 FAIL/NOT RUN；前端新 API 迁移、旧端点下线、双方言部署/恢复、经批准的一次性真实数据导入（若有迁移源）和交接完成。仅此时声明本轮 Harness 与后端重建交付完成；生产上线仍需独立的授权及环境证据。

## 5. 阶段准入与能力开放

| 门禁 | 最早批次 | 未通过时的限制 |
|---|---|---|
| 工程/版本/身份/依赖 | Batch01 | 不接真实业务 |
| 确定性 Runtime 闭环 | Batch02 | 不宣称可执行 Core 完成 |
| Session/命令/持久化/恢复 | Batch03–05 | 不宣称安全多会话与跨进程恢复 |
| Harness 审批/幂等/未知结果核对 | Batch06–07 | 不开放 Harness 真实业务写能力；独立 MCP 写工具另需业务端安全认证 |
| Context、模型、安全观测、独立 Host | Batch08–10 | 不宣称第一阶段完整 Harness 完成 |
| G1：完整独立 Harness | Batch10 | 不把业务接入当作补齐内核的途径 |
| 多媒体身份/Provider/Library/Progress 与全新 Schema 准入 | Batch11-A，不等待 G1 | 未固定重要契约/能力/来源策略/冲突规则不进入对应实现；不迁移旧测试数据 |
| 基础业务 HTTP/新 Schema 与独立部署 | Batch11-B–E | 不以单个 Service/Fake 或单一 Bangumi 切片代替承诺多来源验收 |
| Service/Infrastructure 与标准 MCP 只读 | Batch11–12，可与 Core 并行 | 不开放未经审核的工具，不宣称未实测客户端兼容 |
| G2-S：业务写入/Memory 独立验收 | Batch13 业务端，不等待 G1 | 无独立授权/幂等/核对证据不开放对应 MCP 写工具 |
| G2-H 与完整 G2 | Batch12/13 集成端，等待 G1 与 G2-S | 不宣称完整第二阶段完成，不替换前端入口 |
| 前端协议和浏览器读写 | Batch14 | 不声称前端兼容 |
| owner、canary、备份和回滚 | Batch15 | 不进入生产切换 |
| G3 与完整证据 | Batch16 | 不宣称重建交付完成 |

## 6. 当前执行账本与版本记录

| 阶段 | 批次 | 实现状态 | 验收 |
|---|---|---|---|
| 第一阶段：独立 Harness | Batch01 | 实现完成；本地离线门禁 PASS，锁定工具链安装 NOT RUN | PASS（详见 [`Batch01.md`](../../reports/Batch01.md)） |
| 第一阶段：独立 Harness | Batch02 | 实现与功能/合同/安全回归完成；最新统一门禁因缺 Ruff FAIL，构建/隔离安装 NOT RUN | FAIL（详见 [`Batch02.md`](../../reports/Batch02.md)） |
| 第一阶段：独立 Harness | Batch03 | 实现与功能/合同/安全/架构回归完成；最新统一门禁因缺 Ruff FAIL，构建/隔离安装 NOT RUN | FAIL（详见 [`Batch03.md`](../../reports/Batch03.md)） |
| 第一阶段：独立 Harness | Batch04 | 本地统一门禁、259 项测试（2 项允许跳过）、Ruff/mypy、构建/隔离安装及仓库外导入通过；远端 CI NOT RUN | PASS（本地；详见 [`Batch04.md`](../../reports/Batch04.md)） |
| 第一阶段：独立 Harness | Batch05 | 本地统一门禁、259 项测试（2 项允许跳过）、Ruff/mypy、构建/隔离安装及仓库外导入通过；远端 CI NOT RUN | PASS（本地；详见 [`Batch05.md`](../../reports/Batch05.md)） |
| 第一阶段：独立 Harness | Batch06 | 审批绑定、暂停恢复和执行时复验已实现；本地锁定离线门禁 PASS | PASS（本地；远端 CI NOT RUN；详见 [`Batch06.md`](../../reports/Batch06.md)） |
| 第一阶段：独立 Harness | Batch07 | scoped idempotency、unknown reconciliation、人工/查询核对、合成效果故障矩阵已实现；本地累计锁定离线门禁 PASS（318 passed，2 个既定 skip） | PASS（本地；远端 CI NOT RUN；详见 [`Batch07.md`](../../reports/Batch07.md)） |
| 第一阶段：独立 Harness | Batch08 | 稳定轮次选择、token 预算/余量、确定性 Compaction、Memory Reader 接入与 Snapshot 来源/排除/警告已实现；本地累计锁定离线门禁 PASS（340 passed，2 个既定 skip） | PASS（本地；远端 CI NOT RUN；详见 [`Batch08.md`](../../reports/Batch08.md)） |
| 第一阶段：独立 Harness | Batch09 | Chat Completions Adapter、Mock/Fake 合同与安全门禁、运行手册已实现；报告记录累计离线门禁 368 passed、2 个既定 skip | 本地离线 PASS；真实 Provider smoke NOT RUN，集成验收待完成（详见 [`Batch09.md`](../../reports/Batch09.md)） |
| 第一阶段：独立 Harness | Batch10 | NOT STARTED | NOT RUN |
| 第二阶段：业务与 MCP | Batch11-A | 多媒体业务设计/契约历史准入完成；不含运行实现 | PASS（设计范围；详见 [`Batch11-A.md`](../../reports/Batch11-A.md)） |
| 第二阶段：业务与 MCP | Batch11-A2 | 身份/双数据库/数据导入/日历边界设计审查完成；不含运行实现 | PASS（设计/契约范围；详见 [`Batch11-A2.md`](../../reports/Batch11-A2.md)） |
| 第二阶段：业务与 MCP | Batch11-B | Identity/Library/Progress/Plan/Activity/Calendar 与 SQLite/PostgreSQL Repository 实现；本地门禁 PASS（40 passed，含真实 PG Contract/迁移）；性能/备份/远端 CI 归 E | PASS（本地 SQLite + 真实 PostgreSQL；详见 [`Batch11-B.md`](../../reports/Batch11-B.md)） |
| 第二阶段：业务与 MCP | Batch11-C | Catalog/Provider Registry/Lookup/Import、Bangumi Archive staging、TMDB/Open Library Adapter、跨来源搜索与双方言目录；C 门禁 PASS（71 passed，含真实 PG）；真实来源 smoke NOT RUN | PASS（实现/门禁范围；真实来源 smoke NOT RUN；详见 [`Batch11-C.md`](../../reports/Batch11-C.md)） |
| 第二阶段：业务与 MCP | Batch11-D（历史） | 当时 BYOK/绑定/镜像/基线/冲突与旧回写实现；报告的 81 passed/PG migration 与真实账户 NOT RUN 仅为原执行范围。云端写入语义由 ADR-0012 退休 | PASS（历史执行范围；详见 [`Batch11-D.md`](../../reports/Batch11-D.md)，不代表 Pre-E 合规） |
| 第二阶段：业务与 MCP | Pre-Batch11-E 01–05 | 五个 Gate 与累计验收均 PASS | PASS（详见 Pre11E-Final-Acceptance.md） |
| 第二阶段：业务与 MCP | Batch11-E | HTTP/OAuth/本地 Merge、SQLite/PostgreSQL、备份恢复、性能与独立部署验收 | PASS（详见 Batch11-E.md） |
| 第二阶段：业务与 MCP | Batch11-F | Importer 合成验收 PASS；Owner 指定的真实快照迁移未运行 | PASS（合成范围；真实迁移 NOT RUN，详见 Batch11-F.md） |
| 第二阶段：业务与 MCP | Batch12 | MCP Server、Claude Code 认证只读调用及四个只读工具的直接 MCP CLI / Harness Host 集成均 PASS；Cursor/Codex 非必测且未声明兼容 | PASS（详见 `docs/reports/Batch12.md`） |
| 第二阶段：业务与 MCP | Batch12-L | 本地单用户首次安装、SQLite 初始化、MCP 授权及 Claude Code/Codex 实测 | NOT STARTED | NOT RUN |
| 第二阶段：业务与 MCP | Batch13 | NOT STARTED | NOT RUN |
| 第三阶段：前端与交付 | Batch14–Batch16 | NOT STARTED | NOT RUN |

计划建立时仅按用户确认重排计划并同步设计和迁移入口；Batch01/Batch02 的实际代码、命令与结果见 `docs/reports/Batch01.md`、`docs/reports/Batch02.md`，不得据计划存在声称功能已完成。

历史版本：
- [原 B00–B18](../../migration/archive/2026-10-28-original-b00-b18.md)。
- [三阶段重排前的 Batch01–16](../../migration/archive/2026-10-28-pre-three-phase-batch01-16.md)。
- [三阶段重排前设计](../../migration/archive/2026-10-28-pre-three-phase-design.md)。

当前第一阶段以 Fake/No-op Memory 完成 Core 边界验证；业务 Memory 整理在第二阶段。真实模型从原 Batch10 移到 Batch09；安全观测和通用入口在 Batch10 完成；业务整理/MCP/本地单用户安装与接入/写入分别为 Batch11/12/12-L/13；所有前端特定工作集中到 Batch14–16。

2026-10-29 文档修订：第一、二阶段可按独立业务 MCP 契约并行；新增 G2-S/G2-H 证据拆分，解除 Batch11 和 Batch12/13 业务部分对 G1 的开发依赖。本次未实施业务/MCP 或更改批次完成状态，未增加脚本子目标；Core Contract/ADR 的权限、状态和副作用语义保持不变。

2026-10-30 Backend/Identity 修订在历史 Batch11-A 基础上增加 A2 准入及 F 一次性真实快照 importer；B–E 按多媒体契约、Identity、双方言、方案 C 和独立部署实施。12/13 复用统一授权，14–16 直接迁移新 API。本轮更新当前计划账本以区分 A/A2 的设计 PASS 与 B–F/12–16 的 NOT STARTED；历史报告、Harness 代码及其实际验收状态不改写，新增业务命令仍是未来实现要求。

2026-11-10 新增 Batch12-L，位于 Batch12 与 Batch13 之间，补充 Windows 本地单用户首次初始化、SQLite 持久化、本地 MCP 授权，以及 Claude Code/Codex 实际接入验收。Batch12 保持 PASS；Batch12-L 为 NOT STARTED。此批不要求 Cursor、不承诺跨设备同步，也不读取或导入旧数据库。

2026-10-29 Batch07 完成：稳定幂等 key、副作用 unknown 核对和合成效果崩溃矩阵已实现；`uv run --locked python scripts/check.py --batch Batch07` 本地 PASS，远端 CI NOT RUN。真实业务写入仍关闭，批次详情以 [`Batch07.md`](../../reports/Batch07.md) 为准。

2026-10-29 Batch08 完成：按完整轮次的稳定选择、可注入 token 估算与余量、确定性 Compaction、Memory Reader 接入及 Snapshot 来源/排除/警告已实现；`uv run --locked python scripts/check.py --batch Batch08` 本地 PASS（340 passed，2 个既定 skip），远端 CI NOT RUN。真实 provider tokenizer/摘要模型和真实 Memory Service 未验证，批次详情以 [`Batch08.md`](../../reports/Batch08.md) 为准。

2026-10-30 Batch09 本地实现完成：Chat Completions Adapter、显式保守 feature profile、工具参数/Schema 校验、MockTransport 合同/流式/安全覆盖已落地；`uv run --locked python scripts/check.py --batch Batch09` 本地 PASS（368 passed、2 个既定 skip）。真实 Provider smoke 未运行，按计划保留集成验收待完成；不据离线门禁声明真实端点兼容，详见 [`Batch09.md`](../../reports/Batch09.md)。
