# 工程工作流 #11 — Phase 1 验收报告（2026-12-20）

## 1. 结论

**Phase 1 通过。** 日常开发工作流已完成真实验收：独立缺陷修复经 Draft PR、真实 CI、Ready 后合入主线；CI 去重编排经真实 push、Draft、Ready、就绪后 synchronize、取消替代、同 SHA 再就绪与新编排 main 全量验证；主线保护已按 Owner 单独授权配置，并以受控正反例验证；旧/新编排同输入成本对照已用真实 Actions 数据完成。

- PR #17 已在 Owner 明确确认后以 squash 合入 main：merge commit `2f8d0eb28f3bc06cf2595e63b365ef345cc4b3ab`。
- 主线保护生效，**未开启自动合并**（`allow_auto_merge=false`）；高风险变更仍保持人工 Owner 确认。
- 按 Owner 指示，**完成 Phase 1 后停止**：未进入 Phase 2，未构建/分发候选包，未创建 tag，未发布。
- 报告中的时间均为 2026-12-20（Asia/Shanghai）；运行链接指向公开 GitHub Actions。证据截止约 20:30。

## 2. 授权与边界

- Owner 先授权本地修改、提交、推送、创建及更新 PR、转 Ready、CI 验证与必要独立缺陷修复；高风险合并、仓库设置修改、正式发布需单独确认。
- Owner 随后接受独立只读子代理复核替代 Astra，明确授权将 PR #17（base `16171376`、head `e143096d`）squash 合入 main，并授权合并后的主线回归与 CI 成本对照。
- 主线回归通过后，Owner 单独授权按 RFC 配置主线保护并做受控验证，保留回退方案，不开启自动合并；Phase 1 验收后停止，不进入 Phase 2、不发布。
- 未触碰 PR #8 与既有脏重构工作区；未修改发布入口或执行对外发布。

## 3. 缺陷修复与主线回归

### 3.1 PR #27 · Bangumi 公开事件隐私断言

- 独立测试 PR：分支 `fix/bangumi-public-events`，原候选 `278f8a7e` + 本地复核加固 `78adbc0c`，仅改 `backend/tests/backend/integration/test_browser_agent_bangumi_tools.py`。
- 修复随机 ID/时间戳/digest 含 `253` 的误报；保留并加强业务字段、业务文本与敏感主体 ID `253` 的阻断，允许 `sequence`/`latency_ms` 的合法整数 `253`。实际 CI 失败日志确认为 `occurred_at` 微秒片段误报，无真实泄露。
- 本地目标文件 6 passed，Ruff/格式通过；真实 Draft → Ready 后旧编排 12 项检查全部成功，squash 合入 `0ac9bdc50e941daf590879262aa887c631d03746`。探针/PR 已关闭或合并，分支未混入其他改动。

### 3.2 PR #28 · ChatPage 审批忙碌态与测试隔离

