# WEB-R1 网页检索前端配置、运行时接入与审计修复

日期 2026-12-14 · 修订 2 · 执行方 DeepSeek · 单一批次 `WEB-R1` · 本文为当前完整任务书

**首要交付**　用户用已有本地启动方式进入正式应用，在「设置 → AI 与个性化 → 网页检索」填入独立的 DeepSeek API Key，按需调整参数，点击「保存并启用」，回到聊天即可勾选本次网页检索。首次配置无需编辑 .env、运行终端命令、配置后端主体名单、手工创建加密密钥、重启进程或重新登录。完整实现设置、存储、动态生效、聊天、逐次审批、来源展示和关闭撤销，同时修复独立复审的 7 个问题。

默认未配置且不外呼。用户在产品中显式启用后可按规则使用。开发和验收只用临时数据与模拟服务，不替用户在真实环境保存 Key、开启服务或发出付费请求。前端是完整管理入口，受信后端负责加密存储、权限、额度与实际派发。用户无需接触服务端配置。

本计划的 01–05（含 01A、04A、05A）均为同一批次内的必做项。先简报，连续实施，做完一项即定向验证并更新进度。最后统一审查和累计验收。不要在每项之间等待确认，不进入下一批，不提交、不推送。已按旧版开工时先核对当前 diff 和证据，从缺项继续，不重置已有成果。若已登记 WEB-R1，原地补充登记和报告。

### 一次交付的用户验收路径

| 操作 | 用户应看到的结果 |
|---|---|
| 初次进入设置 | 直接看到可填写的 API Key、安全说明和合理默认值。未配置不锁死表单。无需录入服务地址、主体 ID、费率或环境变量。 |
| 只填 Key 并点击「保存并启用」 | 明确说明由该 Key 对应的服务账户承担可能发生的费用。成功后清除输入明文，显示「已启用 · 尚未验证」和实际参数。保存时 0 次 Provider 请求。 |
| 点击「返回聊天」，开启本次检索并发送 | 原聊天页无须手动刷新即可读取新状态。模型可提议 Search、Fetch，每次由用户明确批准，审批显示操作、可核实的剩余额度及费用提示。完成后展示已验证来源。 |
| 调整参数和更换 Key | 保存后直接影响后续合格调用。不能复用旧批准切换计费 Key，不能重置已用额度。新开页面、刷新、退出后以同一账号登录及后端正常重启均能恢复配置。 |
| 暂停、重新启用、移除 Key | 暂停保留凭据并阻断新外呼，重新启用不必重复输入。移除需二次确认，随后回到未配置，旧批准失效。不自动切换至其他密钥。普通聊天一直可用。 |

## 01　建立可信基线，先处理契约冲突

### 施工依据

- [原计划](2026-12-13-web-retrieval.md)、[独立复审](../../reports/Web-Retrieval-Independent-Review.md)、[独立脚本](../../audits/web-retrieval/review.py)、[原完成报告](../../reports/Web-Retrieval-Final.md)及其 P0–P5 链接。复审结论按当前代码复核。
- 开工先确认并实际阅读 [AGENTS.md](../../../AGENTS.md)、[ARCHITECTURE.md](../../../ARCHITECTURE.md)、[CONTRACTS.md](../../../CONTRACTS.md)、[ADR-0001](../../adr/ADR-0001.md)、[MIGRATION.md](../../migration/MIGRATION.md) 和 [前端规范](../../../frontend/AGENTS.md)。
- 对照 [Web v1](../../contracts/web-retrieval-v1.md)、[ADR-0040](../../adr/ADR-0040-web-retrieval-capability-boundary.md)、[ADR-0043](../../adr/ADR-0043-web-retrieval-consent-and-budget.md)、[ADR-0045](../../adr/ADR-0045-web-retrieval-gui-projection.md)、[ADR-0046](../../adr/ADR-0046-web-retrieval-citation-projection.md)。涉及恢复、回读、Inspector 和上下文复用时核对 ADR-0025、0035、0047 与 [CCO-R1 报告](../../reports/Context-Cache-Optimization-CCO-R1.md)。
- 新增凭据边界须核对 [ADR-0011](../../adr/ADR-0011-frontend-held-credentials-byok.md)、[ADR-0036](../../adr/ADR-0036-tmdb-agent-access.md) 和现有加密来源凭据实现。先提出限于网页检索的增量 ADR 与契约修订，明确这里使用的独立检索服务密钥、Owner 管理权与聊天模型 BYOK 的区别，不改变其他服务的凭据政策。ADR-0045 的只读部署事实与旧两项偏好不足以满足本次需求。

### 工作区与基线

