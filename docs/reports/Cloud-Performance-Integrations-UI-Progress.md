# Cloud Performance / Integrations / NekoMeow UI — 当前进度与验收证据

> 权威状态更新时间：2026-12-24（独立 Review 后的 R01–R06 修复轮）。本文件只把**最新已验证状态**作为当前结论；历史轮次的原始长表、旧环境阻塞与旧测试数量完整保存在 [归档记录](archive/Cloud-Performance-Integrations-UI-Progress-through-R22.md)，仅用于追溯，不再作为当前状态依据。

## 1. 结论与授权边界

- 长程目标保持 **active，尚未完成**。已完成工作有效，但仍不建议也不允许进入最终验收或宣称全部达标。
- 固定范围：B01（#50）→ B02（#52/#56/#53）→ B03（#51/#54）→ B05（#45/#46/#55）；排除 Issue 未实施、未评论、未关闭。
- 仅本地实施与验证。**没有 commit、push、Draft PR、合并、发布或生产部署**；用户本轮明确要求继续时不提交、不推送、不创建 PR。
- Owner 已确认 #56 契约：Cloud `server_multi_user` 仅每账号个人 BYOK TMDB；部署级 `OTAKUNEKO_TMDB_READ_ACCESS_TOKEN` 在 Cloud 不生效；`tmdb.api` local-owner 记录 Cloud 不适用。
- 真实 DeepSeek/TMDB/Bangumi/Web 等外部调用、生产网络/生产压测仍需 Owner 单独授权；本地可用 Docker/PostgreSQL 的合成数据验证不停止。

## 2. 工作树

- 任务工作树：`E:/HACCI/Documents/tools/OtakuNeko/.worktrees/fix-cloud-issues`，分支 `fix/cloud-issues`（无 PR）；其他工作树未修改。
- `base_sha`：`884af807b2f85a131be1f56c571c79c38df8ee8d`（origin/main）。
- `head_sha`：`e9d0ee1cb942077792850d3726f6a53fe5352127`（未变，为 origin/main + 未合并 PR #57 单提交；交付须披露叠加关系）。
- 所有本轮及此前改动仍未提交；`git status --short` 有 129 条状态记录（含新增报告/截图/测试）。

## 3. 最新执行单元状态（当前权威）

