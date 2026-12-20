# CI 去重事件矩阵与覆盖清单

`ci`（`.github/workflows/ci.yml`）是唯一直接监听事件的 CI 入口；`frontend-quality.yml`、`business-offline.yml`、`harness-offline.yml` 改为 `workflow_call` 可复用工作流，保留全部门禁命令、超时、只读权限与禁止 secrets/continue-on-error/upload-artifact 的约束。范围判定与汇总判定位于 `scripts/ci_gate.py`（仅标准库），回归测试位于 `backend/tests/harness/governance/test_ci_dedup.py` 与 `backend/tests/harness/contracts/test_batch06_workflow.py`。

## 事件矩阵

| 事件 / 条件 | 模式 | 运行 job | 上报的汇总检查 |
| --- | --- | --- | --- |
| `push` 到 `main` | full | 六项既有 job | `CI main summary` |
| `push` tag（`refs/tags/**`） | full | 六项既有 job | `CI release summary` |
| `push` 其他分支 | lightweight | `Governance static checks`（`pytest tests/harness/governance -q`） | `CI lightweight summary` |
| `pull_request` 且 `draft=true`（`opened`、`synchronize`、`reopened`、`converted_to_draft`） | draft | 按变更范围选择子集；未知、多范围、检测失败→全量六项 | `CI draft scope summary` |
| `pull_request` 且 `draft=false`（`opened`、`synchronize`、`reopened`、`ready_for_review`） | full | 六项既有 job | `CI required summary` |
| `merge_group` | full | 六项既有 job | `CI required summary` |
| `workflow_dispatch` | full | 六项既有 job | `CI manual summary` |

- 不监听 `edited`，避免修改标题/正文时用同 SHA 的绿色汇总覆盖失败或必需状态。
- `pull_request` 校验默认 merge ref（`refs/pull/<n>/merge`，PR 合并结果），不把 checkout 改成 head SHA。
- 所有事件共用单一 `summary` job（`if: always()`），按事件动态求值检查名；没有独立的 skipped 汇总 job，非本事件汇总名不会作为 skipped 检查出现。
- 固定必需名 `CI required summary` **只用于 Ready PR（`pull_request` 且 `draft=false`）与 `merge_group`**；`main`、tag、`workflow_dispatch` 仍运行全量六项 job 并执行同样的逐项失败阻断校验，但分别使用 `CI main summary`、`CI release summary`、`CI manual summary` 独立汇总名，手动运行不会在 PR head SHA 上产生固定必需检查。
- Draft 转 Ready 的同一 SHA 下旧 Draft 绿色汇总（`CI draft scope summary`）不满足必需检查；**同 SHA 再次 Ready 时旧 `CI required summary` 结果可能被复用的风险仍作为独立验收项保留**，命名隔离不能证明该风险已解决，需在后续步骤用严格基线/合并队列或新 head SHA 的协调实测验收。

## Draft 范围映射（fail-closed）

优先级：**全量范围规则优先于重叠的文档/代码范围**。`.github/**`（模板除外）、`scripts/**`（含 `scripts/example.md` 等 .md 文件）、共享配置/锁文件先判为全量；随后才判文档/治理规则，再判各代码家族；未映射路径仍回退全量。因此 `scripts/example.md` → 全量六项，`docs/scripts/example.md`、`frontend/README.md`、`.github/ISSUE_TEMPLATE/*.md` → 治理静态；模板例外 `.github/ISSUE_TEMPLATE/**` 与 `.github/PULL_REQUEST_TEMPLATE.md` 归治理。

| 变更路径 | 期望组件 |
| --- | --- |
| `*.md`、`docs/**`、`.agents/**`、`AGENTS.md`、`CLAUDE.md`、`CONTRIBUTING.md`、`README.md`、`ARCHITECTURE.md`、`CONTRACTS.md`、`.github/ISSUE_TEMPLATE/**`、`.github/PULL_REQUEST_TEMPLATE.md`、`backend/tests/harness/governance/**` | 治理静态 job |
| `frontend/**` | 前端 lint/typecheck/unit/build + 离线 Playwright + Inspector |
| `run-inspector/**` | Inspector |
| `backend/src/otakuneko_*`、`backend/business/**`、`backend/migrations/**`、`backend/tests/backend/**`、`backend/scripts/check_backend.py` | Batch11-B（PostgreSQL） |
| `backend/src/harness_*`、`backend/tests/harness/**`（governance 除外）、`backend/scripts/check.py`、`backend/scripts/batches.json`、`backend/scripts/evaluate.py`、`benchmarks/**`、`backend/benchmarks/**`、`backend/benchmark/**`、`backend/evals/**` | CCO-R1.2 + C5 |
| `.github/**`（模板除外）、`backend/pyproject.toml`、`backend/uv.lock`、`scripts/**`、任何未映射路径、多个范围家族同时命中、空文件列表之外的非法输入、git diff 失败/超时、超过 5000 个文件、超过 1 MB 输出 | 全量六项 job |

