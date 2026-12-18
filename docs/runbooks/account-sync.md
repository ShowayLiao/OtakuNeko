# Bangumi 账户只读接入运行手册

日期：2026-11-04。适用范围：Stage02 OAuth 授权码交换、账户绑定、私有收藏读取与出站安全边界。当前权威产品决策见 [ADR-0012](../adr/ADR-0012-external-media-readonly-and-local-merge.md)；旧 Batch11-D 双向同步内容仅作为历史记录，不再是运行契约。

> Stage02 只证明可信只读访问。Stage03 尚未完成前，遗留 `import_collection` 不能视为最终的用户确认 Merge 流程；不得据此导入真实用户数据或启动 Batch11-E。

## 凭据与 OAuth

- 用户必须主动发起授权或私有收藏读取；没有后台定时读取和无人值守续期。
- 后端部署配置可设置 `OTAKUNEKO_BANGUMI_CLIENT_ID`、`OTAKUNEKO_BANGUMI_CLIENT_SECRET`、`OTAKUNEKO_BANGUMI_REDIRECT_URI`，三项须同时配置。应用级 client secret 与用户 access token 分开管理。
- OAuth state 绑定当前本地 principal、tenant 和 session，五分钟过期且仅可使用一次。授权码只交换一次；未知网络结果需要重新授权。
- 控制台「账户与同步」页的「连接账户」会请求 `POST /api/v2/auth/bangumi/start` 拿到授权页地址（`/api/v2/catalog/providers/{id}/actions/authorize` 在数据源页仅作导航用途）；回调 `GET /api/v2/auth/bangumi/callback` 在服务端用授权码兑换 access token、通过 `/v0/me` 校验并注册账户绑定，随后 302 回 `/console/integrations/sources/bangumi?provider_authorization=success`（失败带 `error_code`）。access/refresh token 不进入浏览器、URL 或日志，只以密文进入服务端凭据仓库。
- 用户凭据（access token、过期时间、可选 refresh token、scope、外部账号身份）保存在 `account_credentials` 表，AES-256-GCM 加密，`account_bindings.credential_ref` 仅保存引用。加密主密钥位于数据库之外：环境变量 `OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY`（urlsafe base64 的 32 字节）优先，否则首次写入时生成 `<data_dir>/credentials/account-credential.key`（仅当前用户可读）。主密钥丢失或更换后，旧密文无法解密，状态显示为 `credential_unavailable`，需要重新授权。
- 凭据仓库位于业务侧 `otakuneko_services.account_credentials` / `otakuneko_infrastructure.account_credential_store`，Media MCP 与第三方 MCP 模块都不接触账户凭据。
- `BangumiAccessTokenGrant` 隐藏 access/refresh token 的对象 repr。调用方不得将 token 写入 URL、Referer、分析事件、崩溃报告或持久化浏览器存储；前端不保存 token。
- 当前实现不宣称 Bangumi OAuth 支持 PKCE 或 scope。授权码有效期和平台行为以官方文档为准；官方 OAuth 参考见 [Bangumi OAuth 指南](https://raw.githubusercontent.com/bangumi/api/master/docs-raw/How-to-Auth.md)。

## 配置与账户绑定

- Bangumi API origin 固定为 `https://api.bgm.tv`；运行时不接受替换 host 的 Provider 配置。OAuth origin 固定为 `https://bgm.tv`。
- OAuth redirect URI 必须使用 HTTPS；仅 `localhost`、`127.0.0.1`、`::1` 可使用 HTTP。本地开发也须配置固定 redirect URI。
- 账户授权与公共数据源解耦：`bangumi.api` / `bangumi.archive` 的启停不影响授权与收藏同步，未授权也不影响公共检索；数据源页不再出现「未授权因此不可用」。
- `register_binding(context, provider="bangumi", authorization=AccountCredential(...))` 要求本地 `sync.authorize` 权限，并通过 `/v0/me` 验证 access token。绑定只保存稳定外部数值账号 ID、owner/tenant、授权范围、`credential_ref` 与绑定状态；token 明文不写入 `account_bindings`。
- 绑定视图包含真实授权状态：`authorized` / `unauthorized` / `reauth_required` / `credential_unavailable` / `revoked`，以及 `credential_expires_at`；仅凭 active binding 不能推断凭据有效。
- 用户撤销本地绑定后，后续读取被拒绝，本地密文与 `credential_ref` 一并清除。解绑不会删除本地 Library、Progress 或历史记录。

## 私有收藏读取与允许的出站请求

每次用户发起的私有收藏页读取均重新使用本次传入的 token，并先请求 `/v0/me`。响应中的稳定数值账号 ID 必须与本地绑定完全一致，之后才可读取该账号的收藏。用户名只用于构造收藏查询路径，不能作为身份校验的替代。

Bangumi 只读传输层仅允许以下路由：

| 方法 | 路径 | 用途 |
|---|---|---|
| `GET` | `/v0/me` | 验证当前 token 对应的稳定账号 ID |
| `GET` | `/v0/subjects/{numeric_id}` | 查询公开条目详情 |
| `GET` | `/v0/users/{username}/collections` | 读取当前用户授权范围内的收藏 |
| `POST` | `/v0/search/subjects` | 公共语义搜索；POST 是搜索协议，不代表业务写入 |
| `POST` | `/oauth/access_token` | 使用应用 client secret 兑换用户授权码 |

路由之外的方法、动态域名、query 中的 access token 和 HTTP redirect 均被拒绝。`push_patch`、服务层 `push_fields`、远端 `query_operation` 均为退役操作；不得调用任何 Bangumi 业务写接口，也不得为退役写请求创建 `sync_operations` 记录。HTTP/MCP 层不得重新暴露这些能力。

## 错误处理与验证

- token 缺失、无效或对应账号不符：拒绝本次私有读取；不能退化到共享应用 token 或其他用户绑定。
- OAuth 交换超时或结果未知：不重放授权码；让用户重新开始授权。
- 网络错误、限流或无效响应不会记录原始响应体或请求凭据。redirect 不跟随，避免把 Authorization 头转发到其他站点。
- Stage02 的离线回归使用 MockTransport/Fake Connector，不调用真实 Bangumi OAuth、账户或写入接口。Gate 证据见 [Pre11E-02-Bangumi-Readonly](../reports/Pre11E-02-Bangumi-Readonly.md)。

在 `backend/` 中验证时使用锁定环境：

```powershell
uv sync --locked
uv run --locked python -c "import sys; print(sys.executable)"
uv run --locked python -m pytest tests/backend/security/test_bangumi_readonly.py tests/backend/security/test_account_scope.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-bangumi-readonly
```

本手册不授权真实账户导入、真实 OAuth 冒烟、Bangumi 业务写入或生产数据库操作。

## 数据架构 v2 增量（2026-11-22）

实现依据见 [ADR-0024](../adr/ADR-0024-media-source-separation-and-personal-history.md)。

### 收藏读取与续传

- 收藏读取写入 `sync_runs` 持久化行（`running/completed/partial/failed`、`phase`、`cursor`、`page_count`、`entry_count`、`error_code`），每次 `request_key` 幂等；HTTP 分页游标按 run 续传，单次请求预算有界，不再受 `remote_snapshots.entry_count ≤ 5000` 限制。
- 每个 run 只做一次 `/v0/me` 绑定核验，后续分页在已确认的绑定上下文中读取；失败保留 cursor 可安全重试，`complete` 仅在游标耗尽时成立，否则为 `partial`。
- 读取字段覆盖状态、评分、点评、标签、`episode_progress`、`volume_progress`、远程更新时间、收藏创建时间（若上游提供）与 privacy；上游未提供的字段保持 `unknown/NULL`。

### Merge 确认与远程删除

- Preview 不写 Library；`mapping_missing`（本地尚未物化 Media）提供 `use_remote / skip`，用户确认后在提交阶段物化并创建 Library 记录（不要求安装 Archive）。
- 完整快照中的 `remote_missing` 提供 `keep_local / remove_local / skip`；默认保留，只有显式 `remove_local` 才删除本地收藏，且保留公共 Media 与业务历史。不完整快照（`partial`）不产生远程删除结论，仅提示。
- 单条 item 的 Media 创建、Library 写入与事件写入在同一事务；整批允许 `partial`，逐条 receipt 可查询，重试已完成条目不会重复创建实体。

### 业务历史

- 新增 append-only `personal_business_events`：`library.added/removed/status_changed/rating_changed/tags_changed/notes_changed/custom_title_changed/progress.updated/library.imported`。
- 首次导入记 `library.imported` 且 `occurred_at = NULL`（表示「导入时观察到的状态」，不是用户当天行为）；之后的本地区修改使用真实时间。
- 查询：`GET /api/v2/library/history?after_sequence=&limit=&media_id=&event_types=`（受 owner 隔离；MCP `library_history` 只读工具等价）。
- 业务事件与 Harness Journal 分离；写入与状态更新同事务，重试按 `event_key` 幂等去重。