| 单元 | Issue | 最新状态 | 已完成与剩余 |
|---|---|---|---|
| B01-01 | #50 | IN_PROGRESS | 尚无完整前后端隔离基准脚本或真实 P50/P95/P99、错误率对照；不得把局部 SQL 降幅外推为整条 Cloud 响应提升。 |
| B01-02 | #50 | IMPLEMENTED / PARTIAL VERIFIED | GlobalEvents 登录门控、头像菜单懒加载聚合 stats、Onboarding/trial/settings 请求合并与短路、GenUI 稳定 key、登录响应 user 复用、导航意图预取已实现并有针对性单测；真实登录/切页/首发送 P95 未测。 |
| B01-03 | #50 | IMPLEMENTED / PARTIAL VERIFIED | SSE 轻量线程化复验、空闲节拍1s、密码登录移出事件循环；真实事务量/事件循环延迟/P95未测。 |
| B01-04 | #50 | IMPLEMENTED / VERIFIED（SQLite + 真实PG16合成） | 去重 session/摘要校验；SQLite/PG 批量 `read_states` 与 `last_activities`；transcript **真分页下推**（`snapshot_page`）+ `user_run_ids` / `assistant_run_ids`；活动 Run 归属下推（`unfinished_run_owners_for_owner`）；历史修复仅针对异常项（`session_repair_snapshot` + `publish_readable_events=False`）；citation 跳过非 `web-<16hex>` 普通文本；`list_sessions`/`list_session_summaries` 支持有界 `limit`/`after` 批量。100轮历史页 SQL 从 1467 降至 14（-99.0%），写 SQL 从 600 降至 0；50会话 `limit=20` SQL 从 57 降至 26（-54.4%）。 |
| B01-05 | #50 | IMPLEMENTED / PARTIAL VERIFIED | `/library/stats` 聚合、首条发送不等待全量会话刷新、成功终态 Run 回放缓存复用；A→B→A 专测断言成功 Run 仅回放一次；真实历史恢复 P95 与重型 ChatPage idle 预取收益未测。 |
| B01-06 | #50 | IMPLEMENTED / ISOLATED VERIFIED | Nginx gzip + hashed static immutable；真实 nginx:1.27-alpine `nginx -t` 通过，隔离合成上游实测 gzip/immutable/SSE响应。生产网络/真实后端长连接压测未测；deploy/tests 尚有1个既有失败（见下）。 |
| B02-01 | #52 | IMPLEMENTED / VERIFIED（SQLite+真实PG/mock） | 网页检索凭据按可信 owner 自服务隔离，去进程级共享槽，无权限不下发管理能力；双账号隔离/轮换/暂停/恢复/移除通过。真实外部 Web/收费模型未调用；高风险需独立复核/Owner确认。 |
| B02-02 | #56 | IMPLEMENTED / VERIFIED（Owner确认契约；SQLite+真实PG/mock） | 运行时仅 Cloud 个人 BYOK（非空部署Token不启用/不上游）；启动告警仅变量名；模板/启动器/runbook/config对齐，本机单用户回归通过。真实 TMDB 上游未测；高风险需复核/Owner确认。 |
| B02-03 | #53 | IMPLEMENTED / AUTOMATED VERIFIED | 个人 TMDB 凭据移入工具详情；实际浏览器经列表管理进入，验证失败/成功/替换/刷新/移除/重存、输入清空、无回显/存储/Console泄漏、A/B切换隔离。真实后端浏览器联调未做。 |
| B03-01 | #51 | PARTIAL | 轻量固定 `/calendar` 探测、错误分类/中文文案、显式受信 `OTAKUNEKO_PROVIDER_PROXY`（仅 backend provider）与模板测试通过；真实 Bangumi 上游、真实代理出站、现场超时根因未验证。 |
| B03-02 | #54 | IMPLEMENTED / VERIFIED（SQLite+真实PG/mock） | per-user 自服务账户 API、加密存储复用、严格自用户/OAuth校验、无新迁移；双账号隔离/重授权/断开/无明文通过。真实 OAuth/上游未验证；高风险待独立复核/Owner合并确认。 |
| B03-03 | #54 | IMPLEMENTED / AUTOMATED VERIFIED | 工具内 Bangumi 账户配置嵌入，OAuth未配置降级/Token绑定/检查/重授权/断开/同步入口与死链清理。本轮真实 Chromium 从列表管理进入完成全生命周期；Mock last_checked_at 与真实投影一致。真实后端浏览器联调未做。 |
| B05-01 | #45/#46 | PARTIAL | 品牌小修、暗色 hover、错误色、accent-text/foreground 对比度安全 token 已落地；仍缺完整9预设×明暗×7视口对比度/无障碍矩阵及 Owner 视觉确认。 |
| B05-02 | #55 | IMPLEMENTED / 待审美确认 | 三枚透明墨线贴纸 SVG、ServerIcon 统一槽位、明暗 before/after 与真实页面截图；透明小图标比例仍待 Owner 审美确认。 |
| B05-03 | #45/#46/#55（横切） | IN_PROGRESS / 本轮修复 | 见第4节 R01–R05：移动端导航已从多行堆叠改为单行可横滑紧凑栏并加真实布局/遮挡断言；全主题、暗色、无障碍矩阵仍未完成。该行是 B05 横切验证汇总，不新增 Issue 范围。 |

## 4. 首轮 Review R01–R06 闭环记录（历史编号，已完成）