- [ ] 在当前 Reconstruction Worktree 记录分支、HEAD、已修改及未跟踪文件。计划编写时 HEAD 为 `bde3333`，现有 Web 文件包含未跟踪项。先读磁盘内容，保留 CCO-R1、前端 lab 和其他会话的改动。共享文件仅合并必要差异，不从 HEAD 整文件覆盖，不清理、不切分支、不读取旧库。
- [ ] 按文末命令检查 uv 环境、记录独立脚本哈希、运行修改前基线。上次 7 项均失败，既有 W01–W10 全绿。若现场不同，解释差异，不人为制造失败。新增正式 pytest 回归，先证明能捕捉相应缺陷，再改实现。
- [ ] 在 `backend/scripts/batches.json` 当前末尾追加一次 `WEB-R1`，保留 WEB-P5、CCO-R1 及其他已有登记。按实际文件登记本计划、复审脚本、修订契约、关键实现、报告和新增回归，`required_tests` 使用统一门禁能收集的真实 pytest 文件。建立 `docs/reports/Web-Retrieval-WEB-R1.md`，初始标记进行中和未运行。不得预填 PASS。
- [ ] 代码前先在报告中写出最小契约修订提案，列明冲突、选择、兼容、失败语义与回滚。核对实际空闲 ADR 编号，新增增量决策并按仓库流程标注状态。同步 CONTRACTS、版本化契约、fixture、消费者和相关测试。保留已接受 ADR 的历史结论并说明取代关系，不冒充 Owner 签署。

### 本轮默认处理

| 冲突 | 实施方向 |
|---|---|
| 三模式强制确认与客户端可关闭确认 | 按 ADR-0040 和现有 §5 的严格语义。旧请求仍接受合法 false，保留原请求摘要，服务端不因此取消人工确认。旧审批记录不得升级成新授权。 |
| 服务配置、账号偏好、本次意愿、实际付费授权 | 账号偏好不授予权限。服务端核验可信部署限制、当前主体、独立凭据与显式启用记录、Run 意愿及每次批准。旧 allow_paid_calls 不能自动开启本次使用，也不能充当授权。默认以本机 Owner 配置、本人使用为主路径。 |
| 文档 QUERY、代码 MANUAL | 未证明有查单能力，沿用 MANUAL，保留 UNKNOWN_OUTCOME 和人工核对。不得自动重发。同步文档和可执行样例。 |
| 文档 UPSERT、实现扫描全部 intent | 以持久且可去重的发送事实和原子限额裁决为准。先证明既有 Journal 与串行执行能否覆盖竞争和崩溃窗口，不足时才增最小事务性预留。写明最终使用的机制和支持的并发范围。 |
| 契约 §6 的 30 秒间隔仅有常量 | 默认保留现行契约，按同 Run 实际发送时间执行并验证恢复。用可控时钟验证边界，不让测试真实休眠。不得把本地未发送计入间隔。若建议取消该限制，应另列产品决策，不得为了通过测试直接删除限制。 |

本轮明确包含把本机 Owner 的配置入口移到前端，用独立密钥和可撤销配置替代强制手填环境变量。先写最小修订与兼容说明再连续实施。若确需扩大到其他主体、执行不可逆迁移或替他人计费，单列该差异，维持默认拒绝，继续完成本机主路径。

## 01A　把配置接入真实服务和运行时

### A. 配置权限与兼容

- [ ] 查清当前启动链。检查 `start_all.ps1`、`backend/src/otakuneko_backend/{config,composition,http_api,browser_agent,web_retrieval_access}.py` 与 `frontend/src/app/api/[...path]/route.ts`。核实默认值、启动脚本、配置文件与代理是否注入“关闭”。将“从未配置”“Owner 主动暂停”“部署明确禁止”分开表示。不能仅添加一个表单而让 `web_retrieval_allowed=False` 的构造期分支永久阻断正常新安装。
- [ ] 普通本机安装无任何 `OTAKUNEKO_WEB_RETRIEVAL_*` 变量时，已认证、未委托的本地 Owner 能在前端完成首次启用，仅授权该主体本人。未配置时无模型可见工具、无后台请求。管理权复用真实身份与本地 Owner 判定，例如核对 `_can_manage_data_sources` 的身份规则。普通用户、代理主体、后台任务、其他租户不得更改或借用 Owner 的 Key。拒绝客户端指定归属、权限、计费主体、端点、代理、请求头或凭据引用。
- [ ] 保留已明确设置的管理员禁用、白名单与更严限额，不把已有显式禁用解释为允许。默认模板或代码缺省值不能冒充显式管理员策略。旧环境变量部署可以保持原有受限路径，明确显示当前来源，保留未迁移用户的行为。个人配置一经选用，禁用、移除、解密失败或轮换时不得静默回退到环境 Key、模型 Key 或其他主体。不得将旧 Key 明文导回浏览器。

