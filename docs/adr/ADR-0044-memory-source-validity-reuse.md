# ADR-0044：按可信来源有效性复用 Memory 读取，不重复注入失效内容

- 状态：Accepted（2026-12-13）
- 日期：2026-12-13
- 关联：[ADR-0039](ADR-0039-context-append-and-projection.md)（Run 内接受事实时间线）、[ADR-0033](ADR-0033-unified-context-contribution.md)（统一上下文贡献与 Reader/Contributor 互斥）；[ADR-0032](ADR-0032-budget-driven-session-compaction.md)（预算驱动压缩）、[ADR-0028](ADR-0028-same-run-auto-compact-and-continuation-boundary.md)（同 Run 自动压缩与续接边界）；[ADR-0001](ADR-0001.md)
- 施工计划：[Context Cache Optimization](../superpowers/plans/2026-12-12-context-cache-optimization.md) §7（CCO-P5）
- 契约：[Context Management v1](../contracts/context-management-v1.md) §9、§13、§14

## 背景

CCO-P2 之后，同一 Run 的普通追加不再移动已发送前缀；但 Runtime 的独立 `MemoryReader` 路径每次主模型调用前仍会重读 Memory。只要查询作用域和结果在两次调用之间不变，重复读取就会产生重复输入：相同查询的 Memory 正文被重新注入、相同事实在时间线上重复出现，并且读取次数本身被误当作缓存收益。

同时，Memory 结果带有来源级有效证据（每条记录的 `version`、`valid_until`）；缺少证据时重读是必须的，不应从本地旧 Hash 或上一次版本推断当前授权。CCO-P5 的边界是：**只在来源提供当前有效性证明时跳过重取，且失效/变化的内容不得留在新请求中。**

## 决策

1. **复用是 Runtime 侧读取优化，不改变上下文协议。** Builder 与生命周期 Kernel 的注入/投影语义保持 P2–P4 不变：复用仅减少一次 `MemoryReader.read(query)` 调用，之后仍把结果交给既有 `_contribute_context`/Builder 时间线处理。不复用时不改变字节形状；复用决策只写 Snapshot `warnings`，不进入 `context-input-v8` hash 载荷。
2. **可信有效性证明。** 仅当以下全部成立才复用上一次查询结果：查询摘要（作用域、策略版本、检索参数，排除仅作上限的 `token_budget`）相同；上次结果 `truncated=False`（同作用域结果完整）；结果中每条记录的 `valid_until` 非空且晚于当前时间。任一记录缺 `valid_until` 或任一条已到期时不复用，继续调用 Reader。
3. **不把本地旧状态当作授权。** 不依据上一 Snapshot、旧 Hash 或 `baseline_memory_versions` 推断 Memory 仍有效；没有可信 `valid_until` 就重读。来源更新、到期与删除的证据只来自本次实际读取的结果。
4. **每次调用重验失效与变化，并阻止失效内容进入请求。** 读取（或复用）后逐条过滤：`valid_until <= now` 的记录丢弃并写 `memory_source_expired`；`status != ACTIVE` 的记录不注入；与上一次已知版本的差集产生 `memory_source_removed`、版本不同产生 `memory_source_updated`。注入候选只含过滤后的活动记录；同一事实身份的新版本仍按 ADR-0039 在时间线中就地替换，不重复注入。
5. **Reader 与已注册贡献路径继续互斥。** 复用只作用于 Runtime 独立 Memory 查询路径：存在注册贡献者或 `memory` 不在允许来源时不读取、不复用；贡献内容与工具观察仍按各自来源身份去重，不同工具调用即使正文相同也不得按文本去重。
6. **权威状态由已提交事实给出，恢复不重复接受。** 复用结果不写入 Journal，也不改变 `accepted_facts` 前缀；恢复仍依赖既有 `context_source_versions`/权限摘要校验，不重跑 Reader/Hook、不重复接受已提交贡献。授权收缩仍由发送前过滤与来源清单校验执行。
7. **计数与收益分离。** Runtime 为每次复用写 `memory_query_reused` 并累加逐 Run 计数；报告分列查询次数、重复输入估算、前缀变化与复用次数，不把减少读取次数折算为 Provider 缓存命中收益。

## 备选方案

- **不缓存、每次重读（P4 现状）**：查询与注入各付一次成本；固定多轮场景中相同 Memory 被重复接受多次，拒绝。
- **无条件按旧 Hash/版本复用**：来源可能已撤销或更新，会把失效内容留在请求中并违反授权即时性，拒绝。
- **在 Builder 内做 Memory 文本去重**：Memory 与贡献/工具结果来源不同、证据不同，文本去重会误删同文不同事实，拒绝。
- **把 Memory 结果写入 Journal 或第二套缓存存储**：引入持久化与恢复边界，且与来源有效性证据脱节，拒绝。
- **记录 Provider 缓存命中**：离线 Fake Reader 不产生真实 usage，减少读取不等于 Provider 命中，拒绝。

## 后果

- 正面：相同查询重复读取与重复注入减少；到期/撤销/更新内容在发送前被过滤；Reader/Contributor 互斥与既有恢复语义不变。
- 代价：`_RunSession` 增加内存级复用状态（查询摘要、结果、有效上限、命中计数），仅在同一 Run 进程内有效；Memory 渲染块不含内容版本标记，因此不参与 P4 的压缩区间携带。
- 边界：不覆盖跨 Run 的 Memory 缓存（跨 Run 仍以来源重新读取为准）；不提供 Provider 命中统计；Memory 与贡献路径的授权收缩仍由既有发送前校验负责（既有安全测试已覆盖）。

## 2026-12-13 修订（CCO-R1 / ADR-0047）

R1 审查证明本 ADR 的 Decision 1–2 不成立：端口返回的 `valid_until` 不是对所有调用可信的有效期证明，且“沿用上一次结果”会让旧记录即使未到期也静默掩盖 `version`、`updated_at`、`valid_until` 或集合变化。R1 起：

- Memory 每次需要独立读取的主调用都按作用域重读；不保留跨调用结果，也不再以 `valid_until` 跳过重取。
- 每次实际读取仍用“本次结果记录 `version` 与 `content` 摘要”合成时间线 revisions；读取失败不发布、不沿用旧结果。
- 到期/移除/更新以 `memory_source_expired`/`memory_source_removed`/`memory_source_updated` 警告标记，输出只保留本次读取结果。
- 本 ADR 的其余决策（查询摘要排除 `token_budget`、不做 Builder 文本去重、不引入第二条 Memory 存储、不统计 Provider 命中）保持有效。
