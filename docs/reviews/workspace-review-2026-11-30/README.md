# 工作区代码 Review（2026-11-30）— 批次执行协议

> 本文件是各批次 Reviewer 的唯一执行协议；凡与此冲突的提示词以本文件 + Lead 消息为准。

## 1. 背景与审查范围

- 仓库：`.`（重建 worktree），分支 `refactor/unified-tool-registration`，HEAD `bcade8b`。
- 待审对象：**未提交工作区**（2026-11-16 至 11-30 累积的多特性实现）：
  - tracked 修改/删除 delta（`git diff HEAD`）；
  - 全部 untracked 新代码/测试/文档。
- 不逐行审阅未改动的既有基线（其验收以 `docs/reports/` 为准）；只在确认调用点/契约一致性时抽查。
- 二进制截图/资产已排除（见 `.artifacts/review-2026-11-30/NON-SOURCE.md`）。
- 每批清单：`.artifacts/review-2026-11-30/Bxx-files.md`（含文件状态、+/- 行数）。
- 全量索引：`.artifacts/review-2026-11-30/INDEX.md`。

## 2. 硬性规则

1. **只读源码**。仅允许写两个产物：本批报告 `docs/reviews/workspace-review-2026-11-30/Bxx.md` 与摘要 `.artifacts/review-2026-11-30/Bxx-summary.json`。不得修改/删除/新建任何源码、配置、测试或文档。
2. 禁止 git 写操作：`add/commit/stash/checkout/reset/clean/restore`；禁止触碰旧 worktree `<LEGACY_WORKSPACE>`（只读参考）。
3. 禁止 `uv sync`、`pnpm install`、`npm install`、网络写接口、启动长期服务/全量测试套件（Lead 统一跑门禁）。
4. 允许：read / grep / glob / `git diff HEAD -- <path>` / `git show HEAD:<path>` / `git log` / `git ls-files`。必要时可对**单个**测试文件做静态无法判断的 spot check，命令与退出码必须记入报告；若失败于环境问题，记录后继续，不要反复尝试。
5. 不要审查未改动的基线文件；不要凭记忆断言文件内容，一切结论必须有 `file:line` 证据。
6. 不报纯风格偏好、理论极端情况、与本批无关的历史问题；区分 **NEW（本次未提交改动引入）** 与 **PRE-EXISTING（既有）**，既有问题不计入阻塞（可列入备注）。
7. 泄漏敏感信息：报告中不得粘贴密钥、token、完整 provider payload；用 `<redacted>`。

## 3. 每批评审流程

1. 读 `AGENTS.md` 的 Review/验证相关规则（全文很短，重点看「Batch 执行与验收」「按需规则与执行方式」）。
2. 按需读 `ARCHITECTURE.md`、`CONTRACTS.md` 相关章节（用 grep 定位标题，不要全文通读），以及本批对应的 ADR/contract 文档（见批次表）。
3. 读本批 manifest，按「源码优先、测试其次」排序。
4. tracked 修改文件：先 `git -c core.safecrlf=false diff HEAD -- <path>` 看 delta；需要上下文时读完整文件（或相关段）。删除文件：`git show HEAD:<path>`，并用 grep 检查其功能/调用点是否已有替换实现（尤其 B05 的 `bangumi_agent_tools.py`）。
5. untracked 文件：读全文；超大文件（>1k 行）按结构分段读关键路径。
6. 测试文件：读新增/修改测试确认意图与断言质量即可（可 skim），重点找「测试未覆盖的风险」「测试断言与实现不符」「测试本身在验证错误行为」；不逐行 review 测试风格。
7. 每条 finding 必须：读周围上下文 + grep 调用点/定义，确认真实可触发后写入。给 `file:line`、代码证据（短引用）、影响、修复建议、置信度（高/中）。
8. 跨批问题只记入「跨批备注」，由 Lead 汇总，不要深挖其他批次。

## 4. 严重度定义

- **P0（阻塞）**：安全/隐私泄漏（密钥、原始 reasoning、越权数据）、权限绕过、数据丢失/损坏、不可逆副作用、契约破坏导致真实调用失败、崩溃/死锁/资源泄漏。
- **P1（阻塞）**：明确逻辑错误（真实触发路径）、竞态、状态机违规、验收标准不满足、幂等/重试语义错误、关键异常路径吞错。
- **P2（非阻塞）**：可维护性问题、测试覆盖缺口、轻微契约漂移、错误信息/日志问题。
- **P3（非阻塞）**：nit / observation / 建议。
- 只报真实、可操作的问题；单批阻塞问题建议 ≤10 条，宁精不滥。

## 5. 报告模板（`docs/reviews/workspace-review-2026-11-30/Bxx.md`）

