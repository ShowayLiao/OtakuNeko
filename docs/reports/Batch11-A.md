# Batch11-A — 多媒体架构与契约设计

状态：**PASS（设计/契约准入包）**。本批只完成架构、契约与 Schema 设计，**未实现 Service/HTTP/MCP/数据库**；所有运行、Provider 与账户验证为 **NOT RUN**。Batch11 整体仍为 **NOT STARTED / NOT RUN**，B–E 未启动。

日期：2026-10-29。工作区：`.`，分支 `refactor/backend-harness-rebuild`。未提交 Git、未修改旧 worktree、未读取/写入旧业务数据库、未调用收费模型或真实 Provider 写接口。

## 1. 依据与适用规范

开始前已实际读取并核对存在：

| 文件 | 本批适用内容 |
|---|---|
| [ARCHITECTURE.md](../../ARCHITECTURE.md) | §三 Backend 业务边界与数据 owner；§四依赖方向、可信身份、模型只提案、无盲目重试、隐私；§六 Memory 边界；§七状态/事件语义 |
| [CONTRACTS.md](../../CONTRACTS.md) | §1.4–1.5 ToolInvocation/Policy（业务仍独立 ACL）；§3 MemoryReader 边界；§5 跨协议不变量；附录 A.3 身份污染拒绝、A.7 unknown 语义 |
| [ADR-0001](../adr/ADR-0001.md) | D02 依赖单向、D04 Runtime 独占状态、D07 Registry/Policy、D08 外部写门禁、D10 Memory Port、D15 业务 API 与 Agent API 并存 |
| [MIGRATION.md](../migration/MIGRATION.md) | 三阶段入口；第二阶段 Batch11–13；G2-S/G2-H 证据拆分；业务线不等待 G1 |
| [Batch11 计划](../superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md) | Batch11-A 文件、步骤、通过标准；§8 待决事项；独立验收约定 |
| [ADR-0003](../adr/ADR-0003-business-service-boundary.md)、[ADR-0005](../adr/ADR-0005-media-identity-and-progress.md)、[ADR-0006](../adr/ADR-0006-provider-capabilities-and-storage.md)、[ADR-0007](../adr/ADR-0007-media-library-and-sync.md) | 业务边界、媒体身份/Progress、Provider/存储、方案 C 同步；ADR-0004 已被取代，本批不执行其 Anime-only/旧数据迁移要求 |
| [backend-migration.md](../migration/backend-migration.md) | §2 所有权、§3 A 交付、§7 测试分配、§8 编码前裁决 |
| [mcp-contract.md](../compatibility/mcp-contract.md) | §1 服务独立、§3 工具契约、§4 认证/ACL、§5 写入/幂等/unknown |

冲突处理：未发现需修改 Core Contract/ADR 的语义冲突。旧实现与新基线的差异按“重建/适配/暂缓/拒绝”分类记录于 [business-api-inventory](../compatibility/business-api-inventory.md)，不以旧代码覆盖新架构。

## 2. 旧实现只读审计

固定参考：worktree `<LEGACY_WORKSPACE>`，分支 `feature-harness`，commit **`bc1cb8546873e1b59bc9cec118cd04b85e6de92d`**（由 `git worktree list --porcelain` 确认）。只使用 `git show`/`git ls-tree`/`git grep` 读取 `backend/app` 与 `frontend/src`；未启动旧应用、未连接/读取旧库、未读取 `.env`。

审计范围与结果：