| 项 | 结果 | 实际修复与证据 |
|---|---|---|
| R01 移动端导航遮挡 | FIXED / VERIFIED | `SettingsShell` 手机端改为单行横向滚动紧凑栏（min-h-9、py-1.5，实测约48 CSS px），仅显示可达目的地，隐藏不可用技能/存储；活动项自动居中，边缘渐隐；桌面仍保留分组与未完成占位。新增 `settings-mobile-nav`。真实手机截图由原先多行占约大段高度、内容顶部被截，变为完整标题/账户配置/最近检查时间/状态全部清晰可见。E2E 断言栏高≤54px且<8%视口、单行、无 disabled、overflowX可滚动、非fixed/sticky、nav底对齐main顶、活动项完整可见；`elementFromPoint` 验证身份元素命中且位于 main 可见范围。另修真实移动端退出后 Popover 仍拦截点击：登出立即 close，User 单测补断言。 |
| R02 Cloud 权限死链 | FIXED / VERIFIED | `McpDependencySection` 仅信任新鲜快照。Cloud 无论 `data_sources` 是否可达，只有个人能力开启才显示个人路径；关闭/字段缺失/未加载/过期时绝不出旧管理链接或旧提示。Cloud 关闭或缺失个人能力显示明确不可用说明并保留 TMDB attribution；本机仅 `deployment_mode=local_single_user && data_sources.access=available && !stale` 保留旧数据源管理/Token提示。新增 `McpDependencySection.test.tsx` 覆盖 Cloud 开启/关闭/缺失、加载中、stale、异常可用edge、本机可用/无权、Bangumi同等组合；既有本地图依赖测试显式种子化已确认Owner权限，48 relevant tests PASS。 |
| R03 Bangumi Mock 契约 | FIXED / VERIFIED | `accountView.auth.last_checked_at` 改为从 `lastTest.checked_at` 投影，不再固定null。E2E 绑定后先断言“尚未进行连接测试”；检查成功断言 `data-source-account-check-status` 含“连接正常”及格式化时间；后断言整面板不再含“尚未…”且“最近检查时间”显示同一时间；刷新后再次断言测试状态与时间一致。新截图显示两处均为 `2026/12/24 14:00:00`。 |
| R04 真实点击路径/生命周期 | FIXED / VERIFIED | Browser 测试起点改为 `/console/integrations` 实际点击工具卡“管理”（覆盖内嵌卡片链接），不再直跳详情。完成：返回列表→重进→刷新→替换→移除→重新保存；Bangumi OAuth降级/无效Token失败反馈→有效Token绑定→重授权替换→检查→断开确认→重连；退出A→登录B验证未继承A状态→B登出→登录A恢复各自后端状态。真实 desktop/tablet/mobile 三项目全通过。 |
| R05 凭据安全覆盖 | FIXED / VERIFIED | 合成 Token 永不进入报告/断言输出。TMDB成功保存/替换后输入框为空；Bangumi绑定后输入卸载，点重新授权重挂输入值仍空，断开后空。每一步断言 localStorage/sessionStorage/Console消息/URL/DOM文本不含任何合成Token（含失败尝试）。全局 `page.on(request)` 检查所有 `/api/v2` 请求：TMDB Token 只允许出现在4次 PUT `/tmdb/credential` JSON body；Bangumi Token 只允许出现在4次 `/bangumi/account/connect` 的 `x-provider-credential` 头；其他URL/头/body均无。TMDB attribution 精确文案断言。A/B切换仅服务器mock分账号状态返回，浏览器不持久化Token。 |
| R06 报告统一 | FIXED | 本文件重写为唯一当前权威状态；此前混合轮次原文归档至 `archive/Cloud-Performance-Integrations-UI-Progress-through-R22.md`。当前前端数量统一为1255；PG通过项与唯一deploy既有失败明确列出；未测性能不填造数。 |

## 4A. 第二轮只读 Code Review R01–R20 整改进展（2026-12-24 晚）

> 本节起 R 编号均为**第二轮 Review 编号**。当前只完成 R01/R02 核心整改、R09/R10 修复并记录 R03；R04–R08 性能深水项、R11–R19 复核矩阵尚未全部完成，不宣称整轮完成。

