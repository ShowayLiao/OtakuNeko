# ADR-0003：多媒体 Backend 目标边界与 Clean-Slate 重建

- **状态：** Accepted（Batch11-A 已冻结模块/契约/存储与准入边界；运行实现仍为 NOT STARTED）
- **日期：** 2026-10-29
- **范围：** Batch11-A–E、Batch12、Batch13；不改变 Core Contracts、Runtime、Loop 或 ADR-0001/0002
- **关联：** [Architecture](../../ARCHITECTURE.md)、[主计划](../superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md)、[Backend 执行规范](../migration/backend-migration.md)、[媒体身份/进度](ADR-0005-media-identity-and-progress.md)、[Provider/存储](ADR-0006-provider-capabilities-and-storage.md)、[Library/同步](ADR-0007-media-library-and-sync.md)

> **2026-11-04 supersession:** ADR-0012 supersedes the permission for selective external-account writeback in decision 9. Existing text is retained as the historical Batch11-A decision; current external account operations are read-only and local updates require the ADR-0012 merge flow.

## 背景

目标为 AI Native 多媒体作品收藏、追踪、推荐与管理平台。Provider-Agnostic、Media-Type-Extensible、Harness-Independent 是业务架构准则。用户已确认旧业务数据库全为无保留价值的测试数据；本次修订取代此前旧数据迁移/ID 对照规划，不实际删除旧库。旧代码仅作为行为、API、权限及校验参考。

## 决策

1. Business Services 拥有业务规则、DTO、错误、资源 ACL 与业务事务语义；Repository/外部客户端 Ports 属于业务边界，Infrastructure 实现数据库、缓存、外部 API、任务及同步。Service 不导入 ORM、HTTP/MCP handler 或 Harness。
2. HTTP API 与 MCP Server 复用同一 Service。入口负责认证及协议映射，Service 使用受信的 ServiceRequestContext 独立验证当前资源权限；不接受模型/参数授予身份，不要求 Core ExecutionContext、Run 或 Approval 对象。
3. Backend 的开发、独立安装和 G2-S 不等待 G1。Harness 通过 Core 外 MCP/Memory Adapter 接入；G2-H 等待 G1、G2-S 和相关 Harness 安全能力，完整 G2 仍需两组证据。
4. Media Catalog 拥有公共媒体身份/资料/关系；Media Library 拥有本地用户收藏；Progress 拥有类型化进度；Calendar、Users/Settings、Memory 各有独立 owner。可按复杂度合并实现模块，但不能混淆归属。Harness Journal 只保存执行事实。
5. 全新设计业务 Schema，不迁移旧 Anime/Collection/Calendar/Users/Settings/Memory，不建旧 ID/外键映射、旧库对照或双写。新系统保留正式 Schema Migration、备份恢复与升级验证，和旧前端 API 语义兼容分开处理。
6. 先固定目标契约，再按最小纵向切片落地；仅有实际消费者的 Provider/Repository/策略才实现。旧算法可在新 Infrastructure 中按契约改写，不继承旧 ORM/旧库/应用启动依赖；临时 Adapter 登记单 owner、目标和退出条件，不形成双业务逻辑。
7. Batch11-A 是业务编码准入；契约稳定后 B 基础服务与 C 多来源目录可并行，D 等所需 Library/Progress/Catalog/Connector 能力，E 完成 HTTP/空库/独立部署。Batch12 按稳定 Service 渐进接入，Batch13 业务端不等待 G1。
8. 本轮目录更新/导入是受限维护任务，不作为普通 Agent 写工具。业务 HTTP CRUD、MCP 写工具与维护任务分别认证；写工具保留幂等、未知结果查询及必要批准，不能靠客户端确认替代 ACL。
9. 内部媒体 ID 不依赖 Provider；Library 采用外部镜像 + 本地独立状态 + 授权选择性双向同步（方案 C）。Provider Registry 是 Backend 设施，Import/Lookup/Account 能力可组合；新增 Provider/媒体类型不修改 Core，不强制新增 Provider 专用 MCP 工具。