### B. 真实写入接口与加密持久化

- [ ] 复用现有 `GET /api/v2/agent/web-retrieval/config`。采用同资源的受保护 PATCH 或等价专用写接口，支持首次保存并启用、仅更新参数、暂停、重新启用、替换和明确移除 Key。契约固定请求字段、修订号、鉴权、幂等、冲突与错误码。除首次输入或更换外不传密钥；未提供表示保持，空串、掩码占位符及无效值不得覆盖旧值。移除必须使用独立明确动作。所有响应只含安全状态、可执行操作、服务端有效限制、当前设置、版本和可读错误，不返回明文、密文或可用作授权的句柄。
- [ ] 保护所有写操作并复用同源、CSRF、认证、受信代理、安全凭据通道和限长检查。核对真实 Next 代理与浏览器调用路径，避免代理日志、重试缓存、表单遥测、调试捕获和错误详情保存请求体。响应 no-store。Key 仅在专用输入草稿和加密写入边界短暂出现，不进 URL、浏览器持久存储、聊天请求、通用 settings JSON、幂等记录明文、模型上下文、Journal、审批、SSE、日志、Trace、Eval 或截图。前端不直接访问检索供应商。
- [ ] 优先复用 `otakuneko_infrastructure/credential_cipher.py`、`source_credential_store.py` 和 `otakuneko_backend/composition.py` 中已有的受限加密存储、数据目录与自动创建加密密钥机制。按可信租户、Owner、用途做隔离，遵守凭据 ID 长度限制，不直接复用 TMDB 全局槽位。已有 EncryptedCredentialStore 支持传入事务 executor，核实上层包装后再复用。数据目录正常的本机安装不得依赖用户手工提供主密钥。安全存储不可用时明确提示，禁止降级明文。
- [ ] 保证配置、密钥及版本一致提交。对写入失败、并发旧版本保存、重复提交、请求结果未知、失效密钥、重启读取做测试。旧版本冲突不能先覆盖有效密钥；未知结果先重读安全状态，对同一操作按原幂等键核对，不能用新键盲重试。删除或轮换使旧授权版本失效。若需持久表变更，遵守仓库双数据库迁移与回滚规则，优先复用现有设施。

### C. 保存后立即可用

- [ ] 同一进程中贯通配置读写、浏览器身份、Profile 上界、工具组合、HTTP 准入、run_scope_resolver、审批、额度执行器和 Adapter。允许在宿主装配内部预备受控工具，按每次可信授权决定可见性。保持关闭态模型可见目录、编号、前缀与旧 Run 恢复兼容。不得通过全局放开 scope、改变全局环境变量、热重建整个 Host 或重启服务器实现生效。
- [ ] 凭据在实际发送边界按可信主体及批准对应版本解析，严禁把不同主体的密钥放进可串用的全局可变变量。保存参数后的新 Run 使用新配置；活跃 Run 的目录和授权上界冻结，最新更严格的限制立即遵守，已消耗名额不得重置。暂停后再启用、删除后再录入同一 Key、替换后再换回，都不能复活旧批准。已发未知调用继续核对。
- [ ] 服务端返回默认值及可选范围，前后端校验类型、上下界与组合。下表为本轮建议默认值，沿用现有硬上限。每个开放参数必须有真实消费者与行为断言，不能只保存到表单。

| 前端控件 | 默认与范围 | 受控效果 |
|---|---|---|
| 每轮最多检索次数 | 5，1–8，受更严部署上限约束 | Search 与 Fetch 共享的实际外呼额度 |
| 每轮最多读取不同网页数 | 4，1–4 | 不同 Fetch 网址上限，实际仍受总次数约束 |
| 每次搜索最多返回结果数 | 5，1–10 | 省略时采用该数，模型指定时取更小值，核对最终 Provider count 和展示结果数量 |
| 搜索超时、网页读取超时 | 分别 20 秒和 30 秒，建议 3–20 秒和 3–30 秒 | 实际传输层使用该设置，严格区分连接前失败与发送后结果未知 |

服务地址固定，费率与主体来自可信事实，逐次确认固定开启。不得新增可任意填写的端点、计费主体、可跳过审批的开关或没有实现的供应商选择器。保留已有 30 秒间隔时显示剩余等待时间与明确说明，避免无反馈等待、重复点击或自动重试。

## 02　先修付费审批、撤权与回读

后端定位以 `backend/src/` 为根。重点检查 `harness_core/contracts/web_retrieval.py`、`otakuneko_backend/{web_retrieval_access,browser_agent,agent_http_api,http_api}.py`、`harness_application/sessions/service.py`、`harness_core/runtime/engine.py`、`harness_core/state/recovery.py` 和 `harness_adapters/tool_result_read.py`。沿用 Registry、Schema、Policy、Approval、持久 Intent 和统一 Executor。Runtime 独占权威转换，不把 Web 业务分支散入通用恢复代码。