| 二轮编号 | 结论 | 实际完成/证据与剩余 |
|---|---|---|
| R01 活动Run授权/租约 | FIXED / VERIFIED（SQLite+HTTP+委派/租约专测） | `RunConcurrencyGuard` 统一使用 `(tenant_id, owner_ref)` 维度贯穿 `acquire`/`bind_run`/`reconcile_owner_runs`/`active_for_owner`/`release`；`accept_run` 改用 `list_active_run_ids_for_reconciliation` 权威集合（保留过期/撤销委派/无 Session Task Run），用户可见 `list_active_runs` 与生命周期控制 `list_owned_active_runs` 保持分离；数据层 `unfinished_run_owners_for_owner` 按 `(tenant_id, owner_ref)` 提前过滤。`test_cloud_run_lease_identity.py`、`test_cloud_run_lease_http.py`、`test_active_run_authorization.py` 与 p4 回归全部 PASS。 |
| R02 Bangumi幂等（A/B/C） | FIXED / VERIFIED（SQLite+真实PG16+HTTP+前端交互） | **R02A**：`connect_account` 在 `_connector_identity` 之前校验 `completed_idempotent_write`，上游不可用时同键同凭据可靠重放、换凭据 409 `request_key_reused` 且不访问上游、无明文落盘。**R02B**：`bangumiAccount.ts` 透传 `idempotencyKey`，`BangumiAccountSourceDetail.tsx` 维护未确认操作的稳定键、先核对再重试、编辑凭据/切换账号轮换新键。**R02C**：`disconnect_account` 对空绑定写入幂等账本并加账户级锁 `_lock_account_scope`，延迟重试不撤销后续新绑定。真实 PG16 并发多标签页/重授权/旧探测测试通过。 |
| R03 额外归属隔离 | OUT_OF_SCOPE（仅识别记录，未修改） | 观察到并保护其他任务改动：trial_admin.py、otakuneko_services/trial.py、trial_repository.py、repositories.py、library_query.py、migrations postgresql/0025_trial_invite_codes.sql 与 sqlite/0026_trial_invite_codes.sql、deploy/cloud/issue-invites.sh、docs/design/RFC-05-A-conversational-onboarding.md、RFC-59-*、相关 trial/invite/trial model 测试、deploy/tests/test_cloud_ops.py，以及 start_all.ps1/sh 中cloud-invite混合修改。未删除/reset/覆盖；不计入B01/B02/B03/B05完成范围。R14邀请码高风险问题留给对应Owner/任务。 |
| R04 真分页下推 | FIXED / VERIFIED（SQLite+真实PG16） | 新增 `snapshot_page(session_id, offset, limit)`（SQLite 兼容 `source.invalidated`、PG 与 InMemory 等价），`SessionService.get_transcript_page` 与 HTTP `/transcript` 保持既有签名游标格式并直接 SQL `LIMIT/OFFSET`。 |
| R05 摘要有界批量 | FIXED / VERIFIED（SQLite+HTTP） | `list_session_summaries(identity, limit, after)` 先切片再调用 `latest_runs_for_sessions` 与 `read_states`（未指定上限时按 100 分块）；HTTP `/sessions` 传入 `limit+1`/`after`，单页最多投影 `limit+1` 会话。 |
| R06 client_request_id N+1 | FIXED / VERIFIED（SQLite+PG16） | `owners_for_runs` + `client_request_ids_for_runs` 批量读取；`get_client_request_ids` 改用索引查询 `user_run_ids(session_id, run_ids)`，不再全量扫 Transcript snapshot。 |
| R07 citation逐Run放大 | FIXED / VERIFIED（SQLite+HTTP） | HTTP `/transcript` 仅对正文匹配 `web-[0-9a-f]{16}` 的 assistant 消息调用 `web_citation_projector`（避免 `"web-based"` 等误触发）；`project_run_web_citations` 同步收紧正则并对 `invocation_id` 去重。 |
| R08 历史修复/活动Run/热路径 | FIXED / VERIFIED（SQLite+PG16冒烟） | 新增 `session_repair_snapshot(actor)` 单查询识别待修复 admission 与终态 Run，配合 `assistant_run_ids(session_id)`；健康历史读取 0 写入、0 全量 snapshot、不重复发布 `result_readable`（启动修复仍传 `publish_readable_events=True`）；异常缺失 assistant/未决 admission 仍精确修复。活动 Run 归属下推 `unfinished_run_owners_for_owner` 已就位（100 无关活动+2 自有仅 2 条读 SQL）。 |
| R09 网页检索重复读取 | FIXED / VERIFIED | web_retrieval_settings_view只加载一次owner-scoped snapshot（功能禁用/主体不允许不读），reason/parameters/effective limits均由同一快照派生；无跨账号缓存。新增monkeypatch state计数回归：一次GET=1次state，暂停更新后立即同源反映revision/paused/limits，另一账号独立1次读取。test_web_retrieval_deployment.py 24 passed。 |
| R10 收藏统计失效 | FIXED / VERIFIED（含R10A全部入口） | `dashboard.ts` 单调 `statsVersion` + `subscribe` + `identityEpoch` 防串号；`collectionSync.ts` 在 `applyPlan` 与 `getPlanResult`（确认 `imported_items > 0`）触发失效；`CloudCollectionStatsInvalidation.test.tsx` 覆盖菜单 10→15、中断后恢复成功、预览/失败/pending 不误失效、切号防覆盖。 |
| R11 Cloud权限组合 | 首轮已修复，二轮复核部分 | 首轮McpDependencySection stale/权限组合已落地；二轮要求服务端个人接口可用条件与能力投影逐项核对未完成。 |
| R12 SSE撤权专项 | NOT STARTED（二轮） | 需全局+单Run真实撤权/停用/过期/委派/取消资源释放/事务与事件循环延迟；此前只有模拟/静态。 |
| R13 账户状态一致性 | 首轮Mock/E2E已改善；竞态待验 | last_checked_at投影一致；旧检查请求晚到覆盖新绑定等并发未真实压测。 |
| R14 邀请码高风险 | OUT_OF_SCOPE / REPORTED | 归属其他任务，见R03；不混入本交付，未验证修复。 |
| R15 Onboarding强制刷新竞态 | NOT STARTED（二轮） | 需首次在途强制重入/失败/切号/晚到。 |
| R16 浏览器真实路径 | 首轮已完成并复验 | 上轮已container测试从列表点击管理、返回/重进/刷新/替换/移除/断开/A-B重登；本轮未重复。 |
| R17 浏览器凭据安全 | 首轮已完成并复验 | 上轮已全请求范围URL/headers/body、storage、console、DOM及attribution断言；本轮未重复。 |
| R18 移动端视觉 | 部分完成 | 上轮已单行rail、真实布局/遮挡断言与三视口截图；暗色/7视口/9主题/reduced-motion/键盘焦点矩阵仍未完成。 |
| R19 部署资产 | 部分验证，待补 | 已有nginx -t+gzip/immutable/SSE合成响应；待查重复Cache-Control、Provider proxy空fallback文档/代码、calendar128KiB合成大响应、Windows/Shell项目标识一致性。 |
| R20 报告差异 | 进行中 | 本节统一第二轮状态；未做全量git diff --check/换行审计，不清理他人格式差异。 |

