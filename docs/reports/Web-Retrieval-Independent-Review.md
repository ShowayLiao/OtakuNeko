# 网页检索 WEB-P0–P5 独立复审

2026-12-14 · `refactor/unified-tool-registration` · HEAD `bde3333` 加当前未提交改动

**建议保持默认关闭，暂不放行付费外呼。** 旧的上下文失败已在后续 CCO-R1 门禁中消失。网页检索仍有独立的验收问题，最重要的是客户端设置能取消服务端要求的逐次确认，以及撤权后曾批准的操作仍可在恢复权限后执行。

复审范围为 [实施计划](../superpowers/plans/2026-12-13-web-retrieval.md)、[分阶段报告汇总](Web-Retrieval-Final.md)、[版本化契约](../contracts/web-retrieval-v1.md)、`CONTRACTS.md` §1.10、`ARCHITECTURE.md`、`docs/adr/ADR-0001.md`、ADR-0040/0043/0045/0046、`docs/migration/MIGRATION.md` 及对应代码和测试。仅增加本报告与[独立复现脚本](../audits/web-retrieval/review.py)，未修改生产代码、原计划、既有报告、测试或门禁。

## 1. 复现结果与修复要求

下表优先级按对付费、权限和正确性的影响划分。7 个用例专门针对未覆盖的边界，不能据此推算日常失败率。均使用脚本模型、MockTransport、临时 SQLite 和合成内容。后端路径相对 `backend/src/`。

| 优先级与用例 | 当前行为 | 依据、位置与验收要求 |
|---|---|---|
| 阻塞 · confirm | 部署和身份已授权，`full_access` 加 `confirm_each_call=false`，未人工批准即成功发出 1 次模拟请求。 | `harness_core/contracts/web_retrieval.py` 127–129、163–165 移除确认 scope 后策略弃权。ADR-0040 第 7 条和契约 §5 要求三模式均人工确认。应由服务端强制，客户端参数不能放宽。三模式分别测缺省、true、false 及流式和非流式提案，未批准时请求数必须为 0。 |
| 阻塞 · revoke | 已批准、派发前移除 Web 权限，恢复抛出目录变化错误。撤权期间 0 次请求，但 Run 仍为 waiting_approval，审批为 approved。同会话新请求实测 SessionBusy。恢复权限并再次 resume 后，旧批准产生 1 次请求。 | `harness_application/sessions/service.py` 3076、`harness_core/runtime/engine.py` 2267、`harness_core/state/recovery.py` 53–54。保留目录完整性校验。让 Runtime 明确处理已撤销且未发送的批准，释放会话或要求重新审批。恢复权限不能复活旧批准。已发送且结果未知的调用继续核对。 |
| 高 · reread | 同主体、同会话保留 session:read，移除 Web 能力及两个 scope。正文偏移 20000 处在撤权前后都能读 100 字符。 | `harness_application/sessions/service.py` 2178–2235 只校验通用会话、委托和归属。计划 P4 要求撤权后拒绝回读。区分本轮关闭外呼与真正撤销来源读取权限，分别验证 Journal 短结果和 Artifact 长文。此用例没有证明跨用户访问。 |
| 高 · quota | 单 Run 配额 1，先批准格式错误的 Fetch，再批准合法 Search。依次得到 web_invalid_url、web_quota_exhausted，实际外呼 0 次。 | `harness_adapters/web_retrieval_budget.py` 70–96、109–139 统计所有历史 intent。按稳定 invocation 去重，只释放能证明未发送的预留，未知仍保守占用。验证 URL 限额、重启及并发最后名额。 |
| 高 · connect | 模拟连接建立前失败，发送 0 次，Run 进入 waiting_reconciliation，原错误被替换成 effect_outcome_uncertain。 | `harness_adapters/web_retrieval.py` 628–643、`harness_core/tools/executor.py` 57、312–322。用可信发送阶段证据保留确定失败，发送后断流仍为未知。禁止把全局 provider_error 或 timeout 一概当作未发送。 |
| 高 · empty | Fetch 返回空字符串仍生成可解析引用并标注 read=true。 | `harness_adapters/web_retrieval.py` 709–720、`otakuneko_backend/web_retrieval_access.py` 318–334。只有确实获得有效正文才标为已读。空白、缺正文、仅摘要、真实正文分别验证。未取得最终跳转地址时不应把请求地址冒充 final_url，见适配器 774–780。 |
| 高 · filtered | 原始搜索数组有 1 项，URL 无效被过滤，计费函数返回 not_billed。 | `harness_adapters/web_retrieval.py` 521–539、666–678。先记录原始有效性及发送事实再生成展示结果。协议不明确时标 unknown。P4 尚未持久化计费事实，因此这里只能证明本地分类错误，无法推断实际账单。 |