## 固定汇总检查语义

- 单一 `summary` job 使用 `needs: [scope, governance, frontend, harness, business]` 且 `if: always()`，按事件名表达式求值为 `CI required summary` / `CI main summary` / `CI release summary` / `CI manual summary` / `CI draft scope summary` / `CI lightweight summary`（未配置事件回退为 `CI summary (non-gate: <event>)`），即使上游失败、跳过或取消也会上报。
  - `CI required summary`：Ready PR 与 `merge_group`；`CI main summary`：`refs/heads/main` push；`CI release summary`：`refs/tags/**` push；`CI manual summary`：`workflow_dispatch`；`CI draft scope summary`：Draft PR；`CI lightweight summary`：其他分支 push。
- 汇总通过 GitHub API 读取当前 run 的逐个 job 结果，按叶子 job 名匹配（可复用 workflow 的 API 名称带调用 job 前缀，如 `Frontend gates / Frontend offline Playwright`），核对六个组件 job 与治理 job 的结论，防止可复用工作流整体成功掩盖内部跳过。
- 期望项必须为 `success`；缺失、`skipped`、`failure`、`cancelled`、`timed_out`、`neutral` 一律阻断。
- 非期望项只允许 `success` 或 `skipped`；`failure`、`cancelled`、`timed_out`、`neutral` 等其他结论或任何仍在 `pending` 的 job 一律阻断。
- `scope` job 结果必须成功，输出的 `mode`、`summary_kind` 与各范围标志必须与事件分类和允许的集合一致，否则阻断；jobs API 的 `total_count` 必须为非布尔整数且等于实际返回条数，缺失、类型错误、偏大或偏小都表示结果不完整或不一致并阻断。
- 汇总 job 仅有 `actions: read` 与 `contents: read`；不使用 secrets、`continue-on-error` 或 `|| true`。

## 并发与取消

- `group: ${{ github.workflow }}-${{ github.event_name }}-${{ github.ref }}-${{ (main 或 tag) && github.run_id || 'shared' }}`；`cancel-in-progress: ${{ !(main 或 tag) }}`。
- 并发键包含 `github.event_name`：同一 ref 上的 `push`、`merge_group`、`workflow_dispatch` 属于不同组，互不取消；同一 PR 的 `pull_request` 新 `synchronize` 与原 run 同组并 `cancel-in-progress: true`，淘汰过期运行；功能分支同事件 push 也淘汰该分支过期 push 运行。
- `main` 与 tag 组同时带 `github.event_name`、`ref` 与 `github.run_id` 且 `cancel-in-progress: false`，不会替换待运行任务，也不会让后一次合并取消前一次主线集成回归或发布全量。

## 覆盖清单

| 原有门禁 | 新触发与覆盖 |
| --- | --- |
| 前端 lint/typecheck/unit/build | Draft `frontend/**`；Ready/`merge_group`/main/tag/`workflow_dispatch` 全量 |
| 前端离线 Playwright | 同上 |
| Inspector 构建/单测/浏览器 | Draft `frontend/**` 与 `run-inspector/**`；全量事件 |
| Batch11-B 真实 PostgreSQL | Draft 业务后端路径；全量事件 |
| CCO-R1.2 累计门禁 | Draft harness 路径；Ready/`merge_group`/main/tag/`workflow_dispatch` 全量 |
| C5 context quality | 同上 |
| 治理静态回归 | 功能分支 push 轻量；Draft 文档/治理路径；全量事件由 CCO-R1.2 的 `pytest tests/harness` 覆盖 |

## 负例与验收

`backend/tests/harness/governance/test_ci_dedup.py` 覆盖：事件矩阵（`required`/`main`/`release`/`manual` 等）、路径映射正负例、多范围与未知路径升级全量、git 失败升级全量、四类全量汇总的成功与组件失败阻断、手动事件不能冒用 required 类型、汇总期望缺失/跳过/失败/取消/未完成/非法 Draft 子集/非法范围输出/API 不完整（含 `total_count` 缺失、非整数、布尔值、偏大、偏小）、非期望作业出现 `neutral`/未知结论、scope 或 caller 失败、内部跳过不被整体成功掩盖、CLI 退出码、workflow 静态约束（触发事件、并发、动态汇总命名与固定必需名唯一性、`always()`、逐项核对、最小权限、无 secrets/失败掩蔽）。真实 Actions 验证需按 run、event、head SHA、实际检出 SHA 与 suite/check 分列；手动运行成功不能替代 Ready 实证，同 SHA 再次 Ready 的旧结果风险单独验收。