## 5. 最新实际验证证据

### 5.5 最终门禁、Playwright E2E 与 `list_sessions` 批量优化（2026-12-25 凌晨，当前最新）

| 检查 | 结果 | 详情 |
|---|---|---|
| `list_sessions` `last_activities` 批量 + `limit/after` 提前截止基准 | PASS | 50 会话 `GET /sessions?limit=20`：`transcript_sql` **57 → 26（-54.4%）**，P95 **23.487 ms → 13.565 ms（-42.2%）**；100 轮 `/transcript?limit=20` 保持常量 14 SQL、P95 `11.259 ms`；`PostgresTranscript.last_activities` 真实 PG16 冒烟 `PG_LAST_ACTIVITIES_OK`。 |
| Harness R01 / R04–R08 定向回归（`list_sessions` 改后） | PASS（exit 0） | 6 个测试文件：**15 passed**（16.05s）。 |
| 离线 Playwright E2E（`console.mock.spec.ts` + `f1-ui.mock.spec.ts`） | PASS（exit 0） | **100 passed / 5 skipped / 0 failed（3.5m）**，覆盖 desktop / tablet / mobile 三视口（含 R02B 稳定操作键与 R10 收藏统计 10→15 刷新）。 |
| `scripts/check_backend.py --work-package Batch12-server --require-postgres`（隔离 PG16，已清理容器） | **FAIL → 定向修复后 1 项环境时机差异** | `wheel-build` / `wheel-content` / `wheel-entry-imports` / `ruff-format`（358 files）/ `mypy-business`（137 strict files）/ `mcp-required` / `postgres-required` 全部 **PASS**；`tests/backend` **1666 passed / 7 skipped / 2 failed**（2108.58s）；`ruff` 2 处 import 排序已修复并全量复跑 `All checks passed!`。失败 1：`test_http_agent_api.py::test_production_agent_identity_defaults_to_empty_capabilities`（测试 monkeypatch `capture_identity(identity)` 未转发 `**kwargs`），修复后单测 **PASS**；失败 2：`test_mcp_remote_discovery.py::test_unreachable_and_disallowed_endpoints_are_classified`（未改动文件；本机 Windows 对 `127.0.0.1:1` 连接拒绝耗时 >2.0s 返回 `timeout` 而非 `network_error`，未削弱测试）。修复后未再次重跑完整 35 分钟 `Batch12-server`。 |
| 真实外部模型 / TMDB / Bangumi / Web / 生产网络压测 | **NOT RUN** | 需 Owner 单独授权；本轮严格使用离线/合成数据。 |

### 5.4 R01A / R02A-C / R10A 收尾与 R04–R08 实施验证（2026-12-24 深夜，历史）

