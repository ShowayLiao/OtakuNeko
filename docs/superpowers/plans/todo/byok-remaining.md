# TODO：BYOK 剩余迁移（模型 Provider + C 业务 Provider）

- 状态：Proposed（ADR-0011 已接受；Batch11-D 的 Bangumi 账户同步已完成 BYOK 重做）
- 决策：[ADR-0011](../../../adr/ADR-0011-frontend-held-credentials-byok.md)：所有外部凭据前端持有、按请求传入、后端不持久化
- 目标：将模型 Provider 与 C 的 TMDB/Open Library 等业务 Provider 也迁到 per-request 凭据，移除共享服务端 key 路径
- 非目标：不做服务端 Secret Store；不做共享 key 回退；不让凭据进入模型/工具参数/日志/Trace/Eval

## 已完成（D）

- [x] 移除 `CredentialVault` 与 Bangumi 服务端 OAuth Authorizer。
- [x] 绑定只存 provider/external account/scopes；`credential_ref` 不再写入。
- [x] import/push/query 每次携带前端凭据；operation/baseline/DB 不含 token。
- [x] 测试覆盖缺失凭据拒绝、绑定不持久化、unknown 不换 key。

## 模型 Provider / Host（Core 线）

- [x] 外部注入过渡：`HARNESS_MODEL_*` 启动注入、`InjectedModelGateway` per-call 凭据、无持久化、缺凭据 fail closed；测试/门禁 PASS（真实 endpoint NOT RUN）。
- [x] Key 不进入 `HostConfig`、Journal/Checkpoint/Event/Trace/Metrics/Eval/SSE；CLI 读取后移除 env key。
- [ ] 前端 per-Run Transport/header 接入：已认证客户端提供，不进入 `RunRequest` 模型可见字段、消息、工具参数、Memory。
- [ ] 多 Run/多客户端隔离、恢复/后台 Run 必须重新提供凭据；无凭据明确失败，不静默重放旧凭据。
- [ ] 负向测试：模型输出/工具参数无法注入凭据；Trace/Eval 断言无 key；多 Run 隔离。
- [ ] 真实模型 endpoint smoke（需授权/测试 key），不得用 Fake 代替兼容证据。
- [ ] 前端/Transport 安全说明：TLS、CSP、短生命周期 token、清除入口；不在 URL/Referer/分析事件泄漏。

## C 业务 Provider（TMDB/Open Library/其他）

- [ ] 将 `ProviderConfig.api_key/access_token` 的共享路径改为按请求凭据；Provider Registry 只保留能力/路由/端点。
- [ ] Business Service DTO/Request Context 接收 transient provider credential；Connector 只本次使用；不写 DB/缓存/镜像/DTO。
- [ ] TMDB/OpenLibrary 请求头/参数按用户凭据传入；缺失时 `provider_unauthorized`，不回退共享 key。
- [ ] 凭据不进入搜索结果、Catalog 镜像、source values、审计 payload。
- [ ] 测试：两个用户不同 key 不串用；缺失/无效 key 失败；DB/日志无 key；Fake 不替代真实 smoke。
- [ ] 真实来源 smoke 仍需单独授权；NOT RUN 不得写成兼容。

## MCP / 其他入口

- [ ] 凭据通过已认证 Transport/服务端会话元数据传入，不通过 MCP tool arguments 或模型可见参数。
- [ ] MCP 结果/错误脱敏；不得把 key 写入 SSE/Event/log/Eval。
- [ ] 无凭据时业务工具返回明确认证错误，不让 Agent 猜测/复用他人凭据。

## 验收

- [ ] 全仓 grep 无共享模型/业务 key 回退路径；DB Schema/测试断言无凭据列写入。
- [ ] 缺凭据 fail closed；不同用户 key 隔离；日志/Trace/Eval/错误无 key。
- [ ] 恢复/后台无凭据不会静默运行。
- [ ] 真实 smoke 未运行则保持 NOT RUN，不能以 Fake 测试声称上线。
