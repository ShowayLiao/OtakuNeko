# ADR-0039：Run 内统一追加与接受事实时间线

- 状态：Accepted（2026-12-13）
- 日期：2026-12-13
- 关联：[ADR-0038](ADR-0038-context-management-contract-v1.md) 决策 6（位置校验与确定性全序键）、决策 13（持久化与恢复）；[ADR-0033](ADR-0033-unified-context-contribution.md)；[ADR-0001](ADR-0001.md)
- 施工计划：[Context Cache Optimization](../superpowers/plans/2026-12-12-context-cache-optimization.md) §4（CCO-P2）
- 契约：[Context Management v1](../contracts/context-management-v1.md) §6、§9、§10、§13、§14

## 背景

ADR-0038 决策 6 要求 Snapshot 块排序使用全序键 `(injection_point, order, source_id)`，避免依赖 dict/set 迭代顺序。该规则解决了确定性，但每次构建都全量重排会带来缓存前缀问题：Run 中后到的贡献者按自身 `order` 插入到已发送消息之间，导致旧消息移动、改写或重复，前一次调用已写入供应商缓存的前缀失效。

CCO-P1 已用固定轨迹 harness 量化了每次调用的前缀变化（`benchmarks/cache-v3`、`e57db6…` 基线）。CCO-P2 在**不改静态/半静态区、不改压缩与预算算法**的前提下，把 Run 内动态事实的可见顺序从“每次全量排序”改为“首次定位、后续按接受顺序追加”。

## 决策

1. **接受事实时间线。** Run 首次提交（首个携带 `accepted_facts` 的 Snapshot）仍按既有全序键决定初始位置；后续调用的动态投影只保留已接受事实的首次位置与顺序，并按接受顺序追加新事实。跨批不排序；同一批内未接受的新贡献先按 `(injection_point, order, source_id)` 全序排序后追加。初始输入、静态指令、工具定义与不可变槽位位置不变。
2. **事实身份与版本分离。** 事实身份为三元组 `(source_kind, source_ref, fact_id)`；`content_version` 与 `content_sha256` 单列记录。同身份新版本视为就地替换（保持位置），版本更新不铸造新事实；重复投递折叠为一条事实。
3. **追加范围。** 只有动态投影块（`dynamic.before_user_input`、`dynamic.after_user_input`、`dynamic.append`，以及以追加语义注册的半静态来源）进入事实时间线。静态指令、工具定义、历史/当前输入槽位与 `RUNTIME_CONTROL` 控制消息不进入时间线；控制消息固定动态尾部，可在调用间出现或消失。
4. **拒绝回插。** Run 已有接受事实时，新贡献若声明非 `dynamic.append` 注入位置（static/semi-static/其它动态位置），`ContextBuilder` 以 `ContractValidationError("accepted context timeline cannot re-insert source: …")` fail-closed，不静默重排。安全撤销、来源删除与授权收缩仍必须立即生效：新投影不含该事实；无法合法重建时受控失败。
5. **Builder 职责不变。** `_plan` 仍是唯一布局来源；`ordered_sequence` 只用于首提交与同批未接受贡献的排序，之后动态槽位由时间线填充；`_validate_tool_pairing` 继续执行，压缩与预算判定算法不变（时间线只重排“装得下/装不下”的既有块，不改变成本）。
6. **Runtime 提交边界。** Runtime 在既有 Journal 提交边界维护 Run 的已接受事实列表，并把 `accepted_facts` 与 `timeline_policy_version` 绑定进 `ModelStarted`。当完整列表在事件 payload 上限（32768 canonical JSON 字节）内时直接写入 `context_source_versions.accepted_facts`；超过上限时写 append-only 增量（`accepted_fact_delta` + `accepted_fact_count`），恢复时按事件顺序合并后与 Snapshot 清单逐项核对。payload 仍不含正文、reasoning 或密钥。
7. **恢复。** 按 Journal 顺序合并未见的有效增量，重验事实身份、来源版本元组（`session_history_version`、`journal_cursor`、`selection_policy_version`、`lifecycle_registry_digest` 的稳定基线）与 `content_sha256`；不重跑 Hook、不重新猜测顺序。缺失基线/摘要/版本无法合法恢复时受控停止。
8. **版本化。** `context-input-v7` 在 v6 基础上把 accepted facts（身份、版本、正文摘要与来源版本元组）纳入 hash；历史选择策略升为 `context-timeline-v1`。旧 v6 Snapshot 仍可 `from_dict` 读取（facts 缺省为空，下一个 Snapshot 按全量排序建立首提交）；`vertical_slice.json` 等黄金 fixture 只在无法由旧协议解释处更新。
9. **不扩大实现范围。** REPLACE 语义=同身份新版本就地替换；SUPERSEDE/REMOVE 的块级投影引擎化仍留后续批次，本 ADR 不实现。

## 备选方案

- **继续每次全量排序**：前缀持续移动，缓存无法积累，且与计划 §2 目标冲突，拒绝。
- **仅缓存首提交位置但不在 Journal 记录事实**：恢复无法核对顺序与版本，只能重跑 Hook 猜顺序，违反 ADR-0038 决策 13，拒绝。
- **为上下文事实新建存储/表**：违反 ADR-0038 决策 18 与 ADR-0001 边界，拒绝。
- **每次把完整事实列表写入事件**：长 Run 无界增长并突破 32 KiB payload 上限，拒绝。

## 后果

- 正面：同 Run 普通追加时旧消息移动、改写、重复次数为零；已发送前缀稳定；恢复可核对来源与顺序；事实身份与版本分离。
- 代价：`context-input-v7` 一次性升版并更新 hash 断言；`ModelStarted` payload 增加事实/增量字段；非追加注册规则从“重排”变为 fail-closed，Host 注册需使用默认 `dynamic.append`。
- 兼容与边界：旧 Snapshot 读取保持兼容；真实 Provider 缓存命中、付费长程运行仍 NOT RUN；REPLACE/SUPERSEDE/REMOVE 块级引擎语义与 Inspector 前端消费不在本批。