| 检查 | 结果 | 详情 |
|---|---|---|
| R01A + R02A/C + R04–R09 后端定向（SQLite） | PASS（exit 0） | `pytest` 11 个测试文件：**51 passed / 4 skipped（PG 变体未设 DSN）/ 0 failed**（122.53s）；含新增 `test_r04_r08_performance_contracts.py`、`test_cloud_run_lease_identity.py`、`test_cloud_run_lease_http.py`、`test_cloud_bangumi_idempotency.py`、`test_cloud_bangumi_disconnect_idempotency.py`。 |
| `test_p4_admission.py` + `test_p4_api_contract.py` | PASS（exit 0） | **13 passed**（1.39s）。 |
| 真实隔离 PostgreSQL 16（R02 + R04–R08） | PASS（exit 0） | 临时 `postgres:16-alpine` 容器（合成数据，已删除）：`test_postgres_read_states_batch.py`（含新增 `snapshot_page`/`user_run_ids`/`assistant_run_ids`）、`test_cloud_bangumi_disconnect_idempotency.py`、`test_cloud_bangumi_account_http.py`、`test_cloud_bangumi_idempotency.py`、`test_cloud_web_retrieval_http.py`、`test_cloud_tmdb_credentials.py`：**20 passed / 0 skipped / 0 failed**（152.32s）；另 `PostgresRunJournal.session_repair_snapshot` 真实 PG16 冒烟 `PG_REPAIR_SNAPSHOT_OK`。 |
| 真实隔离 PostgreSQL 16 扩展回归 | PASS（exit 0） | `test_cloud_byok_multiturn_postgres.py`、`test_postgres_gate04.py`、`test_harness_postgres_adapters.py`、`test_transcript_outbox.py`、`test_transcript_reference_persistence.py`、`test_http_agent_api.py`：**73 passed / 0 skipped / 0 failed**（164.85s）。 |
| 后端静态检查（改动文件 + 全量 mypy） | PASS（exit 0） | `ruff check` All checks passed；`ruff format --check` 10 files already formatted；`mypy src` **Success: no issues found in 379 source files**。 |
| 前端定向 R02B + R10A | PASS（exit 0） | `bangumiAccount.test.ts`、`dashboard.test.ts`、`CloudCollectionStatsInvalidation.test.tsx`、`PersonalBangumiAccount.test.tsx`：**4 files / 22 tests passed**。 |
| 前端全量门禁（本轮代码快照） | PASS（exit 0） | `pnpm lint`（0 errors / 9 既有 warnings）、`pnpm typecheck`、`pnpm test -- --reporter=dot`（**113 files / 1,266 tests passed**）、`pnpm build`（26 static pages）。 |
| R04–R08 隔离合成基准（SQLite + ASGI，BEFORE → AFTER） | PASS | 100 轮历史 `GET /transcript?limit=20`（含 `"web-based"` 无引用文本）：`journal_read_sql` **654 → 3（-99.5%）**、`journal_write_sql` **600 → 0（-100%）**、`transcript_sql` **213 → 11（-94.8%）**、`snapshot_calls` **3 → 0**、`final_answer_calls` **100 → 0**，合计 SQL **1,467 → 14（-99.0%）**，P95 **154.993 ms → 24.110 ms（-84.4%）**；20/50/51/100 轮均保持常量 O(1)。`active_reconcile`（100 无关活动+2 自有）：`journal_read_sql=2`、`0` 写、P50 `0.383 ms`。错误率 `0%`。 |
| `scripts/check_backend.py --work-package Batch12-server --require-postgres`（本轮最终代码快照） | **NOT RUN** | 本轮已重跑上述真实 PG16 定向+扩展回归共 93 passed，但未重跑完整约 32 分钟的 `Batch12-server` 1649 用例全量门禁；不得沿用早前快照结果。 |
| 离线 Playwright 浏览器全套 E2E（本轮代码快照） | **NOT RUN** | 上次 91 passed/5 skipped 为二轮修改前快照，提交前需在最终快照上重跑。 |
| 真实外部模型/TMDB/Bangumi/Web/生产网络压测 | **NOT RUN** | 需 Owner 单独授权；本轮严格使用离线/合成数据。 |

### 5.3 第二轮 Review 整改验证（2026-12-24 夜，历史）