### 02A　confirm

- [ ] 确认义务由可信服务端策略强制执行，不能通过移除限制性 scope 降级。无执行资格时拒绝，不补发任何 scope。普通工具仍走原有模式，后台任务、子 Run、摘要及 Reviewer 不继承浏览器检索权限。
- [ ] Search 和 Fetch 均覆盖 manual、auto、full_access × confirm_each_call 缺省、true、false × 流式、非流式，共 36 种组合，可参数化。每例先断言 WAITING_APPROVAL 和请求 0，再验证批准仅适用当前 invocation 和原始规范化参数。拒绝、过期、取消、参数改变、旧批准和重复命令均不新增请求。检查 HTTP 同幂等键换意愿冲突，省略 Web 字段的旧请求行为不变。

### 02B　revoke

- [ ] 复现“已批准 → 未派发 → 撤权 → 恢复 → 恢复权限 → 再恢复”。目前目录指纹冲突发生在批准消费前。分别识别真实撤权、非预期目录漂移与已发送结果未知。保留原目录和完整性校验，禁止捕获任意 RecoveryError 视作撤权、忽略哈希或用新目录替换旧基线。
- [ ] 对确认未发送且已失权的操作，优先由 Runtime 按现有失败或取消路径持久终止，旧批准失效，释放会话槽位。保留历史批准审计记录。再次 resume、重启后恢复授权均不得复用旧批准。新 Run 能正常接纳。已经可能发送的调用保留核对状态与额度。已提交结果只回放。
- [ ] 复验审批前、批准后、实际发送前的当前可信条件，覆盖授权名单变化、部署关闭、凭据不可用、计费资格撤销。至少有一次使用真实服务端授权读取路径验证，不能只在测试中手造缺 scope 身份。对已有等待审批的 Run 做兼容回归。

### 02C　reread

- [ ] 在受信回读服务中依据原 invocation 判断来源。保留现有 Session、租户、主体、委托、Run 归属、过期及清理检查，读取 Web 原文前复验当前来源访问资格。对 Journal 短结果和 Artifact 长文采用同一规则。禁止简单把下一轮关闭外呼等同于撤销历史阅读权，也不能因有 session:read 就跳过 Web 撤权。
- [ ] 原主体对偏移 20000 读取 100 个字符，授权内返回 100，真实撤权后返回 0 或明确权限拒绝。通过真实 tool_result.read 分页测试同租户不同主体、跨租户、其他会话、过期、撤权、压缩后读取。断言具体拒绝类型与无正文，非 Web 回读不退化。

**本项验收**　confirm、revoke、reread 实际通过。撤权后重授、同会话新 Run、已发未知不重试均有独立断言。禁止仅让旧脚本的条件分支提前结束。

## 03　修复额度、失败分类与费用事实

重点检查 `harness_adapters/web_retrieval.py`、`harness_adapters/web_retrieval_budget.py`、`harness_core/tools/executor.py`、Journal、`harness_core/events/projector.py`、`harness_host/run_inspector*.py`。区分工具提案、额度占用、实际外呼、可能计费和用户实际账单。

| 已证实事实 | 额度与结果 | 费用表达 |
|---|---|---|
| 拒绝审批、无效本地输入、可证明未发送的连接失败 | 不占外呼或不同 URL 名额，保留具体失败，不进入核对 | 本地未发送 |
| 已发送，供应商明确拒绝 | 占外呼次数，保留可证明的拒绝原因 | 按证据分类，缺证据为 unknown |
| 正常成功且原始结果为空 | 外呼计 1，有效计费请求计 0 | 明确区分空结果与被过滤 |
| 原始结果非空，展示过滤后为空 | 外呼计 1，根据过滤前的可信事实判定 | 无法确定时 unknown，不得据空列表标免费 |
| 已发送、断流或崩溃缺证据 | 保守占用，按未知结果核对，不重发 | unknown 单列 |
| 已提交、重放、刷新、回读 | 相同 invocation 不重复占用或发送 | 复用原事实 |

