# Batch12-L — 本地单用户安装与 MCP 首次接入

日期：2026-11-10
状态：**计划新增；NOT STARTED**
位置：Batch12 之后、Batch13 之前

## 目标

让 Windows 本机用户从源码 checkout 开始，通过双击启动入口初始化本地 SQLite 和唯一 Owner，并在不配置外部 OAuth/IdP 的情况下授权 Claude Code 与 Codex 连接本机 MCP。启动后打开本机授权向导；用户只需确认要连接的 Agent，不手填 OAuth client secret、API key 或 bearer token，也不复制粘贴 token。数据保存在本机，不承诺跨设备同步。

当前 Batch12 已交付标准 MCP 服务、Claude Code OAuth 只读调用以及四个只读工具的 Host/CLI 证据；但生产启动要求 OAuth introspection 配置，合成 fixture 不能替代普通用户的首次安装与授权流程。本批补齐这条本地路径，不改变 Batch12 已完成状态。

## 适用基线

- `ARCHITECTURE.md`、`CONTRACTS.md`、`docs/adr/ADR-0001.md` 与 `docs/migration/MIGRATION.md`：可信身份由服务端构造、依赖方向、安全不变量及当前 Batch01–16 入口。
- `docs/adr/ADR-0003-business-service-boundary.md`、`ADR-0005-media-identity-and-progress.md` 至 `ADR-0010-media-plans-calendar-and-legacy-import.md`、`docs/migration/backend-migration.md`：业务 Service、身份、SQLite、本地授权、存储和迁移边界。
- `docs/adr/ADR-0008-identity-authentication-and-delegation.md` §2：Local Single User 通过本机管理命令或一次性 setup secret 原子初始化唯一稳定 Owner，默认 loopback，不提供任意用户名登录。
- `docs/compatibility/mcp-contract.md`：MCP 凭据与浏览器 Session、Provider 凭据隔离；MCP 参数和客户端元数据不能授予身份或权限；业务 Service 每次访问复验 ACL。
- `docs/reports/Batch12.md`：Batch12 的真实完成证据和未覆盖的本地首次使用缺口。

## 范围与约束

- 首发平台为 Windows 10/11；GitHub 源码下载后的首次运行以双击脚本为入口。其他操作系统不作支持声明。
- 使用本机 SQLite，数据库置于当前 Windows 用户的数据目录，不放入源码 checkout。源码升级、重拉或重置配置不得默默覆盖用户数据库。
- 本地首次初始化必须原子创建唯一 Owner，重启后 Owner ID 稳定；二次初始化和网络请求不能重新认领 Owner。
- 本地 MCP 仅监听 loopback。无外部 OAuth/IdP 时可完成本机认证；非 loopback 远程模式仍使用当前 OAuth 与 TLS 要求。
- MCP 使用与浏览器 Session、Bangumi/Provider 凭据分开的本地授权。授权需可撤销、只映射到初始化后的 Owner，并仅开放 Batch12 四个只读工具。不得从 tool arguments、MCP metadata 或 clientInfo 读取 actor、owner、tenant 或 scope。
- 普通用户不输入或复制任何密钥/token。双击启动后自动打开 loopback 授权向导；用户明确选择并确认 Claude Code/Codex 后，由本地配对流程安全配置对应的用户级 Agent 设置。不得静默覆盖现有配置。
- 若本地授权改变 ADR-0008 或 MCP 契约，必须先修订 ADR/契约，再实现代码与测试。
- 不读写或导入已知旧 worktree/数据库；除合成验收记录外，不使用真实用户数据。没有 Owner 指定与授权时不执行真实迁移。
- 不实现跨设备同步、远程部署、OAuth/IdP 登录、MCP 云写工具，也不验收 Cursor。Batch13 仍负责业务写入与 Memory。

## 实施步骤