## 真实运行证据（持续补充）

- 保留历史失败证据：`pull_request` Draft run [50491527631](https://github.com/ShowayLiao/OtakuNeko/actions/runs/50491527631)（head `3c40630c`）在 Batch11-B 与离线 Playwright 失败后，`CI draft scope summary` 如实失败；失败根因由独立测试 PR #27 与已合入的 #19 修复，不能以成功轻量 push 放行。
- 同步主线并加固汇总后，head `77fbd83f` 的 `push` run [50610039239](https://github.com/ShowayLiao/OtakuNeko/actions/runs/50610039239) 成功：实际启动 `CI scope`、`Governance static checks`、`CI lightweight summary` 三个作业，未选中的 caller 显示为 skipped；该汇总仅覆盖轻量治理，不构成合并放行证据。
- 同一 PR 的新提交淘汰旧运行：Draft head `77fbd83f` 的 `pull_request` run [50610042942](https://github.com/ShowayLiao/OtakuNeko/actions/runs/50610042942)（实际检出合并结果 `80f6064e4d884da565e3f2f69c571048c7991df1`）在新提交 `b4d3c858` 推送后被取消；其已启动的 Playwright 结论为 `cancelled`，随后启动的 `CI draft scope summary` 如实失败。替代它的 `pull_request` run [50610698968](https://github.com/ShowayLiao/OtakuNeko/actions/runs/50610698968)（实际检出合并结果 `ce65f0d3a1084dd499aebd3f1c989e159089a29b`，合并 `b4d3c858` 到 `16171376`）全量成功。
- head `b4d3c858` 的 Draft 全量运行 `50610698968` 实际启动 8 个作业（`CI scope`、Batch11-B、CCO-R1.2、C5、Inspector、前端 lint/typecheck/unit/build、离线 Playwright、`CI draft scope summary`；独立治理作业为 skipped），六项覆盖全部 `success`，汇总由本次 run 的 jobs API 叶子作业结论得出并成功；同一 head 的轻量 push run [50610693337](https://github.com/ShowayLiao/OtakuNeko/actions/runs/50610693337) 只启动 3 个作业并成功，两者互不取消。
- Ready 切换与就绪后更新：head `b4d3c858` 转 Ready 触发的 run `50612657317` 已按全量启动六项，但被新提交 `3464bc7b` 淘汰，随后 `CI required summary` 如实失败；替代它的 Ready `synchronize` run [50612740559](https://github.com/ShowayLiao/OtakuNeko/actions/runs/50612740559)（实际检出 `d9541c753fd62d71460176283f05febedb611aaf`）六项全部成功，`CI required summary` 成功（check run `156175698851`，GitHub Actions app `15368`）。同一最终 head 的轻量 push run [50612734847](https://github.com/ShowayLiao/OtakuNeko/actions/runs/50612734847) 只启动 3 个作业并成功。
- 同一 SHA 转回 Draft 再 Ready：head `3464bc7ba95c61e1d918a993be32ab635df8fe17` 先由 Ready 转回 Draft，触发 run `50613821284`（scope 成功、六项启动后因再次 Ready 被取消，`CI draft scope summary` 如实失败，check run `156176241140`）；随即在同一 SHA 再次 Ready，触发 run [50613885542](https://github.com/ShowayLiao/OtakuNeko/actions/runs/50613885542)（实际检出仍为 `d9541c753fd62d71460176283f05febedb611aaf`），重新执行六项并生成**新的** `CI required summary` 成功（check run `156179418912`）。同一 SHA 上旧的 check run `156175698851` 仍然保留，说明旧绿灯不会被新运行删除；新运行会独立重新判定，但旧结果是否会影响分支保护/自动合并仍须在保护规则与受控 PR 中验收，当前不得据此声称风险已解决。
- 真实 Draft、Ready、就绪后更新、取消替代与同 SHA 再次 Ready 的最终 head、run ID、实际检出合并结果 SHA、逐项结论和成本对照，以 `docs/reports/` 验收报告及对应 Actions 运行记录为准；本地静态/负例测试不替代远端证据。