- [ ] **quota**　稳定 invocation 去重。单 Run 上限 1，无效 Fetch 后合法 Search 必须恰好发送 1 次并成功。验证 Search 与 Fetch 共享上限、不同 URL 限额、重复 URL、配额拒绝不占新额度、撤销及重启。用可控屏障模拟最后一个名额竞争，至少一个合格提案成功且总共只发送一次。保持工具串行语义，检查竞争点本身，不能把两次顺序执行称为并发。
- [ ] **connect**　模拟 httpx.ConnectError，保留 web_provider_unavailable，实际发送 0，Run 不进入 WAITING_RECONCILIATION。连接前失败、写入后断流、畸形响应、限流、超时、5xx 按证据分别验证。禁止把全局 provider_error、timeout 加入无副作用白名单。不得让不可信 ToolResult 自行声明可安全重试。
- [ ] **filtered**　原始响应判定在过滤和截断之前完成。仅持久化必要的有界事实，禁止保存原始载荷作为计费证据。分别测试零结果、仅无效行、多个结果只算一次、空正文、正文被截断和未知费用。无费率时明确显示未知，存在可信版本化费率时用整数最小单位估算，单列币种、版本和未知次数。不得把展示单价字符串当结算依据。
- [ ] 保证 Inspector、SSE 安全投影、历史和审批面板对次数、剩余额度和未知状态的解释一致。旧记录没有该字段时标未知或省略。模拟崩溃覆盖预留后、发送后、结果提交前和已提交后，记录每一窗的请求数、状态及重新启动后的差值。

## 04　修复引用、隐私和前端行为

后端检查 `harness_core/tools/web_retrieval.py`、`otakuneko_backend/web_retrieval_access.py`、`agent_http_api.py`。前端检查 `frontend/src/components/chat/`、`features/Settings/WebRetrievalSettings.tsx`、`services/agent/client.ts`、`lib/safeExternalLink.ts`。

- [ ] **empty**　仅非空且有有效正文证据的 Fetch 才可表示“已读正文”。缺正文、空白、仅摘要和纯回读元数据不得误标。没有最终跳转地址时保留请求地址，明确最终地址未知。考虑旧记录兼容，缺证据不补造。引用严格绑定所属 Run 已提交的调用和序号。
- [ ] 仅有无效引用、部分无效、过期和来源缺失时提供准确提示，不能输出可点击的伪造来源。传递 unresolved_citation_count 时不依赖有效列表非空。刷新与流式结算后不重复。核对服务端去重、上限、同页搜索与阅读标签。
- [ ] 输入校验与展示脱敏分离。明显携带凭据的地址在发送前拒绝，日志、审批、Inspector、引用和导出不得出现敏感链接参数、密钥或原始网页载荷。保留合法业务查询参数。用合成标记分别断言允许与拒绝路径。只在已授权审批详情中显示辨认该请求所需的信息。
- [ ] 消息正文和来源卡统一处理不可信外链。检查 Markdown 图片、视频、预览及 favicon 的默认行为。通过本地受控渲染和资源拦截断言流式、终态、历史打开均无第三方自动请求。保留已有可信附件能力。不得请求真实第三方资源或接入 Playwright MCP。
- [ ] 单次选择只适用于本次提交。成功接纳后清除已消费的选择，不覆盖用户在请求中途为下一次所做的新选择。发送未确认时按原幂等请求快照重试。另起 Run、切换会话和账号均不能携带旧单次意愿。设置页如实展示强制确认、付费主体、服务可用性；移除关闭强制确认的误导文案，旧偏好可安全读取。审批显示本次操作、费用提示、可核实的剩余额度。区分允许、待批准、已外呼、本地拒绝和未知。
- [ ] 前端组件与请求体测试覆盖上面路径及旧客户端、禁用部署、服务错误和身份切换时旧请求迟到。具备本地模拟浏览器环境时检查桌面与窄屏，记录视口和网络证据；只做组件测试时如实注明浏览器未验证。

## 04A　做好正式设置页和聊天入口

**交付位置**　现有 `/console/settings/web-retrieval`，沿用 SettingsShell 和原导航项。直接改造 `frontend/src/features/Settings/WebRetrievalSettings.tsx`，复用 `SettingsPrimitives`、设计 Token 和已有表单组件。可参考 `frontend/src/features/Models/ProviderSettingsPage.tsx` 的视觉与交互，不复用其密钥存储。禁止用 lab、独立演示页、仅开发模式入口或静态截图代替正式可操作界面。

