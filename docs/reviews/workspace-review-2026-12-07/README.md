# 2026-12-07 分批代码审查轮次（workspace-review-2026-12-07）

本文件是本轮审查的权威执行协议。所有审查者（Reviewer）必须先完整阅读本文件，再按各自批次清单执行只读审查。

## 0. 一句话目标

对 `ab2a197`（2026-11-30 上轮审查收尾提交）之后产生的**全部代码/文档/数据改动**做分批、只读、可复核的代码审查，产出每批报告与统一汇总；识别真实可触发的阻塞问题（P0/P1），区分 NEW 与 PRE-EXISTING，非阻塞问题只记录不实施。

## 1. 范围（Scope）

审查范围 = 以下三部分之和，不含范围外内容：

1. **已提交增量** `ab2a197..HEAD`（HEAD = `da5514c`）。含两个提交：
   - `2135125` feat(model): provider usage telemetry / request evidence / call metadata；
   - `da5514c` feat(benchmark): freeze cache-v2 business dataset and live capture infrastructure（含 `benchmarks/cache-v2/` 约 3.97 万行 JSON 数据、`benchmarks/cache-v1/`、`backend/benchmark/` 代码与测试、渲染/运行脚本、报告）。
2. **未提交 tracked 修改**（`working-tree vs HEAD`，133 个文件）。
3. **未跟踪新文件** `untracked (new vs HEAD)`（约 227 个文件，含 Run Inspector 前端、RI/TMDB/benchmark 报告与计划、context-v1 evals 数据、新 ADR/契约/迁移）。

**不在审查范围**（记录在 `NON-SOURCE.md`，不逐行审阅）：二进制截图/QA 产物、SQLite journal/wal/shm、临时调试目录与凭据残留文件、生成缓存。B10 只做存在性/安全/卫生检查。

**非目标**：不修改任何源码；不修复发现的问题；不运行完整测试套件（由 Lead 统一执行门禁）；不做 git 写操作（不 commit/stash/checkout/reset/clean）；不访问旧 OtakuNeko worktree 的未提交内容；不安装依赖（禁止 `uv sync` 之外的联网安装、禁止 `pnpm install`）。

## 2. 基线与文件清单

- 每批文件清单：`.artifacts/review-2026-12-07/Bxx-files.md`（B01–B10）。
- 基线列语义：
  - `committed ab2a197..HEAD`：已提交内容。用 `git -c core.autocrlf=false show HEAD:<path>` 读取；变更对照用 `git -c core.autocrlf=false diff --ignore-cr-at-eol ab2a197..HEAD -- <path>`。
  - `working-tree vs HEAD`：未提交修改。用 `git -c core.autocrlf=false diff --ignore-cr-at-eol -- <path>` 看 diff，Read 看全文。
  - `untracked (new vs HEAD)`：新文件，直接 Read。
- **行尾噪声**：仓库无 `.gitattributes`，工作区 CRLF 导致 `git diff` 出现整文件 diff。禁止把行尾/换行差异当作代码改动报告；统计真实改动必须加 `--ignore-cr-at-eol`。
- 已删除文件 `backend/src/harness_core/ports/context_provider.py` 在清单中仍会以 working-tree 条目出现，审查其删除是否彻底（引用清理、契约更新、测试替换）。
- 同一文件可能出现在两个批次的不同基线上（例：`harness_core/runtime/engine.py` 的 committed 部分在 B02、working-tree 部分在 B01）。按清单归属批次审，跨批次影响写入报告 §6。

## 3. 严重性与阻塞标准

- **P0 阻塞**：安全漏洞/权限绕过/凭据泄漏、数据丢失或损坏、持久化/迁移不可逆错误、已冻结契约被破坏、生产路径不可用。必须阻塞。
- **P1 阻塞**：功能正确性错误、状态机/幂等/竞态/恢复缺陷、验收标准未满足、明显的契约不一致、可触发的前端严重回归。必须阻塞。
- **P2 非阻塞**：健壮性缺口、可维护性问题、测试覆盖缺口、性能隐患但无实际触发证据。记录不阻塞。
- **P3 非阻塞**：风格/命名/文档措辞/理论风险。记录不阻塞。

判定规则（重要）：
1. 只报告**真实可触发**的问题；给出 `file:line`、触发路径和影响。无法构造触发路径的理论风险归 P3。
2. 标注 **NEW**（本次增量引入）或 **PRE-EXISTING**（既有代码，非本轮增量）。PRE-EXISTING 只在被本轮改动实质影响时报告。
3. 不因 CRLF、格式、个人风格、无收益抽象优化要求修改（YAGNI/KISS/最小改动）。
4. 与 `ARCHITECTURE.md`、`CONTRACTS.md`、`docs/adr/` 冲突时，引用具体条款；重要语义变更属于契约问题而非风格问题。
5. 安全默认不变量：`backend/src/harness_core/` 不导入 web/ORM/厂商 SDK/MCP transport/adapters；Runtime 独占状态转换；ExecutionContext 服务端构造；Tool 必经 Registry/校验/Policy/Approval/Executor；副作用稳定 invocation/idempotency；原始 reasoning/密钥/provider payload 不进默认输出；InMemory 不称跨进程恢复。

