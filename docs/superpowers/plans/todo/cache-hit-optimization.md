# TODO：Context 缓存命中优化

- 状态：Proposed（尚未排期）
- 来源：2026-11-03 Context 构建分析
- 目标：在保持确定性、来源/信任标签和预算语义不变的前提下，提高 provider prompt/prefix cache 命中率。

## 背景

当前 `ContextBuilder` 优先保证确定性、可审计和预算正确性，没有显式缓存设计。已有部分前缀友好性：
system instruction 固定在头部、历史按时间顺序、Observation 在尾部追加、provider payload 只发送 role/content。
但滑动窗口、压缩、索引式工具名和缺失 cache 元数据会破坏命中。

## 任务

- [ ] 稳定工具名：用 `capability_id` / `action_id` 生成稳定、可映射的 provider 工具名，替代 `tool_{index}`；可见能力集合变化时不要重命名未变化的工具。
- [ ] 稳定前缀选择：不要从历史头部丢弃/压缩；把易变内容放在尾部，压缩只作用于中后段或独立 summary block；保留稳定 prefix 边界。
- [ ] Provider cache 控制：为 Anthropic 增加显式 `cache_control` breakpoint；对 OpenAI/DeepSeek 保证前缀字节稳定（消息顺序、JSON key 顺序、工具 schema 顺序稳定）。
- [ ] 缓存用量：解析并暴露 provider 的 cached token 字段（如 `prompt_cache_hit_tokens`、`prompt_tokens_details.cached_tokens`），在 Metrics/Trace 中记录 hit rate。
- [ ] `prefix_hash`：新增稳定前缀 hash；测试断言同一前缀在相邻 step 不变，只有尾部追加时 prefix hash 不变。
- [ ] Token 估算校准：用 provider tokenizer 或按 provider 校准估算；评估 10% margin 是否导致过早压缩。
- [ ] Cache-aware 压缩：压缩策略显式区分“可牺牲的尾部内容”和“必须稳定的前缀”，避免压缩动作反噬缓存。
- [ ] 回归评测：在 `evals/harness` 增加缓存命中/前缀稳定性指标，但不改变现有 baseline 的确定性语义。

## 验收标准

- [ ] 相邻模型调用仅尾部新增 Observation 时，provider 消息前缀字节保持不变；测试覆盖。
- [ ] 工具集合不变时，工具名和 schema 字节稳定；新增/移除能力只影响对应工具。
- [ ] 预算不足时优先压缩尾部/生成独立 summary，不从头部静默丢弃稳定前缀；排除/压缩仍记录在 Snapshot。
- [ ] cached token 可观测，且不泄漏 reasoning、密钥或 provider 原始 payload。
- [ ] 现有 Batch08 Contract/Security 测试和 Batch10 离线 eval 不回归。

## 涉及文件

- `backend/src/harness_core/context/builder.py`
- `backend/src/harness_core/context/selection.py`
- `backend/src/harness_core/context/tokens.py`
- `backend/src/harness_core/context/compaction.py`
- `backend/src/harness_adapters/model/chat_completions.py`
- `backend/src/harness_core/contracts/context.py`
- `backend/src/harness_core/contracts/models.py`
- `backend/tests/harness/contracts/test_batch08_snapshot.py`
- `backend/evals/harness/`

## 非目标 / 安全约束

- 不把 cache 元数据写入 trust label，不改变来源标记语义。
- 不因为“缓存命中”跳过 token 预算、来源校验或安全检查。
- 不引入 provider 特定字段到 Core Contract；provider 差异放在 Adapter/feature profile。
- Cache 优化不能改变 Snapshot 的不可变性和可审计性。