| 检查 | 结果 | 详情 |
|---|---|---|
| R01 active-Run 授权/租约专测 + p4 现有测试 | PASS | `test_active_run_authorization.py`、`test_p4_admission.py`、`test_p4_api_contract.py` 合计 **17 passed**。 |
| R02 Bangumi 幂等 HTTP/SQLite 测试 | PASS | `test_cloud_bangumi_idempotency.py`+`test_cloud_bangumi_account_http.py`：**4 passed / 1 skipped**（PG变体本轮未配置DSN跳过）。 |
| R09 网页检索设置单快照 | PASS | `test_web_retrieval_deployment.py`：**24 passed**；新增计数证明每GET一次owner snapshot。 |
| R10 收藏统计缓存/User | PASS | dashboard/User 2 files **9 passed**；验证菜单内失效刷新、旧响应晚到不回写；全量frontend **112 files / 1255 tests passed**。 |
| 二轮修改后 Frontend 全量 | PASS | lint exit0，0 errors/9既有warnings；typecheck exit0；test exit0 1255；build exit0。 |
| 二轮修改后 Backend 静态/定向 | PASS（定向） | 改动文件 Ruff check/format PASS；mypy src PASS；cloud_web_retrieval_http + cloud_foundations + application_events 回归 **20 passed/1 skipped(PG)**。 |
| 二轮修改后完整业务门禁/真实PG/全套浏览器 | **NOT RUN** | 本轮未重跑 Batch12-server（上次1649通过为二轮修改前快照）；R02 PG变体与全套Chromium在本轮代码上需最终重跑，不冒用旧结果。 |

### 5.1 本轮 Review 修复后（2026-12-24 晚）

| 命令/范围 | 结果 | 证据/边界 |
|---|---|---|
| `pnpm lint`（frontend） | PASS（exit0） | 0 errors，9 个既有 warnings；无新增错误。 |
| `pnpm typecheck`（frontend） | PASS（exit0） | 含新增/修改 TS/TSX/E2E。 |
| `pnpm test -- --reporter=dot`（frontend） | PASS（exit0） | **112 files / 1255 tests passed**。 |
| `pnpm build`（frontend） | PASS（exit0） | Next 生产构建成功，含 SettingsShell/User/McpDependencySection 修改。 |
| `E2E_OPENSSL=Git openssl; pnpm exec playwright test --config=offline.config.ts e2e/console.mock.spec.ts e2e/f1-ui.mock.spec.ts --reporter=line` | PASS（exit0） | **91 passed / 5 skipped（3.1m）**，desktop/tablet/mobile 三项目；skipped为仅桌面账号菜单用例。真实离线 Chromium + 合成 mock，不代替真实后端/外部服务/人工全主题验收。 |
| 新增云凭据 E2E 三视口（包含在上一行） | PASS | 最终单次三项目 **3 passed（37.9s）**；desktop先单独 **1 passed（18.3s）**；覆盖列表管理点击、完整生命周期、A/B重登、凭据全链路与手机布局守卫。 |
| `pnpm exec vitest run src/features/Settings/SettingsShell.test.tsx`（R01改后） | PASS | 28 passed；另 User.test 4 passed。 |
| `pnpm exec vitest run McpDependencySection.test.tsx McpDetailPage.test.tsx SettingsShell.test.tsx`（R02改后） | PASS | 48 passed（3 files）。 |
| 截图人工查看 | 部分人工 | 已查看刷新后的 desktop Bangumi 与 mobile Bangumi/TMDB：desktop两处时间一致；mobile标题完整、账户名/身份/最近检查时间/状态完整可见、无顶部覆盖；其余 tablet/desktop TMDB 图由同一真实测试生成，未逐张人工审美签收。 |

### 5.2 后端/数据库/Nginx 已取得的证据（按运行快照）

