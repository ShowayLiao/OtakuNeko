# ADR-0004：独立 Anime Catalog 与收藏生命周期分离

- **状态：** Superseded（历史决定，不再指导实施）
- **日期：** 2026-10-29
- **范围：** Backend Catalog / Collection；Core Contract 不变
- **关联：** [业务边界 ADR](ADR-0003-business-service-boundary.md)、[迁移规范](../migration/backend-migration.md)、[Batch11–13 主计划](../superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md)

> 用户最新决策已升级为多媒体、多来源与 Clean-Slate 重建。当前身份/进度以 [ADR-0005](ADR-0005-media-identity-and-progress.md)、Provider/存储以 [ADR-0006](ADR-0006-provider-capabilities-and-storage.md)、Library/同步以 [ADR-0007](ADR-0007-media-library-and-sync.md)为准。以下正文仅保留历史：Anime 不再是顶层抽象、Provider ID 不作业务主键、不迁移旧测试数据；Archive 仅作为 Bangumi Provider 策略继续使用。不得执行下文旧 ID 对照或旧业务数据迁移要求。

## 目标

Anime Catalog = Bangumi Archive 动画基础目录 + Bangumi API 实时补充 + 本地统一搜索与查询。目录更新独立于用户收藏；全量表示选定快照中、已核实覆盖范围的动画目录，不承诺包含所有在线/受限/已移除条目或在线 API 的全部字段。

## 已接受决策

1. AnimeCatalogService 提供搜索、详情、章节、关联作品、多语言名称/别名及归一化查询，执行结构化筛选和稳定排序，返回统一业务 DTO。数据来源、版本、新鲜度与部分结果可解释；不把 Archive/SQL/索引实现暴露为调用参数。
2. Catalog Infrastructure 实现快照导入与版本管理、本地 Repository/索引、Bangumi API Client、缺失/过期补充、字段级 Live Overlay 合并、缓存、请求限制及失败恢复。Service 定义查询和合并的业务语义，Infrastructure 承担实际 I/O，初期可同进程运行。
3. Archive 基础快照与 API Live Overlay 分开保存来源和时间信息，提供一个逻辑 Catalog owner。新快照不能无条件覆盖较新的 live 字段；未知/缺省不能冒充明确删除。章节及关系区分完整集合和部分响应，字段清空、旧数据失效及索引更新有确定规则与测试。
4. CollectionService 只拥有用户收藏状态、进度、评分、归属及同步。以统一作品引用关联 Catalog；常规同步不逐条刷新已有作品完整详情，仅对必要的缺失引用请求 Catalog 补充。用户状态与公共评分/收藏统计不可混用。
5. 公共导入、索引重建、快照激活/回滚只操作 Catalog-owned 数据，不覆盖或级联删除用户收藏、日历、记忆或 Harness Journal。快照中暂时缺失的被引用作品保留可解析引用及明确缺失状态，不据此删除用户状态。
6. 第一版以 **Bangumi Subject ID** 为作品外部标识。跨平台扩展由显式来源命名空间与 ID 映射边界承担；没有第二来源消费者时不预建完整跨平台实体系统。
7. 本地搜索优先；结果不足、必要数据缺失或超出新鲜度要求时按明确的有界策略调用 API。远程结果通过 Catalog 校验、去重及合并后返回。断网时可返回带来源/过期/部分标记的已知本地数据；本地也缺失时明确区分无匹配、资料缺失与上游不可用，不能虚构完整结果。
8. 导入先在独立 staging 版本校验，再将数据与索引作为一致版本激活；失败继续使用原有效版本。首次无有效快照时必须报告未就绪/有限 API 覆盖，不能把空目录当作导入成功。索引是可重建派生数据，不是新数据 owner。
9. 首版只建模动画业务所需 Subject、名称/别名、Episode 和关联作品；其他类型的关联目标允许保留有类型的外部引用。使用本地数据库与可重建本地索引，不预引入向量数据库、消息队列或独立搜索集群。

## Batch11-A 必须完成的存储与 ID 裁决

| 候选 | 收益 | 代价与必须验证的风险 |
|---|---|---|
| Bangumi Subject ID 直接作为内部键 | 首版简单，外部引用直接 | 跨平台扩展、上游合并/重定向及旧 ID 兼容需显式处理 |
| 内部稳定主键 + 来源/外部 ID 唯一映射 | 可隔离外部标识变化，支持多来源 | 多一层映射，迁移和查询更复杂，需证明当前收益 |

Batch11-A 根据实际旧表、外键、日历关联和接口 ID 决定方案，在本 ADR 追加选择、理由、唯一约束、Collection/Calendar 引用方式、重定向/重复条目处理和旧新 ID 对照。本文不预设最终物理实现。不得把用户 ID 或旧表行号未经映射当成 Subject ID。

同批还需固定：业务数据库/本地搜索方案、动画筛选范围、名称/别名解析、来源字段映射、fresh/stale 和 API fallback 判定、字段优先级及完整集合删除语义、导入激活/回滚边界。缺少这些裁决时不接纳 Batch11-A PASS，也不开始相关 Schema/迁移代码。

## 官方资料与事实边界

2026-10-29 只读核对：[Archive README](https://github.com/bangumi/Archive#readme) 说明 wiki 导出范围与定期更新；[latest 元数据](https://raw.githubusercontent.com/bangumi/Archive/master/aux/latest.json) 提供资产地址及版本相关信息。项目实现时重新固定来源版本、下载标识和摘要，核实所选包；更新频率不作为可用性保证，不能依赖远端永久保留历史包。

[官方导出代码](https://github.com/bangumi/server/blob/master/cmd/archive/main.go)可核对 ZIP 内 `subject.jsonlines`、`episode.jsonlines`、`subject-relations.jsonlines` 等布局，以及 `favorite` 是公共聚合计数。它不能作为个人收藏导入来源。别名来自何处、所选包与在线 API 的字段差异、数据使用规范由 Batch11-A 的来源核实表逐项确认，不从代码许可证推断数据授权。

本次未下载完整 Archive、访问真实用户数据或运行导入；字段覆盖与实际服务 smoke 均不能据文档声明 PASS。