## Batch11-A 冻结的实现决策（2026-10-29）

本节把已接受的方向落成可编码边界；细节见 [service-contracts](../compatibility/service-contracts.md)、[service-ownership](../compatibility/service-ownership.md) 与 [backend-schema](../migration/backend-schema.md)。这些是设计决定，**不代表任何 Service/HTTP/DB 已实现或测试已通过**。

1. **模块与依赖**：`otakuneko_services` 只依赖业务 Port/DTO，不导入 Web/MCP/ORM/HTTP 客户端/Core；`otakuneko_infrastructure` 实现 Repository、Provider/账户 Connector、认证适配器；`otakuneko_backend` 只做认证、映射与组合。架构测试由 11-B 建立并约束后续包。
2. **请求上下文**：HTTP/MCP 适配器从已验证凭据构造不可变 `ServiceRequestContext`（principal/tenant/scopes/request_id/auth_method/deadline）。Service 独立检查 scope 与资源 owner；请求参数、模型输出、Provider 结果不能授予身份。scope 固定为 catalog/library/progress/calendar/settings/sync 的读写与 `calendar.propose`、`catalog.maintain`、`sync.authorize`。
3. **契约与错误**：所有入口共用 envelope（`schema_version/status/data/error/next_cursor`）、分页与错误 category/code；写请求带 `request_key`，同 key 同摘要幂等、同 key 改摘要拒绝；本地写与幂等记录同事务。
4. **事务**：Service 的 async 公开方法拥有一个本地事务；Repository 同步且不提交；外部网络调用在事务外，结果随后以新事务落库。读/写均要求乐观 `expected_revision`（创建为 0）。
5. **存储**：v1 使用 SQLite 3.45+（标准库 `sqlite3`）+ 版本化 SQL 迁移 + 备份恢复；不引入 ORM。PostgreSQL 只在 Repository 层替换，Service/DTO 不变，本轮不承诺。迁移文件按包分配编号段，历史迁移不可改写。
6. **共享文件归属**：`contracts.py`/`ports.py`/`config.py`/`composition.py` 由 11-B 持有；11-C/11-D 实现自己的 Port/service/Repository/migration 与 factory，不编辑前者的文件；组合根最终由 11-E 统一接线。公共→公共媒体合并本轮无消费者，不实现。
7. **入口范围**：11-E 实现 HTTP 主要业务；Batch12 实现 MCP Server 与 Harness Adapter；二者调用同一 Service/DTO/ACL。业务不依赖 Core，G2-S 不等待 G1。
8. **参考审计**：旧代码参考 commit 固定为 `bc1cb8546873e1b59bc9cec118cd04b85e6de92d`，只读审计行为/API/权限；不访问旧库、不建旧数据映射或双写。旧接口的重建/兼容/暂缓处置记录在 [business-api-inventory](../compatibility/business-api-inventory.md)。

**A 的准入结论**：身份、Library/Progress、Provider 能力、方案 C 同步与全新 Schema 已足以开始 11-B/11-C；缺失证据（运行实现、真实 Provider smoke、账户授权、HTTP/MCP 互操作）分别在 B–E/12/13 记录，当前为 NOT RUN。

## 后果与验收

- 独立 Backend 包、测试入口与部署配置不能暗中安装或启动 Core、模型、前端或旧 worktree；测试从 Fake 到隔离数据库，再到实际只读数据源 smoke 分层记录。
- 旧行为仅作参考；Catalog/Library/同步按 ADR-0005–0007 重建。精确旧前端参数与响应投影在 Batch14 完成，不恢复旧数据或把外部 ID 作为内部主键。
- 新契约影响业务数据或接口时更新业务 ADR、fixtures 和映射；不为迁移修改 Core 协议。
- 本 ADR 是已确认的设计决定，不代表 Batch11/MCP/新数据库已实现。既有 Core 代码与全部报告/归档事实不改写，Batch07–10 的既定目标不改变。
