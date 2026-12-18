# ADR-0050：Web 检索动态部署配置、加密凭据与撤权即时生效

- 状态：Accepted（2026-12-14）
- 日期：2026-12-14
- 关联：[ADR-0040](ADR-0040-web-retrieval-capability-boundary.md)、[ADR-0043](ADR-0043-web-retrieval-consent-and-budget.md)、[ADR-0045](ADR-0045-web-retrieval-gui-projection.md)、[ADR-0046](ADR-0046-web-retrieval-citation-projection.md)
- 施工计划：[Web Retrieval R1](../superpowers/plans/2026-12-14-web-retrieval-r1.md)
- 审查依据：[Web Retrieval 独立复审](../reports/Web-Retrieval-Independent-Review.md)
- 契约：[Web Retrieval Capability Contract v1.1](../contracts/web-retrieval-v1.md)；[CONTRACTS.md](../../CONTRACTS.md) §1.10

## 2026-12-15 修订（替代下文决定 4 和 6 的审批与额度范围）

手动模式逐次人工确认，自动模式交给现有审批模型，完全允许模式直接执行已授权操作。拒绝策略优先，保留逐次授权复核和 Run 联网开关。 策略对合法请求返回 ABSTAIN，保留已有待审批记录。旧 confirm_each_call 无权改写权限模式。

以 (run_id, model_call_id) 统计实际发送次数和不同抓取 URL，恢复不清零。历史 *_per_run 参数沿用原名和数值，按一次模型调用生效。部署环境变量仅用于无持久配置时的默认值。同一 Run 多次模型调用的总费用可能增长，仍受 Runtime 工具和步骤预算约束。

短正文完整提交即可标为已读，截断正文还须成功保存原文 Artifact。公开引用移除查询和片段。响应字节上限用于拒绝超大传输，正文字符上限独立控制预览。

## 背景

WEB-P0–P5 的能力边界、审批与引用投影成立，但独立复审发现配置链与执行链仍不满足“正式前端可用”：

1. 部署开关与 API Key 只来自环境变量；正式用户无法在设置页填写、轮换、暂停或恢复，正常安装必须手工改环境变量。
2. `confirm_each_call=false` 可让 web 调用跳过人工确认，与 ADR-0040 的“每次外呼人工同意”冲突。
3. 部署状态在 Host 启动时固定：撤权、预算耗尽或凭据移除后，恢复 Run 仍可能沿用旧批准执行；`tool_result.read` 读取正文不复核授权。
4. 额度以“提议/意图”计数，未实际外发的本地失败也消耗额度；发送前确定失败仍进入 `WAITING_RECONCILIATION`。
5. 配置保存在明文 `settings` 或环境变量中，无法安全保存密钥；前端只能读部署投影、不能配置。
6. 离线评测存在伪证：W03 写死答案、W04/W10 绕过授权服务直读存储、汇总按预期补零、缺少可执行的错误实现反证。

本 ADR 记录 WEB-R1 的修订语义，不改变既有 ToolInvocation/审批/Journal 持久化形状，不新增第二套 Run 状态。

## 决策