| 验证 | 结果 | 边界/说明 |
|---|---|---|
| 临时隔离 `postgres:16-alpine`：`test_postgres_read_states_batch.py`；既有 cloud多轮PG；#52/#54/#56 SQLite+PG变体 | PASS | 1 passed；4 passed；6 passed；3 passed。均合成账号/mock上游；临时容器已删除，用户自启DB未触动。 |
| `check_backend.py --work-package Batch12-server --require-postgres`（临时PG，`backend/.artifacts/check-backend-batch12-pg.log`） | PASS（exit0） | **1649 passed / 7 skipped（1954.38s）**；ruff、format356 files、mypy strict137 files、wheel、mcp-required、postgres-required均通过。6 skipped仅Batch11-E长SQLite验收，1 skipped为容器缺PG客户端工具的备份恢复测试。**该门禁运行于早前快照；其后 #51 仅新增 provider 代理读取/模板并通过定向19+部署测试/mypy；最终提交前须对最终工作树重跑必需门禁。** |
| 真实 `nginx:1.27-alpine` 渲染模板 `nginx -t` + 隔离合成 upstream curl | PASS | syntax successful；API JSON gzip+Vary；hashed static immutable+gzip+Vary；HTML无immutable/gzip；SSE no-store/X-Accel-Buffering no/事件体完整。临时网络/证书/容器已清理；生产网络/长连接未测。 |
| `deploy/tests` | 74 passed / **1 failed（既有）** | 唯一失败：`test_cloud_ops.py::test_start_all_dual_mode_contract_in_both_shells`，旧断言期望 `'cloud-preview' { Start-CloudPreview }` 与叠加基线 e9d0ee1c 启动器不一致；本轮未改该治理/旧测试。另有既有 ruff 基线 E501 不在本次改动范围。 |
| SQLite trace 20会话 read_state投影 | PASS | 4条 vs逐条80条，SQL数下降95%；仅投影局部，不是整条响应P95。 |

## 6. 性能对比（只列实测；未测不造数）

| 指标 | 优化前/替代路径 | 已取得证据 | 尚缺 |
|---|---|---|---|
| SQLite 20会话摘要 read_state投影SQL | 逐会话80条 | 批量4条，-95%，结果逐项等价 | 真实PG查询计数/整条摘要耗时 |
| transcript user-run request id | 每user消息重读全量snapshot | 每页一次snapshot+逐项权限/owner校验；MCP/HTTP测试通过 | 真实历史恢复P50/P95/P99 |
| citation投影 | 串行N个Run等待 | 有界4并发，降级保持；回归8 passed | 真正批量Journal API/真实延迟 |
| 成功终态Run回放 | 返回会话再次watchRun | A→B→A专测成功Run只回放1次且活动显示 | 真实浏览器/云网络恢复时长 |
| 匿名轮询 | 未认证也启动snapshot/watch | 单测匿名0次，仅认证后启动 | 真实浏览器请求计数基线对照 |
| 登录/切页/首发送/历史恢复 P50/P95/P99、错误率、事务量 | — | **NOT RUN** | 必须先用合成账号/PG/模拟模型建隔离基准，再对比优化前后；R01–R06 后下一步重点。 |

## 7. 当前剩余与下一步（B01 优先）

1. **二轮后续优先级**：先继续 R04–R08 真实性能热路径与完整隔离基准（当前仍未完成，无完整P50/P95/P99前后对照）；再补 R12/R13/R15/R19；最终重跑后端Batch12/真实PG与前端全量+浏览器门禁。
2. 建立可重复隔离基准：PostgreSQL、合成账号、模拟模型；记录环境、请求数、SQL/事务数、P50/P95/P99、错误率与前后SHA。
2. 会话/消息分页下推；活动 Run 查询范围收敛；citation 单次批量读取；历史修复异常热路径。
3. 评估 ChatPage 重型依赖 idle 预取收益（未证明收益前不盲目预取）。
4. 实测登录、切页、首条发送、历史恢复对照；不得以局部SQL数替代端到端。
5. 继续 B05：暗色/dark、9主题×明暗×完整多视口、reduced-motion/无障碍与视觉Owner验收。
6. 真实Bangumi OAuth/上游、真实TMDB、DeepSeek、生产网络需单独授权，保持 NOT RUN。最终提交/推送/Draft PR 仍需全部授权工作完成且必需测试通过后按仓库规则执行。

## 8. 证据资产

- 当前截图（本轮刷新）：[desktop TMDB](assets/cloud-ui/desktop-cloud-tmdb-personal-credential.png)、[desktop Bangumi](assets/cloud-ui/desktop-cloud-bangumi-personal-account.png)、[tablet TMDB](assets/cloud-ui/tablet-cloud-tmdb-personal-credential.png)、[tablet Bangumi](assets/cloud-ui/tablet-cloud-bangumi-personal-account.png)、[mobile TMDB](assets/cloud-ui/mobile-cloud-tmdb-personal-credential.png)、[mobile Bangumi](assets/cloud-ui/mobile-cloud-bangumi-personal-account.png)。
- 既有图标 before/after 明暗预览与离线 desktop 列表/详情截图保留在 `docs/reports/assets/cloud-ui/`。
- 完整历史记录（旧长表，仅追溯）：[归档到 R22](archive/Cloud-Performance-Integrations-UI-Progress-through-R22.md)。