## 2. 前端、隐私和契约一致性

- **单次选择会延续。** `frontend/src/components/chat/index.tsx` 1607、1981–1984、2038、2160–2163、3154。手动选择只在身份初始化时清空，普通发送成功、重试和切换会话时仍会复用。聊天提示写的是“本次发送”。应将显式选择限定到本次发送，新 Run 与重试重新取意愿。明确账号偏好与付费授权的区别。ADR-0045 把偏好定义为 GUI 默认值，当前设置页也如此描述，不能以此证明有可撤销的服务端付费授权。
- **敏感链接未按计划处理。** 用合成带 token 查询参数及片段的 URL 复验，审批展示、模拟外呼和已读引用中均保留完整字符串。`harness_core/tools/web_retrieval.py` 291 的展示脱敏函数没有生产调用方。输入端应拒绝明显含凭据的链接，显示层独立脱敏，审批绑定实际发送参数。不要简单删除所有合法查询参数。
- **未自动加载第三方资源的承诺缺证据。** `frontend/src/components/chat/MessageList.tsx` 49、269–281 仅覆盖 Markdown 的 a。安装版本的 Markdown 默认仍注册图片及视频组件。建议用受控资源拦截测试验证正文、流式及历史渲染均无自动第三方请求。本轮没有实测浏览器出站流量。
- **无法核实的引用提示缺失。** `otakuneko_backend/agent_http_api.py` 仅在有已验证引用时附加 unresolved_citation_count，前端未消费该计数。仅无效引用的回答无法显示不可用提示。来源卡片本身使用服务端投影，保留这一做法。
- **契约互相矛盾。** ADR-0040 和 CONTRACTS 写 QUERY，对应能力定义 242、270 行和单测使用 MANUAL。未证明供应商支持查单，建议按变更流程明确人工核对。ADR-0043 第 5 条写 SQLite 条件 UPSERT，实际用 Journal 扫描。契约 §6 写最小间隔 30 秒，生产代码只有常量。先确认是否需要该间隔，再同步实现和契约。费用、费率版本与剩余额度缺乏相应事实，不能被总额度或配置展示替代。

## 3. 评测为何仍是 10/10

当前两次独立临时状态运行均通过，摘要均为 `b30f540bfecb82f609c6c7c102b58f705ce6849a4ee6f58ca2570c32980a7367`。核对原始报告生成物后发现，旧摘要 `b147522b…` 的 W02 少了 6 条基线检查。两次新结果一致，旧摘要不能代表当前脚本。