## 4. 交付物与报告模板

每个批次必须产出两个文件（只允许写这两个文件，外加自己的临时命令输出；不得改源码/他人报告）：

1. `docs/reviews/workspace-review-2026-12-07/Bxx.md`（中文），模板：
   - §1 范围与材料：实际审阅文件清单、读法（全文/片段/结构校验）、coverage_gaps。
   - §2 阻塞问题（P0/P1）：每条含 `ID | 严重度 | NEW/PRE-EXISTING | 位置 file:line | 问题 | 触发路径/影响 | 证据 | 建议`。
   - §3 非阻塞观察（P2/P3）：可合并同类，简洁。
   - §4 契约/架构/安全审查：对照 ARCHITECTURE/CONTRACTS/ADR 的结论；明确未发现问题的关键不变量。
   - §5 测试与验证：若运行了定向命令，记录命令、工作目录、退出码、结果；否则写 NOT RUN 及原因。
   - §6 跨批次与文档一致性：与其它批次共享文件的影响、报告/计划/ADR 声称与代码是否一致、需要 Lead 复核的疑问。
   - §7 结论：`通过` / `有条件通过` / `阻塞`，一句话理由，P0/P1 计数。
2. `.artifacts/review-2026-12-07/Bxx-summary.json`：
   ```json
   {
     "batch": "B01",
     "title": "...",
     "verdict": "pass|conditional|blocked",
     "reviewed_files": 36,
     "fully_read": 30,
     "skimmed": 6,
     "blocking": [{"id":"B01-1","severity":"P1","new":true,"location":"path:line","summary":"...","trigger":"...","evidence":"..."}],
     "nonblocking_count": 5,
     "coverage_gaps": ["..."],
     "top_risks": ["..."],
     "notes": "..."
   }
   ```
   注意 JSON 中不得写原始 provider payload/密钥/用户敏感数据。

覆盖要求：清单中每个**源码/文档/配置**文件至少被读过主体内容；数据文件（`benchmarks/cache-v2/**`、`backend/evals/harness/baselines/**`）做结构/一致性/哈希校验并抽样，不逐行。`coverage_gaps` 必须如实列出未覆盖项及原因。

## 5. 批次、负责人与清单

| 批次 | 负责人 | 主题 | 清单 |
|---|---|---|---|
| B01 | reviewer-core | 上下文贡献重构（未提交 harness 流，ADR-0033） | `.artifacts/review-2026-12-07/B01-files.md` |
| B02 | reviewer-core | 模型用量遥测（committed 2135125）+ RunUsage 前端 | `B02-files.md` |
| B03 | reviewer-ri-backend | Run Inspector 后端 + 集成测试 + 报告 | `B03-files.md` |
| B04 | reviewer-ri-data | Run Inspector 前端数据层（api/graph/sequence/trace/stores/lib） | `B04-files.md` |
| B05 | reviewer-ri-ui | Run Inspector 前端 UI（components/App/styles） | `B05-files.md` |
| B06 | reviewer-services | 业务 Service 层 + Infrastructure + 迁移 + TMDB 源 | `B06-files.md` |
| B07 | reviewer-backend-api | otakuneko_backend：HTTP/Internal/MCP/Browser/Agent + 写入工具 | `B07-files.md` |
| B08 | reviewer-frontend | 前端应用改动（chat/collection/media/integrations/e2e） | `B08-files.md` |
| B09 | reviewer-benchmark | Benchmark/evals：cache-v1/v2、context-v1、统计与冻结 | `B09-files.md` |
| B10 | lead | 文档/契约/ADR/报告一致性 + 配置/CI/卫生 | `B10-files.md` |

## 6. 各批次审查重点