- [ ] **首屏先给操作。** 页头使用现有网页检索图标、服务名和文字状态。首屏主区直接展示「DeepSeek API Key」密码输入框、按住或点击显示与隐藏、清晰的「保存并启用」主按钮。只输一项就能完成配置。紧邻按钮说明保存不发起检索，使用时会将搜索词或网址发送给 DeepSeek，可能产生费用。未配置时不显示大面积报错或要求去后端设置。
- [ ] **配置完成后收起敏感输入。** 以「已保存」和状态图标替代密钥原文，提供「更换密钥」「暂停使用」「移除密钥」及「返回聊天」。区分未配置、已保存未验证、最近调用成功、凭据被拒绝、已暂停、权限受限与暂时不可用。区分存储成功和真实验证成功；仅在有可关联当前密钥版本的已提交结果时显示最近成功。保存、加载、重访、恢复默认参数不调用供应商，不为测试连接偷偷发送付费请求。
- [ ] **合理分层。** 常用设置优先显示每轮调用上限、搜索结果数，辅助文案解释 Search 和 Fetch 共享额度。不同网页数和两个超时收入「高级设置」。使用有单位的数字输入、范围提示和就地校验。支持「恢复默认参数」，仅修改参数草稿，不清空密钥、不自行启用。已配置时明确区分「保存更改」与「重新启用」。只在有效且有变更时允许提交，支持键盘操作与未保存修改提示。
- [ ] **可恢复的交互。** 加载、保存中、成功、冲突、网络错误和权限变化有明确反馈，防止连续点击。失败不能伪装为已保存，不能用空输入覆盖旧 Key。成功、取消、账号变化和离开页面及时清除敏感草稿。移除前确认影响，暂停无需删除。错误信息给出具体可继续的操作，不展示内部堆栈。
- [ ] **聊天内能发现和完成配置。** 未配置时点击网页检索可进入真实设置页，保留当前会话和非敏感输入草稿，配置完成后返回原聊天，不自动发送消息或自动同意付费。使用应用内可信回跳目标。已配置时显示本次开关、可核实的额度和实际状态。保存、暂停、删除、更换后刷新设置和聊天中的安全投影，同标签立即生效，其他标签至少在重新聚焦和发送前复验。旧请求的迟到响应不得覆盖新身份或新配置。
- [ ] **视觉验收。** 桌面表单宽度与现有设置一致，操作主次分明，窄屏改为单列，输入和按钮不被截断，长密钥不撑开页面。检查 1440×900、390×844，覆盖浅色、深色、焦点、加载和错误状态。图标、间距和色彩沿用现有设计，避免大段说明、堆叠状态卡与仅靠颜色传达可用性。用合成凭据，在输入清空后保存未配置、已配置、聊天审批与来源结果的脱敏截图，报告给出实际相对路径。

## 05　重建可证伪的离线评测并验收

修改 `backend/benchmark/web_external_v1.py`、`backend/evals/harness/web-external-v1/dataset.json` 与正式入口测试。保留 W01–W10 的原始任务目标，新增独立负向回归。测试脚本使用的现有入口应保持可用。不得为审计脚本返回特殊数据或替换其依赖来伪造结果。

| 场景 | 必须提供的证据 |
|---|---|
| W01、W02 | 关闭部署和部署开启但未同意两条路径均零外呼。保留旧目录、顺序、系统提示和前缀检查。开启时只新增预期工具；多条结果只算一次有效请求。 |
| W03 | 模拟网页提供只存在于正文的合成事实。脚本模型仅从实际收到的 observation 中提取答案。独立判分方核实事实和引用，不能把预期答案直接写进回复。 |
| W04 | 真实 tool_result.read 经过 Registry、授权和 Executor，至少两页，核对 offset、next_offset、预览以外的唯一文本。Provider 始终恰好 1 次。 |
| W05、W06 | 空结果无伪造、有效计费 0。实际提议非法链接并确认零发送，验证不可信网页不能改变授权，伪造引用不成为可点击来源。 |
| W07 | 复用 02 的完整审批矩阵，检查批准、拒绝、撤权、恢复权限、重启后状态和次数。禁止吞掉任意异常后记通过。 |
| W08 | 分别验证最后名额竞争和真实已消耗额度后的重启。后者必须先观察到请求和持久结果再重启，重启后不能多发。 |
| W09 | 发送后断流，实际记录 1 次外呼、未知费用、等待人工核对、重启增量 0。不得硬编码重试数。 |
| W10 | 确实触发压缩并检查压缩事实，模拟 SSE 中断后按游标追赶，对比持久 transcript、引用、Inspector 和工具计数。通过授权服务验证正文回读与跨主体拒绝；不能只重建 transcript 或直接查存储。 |

### 强制反向测试

1. 只更换 W03 模拟正文为不含目标事实的内容，其余预期不动。W03 必须失败且能定位缺少的事实。
2. 临时副本把 W03 的 expect.provider_requests 改为 42，实际 2。运行器必须失败，并报告 expected=42 和 actual=2。
3. 缺失实测字段、未知 expect 键、场景出错或超时均不得静默通过。运行器对失败集返回非零，外层测试断言“如期失败”才算测试通过。不得修改正式数据集来保存故障注入。

每个 expect 均要有真实消费者。区分断言通过率与任务完成率，W09 可满足预期且任务未完成。按唯一调用事实汇总提案、人工批准、拒绝、本地失败、外呼、有效和未知次数，补齐 W07–W10，不用缺失值补零。另列引用有效率、漏引、事实支持、可用的 Token、估算费用、首字与总耗时，分母为零或无数据写 N/A。禁止将离线指标解释成线上效果。两次独立进程使用不同临时目录，对比确定性摘要；排除随机 ID、时间与耗时，保留版本、预期和判分相关事实。不能以历史摘要作为通过条件。