- 复用本地候选 `0f889ac1`，在最新 main 同步为 `3d6a5c3949f32c4956c056c3393242fa55d7f072`。
- 产品侧仅让审批按钮在初始化水合/运行期间保持忙碌禁用，不放宽后端审批校验；测试侧重置 mock 队列并等待按钮可用，不延长固定超时或跳过用例。
- 最新 main 本地复验：ChatPage 文件连续两轮 68 passed，`pnpm typecheck` 退出码 0，变更文件 ESLint 0 errors（1 条既有 warning）。真实 Draft → Ready 旧编排 12 项全部成功，squash 合入 `161713760f73bb4218d92b7bdd36a06218a321d0`。
- 合入后主线 `16171376` 的 [frontend-quality 50609833035](https://github.com/ShowayLiao/OtakuNeko/actions/runs/50609833035)、[business-offline 50609833213](https://github.com/ShowayLiao/OtakuNeko/actions/runs/50609833213)、[harness-offline 50609833091](https://github.com/ShowayLiao/OtakuNeko/actions/runs/50609833091) 全部成功，原主线 ChatPage 红灯消除。

## 4. PR #17 · CI 去重与固定必需汇总

### 4.1 最终内容与复核

- 最终 head `e143096d720298e5bc18222366dcaa2622150671`，base `161713760f73bb4218d92b7bdd36a06218a321d0`；包含事件矩阵、Draft fail-closed 范围判定、并发分组、`always()` 单一汇总、`evaluate_summary` 逐项核对、最小权限及收紧后的 `total_count`/非期望结论校验。
- 本地离线：新增负例先红后绿；定向 CI/合同测试 83 passed、完整治理 215 passed、Ruff 通过；合并树后端 89 passed、ChatPage 68 passed、typecheck 通过、reload Playwright 连续三次 3 passed。真实 jobs API 返回体回放成功轻量 PASS、失败 Draft FAIL。
- 独立复核：Owner 接受独立只读子代理替代 Astra。最终绑定 base `161713760f73bb4218d92b7bdd36a06218a321d0`、head `e143096d720298e5bc18222366dcaa2622150671`，时间 18:45:36 +08:00，结论 **APPROVE，无阻塞缺陷**。残余风险为同 SHA 旧结果语义、保护配置、tag/manual/merge_group 未实测等，均未冒充已解决。
- Owner 于 2026-12-20 19:54 明确确认上述最终 base/head 后，PR #17 以 squash 合入为 `2f8d0eb28f3bc06cf2595e63b365ef345cc4b3ab`。

### 4.2 真实事件证据摘要

完整逐作业表见同目录的 Phase 1 证据记录；关键结论：

| 场景 | 真实 run（节选） | 结果 |
| --- | --- | --- |
| 功能分支 push 轻量 | `50610039239`、`50610693337`、`50612734847`、`50615040937` | 只启动 scope、治理、轻量汇总 3 个作业，全部 success，约 42–48s |
| Draft 按范围/全量 | `50610698968`（head `b4d3c858`，实际检出 `ce65f0d3…`） | 修改 CI 触发全量，六项全部 success，`CI draft scope summary` success；8 个启动作业 1379s ≈ 22.98 分钟 |
| 取消替代 | `50610042942 → 50610698968`；`50612657317 → 50612740559`；`50613821284 → 50613885542` | 同 PR 新运行取消旧运行；被取消 run 汇总如实 failure；替代 run success |
| Ready 与就绪后更新 | `50612740559`、`50613885542`、`50615046836` | 六项全量真实执行并 success，产生固定名 `CI required summary` success；实际检出为合并结果 `d9541c75…` / `4cf80a05…` |
| 同 SHA 转回 Draft 再 Ready | `50613821284`（draft）与 `50613885542`（再次 Ready），head `3464bc7b` | 旧 `CI required summary`（`156175698851`）仍保留；再次 Ready 生成新的独立 `CI required summary`（`156179418912`）success；风险语义由下方保护受控验证补充 |
| 最终 head 全绿 | `50615040937`（push）、`50615046836`（Ready synchronize） | 最终 head `e143096d` 检查全部通过或按预期 skipped，两个汇总来源均为 GitHub Actions app `15368` |

未授权/未启用的 `merge_group`、tag、`workflow_dispatch` 新编排未实跑；不为演练创建 tag。离线事件映射与负例测试覆盖这些分支。旧编排下 main 中间提交 `0ac9bdc5` 的两次旧运行被下一 main push 取消；新编排下 main 使用 run_id 独立组，不取消每次回归。

### 4.3 合并后新编排 main 全量

合入 #17 后 main 为 `2f8d0eb28f3bc06cf2595e63b365ef345cc4b3ab`，触发唯一 `ci` push run [50621863494](https://github.com/ShowayLiao/OtakuNeko/actions/runs/50621863494)，成功：

- 实际检出 `2f8d0eb28f3bc06cf2595e63b365ef345cc4b3ab`（CI scope 日志确认）。
- 实际启动 8 个作业：CI scope 5s、Batch11-B 235s、CCO-R1.2 175s、C5 59s、前端 lint/typecheck/unit/build 117s、Inspector 75s、离线 Playwright 749s、`CI main summary` 5s；独立治理 skipped。六项覆盖全部 success，总 1420s ≈ 23.67 分钟。
- 汇总检查为 `CI main summary`（check run `156205061310`），未占用 `CI required summary` 名称；main 回归通过。

## 5. 同输入成本对照（真实数据）

口径：一次功能分支 push + 一次 PR 更新；实际启动作业数包含 scope、治理、汇总，不含 skipped caller；执行秒数为各启动作业 `started_at → completed_at` 之和 ÷ 60。全部为 GitHub 托管 runner、同一仓库与相同锁文件；旧样本/新样本分别运行，排队与缓存波动保留，不作外推。

- 纯文档补丁：旧探针 #29 head `19dbe6b0a509a27acc250b6c6b986d8abd1d6c10`；新探针 #31 head `0e8b59acb8890092a61c6cca07d153f85e8688d5`，均只新增同一份 `docs/reports/ci-cost-probe-docs-2026-12-20.md`（新分支 cherry-pick 同一补丁）。探针均不合并。
- 业务后端代码补丁：旧探针 #30 head `6e6fd28c8cde070e1c358d89dbaa77457ca7072f`；新探针 #32 head `821d7beed9d90556b5052eab85979cc02327bf16`，均只新增同一个占位测试 `backend/tests/backend/test_ci_cost_probe_2026_12_20.py`。探针均不合并。

### 5.1 纯文档改动

| 编排 / 状态 | push 实际作业 / 秒 | PR 更新实际作业 / 秒 | 合计 | 覆盖 |
| --- | --- | --- | --- | --- |
| 旧编排（#29） | 6 / 1340s（business 293、frontend 825、harness 222） | 6 / 1399s（314、844、241） | **12 作业 / 2739s = 45.65 分钟** | 每个事件都跑旧三套 workflow 的全部六项，共两遍 |
| 新编排 Draft（#31） | 3 / 39s（scope 5、治理 27、轻量汇总 7；run `50621937761`） | 3 / 44s（scope 7、治理 31、Draft 汇总 6；run `50621979084`） | **6 作业 / 83s = 1.38 分钟** | push 仅治理；Draft 文档范围仅治理，按设计不跑其余五项 |
| 新编排 Ready（#31 转 Ready） | 3 / 39s（同上） | 8 / 1302s（scope 5、Batch11-B 237、CCO-R1.2 183、C5 71、前端构建 142、Inspector 97、Playwright 560、required summary 7；run `50622229362`） | **11 作业 / 1341s = 22.35 分钟** | 六项全量全部 success，`CI required summary` success（check run `156205372536`，GitHub Actions `15368`） |

- Draft 合计作业数减少 6（-50%），执行分钟减少约 **97.0%**；Ready 合计作业数减少 1（-1/12），执行分钟减少约 **51.0%**，且保留全部六项必跑。
- 旧编排不区分 Draft/Ready：旧 workflow 不监听 `ready_for_review`，Draft 转 Ready 本身不触发新 run；旧 PR 每次 push/update 都按上表重复全量。因此旧 Ready 的单次 push+PR 更新成本与旧 Draft 实测相同（12 作业 / 45.65 分钟），未另造重复旧 Ready 样本。

### 5.2 业务后端代码改动

| 编排 / 状态 | push 实际作业 / 秒 | PR 更新实际作业 / 秒 | 合计 | 覆盖 |
| --- | --- | --- | --- | --- |
| 旧编排（#30） | 6 / 1481s（business 268、frontend 1035、harness 178） | 6 / 1643s（309、1062、272） | **12 作业 / 3124s = 52.07 分钟** | 旧三套 workflow 全部六项，共两遍 |
| 新编排 Draft（#32） | 3 / 39s（scope 4、治理 28、轻量汇总 7；run `50621942488`） | 3 / 252s（scope 7、Batch11-B 240、Draft 汇总 5；run `50621983386`） | **6 作业 / 291s = 4.85 分钟** | push 仅治理；Draft 业务范围只跑 Batch11-B，其余 skipped，汇总 success |
| 新编排 Ready（#32 转 Ready） | 3 / 39s（同上） | 8 / 1479s（scope 5、Batch11-B 313、CCO-R1.2 159、C5 40、前端构建 198、Inspector 83、Playwright 674、required summary 7；run `50622531235`） | **11 作业 / 1518s = 25.30 分钟** | 六项全量全部 success，`CI required summary` success（check run `156206813410`，GitHub Actions `15368`） |

- Draft 合计作业数减少 6（-50%），执行分钟减少约 **90.7%**；Ready 合计作业数减少 1（-1/12），执行分钟减少约 **51.4%**，六项全部保留。
- 旧 Ready 同上：旧编排对 Draft/Ready 无差别，单次更新成本与旧 Draft 实测相同。

结论：真实同输入样本表明，新编排在 Draft 与 Ready 两种状态下都减少重复全量执行和合计运行分钟数，同时 Ready 保留全部六项必跑；Draft 的范围裁剪按路径映射有意跳过不相关门禁。未以推算值替代实测。两个新探针 PR #31/#32 及其分支不合并，验证后关闭。

## 6. 主线保护配置与回退

### 6.1 变更前快照

在 `main=2f8d0eb2` 上只读保存：`branches/main/protection` 返回 HTTP 404 `Branch not protected`；branch `protected=false`、`protection.enabled=false`、必需检查为空、`enforcement_level=off`；rulesets `[]`；`allow_auto_merge=false`；merge/squash/rebase 允许、`delete_branch_on_merge=false`；Actions 工作流默认权限 read。原始响应保存在操作者本地受控目录，不包含秘密。

### 6.2 已应用的规则（经典分支保护）

`PUT /repos/ShowayLiao/OtakuNeko/branches/main/protection` 返回 200，随后 GET 回读确认：

- `required_status_checks.strict = true`；仅要求 `CI required summary`，且 `app_id = 15368`（GitHub Actions）——同名状态若来自其他来源不满足。
- `required_pull_request_reviews.required_approving_review_count = 0`，`dismiss_stale_reviews = true`：要求经 PR 合入，不强制额外人工批准数（Owner 单人维护），过期 review 失效。
- `enforce_admins.enabled = true`：管理员同样受保护；`allow_force_pushes=false`、`allow_deletions=false`。
- branch `protected=true`、`enforcement_level=everyone`；rulesets 仍为空；`allow_auto_merge=false`。**未开启自动合并**，也未配置自动风险分类；高风险合并仍由 Owner 明确确认，保持人工合并。

### 6.3 回退方案

- 因变更前无保护、无规则集，回退为 `DELETE /repos/ShowayLiao/OtakuNeko/branches/main/protection`（或置空保护），恢复快照中的无保护状态；保持 `allow_auto_merge=false`，不修改其他仓库设置。
- 变更前原始 branch/rulesets/仓库设置已保存；如需部分回退，可仅移除 `required_pull_request_reviews` 或收紧/放宽检查，但任何放宽须 Owner 重新确认。
- 本次验证全部符合预期，**未触发回退**；若保护导致无法合并正常低风险 PR，先暂停自动流程并按上述方案回退，再定位。

## 7. 受控正反例验证

所有受控 PR 均为临时探针，不合并；正向放行使用普通文档验收报告 PR 实际合入。保护生效后 `gh pr merge` 未使用 `--admin`/`--auto`。

| 用例 | 受控对象 | 实际结果 |
| --- | --- | --- |
| 可信必需检查缺失/未完成 | PR #32（head `821d7bee`）Ready 后全量仍在执行、`CI required summary` 尚未上报 | `mergeStateStatus=BLOCKED`；尝试 `gh pr merge 32 --squash` 退出码 1：`base branch policy prohibits the merge`，PR 保持 OPEN 未合并 |
| 同名非可信检查 | 向 PR #32 head 用 Owner 用户 token 创建 commit status：`context=CI required summary, state=success`（status id `62106351689`，creator 类型 User） | 只有该用户状态时仍 `BLOCKED`，实际合并尝试被拒；之后 GitHub Actions 可信 run `50622531235` 的 `CI required summary` success（check run `156206813410`，app `15368`）才使 `mergeStateStatus=CLEAN` |
| 旧基线 | PR #33（head `19dbe6b0`，基于旧 main `16171376`，落后当前 main `2f8d0eb2` 一个提交）；Ready run `50623866551` 六项与 `CI required summary` 全部 success | `mergeStateStatus=BEHIND`，被严格基线阻断；尝试 `gh pr merge 33 --squash` 退出码 1：`the head branch is not up to date with the base branch`，PR 保持 OPEN 未合并，探针关闭 |
| 同 SHA 旧绿灯 | PR #31（head `0e8b59ac`，base `2f8d0eb2`）：首次 Ready run `50622229362` 全量成功，`CI required summary` check run `156205372536` success，`mergeStateStatus=CLEAN`；随后转回 Draft（run `50623646945`，`CI draft scope summary` failure `156206897848`）并立即再次 Ready（新 run `50623695658`） | 旧 check run 仍保留在 SHA 上；新 run 未完成期间 `mergeStateStatus=BLOCKED`，旧绿灯不能放行；新 run 完成（Playwright 与六项 success）后生成新的独立 `CI required summary` check run `156210074019` success，随后才恢复 `mergeStateStatus=CLEAN`；探针关闭不合并 |
| 正向放行 | 本验收报告文档 PR（仅 `docs/reports/` 新增，普通低风险，基于最新 main） | Draft/Ready 真实新编排全量成功、可信 `CI required summary` success 后 `mergeStateStatus=CLEAN`，按普通文档授权实际 squash 合入（合并记录见 GitHub PR 时间线） |
| 未获确认的高风险 | PR #17 本身（修改 CI 工作流） | 全程保持 Draft/人工确认，直到 Owner 明确确认最终 base/head 后才合并；保护规则不承担风险识别，自动合并保持关闭，由 Owner 人工把关 |

补充：PR #31 在受保护状态下首次 Ready 时已是 `CLEAN`，说明正向条件可满足；同 SHA 再就绪期间为 `BLOCKED`，新 run 完成后恢复 `CLEAN`。该实测证明经典保护的必需检查判定不把旧绿灯当作本次新运行的替代；受控探针 PR #31/#32/#33 均已关闭且未合并。

## 8. 残留限制与停止边界

- `merge_group`、tag、`workflow_dispatch` 在新编排下未实跑；`merge_group` 未启用，不为演练创建发布 tag。离线故障/事件矩阵测试覆盖其名称与失败阻断。
- 自动合并保持关闭，低风险自动合并清单未启用；按 RFC 开放自动合并本身不是 Phase 1 完成条件。风险分类/高风险确认继续由 Owner 与流程人工执行。
- 已合并的 PR #17 分支/其他已合并分支是否删除不是验收条件，未执行破坏性清理；临时探针 PR 关闭且不合并。
- **Phase 2 未开始**：未选候选需求、未构建 wheel/前端候选包、未执行 Windows/Compose 启停或合成旧库升级恢复；未创建 tag、GitHub Release、镜像或部署，未调用真实外部模型/数据。