- **B01**：ADR-0033 统一 context contribution 后，删除 Provider Port/engine 分支是否彻底；是否残留双路径/第二套机制；context 贡献的 trust 标签、预算、截断语义；`personal_definitions.py` 能力注册与权限边界；`inspector_reads.py` 只读端口；`ask_user` 与人机交互语义。
- **B02**：usage 归一化（cache hit/miss、prompt/completion 分解）、request evidence 是否泄漏敏感内容、model call telemetry 的事件/投影/指标一致性、idle/estimate 语义；前端 RunUsage 展示是否与后端契约一致；`Token-Usage-Optimization` 报告声称与实现一致。
- **B03**：debug capture 的脱敏/截断/大小上限/故障隔离；run inspector 存储与读出（`run_inspector.py`/`run_inspector_contract.py`）的预算、前缀过滤、导出、生命周期；HTTP 端点鉴权与只读边界；RI8 诊断/transport 边界；契约 `harness-run-inspector-trace-v1` 与实现一致；测试是否覆盖故障路径。
- **B04**：inspector api client 的鉴权/SSE/重试/错误模型；graph/sequence/trace 推导正确性（时间顺序、父子关系、截断、大 payload）；stores 状态一致性；fixtures 与后端契约一致。
- **B05**：组件渲染安全（XSS/危险 HTML）、大 payload 性能与虚拟化、键盘/a11y、detailV2 语义；`toolchain.test` 与构建配置是否匹配。
- **B06**：TMDB provider（HTTP client、重试/超时/错误映射）、`credential_cipher`/`source_credential_store` 的密钥处理与日志泄漏、迁移 0021/0022 与实体一致性、provider merge/normalization/catalog routing 语义、`local_writes` 状态机与幂等、外部数据信任边界。
- **B07**：HTTP/内部 API 鉴权与信任边界；MCP write tools 的 Policy/Approval/幂等、账本与 reconciliation；`tmdb_tools`/`business_client` 身份传递；browser agent 工具授权；inspector 端点接线（与 B03 共享文件时注明）；`agent-media-collect` 契约一致性。
- **B08**：chat/SSE 状态机与重连、消息/预览 XSS、collection/FindWorksPanel 交互与批量选择、integrations/数据源密钥 UI、e2e fake server 一致性；不得把既有问题记为本轮新增。
- **B09**：benchmark 统计正确性（均值/方差/样本、cache 命中判定、成本估算、预算）、数据集冻结完整性（manifest/SHA256/排序/去重）、`render_run_html`/scripts 的注入与路径安全、context-v1 evals 数据与 suite/manifest 一致性；报告数字与数据是否自洽。
- **B10**：文档/ADR/契约/报告与代码一致性（重点：ADR-0033/0034/0035/0036/0037、compatibility/runbooks、Token-Usage/Cache-Benchmark/RI/TMDB 报告结论是否有代码支撑）；CI/门禁配置（`.github/workflows/harness-offline.yml`、`backend/scripts/batches.json`、`start_all.ps1`、compose/env 示例）；卫生与安全：未跟踪凭据残留、pnpm-lock 未纳入版本控制、CRLF diff 风险、.gitignore 覆盖。

## 7. 环境、命令与限制

- 工作目录：`.`。只读审查；只允许写 `docs/reviews/workspace-review-2026-12-07/` 下自己的 `Bxx.md` 与 `.artifacts/review-2026-12-07/` 下自己的 `Bxx-summary.json`（及临时日志可写在 `.artifacts/review-2026-12-07/tmp/<批号>/`）。
- 禁止：`uv sync`/`pnpm install`/任何联网安装；`git commit/stash/checkout/reset/clean`；修改/删除任何源码、文档、数据；触碰旧 worktree（`<LEGACY_WORKSPACE>`）；访问或修改真实用户数据库。
- Python 定向命令（仅在确认对判定必要且离线性时）：`cd backend`，`$env:UV_CACHE_DIR='.artifacts/review-2026-12-07/uv-cache'`，然后 `uv run --locked --no-sync python -m pytest <单个测试> -q --basetemp=...`。记录命令与退出码。不要运行完整测试套件。
- 前端定向命令：`cd frontend`，`pnpm exec tsc --noEmit`（或 `npx --no-install tsc --noEmit`）仅当必要；不要安装依赖。若命令因沙盒/环境失败，记 NOT RUN 并说明。
- 已知环境噪声（不是本轮代码问题，不要报告为阻塞）：pytest 默认 basetemp ACL WinError 5（用新 `--basetemp` 规避）；Windows IPv6 fixture 失败（pre-existing）；mypy 既有约 22 个错误（pre-existing）；CRLF 全文件 diff。
- 沙盒为 workspace-write；轮次内禁止运行会写工作区缓存的命令（除上述 `UV_CACHE_DIR` 指定目录）。

## 8. 协作与完成定义

1. 先在共享任务板 `team_task_get` 读取自己的批次任务，用当前 revision `claim`；完成后 `complete`。
2. 只写自己的两个交付文件；跨批次问题写在报告 §6 并通过 `send_message` 告知 Lead，不直接改他人报告。
3. 完成时 `send_message` 给 Lead，一行式：`Bxx 完成 | verdict | P0/P1 数 | 关键风险或“无”`。
4. 若发现疑似 P0（凭据泄漏/权限绕过/数据不可逆损坏），立即 `send_message` Lead，不必等报告完成。
5. 完成定义 = `Bxx.md` 已写 + `Bxx-summary.json` 已写 + 任务 `complete` + 消息已发。缺一不算完成。

## 9. 已知跨批次重叠（务必注意）

- `backend/src/harness_core/runtime/engine.py`：B02 审 committed 遥测改动；B01 审 working-tree 上下文贡献改动。同一函数可能两侧都动，跨批次结论写 §6。
- `backend/src/otakuneko_backend/internal_api.py` / `http_api.py`：B07 主审；其中 inspector/TMDB 接线与 B03/B06 相关，B03/B06 只做定向核对并在 §6 标注，不重复全文审查。
- `backend/src/harness_adapters/business/definitions.py` / `bundles.py`：B01 主审（能力注册），B07 关注 agent 工具暴露面，交叉点写 §6。
- `docs/reports/` 下各报告由对应功能批次审查其“声称 vs 实现”；B10 只负责跨报告一致性与索引完整性。
