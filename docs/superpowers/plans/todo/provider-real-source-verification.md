# TODO：首批 Provider 真实来源验收

- 状态：Proposed（未排期；不阻塞 Batch11-D 代码开发）
- 来源：2026-11-03 Batch11-C 报告 §5 / `provider-matrix.md` §6；Batch11-C 的真实 API/Archive smoke 仍为 NOT RUN
- 目标：在真实来源条件和授权具备时，逐项取得可复核的只读证据；在此之前保持来源默认禁用，不用 Fake/Mock/Archive fixture 冒充“三来源上线”
- 非目标：本 TODO 不执行账户写入、不迁移旧数据、不下载全量 Provider 数据、不改变 Core Contract

## 前置条件

- [ ] 明确项目 Owner 对每个来源的启用决定、使用范围与操作授权。
- [ ] 具备隔离测试库/隔离账户；凭据只通过环境/受限 Secret Store 注入，不写入仓库、报告或日志。
- [ ] 已复核来源官方文档的当前版本与使用条款；记录日期/URL。
- [ ] 保持 Business Service 不依赖 Core；真实 smoke 只读，写能力另行验收。

## 任务

### Bangumi

- [ ] 获取官方 Archive release 的真实资产与 checksum（不把 wiki 包当完整 API）；记录版本、日期、文件清单。
- [ ] 在隔离 SQLite 与 PostgreSQL 上执行真实 Archive staging/激活；核对 subject/episode/关系/标题字段与重复导入幂等性。
- [ ] 核实并实现 Archive 数字 `relation_type` 映射；用真实样本与 fixture/conformance 测试覆盖；无法确认的关系继续跳过/quarantine。
- [ ] 使用识别 UA 对真实 API 执行有界 Search/Detail 只读 smoke；记录端点、响应状态、限流/429 处理与失败状态，不保存原始 payload。
- [ ] 记录 Archive/API 许可与再分发限制；公开部署前取得人工确认。缺条件时真实 smoke 保持 NOT RUN。

### TMDB

- [ ] 项目 Owner 明确是否满足非商业、非 ML/AI 关联使用；若不满足，保持默认禁用并记录决定。
- [ ] 若启用：使用隔离 API key 执行 Search/Detail 只读 smoke；验证署名（logo + ToS 通知）、30 天缓存/180 天上限、429 退避与清除缓存操作。
- [ ] 不建立全量镜像、衍生数据集或账户同步；真实 smoke 不默认进入 Agent/MCP 路径。

### Open Library

- [ ] 从可访问官方页面的网络重新核实 API/端点、UA/联系邮箱、限流/批量限制、缓存/持久化、dumps 与元数据/封面许可。
- [ ] 根据核实结果更新 `provider-matrix.md` 与 `StoragePolicy`；在核实前保持默认禁用、不持久化来源字段/评分/图片、不批量抓取。
- [ ] 若启用：执行 Work/Edition 只读 Search/Detail smoke，验证 Work/Edition 粒度、错误/超时与不持久化行为。

### 证据与文档

- [ ] 记录实际命令、配置、来源/Adapter 版本、日期、退出码与脱敏结果；Fake/conformance 与真实 smoke 分表。
- [ ] 真实来源缺失/拒绝/超时按 FAIL/NOT RUN 记录，不以 Mock 抵消“三来源完整验收”。
- [ ] 更新 `docs/reports/Batch11-C.md`（或 E 汇总报告）与 `docs/runbooks/catalog.md`；`Batch11` 整体仍只在全部必要证据通过后标 PASS。

## 验收标准

- [ ] 每个已声明启用的来源都有官方文档依据、真实只读 smoke 证据与失败处理记录。
- [ ] 未满足条件的来源保持禁用，报告中明确 NOT RUN；没有伪造“已上线/完整兼容”。
- [ ] 凭据、原始 Provider payload、用户数据不进入 DTO/日志/报告/审计。
- [ ] 来源禁用/失败不影响本地 Library/Progress/Calendar 与已确认 Catalog 数据。
- [ ] 不读取/修改旧 worktree 或旧数据库；不执行真实账户写入或全量数据下载。

## 涉及文件

- `backend/src/otakuneko_infrastructure/providers/{bangumi,tmdb,openlibrary}/`
- `backend/src/otakuneko_infrastructure/providers/http.py`
- `backend/src/otakuneko_services/provider_contracts.py`
- `docs/compatibility/provider-matrix.md`
- `docs/runbooks/catalog.md`
- `docs/reports/Batch11-C.md` / `Batch11-E.md`（实际证据）
- 测试：`backend/tests/backend/contracts/test_providers.py`、`integration/test_archive.py`、`integration/test_catalog_routing.py`

## 安全约束

- 不在普通 Agent capability/tool 目录开放全局导入/索引激活/凭据管理。
- 外部写入必须用户授权、业务 ACL、稳定幂等/unknown 核对；本 TODO 的真实 smoke 默认只读。
- TMDB/Open Library 的条款未确认前不得启用；Bangumi Archive 公开部署前人工确认许可。
- 任何凭据、原始 payload、用户收藏/账户数据不得写入报告或日志。