```markdown
# Bxx — <批次标题>

## 1. 范围与覆盖
- manifest：N files, +A/-D；完整阅读 X 个、略读 Y 个（列关键文件）
- 已读契约/ADR：...
- 执行的命令与退出码（若有）

## 2. 阻塞问题（P0/P1）
### [Bxx-1][P1][correctness][NEW] <标题>
- 位置：`path:line`（相关 `path:line`）
- 证据：<短代码引用/调用链>
- 问题：...
- 影响：...
- 建议修复：...
- 置信度：高/中

## 3. 非阻塞问题（P2/P3）
简表：| ID | 级别 | 位置 | 问题 | 建议 |

## 4. 契约/架构合规检查
| 检查项 | 结论 | 证据 |
（如：依赖方向、可信 Context、Policy/Approval 必经、内存/安全边界、schema 兼容）

## 5. 测试与验证观察
- 覆盖缺口 / 断言问题 / 未运行项及原因

## 6. 跨批备注
- 给其他批次/Lead 的线索（含 file:line）

## 7. 结论
- 判定：PASS / PASS WITH NOTES / FAIL（FAIL 需至少一个 P0/P1）
- Top 风险（≤3）
- 覆盖声明：本批源码文件是否全部覆盖；哪些只 skim 及原因
```

## 6. 摘要 JSON（`.artifacts/review-2026-11-30/Bxx-summary.json`）

必须为合法 JSON（utf-8，无注释）：

```json
{
  "batch": "B01",
  "verdict": "PASS | PASS_WITH_NOTES | FAIL",
  "reviewed_files": 0,
  "fully_read": 0,
  "skimmed": 0,
  "blocking": [
    {"id": "B01-1", "severity": "P0|P1", "file": "backend/src/...", "line": 123,
     "title": "...", "category": "correctness|security|contract|data|architecture|test", "new": true}
  ],
  "nonblocking_count": 0,
  "coverage_gaps": ["..."],
  "top_risks": ["..."],
  "notes": "..."
}
```

## 7. 完成标准

1. 报告与 JSON 已写入。
2. 在共享任务板把本批任务标记 `complete`（`team_task_get` 拿最新 revision，再 `team_task_update`）。
3. `send_message` 给 `lead`：batch id、verdict、阻塞问题数与一句话标题列表、最大风险、是否覆盖完整。**不要**在消息里重复整篇报告。

## 8. 批次表

| 批次 | 主题 | 文件/+行/-行 | 清单 | 报告 | 重点文档 |
|---|---|---|---|---|---|
| B01 | harness_core contracts / lifecycle / ports + 契约与生命周期测试 | 56 / +8294 / -180 | `B01-files.md` | `B01.md` | CONTRACTS §1.3/1.8/1.9、ADR-0022/0030/0031、docs/contracts/* |
| B02 | harness_core runtime / loop / context / policy / state / tools / events + P4–P9 测试（Lead） | 44 / +5661 / -388 | `B02-files.md` | `B02.md` | CONTRACTS §1、ADR-0014/0028/0032 |
| B03 | harness_application（assist、reference_resolution）+ harness_host（trace/debug） | 20 / +3657 / -132 | `B03-files.md` | `B03.md` | CONTRACTS §1.3/§8.9、ADR-0032 |
| B04 | harness_adapters（model approval reviewer、attachments、fakes） | 21 / +1655 / -82 | `B04-files.md` | `B04.md` | CONTRACTS §1.3、附录 A |
| B05 | otakuneko_backend：HTTP/assist/attachments/structured messages/MCP/browser agent | 51 / +14077 / -2495 | `B05-files.md` | `B05.md` | CONTRACTS §8.9、ADR-0031、docs/compatibility/* |
| B06 | otakuneko_personal + personal_infrastructure（learning/memory/evidence） | 33 / +5753 / -148 | `B06-files.md` | `B06.md` | contracts/personal-memory-learning-v2、ADR-0022 |
| B07 | otakuneko_services + infrastructure + migrations | 44 / +5074 / -106 | `B07-files.md` | `B07.md` | docs/migration/backend-schema.md、service-contracts |
| B08 | frontend chat / agent / structured messages / interaction panel + e2e | 59 / +10938 / -1063 | `B08-files.md` | `B08.md` | ADR-0031、docs/contracts/structured-message-input-v1、docs/compatibility/frontend-protocol |
| B09 | frontend media / library / collections / weekly plan / media assist | 56 / +10096 / -1886 | `B09-files.md` | `B09.md` | service-contracts、ADR-0022 |
| B10 | frontend personalization / settings / shell / app / remaining | 21 / +6274 / -24 | `B10-files.md` | `B10.md` | ADR-0011、docs/contracts/personal-memory-learning-v2 |
| B11 | root scripts、CI、契约与设计文档、ADR/report 一致性 | 79 / +10799 / -225 | `B11-files.md` | `B11.md` | ARCHITECTURE、CONTRACTS、全部 ADR/contracts、start_all.ps1 |

## 9. 已知背景（不要重复发现）

- `uv run --locked python -m mypy src` 在本次改动开始前既有失败（上游报告已记录），属 PRE-EXISTING；若你发现**本次新增**类型错误可报。Lead 会统一跑门禁。
- 上游报告（`docs/reports/`）声称 pytest / ruff / 前端 vitest + typecheck 为 PASS；Review 时可质疑其覆盖，但不要重复跑全量。
- `docs/frontend-qa/` 下的截图与 JSON 审计产物是证据，不作为代码审阅对象（B11 仅需确认其结论与代码现状是否一致）。