| 场景 | 证据和缺口 |
|---|---|
| W03 | `backend/benchmark/web_external_v1.py` 644–651、682 直接把 BODY_FACT 写入脚本回答。只在内存替换模拟正文为无关内容，6 条检查依然通过。把临时数据集预期请求数改为 42，实际 2 次仍通过。1303–1326 按 ID 执行，未比较 expect。应从模型实际收到的观察中提取事实并核对，做缺失正文和错误预期的负向回归。 |
| W04、W10 | 739、1203 直接读取 Journal 存储，未演练 tool_result.read 分页。W10 做 transcript 修复，没有触发上下文压缩或 SSE 断线追赶。1220 附近将任意异常当作越权拒绝。应断言具体拒绝原因，分别覆盖同租户不同主体、失权、过期及跨会话。 |
| W05、W07 | W05 只看无引用，缺零有效计费断言。W07 仅用 confirm_each_call=true，962–968 忽略任意恢复异常且仅要求状态存在，未发现审批仍有效。 |
| W08 | 987–992 分两轮顺序提案，1026 前在第一次已批准但尚未发送时重启。没有覆盖最后名额的并发竞争，也没有验证已有消耗在重启后是否保留。 |
| 汇总 | 14 次模拟请求、13 个工具调用、12 次批准。W10 漏报 2 个工具调用，W08、W09 漏填批准数，W07 另有撤权前的批准。汇总对缺失字段按 0 处理。任务成功率直接取场景断言通过率，W09 如期进入核对也被计为任务成功。应区分断言通过率、任务完成率和调用事实。 |

## 4. 实测记录

| 检查 | 结果 |
|---|---|
| `backend/` 内 `uv sync --locked` 与 `uv run --locked python` 解释器检查 | 均退出 0，解释器为 `backend/.venv/Scripts/python.exe` |
| `uv run --locked python scripts/check.py --batch WEB-P5` | Ruff、格式、mypy 均退出 0。pytest 阶段受限环境创建 asyncio 自唤醒 socket 阻塞，手动终止，进程退出 1，无完整门禁结论。最小事件循环复现相同阻塞。 |
| 后续 [CCO-R1 报告](Context-Cache-Optimization-CCO-R1.md)及 `backend/.artifacts/cco-r1/gate-final2.log` | 核对到 CCO-R1 登记在 WEB-P5 之后，累计门禁 11 项 PASS，2232 passed、4 skipped。此为已有日志证据，不记作本人独立重跑 WEB-P5 成功。 |
| 定向 Python 测试 | 使用 `uv run --locked python -` 在工作线程内以 Windows 本地管道替代 asyncio 自唤醒 socket，调用 pytest.main，临时目录在 .artifacts。10 个 Web 文件 159 项及架构 8 项通过，退出 0。CCO-R1 更新后加测两个上下文文件合计 186 passed，退出 0。未更改仓库网络封锁和断言。 |
| 复现脚本 | 同一进程级适配，执行 review.py，7 个针对性用例全部复现，脚本退出 1。Ruff check 通过。 |
| 前端 | pnpm 自动拉取指定版本失败，改用现有本地依赖。tsc --noEmit 退出 0。Vitest 首次临时目录重命名失败，切换到工作区临时目录后用 vitest run --no-file-parallelism，8 文件 162 passed，退出 0。覆盖 client、ChatInput、chat/index、MessageList、ActivityTimeline、MessageSources、WebRetrievalSettings、safeExternalLink。 |
| 真实环境 | 真实模型、真实检索服务、真实计费和浏览器视觉验收均 NOT RUN。未接触生产数据库和真实用户数据。 |

普通开发环境可从仓库根运行下面的独立复现。脚本退出 1 表示检查未通过。脚本复用现有离线测试组件，未加入统一门禁。

```powershell
Set-Location backend
Get-Location
$env:UV_CACHE_DIR = Join-Path (Get-Location) '.artifacts\uv-cache'
uv sync --locked
uv run --locked python -c "import sys,pathlib; print(sys.executable); assert pathlib.Path(sys.executable).is_relative_to(pathlib.Path.cwd()/'.venv')"
uv run --locked python ../docs/audits/web-retrieval/review.py
```

## 5. 建议验收顺序

1. 先固定服务端逐次审批、撤权后的批准失效、正文读取权限和单次 Run 选择。保留旧请求默认关闭及未知结果不重派。
2. 明确本地未发、已发、结果未知、已提交四种事实。复用现有 Journal，按实际证据修复额度、错误及费用分类。若变更公共协议，先提交最小 ADR 与契约修订方案。
3. 让新的边界用例进入正式测试，补全 W03/W04/W05/W07/W08/W10 及指标。复跑两次离线评测、前端回归和原始累计门禁，更新 P5 与 Final 的证据。保留各批次的历史记录。