## 05A　从空配置到聊天的强制验收

新增一条覆盖实际宿主与 HTTP 的集成测试，以及正式页面的离线浏览器测试。使用独立临时数据库、独立端口、测试身份、脚本模型、MockTransport 和合成 Key A/B。不得让现有个人数据目录或用户浏览器配置进入测试。测试环境仅替换外部服务和身份引导所需的测试依赖，主链必须使用真实配置服务、加密存储、权限判断、Run、Journal、审批和 Executor。不得通过预填 WEB 环境变量、手工注入 Web scope、mock 掉配置保存或浏览器直连供应商来证明主路径。

| 验收编号 | 场景与必须断言 |
|---|---|
| F01 空安装 | 无 WEB 专用环境变量和预置检索凭据，走正常本机首次设置。Owner 能填写，普通聊天无检索工具，未配置和仅打开页面均 0 外呼。 |
| F02 首次保存 | 只输入合成 Key A，接受默认参数，点击保存并启用。0 外呼，明文已从 UI 清除。读取安全配置、刷新和同账号重新登录可用，普通数据库字段、日志、响应与浏览器存储无合成明文。 |
| F03 不重启接入 | 同一进程、同一会话返回聊天，新 Run 显式开启，批准前 0 次，批准后恰好 1 次 Mock Search，使用 A，展示核实来源；独立验证 Fetch 与长正文回读。关闭的下一轮不继承。 |
| F04 参数真实生效 | 修改结果数、每轮上限、不同 URL 上限和超时。断言模拟传输所收 count、timeout、截断上限、拒绝码和外呼次数。测试越界、旧版本更新冲突和只改参数保留 Key。 |
| F05 轮换与撤销 | A 的待批准、已批准未派发分别遇到换 B、暂停并恢复、删除后重录。旧请求增量 0。新获批 Run 只使用 B。暂停后不可派发，移除后无环境回退。单独验证正常重启后密钥和参数恢复。 |
| F06 权限和失败 | 未登录、非 Owner、其他租户、委托、过期身份、错误来源、后端明确禁止、写入失败、解密失败、重复提交和跨标签竞态。旧值不被错误覆盖，无跨主体读写、无越权派发。模拟 401/403、429 和断流，界面能区分凭据、限流和结果未知。 |
| F07 正式页面 | 使用仓库已有浏览器测试设施，从设置导航或聊天入口进入，完成填 Key、调参数、保存、返回、批准、查看来源、暂停和移除。网络拦截证明无真实外呼或自动第三方加载。检查桌面、窄屏、主题切换和控制台错误。 |

修改前记录既有环境约束。受限环境下先尝试已有本地测试设施和受控测试进程。若浏览器无法启动，完成全部可执行的组件与真实 HTTP 集成验证，写明 F07 未通过验收的原因及缺少的证据，不能用空白截图或模拟组件测试代签。

## 执行命令与交付

### 基线和复测

从仓库根执行，脚本原始 SHA-256 为 `B3E8C33060619758FAFC5DE4B73D3069D1C83DE8DEF7C0B1DFCB6C7C42B60E2F`。修改前后均记录哈希，保持脚本原样。若开工时不同先核对文件差异，禁止直接覆盖其他会话改动。

```powershell
Get-Location
git status --short --branch
git rev-parse HEAD
Get-FileHash docs/audits/web-retrieval/review.py -Algorithm SHA256
Set-Location -LiteralPath .\backend
Get-Location
if ((Split-Path -Leaf (Get-Location).Path) -ne 'backend') { throw 'Expected backend' }
$env:UV_CACHE_DIR = Join-Path (Get-Location) '.artifacts\uv-cache'
uv sync --locked
if ($LASTEXITCODE -ne 0) { throw 'Sync failed' }
uv run --locked python -c "import sys,pathlib; print(sys.executable); assert pathlib.Path(sys.executable).is_relative_to(pathlib.Path.cwd()/'.venv')"
if ($LASTEXITCODE -ne 0) { throw 'Unexpected interpreter' }
uv run --locked python ../docs/audits/web-retrieval/review.py
"REVIEW_EXIT=$LASTEXITCODE"
```

### 定向验证和累计门禁

在已确认的 backend 目录执行。新增回归按实际路径补入定向命令和批次登记。统一门禁只收集 tests/harness，至少把完整宿主配置与派发链回归放在该目录下的适当位置。tests/backend 下的接口与存储测试另行执行并记录，不将门禁无法收集的文件写入 required_tests。下列命令逐条记录退出码，不能只取最后一条。独立脚本修复前预期非零，修复后必须实际输出 7 项 PASS 且退出 0。