1. **冻结本地授权契约。** 对比客户端支持的安全配置方式，确定本地 MCP 授权的签发、客户端区分、凭据存储、撤销、轮换和错误语义。推荐使用显式本机配对签发的高熵客户端凭据，服务端只存摘要并映射到稳定 Owner；Claude Code 和 Codex 的实际凭据注入方案必须分别实测。源码示例只包含占位符，密钥不得写入 Git、项目级共享配置、工具参数或日志。
2. **实现双击启动与首次初始化。** 普通用户权限运行启动入口；检查/准备锁定的 Python 运行环境和业务 MCP 依赖，配置本机 SQLite 路径，执行 schema 初始化，原子建立唯一 Owner，然后启动 loopback MCP 并自动打开本机授权向导。已有数据时不重置。首次依赖安装如需网络，应显示进度和可恢复的错误；不要求用户先手工输入命令。
3. **实现本地授权生命周期。** 用户在向导中明确选择并确认要连接的 Claude Code/Codex；本地配对流程生成、保存并注入各自的授权凭据，用户无需查看或复制 token。授权限制为 Batch12 只读能力，可检查、撤销并重新签发。配置写入前展示目标并保留已有 Agent 配置；关闭或重启服务不得无声产生新的 Owner 或新凭据。浏览器登录与 Provider 凭据流程保持独立。
4. **提供可照做的客户端配置。** 编写 Windows 本机启动、状态查看、停止、首次配对、Claude Code 配置、Codex 配置、撤销和故障排查文档。按实施时官方客户端文档记录命令和配置范围；凭据使用用户级安全配置，不写入仓库共享配置，也不要求用户复制粘贴密钥/token。
5. **验证真实本机持久化路径。** 在新建的隔离本地 SQLite 文件上，通过正式 Business Service 支持的本地入口建立验收记录，再由 MCP 只读工具读取；禁止直接 SQL 写入作为唯一证据。若现有服务没有受支持的本地记录写入入口，报告此依赖，不以 Fake 或数据库直写冒充普通用户端到端通过。该验收数据不等于导入了用户的真实旧资料。
6. **分别验收 Claude Code 与 Codex。** 对实际客户端记录版本、添加 MCP 的配置范围、服务发现和至少一次只读调用结果；撤销一个客户端授权后确认该客户端访问被拒，另一个客户端授权按预期工作。另验收空库首次启动、重复启动、服务重启后 Owner/数据保持、停止服务以及无效/撤销凭据。
7. **报告与门禁。** 增加独立 `Batch12-local` backend 工作包门禁，按 `AGENTS.md` 使用 backend 的 uv 项目环境，记录 `uv sync --locked`、`sys.executable`、门禁命令及实际退出码。写入 `docs/reports/Batch12-L.md`，明确分开记录持久 SQLite、合成数据、真实外部账号和跨设备同步的验收范围。

## 验收标准

| 场景 | 通过要求 |
|---|---|
| 新用户双击启动 | Windows 10/11 普通用户从源码 checkout 启动；SQLite 与唯一 Owner 初始化完成，本机授权向导自动打开；无需配置外部 OAuth/IdP 或手工输入 Python/uv 命令 |
| 用户授权体验 | 用户只选择并确认要连接的 Agent；不填写或复制 OAuth client secret、API key、bearer token；启动器安全配置对应的 Agent 用户级设置，不静默覆盖已有设置 |
| 本地安全边界 | 服务默认 loopback；明文非 loopback 绑定被拒；任意客户端/网络请求不能重新认领 Owner 或伪造身份字段 |
| 实际 MCP 主机 | Claude Code 和 Codex 分别成功发现目录并调用真实本地 MCP 的只读工具；报告记录实际版本和配置 |
| 授权生命周期 | 客户端凭据与浏览器/Provider 凭据分离；撤销后访问被拒；凭据不进入源码、共享项目配置、工具结果或日志 |
| 持久数据 | 通过正式 Business Service 建立在 SQLite 中的验收记录可由 MCP 读取，服务重启后仍可读取；Fake/内存服务不是唯一证据 |
| 范围说明 | 不导入旧数据库，不宣称跨设备同步或远程部署；Cursor 记为不测；Batch12 仍只有四个只读 MCP 工具 |

任何实际客户端、授权撤销或持久化用例未运行，均记为 **NOT RUN**，不得将 Batch12-L 标为 PASS。

## 计划产物

- Windows 双击启动/本机初始化入口及其所需后端代码。
- Local Single User MCP 授权契约的 ADR 与 MCP 契约修订（实现前完成）。
- Claude Code、Codex 配置说明与本地运行手册。
- `Batch12-local` 独立门禁及测试、`docs/reports/Batch12-L.md`。

## 后续边界

本批完成后，用户可以在同一台电脑上初始化数据库并让 Claude Code/Codex 访问其中受授权的本地数据。新建安装后的 Library 可能为空；数据录入、外部账户同步与 Memory/写入能力按 Batch11/13/14 的契约和验收另行提供。本批不把本地持久化描述成云端同步，也不把合成验收记录描述成用户的旧资料。