- 旧 HTTP 业务端点 53 个（Collections 9、Subjects 6、Bangumi 2、Dashboard 2、Schedules 9、Users/Auth 6、Memory 1、RSS 7、Proactive 8、Trace 2、models/check 1），逐项记录鉴权、请求/响应、校验、状态码、表/服务与处置；见 [business-api-inventory §2](../compatibility/business-api-inventory.md#2-端点清盘)。
- 旧前端同一 commit 的请求点、DTO、SSE 事件与兼容语义；见 [inventory §5](../compatibility/business-api-inventory.md#5-旧前端调用观察batch14-直接迁移的审计输入)。
- 旧实现中不可复刻的行为：用户名即登录、无密码、公开用户枚举、全局 subject 无权限写/删、全量覆盖清空字段、commit 后报错、幂等写 Agent 表、`total=页长`、`sync_count` 翻倍、schedule 双冲突键、naive 时间/星期混用、网页抓取 fallback 等；见 [inventory §4](../compatibility/business-api-inventory.md#4-旧实现中不得复刻的行为)。
- 处置统计：REBUILD 14、ADAPT 6、DEFER 16、REJECT 5、HARNESS 12（合计 53）；旧数据零迁移。

限制：旧 HTTP 的 500/400 结论来自路由/服务代码静态推断（如 `response_model` 不匹配、commit 后读回），未运行旧应用验证；该限制已在 inventory §6 明示。

## 3. 交付物

| 产物 | 内容 |
|---|---|
| [business-api-inventory.md](../compatibility/business-api-inventory.md) | 旧端点/权限/校验/错误、DTO→新模型映射、不得复刻清单、旧前端兼容输入、Batch14 缺口 |
| [service-ownership.md](../compatibility/service-ownership.md) | Service/Infrastructure/入口所有权、依赖方向、文件与迁移编号归属、事务、ACL 矩阵、测试归属 |
| [service-contracts.md](../compatibility/service-contracts.md) | `ServiceRequestContext`、scope、错误、分页、幂等、Repository/Provider Port、Catalog/Library/Progress/Calendar/Users/Settings/AccountSync DTO 与行为、HTTP/MCP 投影、7 组契约推演、跨服务不变量 |
| [provider-matrix.md](../compatibility/provider-matrix.md) | Bangumi/TMDB/Open Library/预留来源的官方证据、能力、鉴权、限流、存储/缓存/署名、启用阻断与 NOT RUN 状态 |
| [backend-schema.md](../migration/backend-schema.md) | 全新 SQLite Schema：媒体/引用/标题/关系/详情/来源值/图片、Library/Progress/Calendar、Users/Settings/幂等、Account Sync 账本、索引、迁移/备份/恢复、不建表清单 |
| ADR 修订 | [ADR-0003](../adr/ADR-0003-business-service-boundary.md) 增加 Batch11-A 冻结决策；[ADR-0005](../adr/ADR-0005-media-identity-and-progress.md) 增加物理决策；[ADR-0006](../adr/ADR-0006-provider-capabilities-and-storage.md) 更新核实结果与阻断；[ADR-0007](../adr/ADR-0007-media-library-and-sync.md) 增加同步实现决策 |
| 本报告 | 实际命令、证据、PASS/FAIL/NOT RUN、风险与下一批准入 |

未创建：任何 Service/HTTP/MCP/DB 代码、数据库文件、`check_backend.py`、`catalog_smoke.py`、新 MCP 工具、前端改动、旧数据映射。

## 4. 冻结的关键决定

1. **身份**：内部 `media_id` 为服务端 UUIDv4 opaque；外部引用按 `(provider, entity_type, external_id)` 唯一，只挂公共媒体；私有本地媒体不持有外部引用；同名不合并、候选不授予权限；合并为显式审计操作。
2. **Schema/存储**：v1 SQLite 3.45+ 标准库 `sqlite3`、`STRICT` 表、FK/WAL、版本化内嵌 SQL 迁移与备份恢复；无 ORM。决策依据：实际环境 SQLite 3.45.3 具备 FTS5/JSON1/STRICT/backup；单进程部署；11-B/E 仍需在真实隔离 DB 上验证迁移、并发和恢复。PostgreSQL 仅作为 Repository 替换选项，本轮不承诺。
3. **Library/Progress**：Library 五状态、评分 0–10、标签/notes、`(tenant, owner, media_id)` 唯一；Progress 为 `kind`+`unit_kind`+版本化 payload 的有标识联合（episodic/completion/reading），单元状态引用已存在 `contains` 单元，未知总量保持 null，不伪造 Episode/百分比。
4. **Calendar**：`broadcast_slots`（Catalog 来源）与 `calendar_entries`（用户/Agent）分表；Agent 提议必须用户确认；周重复限定 RFC5545 子集；外部刷新/远端删除不覆盖/不删除用户条目。
5. **Provider**：Backend Registry 显式注册 + 可信配置，默认关闭；Lookup/Search/Detail、Import、Account Connector 可组合；按类型/语言/能力路由；总 deadline/单源超时/有界 fan-out/partial；StoragePolicy 以字段白名单强制，禁止整包原始 payload。
6. **来源条件**：Bangumi 使用 Archive 周更快照 + API 补充 + OAuth Connector；TMDB 仅在线最小字段，**因官方条款禁止 ML/AI 关联与商业用途、缓存≤6 个月，默认禁用，启用需 owner 决策**；Open Library 官方页面 2026-10-29 不可达，**NOT VERIFIED**，保持禁用草案、不持久化；豆瓣无官方公开 API 证据，默认禁用。
7. **方案 C 同步**：绑定/镜像/基线/冲突/操作账本分离；pull 字段默认全关；local/remote/base 三方比较；未知结果 `unknown_outcome` 不换 key、不推进基线；远端缺失不删本地；第二 Connector 复用同一 Service。
8. **入口**：HTTP（Batch11-E）与 MCP（Batch12）只映射同一 Service/DTO/ACL；业务入口不要求 Core ID/对象；写请求 `request_key`，本地幂等记录独立于 Agent 表；`calendar.propose` 不能确认。
9. **认证**：旧用户名即登录被整体拒绝；新 `ServiceRequestContext` 仅由认证适配器构造，凭据不入业务库/DTO/日志；Batch14 旧登录兼容需 owner 明确方案。

## 5. 契约示例推演结果

[service-contracts §11](../compatibility/service-contracts.md#11-契约示例推演batch11-a-设计证据) 已逐项推演：无来源本地媒体、新增 media_type、search-only Provider、第二个 Fake Connector、Work/Edition/Season/Episode、账户撤销/未知写入、重复收藏合并冲突。结论：现有身份/Library/Progress/Provider/Sync 模型可在不推翻 Schema 的前提下表达这些场景；相应实例化责任分别归 11-B/C/D。示例仅为设计推演，**不是运行测试**。

## 6. 验证记录

所有 Python 命令在 `backend/` 内执行，使用锁定 uv 环境；临时审计脚本位于被 `.gitignore` 忽略的 `backend/.artifacts/`，不是仓库交付物。

| # | 命令/检查 | 退出码 | 结果 |
|---|---|---|---|
| V1 | `uv sync --locked`（`UV_CACHE_DIR=.uv-cache`） | 0 | PASS；`Resolved 25 packages`、`Checked 25 packages` |
| V2 | `uv run --locked python -c "import sys; print(sys.executable)"` | 0 | PASS；`backend/.venv/Scripts/python.exe` |
| V3 | `uv run --locked python .artifacts/sqlite_probe.py` | 0 | PASS；sqlite 3.45.3、FTS5 True、JSON1 1、STRICT True、backup API True（仅能力探测，不是业务测试） |
| V4 | `uv run --locked python .artifacts/check_batch11a_links.py` | 0 | PASS；10 个文档（含本报告）的相对链接与锚点全部解析 |
| V5 | `git diff --check` | 0 | PASS；已跟踪文档无空白错误 |
| V6 | `uv run --locked python .artifacts/check_batch11a_whitespace.py` | 0 | PASS；10 个文档（含本报告）无行尾空白、tab；均有结尾换行 |
| V7 | `git worktree list --porcelain` | 0 | 固定旧参考 worktree/commit；只读审计 |
| V8 | 官方资料核实（`web_fetch` Bangumi/TMDB 官方页面及官方 GitHub 规范） | —（工具调用，无 shell 退出码） | Bangumi/TMDB 证据与引文见 provider-matrix §3；Open Library/Google Books/豆瓣抓取失败 → **NOT VERIFIED** |
| V9 | 旧应用启动/旧 DB 读写 | — | **NOT RUN（有意）**：只读审计，不访问旧库 |
| V10 | 新功能/合同/安全/架构测试 | — | **NOT RUN**：无运行实现；B–E 执行 |
| V11 | 实际 Provider/Archive smoke、账户授权/回写 | — | **NOT RUN**：不在 A 执行，需凭据/授权/隔离数据 |
| V12 | HTTP/MCP/客户端互操作 | — | **NOT RUN**：Batch11-E/Batch12 |

未运行 `scripts/check.py --batch Batch11`：Batch11 尚无代码门禁注册，A 的通过标准是文档/契约审查与 `git diff --check`；以未注册的 Core 门禁代替设计审查会制造错误证据。

通过标准核对：

- [x] 身份/Library 模型能承载首批与扩展场景（本地无来源、新类型、多外部引用、同名不合并、Work/Edition/Season/Episode）。
- [x] Schema/能力/所有权/Progress/同步规则足以编码（字段、约束、错误、ACL、事务、迁移、备份均已固定）。
- [x] 文档/示例/链接/准入审查有证据（V4/V5/V6 + §5 + 本报告）。
- [x] 无运行实现时业务测试为 NOT RUN，未把设计文档写成已实现。
- [x] 旧数据零迁移、旧库零访问、旧 worktree 只读。

## 7. 风险、限制与未决

**阻塞后续“完整来源验收”的问题（不阻塞 B/C 开发）：**

1. **TMDB 条款阻断**：官方 API Terms 禁止将 API/Content 用于 ML/AI 应用（含训练），商业使用需书面协议，缓存≤6 个月、禁止衍生数据集。本产品为 AI Native/Agent 系统，**TMDB 默认禁用**；启用前需 owner 明确产品性质并获得必要授权。TMDB 的实际 smoke 与“首批三来源完整通过”在该决定前保持 NOT RUN。
2. **Bangumi Archive 许可/再分发未声明**：仓库无 LICENSE、README 未声明署名/再分发条款。默认仅本地个人使用；公开部署前需人工确认。不能声称许可已获。
3. **Open Library 未核实**：官方页面从当前环境不可达，API/限流/批量限制/许可均 UNKNOWN；保持禁用草案（不持久化、不缓存、不批量），发布前人工核实。其 smoke 与完整来源验收 NOT RUN。
4. **SQLite 并发/容量未实测**：A 只验证了引擎能力；11-B/E 必须在真实隔离 DB 上证明迁移/并发/备份恢复。若不足，先提最小修订再换 Repository 实现，不静默改 Service 契约。
5. **旧前端登录兼容未决**：旧登录无密码/无吊销且清空资料，必须替换；Batch14 需 owner 决定本地单用户引导、密码或外部 IdP。该决定不影响 Batch11 Service，但阻塞旧 UI 登录。
6. **旧日程字段缺口**：`watch_type/watch_day/watch_time/duration` 无新类型化字段；Batch14 必须显式投影/降级，不能声称完整兼容。`subject.id` 的 DB PK/来源 ID 混用、`air_time` UTC 假设与星期基准同样是 Batch14 裁决项。
7. **公共→公共媒体合并未实现**：契约保留但无消费者；当前只实现私有→公共合并（11-C），不提供未测试维护 API。
8. **Core 线状态**：Batch08 报告仍为“验证中”，Batch09–10 未完成；本批按计划不等待 G1，G2-H/完整 G2 仍依赖 G1 与 G2-S。

非阻塞后续：Provider 真实账号字段（Bangumi `volume_progress` 是否可写）在 11-D 官方核实；RSS/qB 胶水与 proactive/trace 不属本业务线，保持 DEFER/HARNESS。

## 8. 下一批准入建议

- **11-B 可立即开始**：按 [service-ownership §3](../compatibility/service-ownership.md#3-模块与文件归属避免并行覆盖) 创建 Users/Settings/Library/Progress/Calendar、独立幂等、SQLite 迁移、`check_backend.py`；以 Fake Catalog + 实际隔离 DB 验证。前置条件：本报告 PASS；无需等待 11-C/旧数据/前端。
- **11-C 可与 B 并行**：先 Bangumi Archive/API 最小切片与 Fake Provider；TMDB/Open Library 仅实现禁用/未核实策略下的 Adapter 与 conformance，实际 smoke 记 NOT RUN，直到 §7 阻断解除。
- **11-D 等 B/C 所需能力**：账户绑定/镜像/基线/冲突/操作账本；真实 Bangumi 读写需用户显式授权、隔离账户与限额。
- **11-E 等 B–D 必要证据**：HTTP、空库/Migration/备份恢复、无 Core 独立部署与仓库外启动；再以 `check_backend.py --work-package` 汇总。
- 未获明确指示不进入下一批、不提交 Git、不执行破坏性清理、不启动真实账户写入。

## 9. 修改文件

新增：

- `docs/compatibility/business-api-inventory.md`
- `docs/compatibility/service-ownership.md`
- `docs/compatibility/service-contracts.md`
- `docs/compatibility/provider-matrix.md`
- `docs/migration/backend-schema.md`
- `docs/reports/Batch11-A.md`（本报告）

修改：

- `docs/adr/ADR-0003-business-service-boundary.md`
- `docs/adr/ADR-0005-media-identity-and-progress.md`
- `docs/adr/ADR-0006-provider-capabilities-and-storage.md`
- `docs/adr/ADR-0007-media-library-and-sync.md`

未修改 `ARCHITECTURE.md`、`CONTRACTS.md`、Core 代码、前端、旧 worktree、旧数据库。工作区中既有的 Batch08/Core 未提交改动不属于本批，未触碰、未提交。

## 10. 结论

Batch11-A 的设计/契约准入条件已满足，**PASS 仅限文档与契约范围**。新 Backend 的媒体身份、Library/Progress、Calendar、Provider、方案 C 同步、全新 Schema、权限/错误/事务与文件归属已足够开始编码；运行实现、真实来源、账户授权、HTTP/MCP 互操作和备份恢复均未验证，相应范围保持 NOT RUN。Batch11 整体不通过、不宣称已启动后续批次。