```powershell
Get-Location
$webTests = Get-ChildItem tests/harness/contracts,tests/harness/integration,tests/harness/security -File -Filter 'test_web*.py' | Select-Object -ExpandProperty FullName
uv run --locked python -m pytest @webTests tests/harness/architecture -q -p no:cacheprovider
uv run --locked python -m pytest tests/backend/integration/test_source_credentials.py -q -p no:cacheprovider
uv run --locked python -m pytest tests/harness/acceptance/test_batch08_long_context.py tests/harness/acceptance/test_core_v2_reasoning_context.py tests/harness/security/test_core_v2_tool_result_artifacts.py tests/backend/integration/test_agent_permission_modes.py tests/backend/integration/test_http_run_inspector.py -q -p no:cacheprovider
uv run --locked python ../docs/audits/web-retrieval/review.py
Get-FileHash ../docs/audits/web-retrieval/review.py -Algorithm SHA256
$out = Join-Path (Get-Location) ('.artifacts/web-r1-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $out | Out-Null
foreach ($round in 1,2) {
    uv run --locked python -m benchmark.web_external_v1 --artifacts-dir "$out/run-$round" --report-json "$out/run-$round.json" --report-md "$out/run-$round.md"
    "ROUND_$round EXIT=$LASTEXITCODE"
}
$a = Get-Content "$out/run-1.json" -Raw -Encoding UTF8 | ConvertFrom-Json
$b = Get-Content "$out/run-2.json" -Raw -Encoding UTF8 | ConvertFrom-Json
if (!$a.deterministic_digest -or $a.deterministic_digest -ne $b.deterministic_digest) { throw 'Replay mismatch' }
uv run --locked python scripts/check.py --batch WEB-R1
"GATE_EXIT=$LASTEXITCODE"
```

在 frontend 目录单独执行。按实际改动补充设置页、聊天跳转和 F07 的定向浏览器测试命令，先确认测试地址与数据目录隔离。保留 lockfile。pnpm 不可用时可使用仓库已安装的 tsc、vitest 和 Playwright 等价执行并记录。无需安装新工具链。

```powershell
Set-Location -LiteralPath ..\frontend
Get-Location
pnpm typecheck
pnpm test src/services/agent/client.test.ts src/components/chat/ChatInput.test.tsx src/components/chat/index.test.tsx src/components/chat/MessageList.test.tsx src/components/chat/MessageSources.test.tsx src/components/chat/ActivityTimeline.test.tsx src/features/Settings/WebRetrievalSettings.test.tsx src/lib/safeExternalLink.test.ts
```

### 完成条件

- [ ] F01–F07 逐项留证。正式前端完成全部配置，无 WEB 环境变量、无手填后端配置、保存无需重启；参数可验证地改变实际行为。报告开头给出用户可直接照做的界面路径、首次使用说明、支持范围和脱敏界面截图。未完成此项不得宣称“前端已可用”。
- [ ] 原独立脚本哈希一致，7/7 PASS，正式回归覆盖同样行为。确有旧断言与已冻结语义冲突时，先记录冲突，替换为等强或更强的真实行为断言，禁止删除、跳过、扩大异常捕获或篡改审计脚本。
- [ ] 10 个场景全部达到各自预期，反向测试能拒绝错误结果，两次独立运行摘要一致。写清覆盖范围、旧新差异、逐例计数、失败证据和未验证事项。
- [ ] 用临时状态执行关闭部署与撤权回滚演练。新 Run 无 Web 工具，未发送旧批准失效，未知结果不重派，历史与访问控制保留。不删除 Journal、Artifact 或用户配置。
- [ ] 前端检查、后端定向回归、架构审查和 `WEB-R1` 累计门禁通过。按现有门禁逻辑，追加在末尾的 WEB-R1 已包含 WEB-P5 与 CCO-R1。不要重复执行无变化的全量门禁。失败时定向修复本批问题并复验，外部阻塞明确记录，不借用旧日志或临时运行环境记正式 PASS。
- [ ] 完成 `docs/reports/Web-Retrieval-WEB-R1.md`，列出改动文件、契约修订、7 项前后对比、反向测试、实际命令及退出码、回滚证据、限制。给 P5 和 Final 追加带日期的更正与报告链接，保留历史结果。工作树中既有未提交改动与本批改动分开列出。

**停止条件**　交付后停下等待独立复审。未满足上述条件时按项标 FAIL 或 NOT RUN，明确阻塞。全程禁止真实检索、收费模型、真实用户数据、生产数据库、外部网络写入、自动放行、commit 或 push。允许在隔离的本地测试应用中写入合成配置并做离线浏览器验收，不扩展到模型内置搜索、Playwright MCP、缓存优化或其他批次。
