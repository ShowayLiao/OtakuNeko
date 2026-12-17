# ADR-0010：媒体计划、日历事件、来源播出与消费活动

- 日期：2026-10-30
- 状态：Accepted（领域决策；尚未实现）
- 适用范围：Media Catalog、Library、Progress、Calendar 与一次性 legacy importer

## 背景

当前设计只有公共 `broadcast_slots` 和用户/Agent `calendar_entries`，没有表达用户对媒体的偏好/追更计划，也没有表达已经发生的观看/阅读活动。旧 Schedule 同时混有来源播出时间与用户观看安排；旧 Python Model 注释与旧 Schema 对星期编号不一致，前端还会把 `watch_day`/`watch_time` 重复写入 `day_of_week`/`start_time`。

## 决策

1. **SourceAiring / SourceRelease** 是 Provider 所有的客观外部时间事实（播出、上映、出版）。它归 Media Catalog，带来源、原始外部标识、时区/来源声明与观测时间。来源更新只能修改这类行。
2. **UserMediaPlan** 是用户对媒体的意图、偏好或追更安排，例如优先日期/时段、目标、频率或提醒偏好。它归用户，引用内部 `media_id`；它不是实际日历事件，不代表已消费，也不能由 Provider 刷新覆盖。
3. **CalendarEvent** 是用户确认的日历事实或 Agent 提议。它可选地引用一个 Plan，但独立拥有状态、时间、时区、重复规则和 revision。Plan 修改/删除不得级联删除已经确认的 CalendarEvent；若解除关联，事件仍保留。
4. **ConsumptionActivity** 是用户已发生的观看/阅读/播放等行为，含 `occurred_at`、媒体/单元引用、类型化数量/单位、记录来源与请求幂等引用。它是追加式活动事实，与可覆盖/聚合的 `ProgressRecord` 分离。修改进度不自动生成活动，删除/编辑活动走显式审计流程。
5. 同一媒体可同时有来源播出、用户计划、多个日历事件、消费活动和累计 Progress；每种实体有独立 owner/lifecycle。多媒体类型可注册活动种类和单位，不假设所有实体都有 Episode。
6. 旧日程导入按 ADR-0009 §5 处理。只有可证实字段来源/时间语义/时区/星期制度的数据自动转换；冲突或不明确行进入迁移 quarantine，保存源引用与原因，不静默丢弃。旧 `watch_type` 是行为提示而非授权或新业务枚举；除非用户确认，不直接映射为新 Plan/Event 类型。

## 后果与验收

Schema 增加 `media_plans` 与 `consumption_activities`；`calendar_entries` 可有 nullable `media_plan_id`，外键删除为 `SET NULL`。SourceAiring/Release 继续独立于用户 Calendar。Service Contracts 提供独立 CRUD/查询和 ACL；一次性导入分别统计计划、事件、累计进度、活动记录及 quarantine 数量。

验收覆盖各模型独立创建/更新/删除与跨用户隔离；Provider 刷新不更改用户数据；Plan 删除不删 CalendarEvent；Progress 更新不合成 Activity；不同媒体类型的活动单位校验；旧星期冲突及无法确认的字段进入 quarantine。证据归 `docs/reports/Batch11-B.md`、`Batch11-F.md` 与 Batch14 E2E 报告。