1. **配置入口收敛到正式前端设置页。** 唯一写入口为同源 `PATCH /api/v2/agent/web-retrieval/config`（本机 Owner、CSRF 同源、请求体白名单、revision CAS）；`save/pause/resume/replace_key/remove` 为显式动作，`GET` 只返回脱敏投影。参数（调用/URL 上限、搜索/抓取超时、默认结果数、响应上限）保存后即时成为下一次工具调用的真实上限，未知参数与越界 400。
2. **凭据静态加密、自动初始化。** API Key 只写入新表 `web_retrieval_credentials` 的 AES-256-GCM 密文；加密密钥文件在 `<agent_data_dir>/credentials/web-retrieval.key` 首次使用时自动生成（0600，可被 `OTAKUNEKO_WEB_RETRIEVAL_KEY` 覆盖）。正常安装无需任何 WEB 环境变量、无需手工建密钥。明文只在提交校验与发送边界短暂存在，不进入设置、事件、Trace、SSE、日志、Debug Capture、前端或评测；`last_outcome` 只含安全错误码。
3. **部署状态动态读取。** 能力投影、Run 创建、恢复 Run、额度上限与正文读取每次都读取当前部署状态：四态（禁用/未授权/未配置/暂停）由服务端判定。配置、暂停、恢复、换钥、移除无需重启后端或重新登录；请求体、Run 快照与前端开关都不被信任。
4. **人工确认恒强制。** 任何 web 调用无论权限模式（manual/auto/full_access）都必须真人批准；`web.confirm` 与 `web.execute` 由服务端成对派生；遗留 `confirm_each_call` 只做字节兼容解析，不改变授权与审批。
5. **失败阶段可区分（`effect_started`）。** 外部副作用 ToolResult 显式标注是否已可能外发；发送前确定失败（本地校验/策略/审批/额度/预发送连接失败）标记 `effect_started=false`，保持普通失败、不消耗额度、不进 `WAITING_RECONCILIATION`；发送后断流/超时标记 `unknown` 语义并进入人工对账，额度按实际尝试消耗，恢复增量 0。
6. **额度按实际外呼计数。** 预算包装器以 Journal 中 `effect_started=true` 的持久事实计数，加当前尝试；fetch URL 槽位按实际派发 URL 去重；额度拒绝是本地 `web_quota_exhausted`（`effect_started=false`）。重启后从 Journal 重建，不得多发。
7. **撤权即时生效且可预期。** 恢复/继续执行时重新收窄上下文；已失权或不可见的已批准 Invocation 本地拒绝（`REJECTED`/`AUTHORIZATION`/`effect_started=false`），旧批准置 `REVOKED`，不产生外呼；只有能力定义真实漂移才按身份恢复错误失败。`tool_result.read` 的 web 正文读取使用同一复核，撤权后 0 字节、跨主体拒绝。
8. **引用读取语义如实。** 引用 `read=true` 仅当对应抓取正文非空且已进入可读 Artifact；空正文 `read=false`，前端不得显示为已读；未解析引用计数由已提交事实投影，前端消费而不是展示成可点击来源。
9. **审计分离。** 独立审计脚本 `docs/audits/web-retrieval/review.py` 保持哈希不变、7/7 PASS；008 项修复以测试先行（先证明能捕捉缺陷，再修实现），离线评测 W01–W10 与反证由正式 pytest 入口和两次冷重放摘要证明，禁止为审计脚本或报告返回特殊数据。

## 备选与拒绝

- **保留环境变量为主配置**：拒绝。违反“正式前端配置、无需手工环境变量”的产品目标，也无法安全轮换与暂停。
- **把 Key 写入 settings/明文表或浏览器本地存储**：拒绝。明文泄漏面扩大，且设置包会整包回显。
- **启动时冻结部署状态**：拒绝。撤权/暂停/移除不能即时生效，恢复 Run 可沿用旧批准。
- **仅靠前端开关控制外呼**：拒绝。前端不是信任边界，服务端必须独立判定。
- **允许 `confirm_each_call=false` 免审批**：拒绝。与 ADR-0040 底线冲突。
- **额度按提议计费、失败也占额度**：拒绝。用户与审计无法区分“尝试外发”和“本地失败”。
- **为通过审计脚本而特判返回值**：拒绝。审计证据必须来自真实实现路径。

## 后果

- 设置页成为唯一配置入口，支持保存并启用、暂停/恢复、更换与移除密钥；聊天中网页检索开关只在可用时出现，未配置时引导到设置页。
- Runtime/恢复/读取链增加动态部署与授权复核；已批准未执行的 web 调用可能被本地拒绝并作废批准，Run 可继续或按策略终止，但绝不外呼。
- Host 需要新迁移（SQLite 0023 / PostgreSQL 0022）、新表与新 HTTP PATCH 契约；配置数据与既有 settings 表隔离。
- 评测与报告必须按调用事实计数、区分“断言通过/任务完成”，并给出反证与冷重放一致性；离线数字不得解释为线上效果。
- 未验证项（真实 DeepSeek Key、真实计费与真实网页变化）在 WEB-R1 报告中列为限制，不宣称已验证。
