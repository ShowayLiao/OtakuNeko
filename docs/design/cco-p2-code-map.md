# CCO-P2-A 现状地图：Run 内统一追加顺序

> **性质**：只读调查笔记（CCO-P2 前置）。本文档是 CCO-P2 实施的设计输入，不是已接受的 Contract/ADR 变更。
> **调查基线**：2026-12-13 工作树（未记录 commit hash）；全程只读，未运行 pytest，未修改任何源码/测试/契约。
> **交付**：`docs/design/cco-p2-code-map.md`（本文件，新建）。
> **行号**：均为当前工作树实际行号，格式 `文件:行号`；文件路径相对仓库根。所有"未知/未逐行确认"均已显式标注，未编造。
>
> 关联文档：
> - 审计：`docs/audits/context-cache-optimization/03-dynamic-append-audit.md`、`09-extension-compatibility.md`、`10-findings-and-priorities.md`、`11-proposed-implementation-plan.md`（§CCO-P2，L31-42）
> - 契约：`docs/contracts/context-management-v1.md`（§6/§9/§10/§13/§14/§19）、根 `CONTRACTS.md`（§7.12/§8.4）、`ARCHITECTURE.md` §六
> - ADR：`docs/adr/ADR-0038.md`（决策 2/3/4/5/6/9/12/13/16/17 及 Ctx-P2…P7 补记）

---

## 0. 结论摘要（TL;DR）

1. **当前不存在"追加"语义，只有"每调用重算全序"**：`ContextBuilder._plan` 每次 build 都从当前会话状态重新收集全部来源，再用固定槽位 + `(rule.order, rule.source_id)` 重新排序（`backend/src/harness_core/context/builder.py:918-973`、`:951`），无任何跨调用保留的位置/追加游标。`ContextUpdatePolicy.APPEND` 只是元数据标签（`builder.py:501-506`、`:480-485`）。
2. **决定全序的四层**：① 固定槽位顺序（`builder.py:955-973` 硬编码）；② `injection_point`（仅 memory/fragment 可通过注册规则移动，`builder.py:906-916`）；③ 槽内 `(order, source_id)` 排序（`builder.py:949-953`，order 默认 0、范围 0..1000，`contracts/context.py:245-291`）；④ 同键/同源多块保持贡献顺序（Python 稳定排序）。指令组件另有固定 kind 秩 `builder.py:77-83`。
3. **唯一被设计为 append-only 的通道反而不可达**：`ContextSourceRule.injection_point` 默认 `DYNAMIC_APPEND`（`contracts/context.py:246-260`），但 build 时仍与其他槽一起全量重排；默认路径 memory 在 tool exchange **之后**（`builder.py:969`），新 tool 结果会插到 memory 前面，导致已发送后缀位移（F-APP-01，probe 中 1609/4363 block tokens 被移动）。
4. **Run 内稳定的只有"基线版本"**：`ContextSourceManifest.baseline_version` 覆盖指令指纹/Profile/工具定义/策略模板/压缩策略（`runtime/engine.py:7003-7054`），静态/半静态 baseline 变化必须带固定原因码；动态贡献的排序结果**不**记录任何版本或顺序摘要。
5. **Journal 提交边界只有一个**：主模型调用的 `MODEL_STARTED`（含 `context_snapshot_id`/`context_snapshot_hash`/`context_source_versions`/预算/压缩计数）与 `context.compaction.*` 事件在同一次 `_advance(...)` 中提交（`engine.py:6535-6562`，`_advance` 定义 `engine.py:10295`）。`ContextSnapshot` 正文不持久化，只存在进程内 `session.snapshots`（`engine.py:6499`）。
6. **恢复靠"重放已提交事实 + 从 MODEL_STARTED 清单重算基线"**：`_restore_context_baseline`（`engine.py:7073-7170`）扫描已提交 `MODEL_STARTED`，校验 lifecycle digest / session history order / baseline 变化原因，然后重建 `session_order_version` 与 baseline 字段；快照正文与 block 序列不参与恢复。
7. **因此 §14 的"恢复动态消息有效顺序"当前只覆盖 Session history 顺序**：动态贡献（memory/fragment/tool exchange 的具体顺序）没有被持久化为可核对的顺序描述符；同一进程内 run 内 append-only 可用内存状态实现，崩溃恢复则需要新增可提交的顺序描述（或接受"按版本确定性重算"），这是本改造最大的契约/持久化决策点（见 §E）。
8. **"8 个位置"与审计文档的"9 positions"存在措辞差异**：契约/ADR-0038 冻结 8 个 `InjectionPoint`（`contracts/context.py:82-97`），审计 `09-extension-compatibility.md:75`（F-EXT-09）称 "9 positions"。代码只有 8 个枚举值；本文以 8 为准，差异在 §E 标注为待对齐。
9. **最小改动应聚焦"身份+冻结排序键+顺序版本"三件事**：稳定身份（`ContextBlock.block_id/content_version` 字段已存在但 `to_dict` 不序列化，`contracts/context.py:805-939`）、把首次接受时解析出的 `(injection_point, order, source_id)` 冻结到 Run 状态、把该顺序版本摘要加入 manifest 并在恢复时核对。当前 `_RunSession` 已有同型字段可挂载（`engine.py:452-453`）。
10. **不能改的边界**：8 个位置全部保留、静态/半静态前缀仍由 pinned+rule 校验保护（`builder.py:96-139,897-905`）、`context-input-v6` hash 与 golden 字节形状（`builder.py:64`、`CONTRACTS.md:455`、§19 `context-management-v1.md:808-819`）、零贡献者 manifest 形状（`CONTRACTS.md:454`）、Snapshot 不可变性（`ARCHITECTURE.md:557-559`）。

---

## 1. A. 一次 Run 内：context 构造 → Manifest → Journal 提交 → 恢复（真实时序）

### A.1 时序总表

| # | 阶段 | 代码锚点（文件:行号） | 实际发生的事 | 产生/提交的状态 |
|---|---|---|---|---|
| 0 | Run 准入 | `runtime/engine.py:956-1026`（`_run_admitted`） | 从调用方取初始 history，按 Profile 过滤并校验 history projection（`:976-977`）；构造 `_RunSession`（`:1004-1016`，`history=history_snapshot` 在 `:1016`）；`started = await self._start(session)`（`:1026`） | 内存 `_RunSession`；`session.snapshots=[]`、`session.events`、baseline 字段初值 |
| 1 | Run 启动 | `engine.py:10213`（`_start`）、`:10295`（`_advance`） | Loop 产意图，Runtime 走 `_call_model` | Journal fact + 状态转换（CAS `CommitTransition`） |
| 2 | 每次模型调用入口 | `engine.py:6032`（`_call_model`） | 先恢复 Run 基线：`self._restore_context_baseline(session)`（调用点 `:6044`） | 用已提交 `MODEL_STARTED` 重算 `session_order_version`、baseline 版本/指纹（`:7073-7170`） |
| 3 | 选择/派生 Builder | `engine.py:6059-6133` | 普通 builder 取 `self._context_builder`；`context_window_override` 时 `replace(...)`（`_active_context_builder` `:662-694`）；指令组件按 Session/Profile 派生（`:6071-6129`） | 无写入；builder 保持无 Run 状态 |
| 4 | 工具定义基线 | `engine.py:6134-6155` | 首次调用捕获 `session.tool_definitions` + `visible_tool_definitions_version`；变化则 `context_baseline_changed` fail-closed | `session.tool_definitions`、`baseline_tool_definitions_version` |
| 5 | 记忆读取（旧路径） | `engine.py:6157-6208` | 未注册 contributor 时调用 `MemoryReader`，有界候选（0..1 条 memory `ContextMessage`）；注销/失败降级 | `memory_candidates`（每次重建） |
| 6 | 动态贡献 | `engine.py:6209-6219` → `_contribute_context` `:6833-6926` → `lifecycle/kernel.py:572-713` → `_bind_context_rule` `kernel.py:1184-1222` | 按注册顺序执行 `context.contribute`，合并 fragments，绑定规则，过滤允许范围/过期/重复 ref | `fragments`（候选）+ `source_rules`（本次调用重算） |
| 7 | 历史/交换装配 | `engine.py:6220-6242` | reasoning 消息、session history、`protocol_exchange`（provider 原生交换）传入 builder | 仅内存 |
| 8 | 来源清单 | `engine.py:6248-6256` → `_source_manifest` `:6928-7001` | 生成 `ContextSourceManifest`：session_history_version、journal_cursor、memory_scope_version、visible_tool_definitions_version、policy_template_version、run_budget_version、compaction_policy_version；有 contributor 时加 `lifecycle_registry_digest`/`selection_policy_version`（`_contribution_manifest_fields` `:7056-7071`）；主调用再叠加 baseline 字段（`_context_baseline_fields` `:7003-7054`） | manifest 对象（未提交） |
| 9 | 预算压力评估 | `engine.py:6259-6276`（`_maybe_request_proactive_summary` 定义 `:5036`；`evaluate()` 调用 `:5085`） | 只做确定性评估，`llm_summary_required` 时提交摘要请求（不调用模型） | `ContextSummaryRequested` 事实/事件（另一提交点） |
| 10 | 组装 Snapshot | `engine.py:6277-6335` → `builder.build()` `builder.py:387-431` → `_assemble` `:556-670` → `_plan` `:763-1462` | 固定槽位 + 规则全序、预算 L2/L1/L3、hash（`context-input-v6`，`builder.py:64`、`hash_inputs` `:1464-1491`） | `ContextSnapshot`（不可变，内存） |
| 11 | 观测/后处理 | `engine.py:6346-6423` | 快照后处理、`context.compaction.*` 事实、`context.snapshot.created` 只读锚点（Ctx-P6） | 事件候选 |
| 12 | 历史访问复验 | `engine.py:6425-6427` | 发送前调用 SessionHistoryAccess 复验 | 无写入；失败则受控停止 |
| 13 | 请求构造/预算预留/Step | `engine.py:6429-6480` | `messages_from_snapshot`（`:6429`，`builder.py:1493-1507`）；`projection.after`；ModelRequest；reserve 输入/输出预算 | 预留记录（内存） |
| 14 | 快照登记 | `engine.py:6499` | `session.snapshots.append(snapshot)`（仅进程内，供内部使用/诊断） | 进程内存 |
| 15 | **Journal 提交边界** | `engine.py:6500-6562`；`model_started` 构造 `:6535-6553`；`_advance` 调用 `:6554-6562` | 同一次 `_advance` 提交 `events=(*compaction_events, started)` + 状态/预算/Step/CAS；`started.payload` 绑定 `context_snapshot_ref`（=`snapshot_id`）、`context_snapshot_hash`、`context_source_versions`（manifest `to_dict()`）、`context_budget`、`provider_id`/`model_id`/`call_kind`/`attempt` 等 | **durable 事件 `MODEL_STARTED` + Journal/Checkpoint 原子提交**（`_advance` 定义见 `engine.py:10295`） |
| 16 | 提交后内存更新 | `engine.py:6563` | `session.baseline_fragment_versions = dict(manifest.fragment_versions)` | 内存（下次调用用） |
| 17 | 模型执行 | `engine.py`（`_call_model` 余下部分，未逐行展开） | 调用 provider；本 Run 内后续调用回到步骤 2 | 模型结果事实（`MODEL_COMPLETED` 等） |
| 18 | 恢复 | `engine.py:2076`（`resume`）→ `:3363`（`_recover_session`） | 从调用方取 history（`:2133-2134`，**不是**从 Journal）；`load_run`（`:2122`）、events（`:2138`）、checkpoint（`:2151`）、`LoopState.from_checkpoint_dict`（`:2170`）、`list_facts(after accepted_fact_cursor)`（`:2171-2174`）、`replay_newer_tool_facts`（`:2180-2187`）、`restore_observations`（`:2188-2193`）；构造 `_RunSession(history=history_snapshot)`（`:2220`） | 重放已提交事实；不重放 Snapshot 正文 |
| 19 | 恢复后的下一次模型调用 | 同步骤 2 | `_restore_context_baseline` 用已提交 `MODEL_STARTED` 清单校验并重建基线；跳过摘要调用的 `MODEL_STARTED`（`:7094-7097`，注释："A summary Snapshot contains only its frozen Session source. It must not replace the normal Run's Provider or visible-tool baseline on recovery."） | baseline 版本/顺序版本重建 |

### A.2 时序图（主调用 + 提交 + 恢复）

```
Run 准入 (_run_admitted 956-1026)
  history_snapshot = _profile_history(...); validate_history_projection (976-977)
  _RunSession(history=history_snapshot, snapshots=[]) (1004-1016) -> _start (1026)
        |
        v
_call_model (6032)
  _restore_context_baseline (6044 -> 7073-7170)
    for MODEL_STARTED in journal events (skip summary model_call_id 7094)
      manifest = ContextSourceManifest.from_dict(context_source_versions) (7101)
      check lifecycle_registry_digest consistency (7102-7110)
      check session history order digest (7147-7163) -> session_order_version (7164)
      baseline_version / reason / fragment_versions (7121-7131,7133)
  builder = _active_context_builder (6059-6133)   # stateless
  tool baseline capture (6134-6155)
  memory candidates (6157-6208) | context.contribute -> fragments+rules (6209-6219)
  history + protocol_exchange (6220-6242)
  manifest = _source_manifest(...) (6248-6256, 6928-7001)
  maybe proactive summary evaluate (6259-6276)
  snapshot = builder.build(...) (6277-6335)
     _plan: sources -> rules -> ordered_sequence (918-973) -> budget L2/L1/L3 -> ordered()
  snapshot.created observation (6405-6423)
  history access recheck (6425-6427)
  request/projection/budget reserve (6429-6480)
  session.snapshots.append(snapshot) (6499)          # memory only
  started = projector.model_started(...) (6535-6553) # context_source_versions = manifest.to_dict()
  _advance(..., events=(*compaction_events, started)) (6554-6562)  # <== JOURNAL COMMIT
        |
        v
  后续调用重复上述（每次重新 build；无持久 block 位置）
```

### A.3 摘要模型调用（与主调用不同的提交）

- 入口：`_maybe_request_proactive_summary`（`engine.py:5036`）；评估 `evaluate()`（`:5085`）；请求提交 `decide`（`:5104-5108`）。
- 摘要 builder：`replace(self._active_context_builder(), ...)`（`engine.py:5261-5275`），使用清空指令组件/冻结的 Session 来源重建；`build` 在 `:5333`；`context.snapshot.created` 在 `:5389`；`session.snapshots.append` 在 `:5440`；`MODEL_STARTED` 在 `:5466-5483`；单独 `_advance` 在 `:5484-5491`。
- 该 `MODEL_STARTED` 也带 `context_source_versions`，但恢复时被 `model_call_id == loop.context_summary_model_call_id` 跳过（`:7094-7097`），不覆盖主调用 baseline。
- 摘要完成会把被覆盖 entry 移出 Session 历史投影（`CONTRACTS.md:466`），因此下一次主 Snapshot 的 history 前缀**合法地**重写——append-only 不变量必须显式豁免"compaction/summary 投影切换"。

### A.4 恢复的"能"与"不能"

**能**：
- 从 `MODEL_STARTED` payload 恢复：snapshot id/hash、manifest 各版本、baseline_version/change_reason、compaction_count、budget、provider/model/call_kind。
- 从 Journal 事实 + Loop 状态重放：已提交 tool facts、观察、状态机。
- `context/trace.py:49` 读取 `context_source_versions`；`rebuild_context_trace`（`trace.py:236`）只消费已提交事件重建引用级轨迹（Ctx-P6）。

**不能**（与 CCO-P2 直接相关，见 §E）：
- 恢复 Snapshot 正文/block 序列：正文不持久化（`ARCHITECTURE.md:558`；ADR-0038 决策 13；Ctx-P6 补记"Snapshot body NOT persisted"）。
- 恢复"上一次模型调用实际使用的动态组件顺序"：manifest 只有版本摘要，没有 accepted-order 描述符；`session.snapshots` 是进程内存。
- 恢复历史序之外的贡献身份：memory/fragment 的 ref/content 版本仅以 `fragment_versions` 摘要形式存在（`_source_manifest` 内 `fragment_versions`），但顺序与逐块身份未提交。

> 结论：**同进程 Run 内**实现 append-only 只需 Run 内存状态；**崩溃恢复后**继续保证"已接受事实不重排"需要新增可提交的顺序描述（例如顺序摘要 + 按事实游标可重放的接受记录），否则只能声明"按版本确定性重算，前缀不保证字节一致"。这是 CCO-P2 的 Contract/ADR 决策点，不是纯 builder 改动。

---

## 2. B. 当前排序算法（伪代码级）

### B.1 输入来源收集（`_plan`，`builder.py:763-1462`）

`_plan` 的实参（`build()` 传入，`builder.py:387-431`；`_assemble` 汇总 `:556-670`）：`history`、`memory_candidates`、`fragments`、`observations`、`protocol_exchange`、`input_references`、`tool_definitions`、`source_rules`、`controller_notes`、`run_budget_notice`、`continuation_prompt`、`required_history_refs`、`reserved_output_tokens`、`source_versions`。

校验与派生（行号为实际读取位置）：

```
_plan(...):
  785  continuation_costs = _continuation_costs(continuation_tokens)
  786-790 exchange = tuple(protocol_exchange); 校验类型; _validate_tool_pairing(history+exchange)
  791  turns = history_turns(history)
  792-793 required_history_refs ⊆ history refs
  794-800 memory candidates 必须是 MEMORY / UNTRUSTED_DATA / USER
  801-805 fragments 类型 + ref 唯一
  806-814 双路径拒绝: (kind,ref_id) 不得同时出现在 history/memory/exchange 与 fragments
  815  instructions = _instruction_blocks()          # 指令组件块（固定）
  816-821 control_blocks = _runtime_control_blocks(...)  # 4 类动态控制块
  822-861 current 用户输入块 + input_references -> reference_blocks
  863  full_turns = 每 turn 逐消息转 block
  864-868 selected = 必选历史 turn 原子选中（含 required refs 的整 turn）
  869-886 exchange 非空 => tool_blocks=exchange 消息；否则 observations -> USER envelope
  887-890 memory_blocks/fragment_blocks/collapse_blocks 初值; tool definitions
  897-905 pinned_sources = instructions + current + reference + tool_blocks + 所有 history 消息
  906-911 placeable_sources = 仅 memory_candidates + fragments
  912-916 rules = _validate_source_rules(source_rules, placeable, pinned)  # 见 B.3
  918-973 ordered_sequence(...)                    # 见 B.2
  975-983 ordered() = ordered_sequence(instructions, selected, memory_blocks, fragment_blocks,
                                        trailing_blocks=control_blocks, collapsed_blocks=collapse_blocks)
  985-1020 成本函数 cost()/untrimmed()/tool body 压缩
  1022-1054 untrimmed 总量
  1056-1087 工具正文压缩（按 -token_estimate 排序，assistant 永不压缩）
  1089-1125 required/uncontainable 判定与 fail-closed
  1127-1374 可选 L2 丢弃（history 逆序 / memory 正序 / fragments 正序）、L1 snip-v1、L3 collapse-v1
  1376 blocks = ordered()        # <== 排序在这里才最终确定（预算决定内容之后）
  1377 _validate_tool_pairing(blocks)
  1378-1400 hash 策略 + sources 清单（原始 content/original_digest）
  1401-1432 估算/margin/warnings/compaction metadata/补充 source 版本
  1434-1443 assessment（budget_assessment）
  1444-1462 返回 _ContextPlan(blocks=blocks, ..., sources=sources, assessment=..., compaction=...)
```

要点：
- **排序在预算裁剪之后**（`ordered()` 在 `:1376`）：先按来源类型选内容（L2/L1/L3），再整体重排；因此同一 Run 内若预算层级变化（例如 L2 丢弃的可选 history 被恢复/新增），全序会变。
- **`order` 不在 build 时被"解析一次"**：每次 build 都从调用方传入的 `source_rules` 重新解析、重新排序（`:942-953`）。规则来源是 lifecycle 注册元数据，`kernel._bind_context_rule` 每次贡献重新绑定（`kernel.py:1184-1222`）；`engine._contribute_context` 仅保留本次合并来源对应的规则（`engine.py:6903-6906`）。
- `memory_blocks`/`fragment_blocks` 在预算阶段才实际生成（`builder.py:1158-1223`）；默认追加顺序为 memory → fragments（`:969-970`），与 engine 的收集顺序无关（engine 先 memory 后 contribution，`engine.py:6157-6219`）。

### B.2 全序算法（`ordered_sequence`，`builder.py:918-973`）伪代码

```
def ordered_sequence(instructions, turns, memory_contributions, fragment_contributions,
                     trailing_blocks=(), collapsed_blocks=()):
    slots: dict[InjectionPoint, list[(int, str, ContextBlock)]] = {}
    default_memory = []; default_fragments = []

    # 第 1 步：只有 memory / fragments 参与"规则放置"
    for contributions, default in ((memory_contributions, default_memory),
                                   (fragment_contributions, default_fragments)):
        for block in contributions:                       # 贡献顺序
            rule = rules.get(_source_key(block.source))   # "<kind>:<ref_id>"
            if rule is None:
                default.append(block)                     # 无规则 -> 默认槽
                continue
            slots[rule.injection_point].append((rule.order, rule.source_id, block))

    # 第 2 步：每个注射点内排序（每次 build 都重新排，无记忆）
    placed = {point: [e[2] for e in sorted(entries, key=lambda e: (e[0], e[1]))]
              for point, entries in slots.items()}

    # 第 3 步：固定槽位拼接（硬编码全序）
    return (
        *placed[STATIC_SYSTEM_BEFORE],          # 956 规则放置
        *instructions,                          # 957 指令组件（kind 秩 77-83）
        *placed[STATIC_SYSTEM_AFTER],           # 958
        *placed[STATIC_TOOLS_EXTENSIONS],       # 959
        *placed[SEMI_STATIC_BEFORE_HISTORY],    # 960
        *collapsed_blocks,                      # 961 L3 折叠摘要（半静态区）
        *(turns[i] for i in sorted(turns)),     # 962 历史 turn 顺序（按 turn index）
        *placed[SEMI_STATIC_AFTER_HISTORY],     # 963
        *placed[DYNAMIC_BEFORE_USER_INPUT],     # 964
        current,                                # 965 当前用户输入
        *placed[DYNAMIC_AFTER_USER_INPUT],      # 966
        *reference_blocks,                      # 967 输入引用
        *tool_blocks,                           # 968 工具交换/观察（历史驱动）
        *default_memory,                        # 969 无规则 memory（默认动态区）
        *default_fragments,                     # 970 无规则 fragments
        *placed[DYNAMIC_APPEND],                # 971 规则放置的 dynamic.append
        *trailing_blocks,                       # 972 4 类 runtime control
    )
```

关键性质（决定改造方式）：

1. **排序键是 `(order, source_id)`**（`:951`）。`order` 来自注册规则（默认 0，范围 0..1000，`contracts/context.py:152,289`）；`source_id` 是 rule 绑定后的 `"<kind>:<ref_id>"`（`contracts/context.py:398-407`；`kernel.py:1184-1222`）。Python `sorted` 稳定 ⇒ 同键多块保持贡献顺序（同一来源多 fragment 时顺序 = 贡献/收集顺序）。
2. **只有 memory/fragment 可移动**：`pinned_sources`（`:897-905`）覆盖 instruction/current/reference/tool/history；对它们写规则会 fail-closed："context source position is fixed and cannot be moved"（`:116-119`）；未知来源："unknown context source rule"（`:120-121`）。
3. **静态/半静态位置有额外门槛**（`_validate_source_rules`，`builder.py:96-139`）：
   - zone STATIC ⇒ lifecycle ∈ {GLOBAL, PROFILE}（`:122-128`），且 update_policy 必须 FROZEN（`:129-132`）；
   - zone SEMI_STATIC ⇒ lifecycle ∈ {GLOBAL, PROFILE, SESSION, RUN}（`:133-137`）；
   - 重复规则报错（`:114-115`）。
   这让"某次调用的 memory 抢占静态区"不可能，但**没有**阻止"后续动态贡献按更小 order 插到已发送动态内容之前"（F-APP-04）。
4. **默认动态区顺序 = tool_blocks → memory → fragments → placed(dynamic.append) → 4 控制块**（`:968-972`）。新 tool exchange 天然插在 memory/fragments 之前 ⇒ 一旦 memory/fragments 已存在，新 exchange 会推动它们位置（F-APP-01，probe：call 6/9/12 中 memory-A 位置 3→4→5→6，moved token 696/1157/1609）。
5. **`trailing_blocks` 顺序固定**：retrieved 通知（memory/fragment 非空时出现）→ run_budget → controller_notes → continuation（`builder.py:522-554`）。retrieved 通知的"出现/消失"本身会移动其后所有控制块；这是另一处 tail shift（audit 09 F-EXT-01 只说 default dynamic tail 是 `:971`，未覆盖控制块内部顺序）。
6. **指令组件**全量进 `STATIC_SYSTEM_BEFORE` 槽（`builder.py:467-487`，元数据 `injection_point=STATIC_SYSTEM_BEFORE`，`lifecycle=GLOBAL`，`FROZEN`）；组件顺序 = `effective_instruction_components()` 输出（按 `_INSTRUCTION_KIND_ORDER` 稳定排序：BASE 0 / PROFILE 1 / TRUST_BOUNDARY 2 / EXTENSION_PROTOCOL 3 / CONFIGURED 4，`builder.py:77-83`、`:350-365`）。
7. **`evaluate()` 与 `build()` 共用同一 `_plan`**（`builder.py:719-761`；测试 `test_evaluate_and_build_share_the_same_plan`），预算评估结果与实际组装一致；改造排序必须同步保持该一致性。

### B.3 8 个位置 × 来源类型映射表

契约位置定义：`backend/src/harness_core/contracts/context.py:82-97`（`InjectionPoint`，8 值 + `zone` property `:94-97`）；契约文本 `docs/contracts/context-management-v1.md:273-310`。行号为当前实现。

| # | InjectionPoint | zone | 默认槽位/实现位置 | 哪些来源天然落在这里 | 可被 ContextSourceRule 重定位？ | 槽内排序键 | 相关块元数据（`ContextBlock` 字段） |
|---|---|---|---|---|---|---|---|
| 1 | `STATIC_SYSTEM_BEFORE` | STATIC | `builder.py:956`（规则放置）→`:957` 指令组件 | 指令组件（base/profile/trust_boundary/extension_protocol/configured）；注册规则宣称 static 的 memory/fragment（须 GLOBAL/PROFILE + FROZEN） | 是（仅 memory/fragment；指令块 pinned，不可移动） | 放置块 `(order, source_id)`；指令块 kind 秩 + 组件序 | 指令块：`semantic_type=INSTRUCTION, zone=STATIC, injection_point=STATIC_SYSTEM_BEFORE, lifecycle=GLOBAL, update=FROZEN`（`:467-487`）；放置块由 `_block` 生成，元数据默认 None（`:1509-1524`） |
| 2 | `STATIC_SYSTEM_AFTER` | STATIC | `builder.py:958` | 注册规则把 memory/fragment 放到静态区尾部 | 是（同上门槛） | `(order, source_id)` | 默认 None；只有 placement 语义由 manifest/规则承载 |
| 3 | `STATIC_TOOLS_EXTENSIONS` | STATIC | `builder.py:959` | 工具定义/工具扩展相关的规则放置块 | 是（同上门槛） | `(order, source_id)` | 默认 None；工具定义本体走 `projected_tool_definitions`（`ContextSnapshot` 顶层，不占 block 槽） |
| 4 | `SEMI_STATIC_BEFORE_HISTORY` | SEMI_STATIC | `builder.py:960` | 规则放置在历史之前的半静态块（如 profile 片段、稳定摘要） | 是（lifecycle 需 SESSION 或更宽） | `(order, source_id)` | 默认 None |
| 5 | `SEMI_STATIC_AFTER_HISTORY` | SEMI_STATIC | `builder.py:963` | 规则放置在历史之后的半静态块 | 是（同上） | `(order, source_id)` | 默认 None |
| 6 | `DYNAMIC_BEFORE_USER_INPUT` | DYNAMIC | `builder.py:964` | 规则放置的动态块（当前任务之前） | 是 | `(order, source_id)` | 默认 None |
| 7 | `DYNAMIC_AFTER_USER_INPUT` | DYNAMIC | `builder.py:966` | 规则放置的动态块（当前任务之后、工具交换之前） | 是 | `(order, source_id)` | 默认 None |
| 8 | `DYNAMIC_APPEND` | DYNAMIC | `builder.py:971` | 规则放置的动态块（工具交换/默认 memory/fragments 之后） | 是 | `(order, source_id)` | 默认 None；`control:*` 块元数据固定 `semantic_type=RUNTIME_CONTROL, zone=DYNAMIC, injection_point=DYNAMIC_APPEND, lifecycle=RUN, update=APPEND`（`:489-506`），但**位置**是 `:972` 固定尾部 |

非位置化的来源（按类型，决定"谁能入序"）：

| 来源类型 | 产生/构造（文件:行号） | 入序方式（槽位） | 排序/顺序决定者 | 身份（SourceRef） | 备注 |
|---|---|---|---|---|---|
| instruction（指令组件） | `builder.py:467-487`；`InstructionComponent` 契约 `contracts/context.py:178-242` | 固定槽 `:957` | `_INSTRUCTION_KIND_ORDER`（`:77-83`）+ `effective_instruction_components` 输出序（`:350-365`）；Run 内 FROZEN，变化受 baseline_version/change_reason 门禁 | `SourceRef(INSTRUCTION, ref_id="instruction:<component_id>:<version>")`（`contracts/context.py:210-213`；合成 base 见 `builder.py:65`） | 静态前缀；`builder.py:480-485` 元数据；`_validate_source_rules` 禁止把其当可移动来源 |
| runtime_control（检索通知/run budget/controller notes/continuation） | `builder.py:508-554` | 固定尾部 `:972`（在所有 dynamic 之后） | 固定创建顺序：retrieved（`:523-529`）→ budget（`:530-536`）→ notes（`:537-545`）→ continuation（`:546-553`） | `SourceRef(RUNTIME_CONTROL, ref_id="control:<name>")`（`:489-506`） | `retrieved` 仅当 memory/fragments 非空；这使控制块集合随调用变化 → tail shift（见 §E） |
| memory（MemoryReader 路径） | `engine.py:6157-6208`（`MemoryReader` 候选）→ `builder.py:887-970` | 无规则时默认槽 `:969`；有规则按位置 | 无规则：候选收集序（每次重建）；有规则：`(order, source_id)` | `SourceRef(MEMORY, ref_id=...)`（engine/builder 生成；契约要求 MEMORY/untrusted/USER，`builder.py:794-800`） | 注册 contributor 后该路径不执行（双轨保护，`CONTRACTS.md:527`；`engine.py:6174` 判定） |
| fragment（context.contribute） | `engine.py:6209-6219` → `kernel.py:572-713` → `builder.py:801-970` | 无规则默认槽 `:970`；有规则按位置 | 无规则：贡献顺序（注册顺序×每个 handler 输出序）；有规则：`(order, source_id)` | `SourceRef(CONTEXT_PROVIDER, ref_id=...)`；适配 Memory 时保持 `MEMORY`（`CONTRACTS.md:526`） | ref 唯一校验 `builder.py:801-805`；跨路径去重 `:813-814`；引擎合并去重 `engine.py:6886-6894`；规则绑定 `kernel.py:1184-1222` |
| tool exchange / observations | `engine.py:6220-6242`（`protocol_exchange` 优先）；`builder.py:869-886` | 固定 `:968`（`tool_blocks`） | `protocol_exchange` 列表顺序；否则 observations 顺序；pinned 不可移动 | exchange 消息的 `SourceRef`（model_output/tool_result/…）；observations → `TOOL_RESULT, ref_id=invocation_id`（`builder.py:875-885`） | 非空 exchange 会**替换** legacy observation 渲染（`:869-873`）；tool pairing 校验 `:790`、`:1377`、`:1599-1619` |
| session history（turns / collapsed 摘要） | `engine.py:6220-6242`；`builder.py:863-868` | turns 固定 `:962`；L3 collapsed 在 `:961`（历史之前） | turn index 升序；turn 内消息原序；collapsed 顺序由压缩策略/预算决定 | `SourceRef(SESSION_HISTORY, ref_id="history:<n>")`；摘要块按 collapse 生成 | 必选 refs 原子选中（`:864-868`）；`session_order_version` + order digest 恢复校验（`engine.py:7076-7082,7147-7167`） |
| current user input + input references | `builder.py:822-861` | current `:965`；references `:967` | 输入本身；references 按 `InputReferenceProjection` 输入顺序（唯一 id 校验 `:836-838`） | `USER_INPUT, ref_id=user_ref`；引用 `ref_id="{user_ref}:reference:{id}"`（`:846-850`） | references 为不可信数据；当前任务永不被有损压缩（测试 `test_batch08_snapshot.py:55-76`） |
| continuation（provider continuation） | 不是独立块：附着在 assistant/tool `ContextMessage.continuation_ref`；运行时控制块 `control:continuation` 另计 | assistant/tool 块随 exchange/历史；控制块 `:972` | provider 交换顺序；`continuation_tokens` 预算计入但**不进入 hash**（`builder.py:1379-1385`、`hash_inputs:1464-1491`；契约 `context-management-v1.md` §19/`CONTRACTS.md:455`） | `continuation_ref` 字符串（adapter 私有） | 压缩/降级时清空并记 `continuation_degraded`（`CONTRACTS.md:467`） |
| 摘要投影（LLM summary / L3 collapse） | 摘要调用 `engine.py:5240-5340`；L3 `builder.py:1300-1374` | summary 调用使用独立 builder；主调用侧 collapse 块 `:961` | 摘要覆盖范围 + 压缩策略版本；主调用历史投影中被覆盖 entry 移除（`CONTRACTS.md:466`） | collapse 块 `ref_id=compressed_ref`（`builder.py:1364-1372`） | 合法改写前缀；append-only 必须豁免该转换 |
| mailbox / legacy context_provider 预留 | 契约 `contracts/context.py:60-80`（`SourceKind`）+ scenario allowlist；`engine.py:483-486` | 无 live 用例；预留槽/scope guard | 未实现 | `CONTEXT_PROVIDER` | audit 09 F-EXT-07；改造不得释放该保留位 |

### B.4 "谁决定全序"速查

| 顺序维度 | 决定者 | 是否 Run 内稳定 | 证据 |
|---|---|---|---|
| 槽位先后 | 硬编码 `builder.py:955-973` | 是 | 每次 build 同一函数 |
| 落在哪个槽 | `ContextSourceRule.injection_point`（注册时决定，绑定后写入 manifest 摘要） | 规则集 Run 内不可变（lifecycle digest 校验） | `engine.py:7102-7110`、`CONTRACTS.md:535` |
| 槽内先后 | `(rule.order, rule.source_id)` | 否：每次 build 全量重排 | `builder.py:949-953` |
| 同键/同源多块 | 贡献顺序（稳定排序） | 部分：memory/fragment 每次重新贡献 | `builder.py:937-948`；audit 03 F-APP-05 |
| 无规则默认槽 | 固定槽（`:968-971`）+ 收集顺序 | 否：tool exchange 增长会推动 memory/fragments | `builder.py:968-970`；F-APP-01 |
| 指令组件 | kind 秩常量 + 组件列表序 | 是（FROZEN + baseline 门禁） | `builder.py:77-83`、`:467-487` |
| 历史 turns | turn index + 会话历史序版本 | 基于 `session_order_version` 校验 | `engine.py:7076-7082,7147-7167` |
| 控制块 | 固定创建顺序 | 否：retrieved 有无会移动后续控制块 | `builder.py:522-554` |

### B.5 现有身份与元数据（改造可复用）

- `ContextBlock`（`contracts/context.py:805-939`）已有可选字段：`block_id`、`content_version`、`semantic_type`、`zone`、`injection_point`、`lifecycle`、`update_policy`（`:819-826`）。**关键**：注释 L818 "全部可选且默认 None；不进入 to_dict 以保持旧输出字节级不变"；`to_dict`（`:869-885`）确实只输出 `schema_version/role/content/trust/source/token_estimate`（+ exchange 字段/parts），因此**加身份/位置元数据不会改变 provider 字节或 golden hash**（测试 `test_context_management_v1.py:276-305` 明确断言）。
- builder 目前只给三类块填元数据：指令块（`builder.py:467-487`）、runtime control（`:489-506`）、L3 collapse（`:1343-1345`）。普通动态块全部 None（F-APP-07，`_block` `:1509-1524`）。
- `ContextSourceManifest`（`contracts/context.py:942-1052`）当前没有 order/append 相关字段；可选扩展位已存在（`session_order_version` L953、`fragment_versions` L954、`baseline_version` L957 等），且 `to_dict` 只在非空时输出可选键（`:991-1014`）⇒ 新增可选键对既有零贡献者/旧 Run 字节形状无害（`CONTRACTS.md:454`、`CONTRACTS.md:535`）。
- `ContextSourceRule`（`contracts/context.py:245-359`）：`injection_point` 默认 `DYNAMIC_APPEND`（`:246-260`）、`order` 默认 0、上限 `MAX_CONTEXT_SOURCE_ORDER=1000`（`:152,289`）；`WILDCARD_SOURCE_ID="*"`（`:254`）在绑定时解析（`kernel.py:1219`）。
- `_source_key`/`context_source_key`（`builder.py:86-93`、`contracts/context.py:398-407`）：`"<kind>:<ref_id>"` 是全序/去重/规则绑定的统一键。
- 审计文档中的 `(order, source_id)` 位置即 `builder.py:944-954,971`（F-EXT-02）；`_source_manifest`/`_context_baseline_fields` 即审计所称 `engine.py:7003-7054,7105-7170`（F-EXT-04/06）。

---

## 3. C. 改造成"初始化定位、后续按接受顺序追加；已接受事实不因排序重排"的最小改动锚点

> 目标不变量（建议写入契约/验收，供实现直接对照）：
>
> **P-APPEND-1（顺序冻结）**：同一 Run 内，组件一旦在某次 Snapshot 中出现，其身份 `(source kind, source ref_id)`、`content_version`、`injection_point` 与相对位置在后续非压缩 Snapshot 中不变；新组件只能追加到其 zone 已接受序列之后，不得插入已发送组件之前。
> **P-APPEND-2（可度量）**：固定 fixture 上连续 12 次调用，相邻 Snapshot 的公共前缀长度 = 前一次 block 数（除压缩/撤销/基线变化），`existing_component_moved_count == 0`。
> **P-APPEND-3（可恢复）**：崩溃恢复后，至少能通过已提交事实验证"下一个 Snapshot 与已提交顺序描述一致"；不能验证时 fail-closed（`invalid_context_sources`/受控停止），不得静默重排。
> **P-APPEND-4（豁免）**：compaction/summary 投影切换、显式撤销/过期/权限收缩、带 `baseline_change_reason` 的基线变化是合法重写；必须记录原因/版本。

### C.1 最小改动锚点清单（每项：文件:行号 + 函数 + 改什么 + 为何）

| ID | 文件:行号 | 函数/位置 | 改什么（最小） | 为何（证据/契约） | 依赖/风险 |
|---|---|---|---|---|---|
| **C1** | `backend/src/harness_core/context/builder.py:918-953`（`_plan` 内 `ordered_sequence`；`:951` 排序；`:942` 规则查找） | `ordered_sequence` | 排序键改为"已解析并冻结的 placement"：priority 顺序 = ① Run 内已接受的 `(zone, accepted_seq)` ② 本次新接受组件 `(rule.injection_point, rule.order, rule.source_id)` 但**仅在已接受序列之后**。实现上把 `sorted(entries, key=(order, source_id))` 换成自定义 key：`(zone_rank, accepted_seq if known else tail_seq, order, source_id)`；需要 builder 接收 Run 提供的 `placement_state`/`accepted_sequence`。 | F-EXT-02 明确要求 "freeze sort keys / restrict mid-run order changes"（`09:68`）；F-APP-04 证明后到小 order 会移动已发送组件；契约 §13.1 "避免…重新排序"（`:613`）、§14 "动态消息的有效顺序"（`:655`） | builder 定义是无 Run 状态的（`engine.py:662-694` 仅 replace 窗口参数），状态必须由 Runtime 传入；不能破坏 `evaluate()`/`build()` 共用 plan（`builder.py:719-761`；测试 `:439-458`） |
| **C2** | `backend/src/harness_core/context/builder.py:1509-1524`（`_block`）；`:1376-1400`（最终块与 sources 清单）；`contracts/context.py:805-939`（`ContextBlock` 字段；`to_dict` `:869-885`） | `_block` / `_plan` 末尾 | 为每个最终 block 计算稳定身份：`block_id = "<kind>:<ref_id>:<sha256(content)[:16]>"`（或 `context:block:<digest>`），`content_version = "sha256:<content hash>"`；`injection_point/zone/lifecycle/update_policy` 按实际槽位/规则填充；**不修改 `to_dict`**（保持字节形状），仅把 `(source_key, block_id, injection_point, order, accepted_seq)` 放进 `snapshot.build_metadata` 的新增子键（例如 `"assembly"`）。 | F-APP-07（普通动态块无身份/元数据，无法做前缀比较）；审计 09 bottom line：在 "component/assembly identity layer" 实施；ADR-0038 §19 行 5 约定 block id 确定性（同内容同 id）且不序列化 | `to_dict` 字节兼容测试 `test_context_management_v1.py:276-305` 必须保持 PASS；`build_metadata` 是否进入 hash 需确认（`hash_inputs` 不含 build_metadata，`builder.py:1464-1491` ⇒ 安全） |
| **C3** | `backend/src/harness_core/runtime/engine.py:410-470`（`_RunSession`，尤其 `:452-453` 已有 `session_order_version`/`baseline_fragment_versions`）；`:6209-6219`（`_contribute_context` 调用）；`:6833-6926`（合并/规则保留） | `_RunSession` / `_contribute_context` | 新增 Run 内存状态：`context_placement: dict[str, tuple[str,int,int]]`（source_key → (injection_point, order, accepted_seq)）与 `context_order_version: str`（对有序 `(source_key, kind, ref_id, point, content_version)` 列表的 `digest_json`）；每次接受新组件时分配单调 `accepted_seq`。**复用现有字段风格**，避免改 builder 公共契约。 | P-APPEND-1/2；§14 要求恢复"已接受的上下文贡献"与"有效顺序"；当前状态只存在于 builder 每次重算中 | 需要确定"首次接受"的时机：进入 Snapshot（真正发送）还是贡献返回（可能被预算丢弃）——建议以**首次进入 Snapshot 的 block 列表**为准（与 provider 可见性一致）；与 L2/L3 预算丢弃交互复杂（被丢弃后再次出现是否算新接受？→ 见 §E 未知 3） |
| **C4** | `backend/src/harness_core/contracts/context.py:942-1052`（`ContextSourceManifest`：字段 `:953-958`、`__post_init__` `:961-989`、`to_dict` `:991-1014`、`from_dict` `:1016-1052`）；`runtime/engine.py:6928-7001`（`_source_manifest`）；`:7056-7071`（`_contribution_manifest_fields`）；`:7003-7054`（`_context_baseline_fields`） | manifest 契约 + `_source_manifest` | 新增**可选**键：`context_order_version: str = ""`（建议名 `dynamic_order_version`/`accepted_order_version`，最终名由 Contract 决定），仅当非空时 `to_dict` 输出（沿用 `:991-1014` 模式）；`from_dict` 白名单加该键；`__post_init__` 校验安全标识格式（复用 `_require_safe_identifier`/`_require_mapping`）。引擎在 `_source_manifest` 填充；零贡献者路径保持不写（`CONTRACTS.md:454`、`:535`）。 | P-APPEND-3；§14/§7.12 要求 Snapshot 可核对来源版本；`MODEL_STARTED` 已绑定 manifest（`engine.py:6535-6553`、`CONTRACTS.md:455`） | 该字段会进入 `context-input-v6` hash（`hash_inputs` 的 `source_versions` 参数，`builder.py:1464-1491`）⇒ 设置后 hash 变化，需要预算内 golden 重签（只影响使用贡献者的路径）；不设置时字节不变 |
| **C5** | `backend/src/harness_core/lifecycle/kernel.py:572-713`（`contribute_context`）与 `:1184-1222`（`_bind_context_rule`）；`runtime/engine.py:6886-6906`（跨贡献去重与规则收敛） | `contribute_context` / `_bind_context_rule` / `_contribute_context` | 在绑定阶段记录"规则解析结果"（point/order/source_id）供 C3 复用；对同一 `source_key` 在 Run 内重复贡献：第一次解析结果冻结，后续重复 ref 不再重新排序（dedupe 已存在，`engine.py:6886-6894`）；若同一 source_key 的 point/order 在 Run 内变化 ⇒ 记录安全 warning（`context_append_order_conflict`，warnings 只允许安全机器码，`contracts/context.py:362-366`）并按冻结值处理（不移动）。 | F-APP-04/05；F-EXT-06（registry immutable within Run）；`CONTRACTS.md:535`（registry digest 不一致 fail-closed） | 规则集本身 Run 内已不可变；但 memory/fragment 的"重复出现"是正常行为，需要区分"同 ref 重复贡献"与"新来源"；warning 新码是否需在 §19 登记待确认 |
| **C6** | `backend/src/harness_core/context/builder.py:955-973`（固定槽位拼接，尤其 `:968-972`） | `ordered_sequence` 的返回拼接 | 若要真正"tail-only append"：把动态区（`:968-972`）改为"已接受动态序列（C3）+ 本次新增尾部"；最小风险版本**不在阶段一改拼接顺序**（仍保持 tool→memory→fragment→placed→control），只冻结排序键并加身份；阶段二再决定是否把默认 memory/fragments 固定到工具交换之前（会改变 provider 可见顺序 + 多个测试 golden）。 | CCO 计划要求 "snapshot N+1 = first N blocks unchanged + appended suffix"（`11-proposed-implementation-plan.md` CCO-P2）；F-APP-01 的位移来自 `:968` 在 `:969-970` 之前 + `:971` 在 `:972` 之前 | 改拼接顺序会直接影响 `test_context_management_v1_slots.py` 的精确顺序断言与 `test_core_v2_reasoning_context.py:101-147` 的 roles 顺序；需与 CCO-P2 设计决策一起评审 |
| **C7** | `backend/src/harness_core/runtime/engine.py:7073-7170`（`_restore_context_baseline`）；`:7094-7097`（跳过 summary 调用）；`:7102-7110`（lifecycle digest 一致性）；`:7147-7167`（history order digest） | `_restore_context_baseline` | 增加对 C4 新 manifest 键的恢复核对：跨 `MODEL_STARTED` 的 order version 必须一致或按已提交事实可重算；不一致 ⇒ 现有 `ContractValidationError`（复用 `invalid_context_sources` 语义，`CONTRACTS.md:535`）；恢复后可重建 C3 的 placement state（若 order version 是 digest 且无法展开 ⇒ 至少校验一致，不能声明精确恢复）。 | P-APPEND-3；§14；F-EXT-08（cache/order 状态必须可派生，不能成为权威） | 若选择"仅 digest、不可展开"，则崩溃后无法精确恢复顺序 → 需在契约中明确"恢复保证级别"（见 §E 未知 1） |
| **C8** | `backend/src/harness_core/context/builder.py:719-761`（`evaluate`）、`:1376`（最终排序）、`:985-1020`/`:1022-1054`（成本与 untrimmed）、`:1127-1374`（L2/L1/L3） | `evaluate` / `_plan` | 确保 `evaluate()` 与 `build()` 使用同一冻结 placement state 与同一预算决策（现在共享 `_plan`，改动集中在 `ordered_sequence` 即可自然一致）；把"预算导致的内容选择变化"（L2 丢弃/恢复）标注为 append-only 的合法例外（不移动已有块，只可能省略）。 | 测试 `test_context_management_v1_slots.py:439-458`（plan 一致性）；§13.3（缓存 vs 压缩权衡） | 预算丢块后重新出现会改变前缀长度（不是移动），必须与"新组件只能追加"区分；需要在验收里定义"重排"与"省略"的不同指标 |
| **C9** | `backend/src/harness_core/context/provenance.py`（Ctx-P2 已有来源诊断；具体行号未逐行读取，标未知）；`context/trace.py:49,236`（`rebuild_context_trace`）；`snapshot.build_metadata`（`builder.py:633-668`）组装键 | 诊断/追踪层 | 在 `build_metadata`/trace 中暴露每个 block 的 `block_id`、`source_key`、`injection_point`、`accepted_seq`、`moved` 标记；trace 8 类变化种类如不足需增量扩展（例如新增"order moved"类），但**只读、不新增 Journal payload**（ADR-0038 决策 16/17）。 | CCO-P1 报告 §6 要求逐项对比轨迹差异；F-EXT-08/09 | `provenance.py` 是否有现成 identity 字段未确认；trace 变化种类是 DTO 契约，改动需要文档/测试同步 |
| **C10** | `backend/src/harness_core/runtime/engine.py:6220-6242`（history/exchange 装配）与 `:6157-6208`（memory 收集） | `_call_model` 的 builder 入参 | 把"本次新增组件"以明确结构传给 builder（而不是只传扁平 `history/memory/fragments`）：`new_sources: tuple[(source_key, seq)]` 或 `placement_state` 参数；当前 builder 只能看到最终列表，无法知道哪些是"上一轮已发送"的。 | P-APPEND-1 实现前提；builder 无状态（`engine.py:662-694`） | 改 builder 公共签名会影响所有 builder 使用方（`context/builder.py` 调用点需全量核对：engine summary/review/assist 路径）；建议用可选 keyword 参数（默认 None ⇒ 旧行为） |
| **C11** | `backend/src/harness_core/context/builder.py:1030-1087`（工具正文压缩排序 `sorted(..., key=-token_estimate)`）；`:1509-1524`（`_recontent` 压缩后重建块） | `_plan` 压缩阶段 | 压缩重写内容时保持身份与位置：`_recontent` 生成的块必须继承原 `block_id`/`source`/`injection_point`（当前 identity 靠 source ref 不会变，但 L1/L3 会生成新块/替换块，需要显式断言"压缩不跨 zone 移动"）；工具正文压缩只改 content，不改顺序。 | F-APP-06（确定性 ≠ 增量稳定）；§13.1；`test_core_v2_reasoning_context.py` 工具正文压缩测试 | L1 snip 会替换 content（same source ref），content_version 会变 ⇒ append-only 比较需区分"内容替换（压缩）"与"移动"；需在验收指标中排除压缩调用 |

### C.2 最小实施序（建议）

1. **阶段 0（无行为变化，先立证据）**：C2 身份 + C9 诊断 + fixture 编写（12 次调用轨迹、prefix/moved 指标），证明现状 F-APP-01/04 可被测试捕获。
2. **阶段 1（消除重排，不改变默认可见顺序）**：C1 冻结排序键 + C3 Run placement state + C5 绑定去重 + C7 恢复校验（同进程保证；崩溃恢复至少 fail-closed）。此阶段应使 `existing_component_moved_count==0`（除 tool exchange 增长引起的 `:968-970` 位移——这部分需要 C6 阶段 2 才能彻底消除；因此阶段 1 验收指标需限定"同 zone 内规则放置块不移动" vs "动态默认区位移"分开统计）。
3. **阶段 2（真正 tail-only，可选/需评审）**：C6 重组动态区拼接；C4 manifest 顺序版本；C10 builder 入参；契约 §13/§14 修订；golden 重签。
4. 每个阶段最后：`backend/` uv 门禁 + 定向 pytest + 契约/安全测试 + 架构依赖审查（只读调查未运行，实施方必须执行）。

---

## 4. D. 受影响契约条款与黄金夹具/测试

### D.1 契约条款（引用原文 + 修订要点）

| # | 条款 | 原文（关键句） | 修订要点（CCO-P2） |
|---|---|---|---|
| D1 | `docs/contracts/context-management-v1.md` §6（L273-310） | L281-294 列出 3 个 Static、2 个 Semi-static、3 个 Dynamic 位置；L298 "工程师可以在注册阶段选择任意合法位置"；L300 "默认运行时注入位置应为 dynamic.append"；L302-308 "对静态、半静态或已存在前缀的更新：1. 必须由注册规则显式允许。2. 必须经过 Runtime 校验。3. 必须能够识别被修改的组件。4. 必须记录基线或投影变化及原因。5. 不得修改已经发送给模型的历史 Snapshot。"；L310 "注入位置属于内部组装元数据，不应自动作为文本发送给模型。" | ① 明确 `dynamic.append` 的语义是"已接受序列尾部追加"，不仅是默认标签；② 为"已存在前缀的更新"增加第 6 条：动态区默认不得插入/重排已发送组件，例外须走 §13.3 的压缩或显式撤销；③ 用稳定身份（block/source identity）兑现第 3 条"识别被修改的组件"；④ 位置集合保持 8 个不变（"9 positions" 措辞需对齐，见 §E）。 |
| D2 | 同 §9（L398-421） | L402-406 五种更新策略（FROZEN/APPEND/SUPERSEDE/REPLACE/REMOVE）；L417 "生命周期与更新策略相互独立"；L419 "所有更新操作都必须具有稳定身份、明确原因及来源记录"；L421 "对安全撤销、隐私失效等必须立即生效的情况，不得因为缓存稳定性而延迟处理。" | ① 给出 APPEND 的可检验定义（尾部追加 + 稳定身份 + 已发送不可移动）；② 说明 SUPERSEDE/REPLACE 实现后如何投影（当前 builder 只投影 L3 collapse，`builder.py:1347`；F-EXT-03），CCO-P2 不得静默实现这些语义；③ 明确撤销例外不受 append 约束（L421 已要求）。 |
| D3 | 同 §10（L425-451） | L429-438 十步组装（其中第 4 步 "解析注册位置和稳定顺序"）；L440 "ContextBuilder 应尽可能保持确定性，不负责执行具有外部副作用的操作。"；L442-449 不得事项 | ① 第 4 步改为"首次接受时解析并冻结注册位置与稳定顺序；后续 Snapshot 复用"；② 补充"排序决策由 Runtime 提供的 Run 状态输入，Builder 仍无副作用/无 Run 状态"；③ 明确 `evaluate()` 与 `build()` 必须共享同一冻结顺序（对应 `builder.py:719-761` 现状）。 |
| D4 | 同 §13（L603-643） | L607-613 "静态区域保持稳定。半静态区域默认 Run 内冻结。动态区域默认增量追加。工具 Schema 和顺序保持确定性。相同上下文组件不重复注入。不无条件每 Step 重新获取稳定内容。避免无实际收益的历史替换和重新排序。"；L628-643 缓存与压缩权衡；L643 "不允许通过永久保留无用内容的方式人为提高缓存命中率。" | ① 把 L609 "动态区域默认增量追加" 落成可测指标：连续非压缩 Snapshot 的已发送序列是前缀，`existing_component_moved_count==0`（新组件只追加）；② 明确例外：compaction/summary、撤销/过期/权限收缩、带 reason 的基线变化；③ 增加"顺序版本"概念与诊断要求；④ 保持 L643 的约束（不能靠不压缩硬撑命中率）。 |
| D5 | 同 §14（L647-665） | L651-659 恢复列表："已冻结的基线版本。已接受的上下文贡献。动态消息的有效顺序。已完成的工具协议交换。已生效的压缩投影。摘要与原文索引。已提交的 Snapshot。"；L661 "恢复时不得因为重新执行 Hook 或 Provider 而重复注入已经提交的内容。"；L663-665 "不要求将所有中间投影重复保存为完整正文。允许通过不可变引用、内容寻址、差异记录及现有持久化机制实现可验证恢复。" | ① 明确"已接受贡献"与"有效顺序"的持久化载体：建议 manifest 顺序版本（digest）+ 已提交事实可重算（或按需新增最小事实/引用，须 ADR 记录）；② 定义恢复保证级别：能验证顺序一致 ⇒ 继续；不能验证 ⇒ fail-closed（`invalid_context_sources`）而不是静默重排；③ 明确 Snapshot 正文仍不持久化（不违背 L663）；④ 若采用"仅 digest"，必须在契约中承认"崩溃后无法逐块重建上一 Prompt，只能保证版本一致/受控失败"。 |
| D6 | 根 `CONTRACTS.md` §7.12（L452-462） | L454 manifest 字段 + "零贡献者路径不写这两个键以保持既有快照形状不变" + baseline_version 语义；L455 "`context-input-v6` hash 覆盖有序消息、可见工具、输出预留与来源清单"；L456 恢复只重放已提交事实与纯 Loop 转换，"不能静默替换" | ① manifest 增补可选"动态顺序版本"键，并明确只在有动态贡献/有可移动来源时写入；② 说明该键进入 v6 hash 的影响与旧 Snapshot 保留原 hash 语义；③ 恢复核对规则与失败码（复用 `invalid_context_sources`，不新增失败码）；④ 与 `MODEL_STARTED` 绑定关系保持（L455）。 |
| D7 | 根 `CONTRACTS.md` §8.4（L523-541） | L528 "每次模型调用的 ContextSnapshot 仍是不可变输入视图。Run 基线记录已解析 Profile、有效可见工具定义与稳定上下文的来源/版本；之后按实际顺序追加已提交会话/Run 事实，保留初始输入位置和必要工具关联。"；L529 来源分界；L531 逐次复验；L535 "Run 内规则集变化或恢复时当前 registry digest 与已提交清单不一致按 invalid_context_sources 受控失败" | ① 这是最强的既有依据（"按实际顺序追加"），修订应把"实际顺序"变成可恢复/可验证的顺序描述（谁在何时接受、冻结的 point/order）；② 明确 contribution 的 per-call 性质与 append 状态的关系（贡献结果不落 Journal 时如何保证顺序）；③ 保持 L529/L531 的来源分界与逐次复验不被弱化；④ 说明与 L535 registry digest 校验的组合。 |
| D8 | `ARCHITECTURE.md` §六（L557-573） | L557 Snapshot 不可变、Compaction 只生成新投影；L558 版本绑定与"默认不持久化完整 Prompt…仅存指纹/引用时，不承诺字节级模型输入复现"；L559 确定性重放定义；L569 "Run 准入或首轮构建时记录已解析的 Profile、可见工具定义与稳定上下文基线及其版本；后续按真实交互顺序追加已提交事实，初始输入留在原位置。Context Engine 尽量保持合法的稳定前缀与确定性工具排序…"；L571 "现有 W9 Snapshot 来源清单是该目标的基础，不等于已实现 Run 基线或缓存指标"；L573 C1–C5 现状 | ① 把 L569 的目标拆成"现状/差距"：当前 builder 每次全量重排，未实现"追加"；② 修订后注明 CCO-P2 关闭的差距与仍未实现部分（SUPERSEDE/REMOVE 投影、真实 Provider 缓存收益 NOT RUN）；③ 保持 L558/L559 不承诺字节级复现的措辞，避免过度承诺恢复。 |
| D9 | `docs/adr/ADR-0038.md` 决策 6（L60，全序 `(injection_point, order, source_id)`）与决策 13（L59，持久化边界） | 决策 6：全序不得依赖 dict/set 迭代顺序；static/semi-static 更新受限；决策 13：Snapshot 正文不持久化，恢复不得重复注入 | 需要 **ADR 补充记录**（不改决策方向）：追加"Run 内首次接受即冻结排序键；后续按接受序列追加；排序状态可经 manifest 版本核对；恢复保证级别"。若引入新的持久化字段/事实，需按 ADR 流程单独记录。 |
| D10 | `docs/contracts/context-management-v1.md` §19（L808-819、L850、L876） | L811 "块顺序可由 ContextSourceRule placement 全序决定（Ctx-P2…）"；L818 §6 现状；L850 "hash policy v6 frozen"；L876 Ctx-P2 完成（15 tests） | §19 是"现状记录"，CCO-P2 落地后必须更新：现行"每次 build 全量重排"事实、CCO-P2 的新行为、指标（moved count/prefix）与未决项；不要把改造写成"Ctx-P2 已完成"的延伸而不更新 §19。 |

### D.2 受影响黄金夹具

| 夹具 | 路径/规模 | 现状关键内容 | 影响判断 |
|---|---|---|---|
| `vertical_slice.json` | `backend/tests/harness/fixtures/contracts/vertical_slice.json`（25089 bytes） | 含 `context_snapshot`：单块 `USER_INPUT ref_id=input-1`、`token_estimate=12`、`snapshot_hash=sha256:1d766d…05f3`、`projected_tool_definitions` 1 项、`estimated_input_tokens=12`、`reserved_output_tokens=256`、`included_refs=[input-1]`；无 `ContextSourceManifest`、无指令块、无动态贡献 | **若默认可见顺序/内容不变**（阶段 1），应保持字节与 hash 不变；若阶段 2 改默认动态区拼接或 block id 进入序列化 ⇒ 需重签，并同步 `test_batch01_contracts.py:83`（round-trip）、`test_batch08_long_context.py:108`、`test_context_baseline.py:209` |
| `context_source_manifest_w9.json` | `backend/tests/harness/fixtures/contracts/context_source_manifest_w9.json`（622 bytes） | 7 个必需键（`journal_cursor=7`），无可选键 | 新增 manifest 键若为**可选且空不输出** ⇒ 夹具不变、`test_core_v2_context_provenance.py:24` 继续 PASS；若改为必需 ⇒ 夹具必须更新（不推荐） |
| `context-v1`/`context-v2` datasets & baselines | `docs/audits/context-cache-optimization/` 报告指向的离线评估资产；`CONTRACTS.md:539-540` 记录 Ctx-P6/P7 新建 context-v2 数据集与基线 `a680…` | Ctx-P5/P6/P7 已承诺不修改 context-v1/vertical_slice；context-v2 是新增 | 阶段 2 若改变默认 prompt 字节 ⇒ 需重签基线与数据集；按 CCO-P1 §6（`11` 依赖的验收方式）逐项对比轨迹差异，不能只看命中率 |
| cache-v3 probe/benchmark fixtures | `benchmark/cache-v3`（路径/文件未逐行确认——未知） | 审计 03/09/10 的 probe 数据（12 次调用轨迹、probe JSON） | CCO-P2 必须用同一固定轨迹验证 `existing_component_moved_count`/prefix 指标；需确认脚本入口（未读，未知） |

### D.3 受影响测试清单（文件:行号 + 关键断言 + 影响）

| 测试文件 | 关键断言/结构（行号） | CCO-P2 影响 |
|---|---|---|
| `backend/tests/harness/context/test_context_management_v1_slots.py`（15 tests，489 行） | L175-214 全 8 位置一次覆盖的**精确全局顺序**（p-static-before → instruction → p-static-after → p-tools → p-before-history → history:0/1 → p-after-history → p-before-input → input → p-after-input → p-append → retrieved control）；L217-267 默认 legacy 顺序（instruction → history → input → reference → model_output → tool_result → memory → provider → control）且空 rules 与默认同 hash；L270-296 同 order 按 source_id 升序（b 后 a ⇒ a,b）；L299-400 8 类 fail-closed 错误消息；L403-436 placement 不拆 tool pair；L439-458 evaluate/build 同 plan；L461-479 placement 不改预算；L482-489 `CONTEXT_INPUT_HASH_POLICY_VERSION=="context-input-v6"` | **核心必改/必扩**：精确顺序断言编码了当前"每调用全量重排"结果。阶段 1 冻结键不改变"首次 build 顺序" ⇒ 这些测试预期仍 PASS（默认路径未变）；但需新增"第二次 build 不移动"的 run-scoped 测试。阶段 2 改拼接顺序 ⇒ L175-267 断言必须更新。 |
| `backend/tests/harness/lifecycle/test_context_contributor.py`（16 tests） | L141-166 注册顺序 + 诊断顺序（`fragments ref_ids == [p:first,p:second]`）；L169 可选失败继续；L187 required 失败码；L254 重复 ref 首个胜出；L346 registry digest；L362 wildcard 规则绑定；L379/L398 concrete 规则匹配/绑定；L271 reentrancy；L297 cancellation | 影响中：C5 需保持"注册顺序 = 贡献顺序"，新增"同 source 重复贡献冻结首次 placement"断言；规则绑定测试需扩展到"冻结后不再重绑"。 |
| `backend/tests/harness/contracts/test_context_management_v1.py`（383 行） | L94-156 8 位置/zone/lifecycle/update/semantic 枚举与 ADR-0038 一致；L163 source rule 默认最小权限；L263-305 `ContextBlock.to_dict()` 字节兼容 + 新元数据 round-trip 不改变旧输出（L303 注释"新字段是内部元数据，不得进入既有 to_dict 输出"）；L356 snapshot 序列化完整；L381 ContextBuildRequest 占位 | **约束**：C2 不得让 `block_id` 等进入 `to_dict`；C4 若新增 manifest 键，需扩展 from_dict 白名单测试（L202 附近拒绝未知键的测试需同步）。 |
| `backend/tests/harness/acceptance/test_core_v2_reasoning_context.py`（345 行，12 tests） | L77-98 legacy hash/token 公式（`context-input-v6`；continuation 不计 hash 不计 hash 但计 token）；L101-147 exchange 渲染 roles `[SYSTEM,USER,ASSISTANT,TOOL,USER,USER,SYSTEM]` 与 ref_ids `[instruction,input,response-1,invocation-1,memory:1,provider-1,control:retrieved_context_notice]`（即 exchange 在 memory/fragment 之前）；L150-166 continuation tokens 审计；L202-209 v6 exchange round-trip；工具正文压缩/历史压缩/丢 ref 不收费等 | 影响高：L101-147 的顺序正好是 F-APP-01 的根因（exchange 在 memory 前）。阶段 2 若调默认动态区顺序 ⇒ 该断言必改；阶段 1 不改默认顺序 ⇒ 保持 PASS，但需新增 run-scoped 追加测试。 |
| `backend/tests/harness/contracts/test_batch08_snapshot.py`（318 行） | L34-52 确定性（同输入同 snapshot）+ `from_dict(to_dict)` round-trip + `snapshot_hash == hash_inputs(blocks, tools, reserved)`；L55-76 required/current 不被有损压缩；L100/114 预算/拒绝；L297-303 历史 turn 原子选择 + `build_metadata["sources"]` 冻结（赋值 TypeError）；L306-318 工具定义 hash | 影响中：`build_metadata` 新增 `assembly`/identity 子键不破坏冻结（只要元数据构造为不可变结构，`:302-303` 断言按 key 访问）；若 `sources` 元素结构改变需明确向后兼容。 |
| `backend/tests/harness/contracts/test_core_v2_context_provenance.py`（109 行） | L59-76 snapshot 持久化 `source_versions`（`journal_cursor==7`、`to_dict()["source_versions"]==manifest.to_dict()`、round-trip、不同 memory_scope ⇒ hash 不同）；L79-93 `MODEL_STARTED.payload["context_source_versions"]==manifest.to_dict()` 且原文不泄漏；L96-109 manifest 拒绝非法版本 | 影响高（C4）：新增可选键后 `to_dict()` 差异只出现在设置时；若不设置，该测试仍 PASS。需新增"设置 order version 后持久化/恢复核对"测试。 |
| `backend/tests/harness/integration/test_provider_continuation_journal.py`（10 tests） | L210 原子提交 continuation；L238 model_call_id rebinding；L272 只保留最近一条；L376 stale replay 不重复；L402 FK 级联；L425 篡改 payload 失败 | 影响低（无直接排序断言），但 C4/C7 改 manifest/恢复路径必须保持这些 Journal/continuation 原子性与安全断言 PASS。 |
| `backend/tests/harness/acceptance/test_batch08_long_context.py:108`、`backend/tests/harness/integration/test_context_baseline.py:209`、`backend/tests/harness/contracts/test_batch01_contracts.py:83` | 引用 `vertical_slice.json` / manifest fixture；baseline 恢复断言（具体行未逐行读取——以文件为准） | 若 `vertical_slice.json` 或 manifest 形状变化 ⇒ 需同步；baseline 恢复测试是 C7 的直接回归对象。 |
| `backend/tests/harness/context/`（Ctx-P5/P6 套件） | 未逐一读取（未知具体文件/行号） | 压缩/补丁交互回归：C11 需保证压缩不动 zone/identity；Ctx-P6 trace 若加变化类需更新 DTO 测试。 |

### D.4 必须新增的测试（验收资产建议）

1. **稳定追加 fixture（12 次调用）**：复用审计 03 的 series/probe 场景（fragment 在 call 6/9/12 进入；tool exchange 每次增长），断言：相邻 Snapshot 前缀（按 `block_id`/`source_key`+`content_version`）严格包含；`moved_count==0`（排除压缩/撤销调用）。
2. **冻结排序键**：构造规则 A(order=10) 先出现、B(order=5) 后出现（F-APP-04 probe）⇒ B 必须追加到 A 之后且 A 位置不变；同时断言 Repo 不因 build 次数改变顺序（同输入两次 build 相等，且不同输入时前缀不变）。
3. **manifest 顺序版本 round-trip & 恢复**：设置/未设置两种路径；未设置时零贡献者字节不变；设置后 `MODEL_STARTED` 持久化、恢复校验通过；篡改 order version ⇒ `invalid_context_sources`。
4. **summary/compaction 豁免**：摘要投影切换后的 Snapshot 允许前缀重写，但必须带 compaction 元数据/版本且不产生"已发送块移动"误报。
5. **撤销/过期/权限收缩**：旧内容不得继续发送（`CONTRACTS.md:528`、§9 L421），且不被 append 规则阻止（fail-closed 优先）。

### D.5 哈希/兼容性要点

- `snapshot_hash` 由 `ContextBuilder.hash_inputs`（`builder.py:1464-1491`）计算：`hash_policy_version` + ordered messages（role/content/trust/source/assistant_tool_calls/tool_call_id/continuation_ref）+ tool definitions + reserved_output_tokens + 可选 `source_versions`。`build_metadata` **不**参与 hash ⇒ C2 的 `assembly` 诊断键安全；C4 的 manifest 新键经 `source_versions` 参与 hash ⇒ 仅在使用贡献者时改变 hash。
- 哈希策略版本 `context-input-v6` 不应因 CCO-P2 变更（除非 message 序列化语义改变）；若阶段 2 改默认块顺序 ⇒ 不是哈希算法变更，而是 Snapshot 内容变更，需要在 CCO-P1 的轨迹对比中逐项登记，并重签 golden。
- `ContextBlock.to_dict()` 字节兼容是硬约束（`test_context_management_v1.py:276-305`）；任何新增序列化字段都应放进 `build_metadata`/manifest，不要放进 block。

---

## 5. E. 风险与未知点

### E.1 风险（按优先级）

| # | 风险 | 说明/触发路径 | 缓解 |
|---|---|---|---|
| R1 | **崩溃恢复无法精确保证 append-only** | Snapshot 正文不持久化（ADR-0038 决策 13），manifest 只有版本摘要；resume 后只能按版本重算。若重算顺序与崩溃前不同，前缀破坏且无检测 | 二选一：① 契约明确"恢复保证级别"= 版本一致 + 受控失败（不改持久化）；② 新增最小可提交顺序描述（digest + 可重放接受记录），需要 Contract/ADR 修订。不做选择就实现会造成"声称追加但恢复后重排"的隐性违约 |
| R2 | 改默认动态区拼接顺序会改变 provider 可见 prompt | `builder.py:962-972` 顺序是现有黄金/测试的基准（`test_core_v2_reasoning_context.py:101-147`、`test_context_management_v1_slots.py:175-267`），且影响真实任务质量（memory 与 tool 结果的相对位置有语义） | 分阶段：阶段 1 只冻结键/加身份/诊断（不改可见顺序）；阶段 2 作为显式决策+评估（CCO-P1 要求逐项轨迹对比），必要时仅对注册了 append 策略的来源启用 |
| R3 | 预算/压缩与 append 语义冲突 | L2 丢弃可选 history/memory/fragment、L1 snip、L3 collapse 都会让"上一轮存在的块"消失或内容变化；预算变化可能让旧块"重新出现" | 明确不变量只约束"未被预算/压缩处理"的组件；指标区分 moved vs omitted vs rewritten；压缩转换豁免并记录策略版本（§13.3 权衡） |
| R4 | 控制块 tail shift | retrieved 通知随 memory/fragments 有无出现/消失，会移动 run_budget/notes/continuation（`builder.py:522-554,972`）；这是当前 F-APP 未覆盖的位移源 | 把控制块纳入 C3 接受序列（每块仅首次出现时定序、之后位置固定），或明确接受"控制块区可位移"并在验收中排除；需产品/契约决策 |
| R5 | 规则/来源绑定在 Run 内重新解析造成漂移 | 每次贡献重新 `_bind_context_rule`（`kernel.py:1184-1222`），虽然 registry digest 校验保证规则集不变，但同一 source 的重复贡献/通配绑定结果依赖本次 fragment 集合 | C5 冻结首次解析结果；新增 run-scoped 断言；保持 digest 校验 |
| R6 | 新 warning/失败码破坏既有契约测试 | warnings 只允许安全机器码（`contracts/context.py:362-366`），但某些测试可能断言 exact warnings/失败码集合 | 复用既有安全码优先（`context_sources_excluded`/`invalid_context_sources`）；新增码需在契约 §19 登记并搜全测试断言 |
| R7 | 诊断/trace DTO 扩展影响已交付 Ctx-P6 | `ContextTrace` 8 类变化是已交付 DTO（ADR-0038 Ctx-P6、§19 已知事项 18） | 只做增量只读扩展，不改 Journal payload/事件白名单；若必须新增变化类，走契约修订 + 测试同步 |
| R8 | 分阶段实施导致中间状态不一致 | 阶段 1 冻结键但未改拼接 ⇒ 仍有 `:968-970` 位移，验收指标必须分场景，不能宣称"已 append-only" | 阶段 1 交付说明只声称"同 point 内规则块不移动"；阶段 2 完成后再宣称完整 tail-only |
| R9 | 审计文档"9 positions"与代码 8 个枚举不一致 | `09:75`（F-EXT-09）称 9 positions；代码只有 8 个 `InjectionPoint`（`contracts/context.py:82-97`） | 实施前与契约负责人对齐措辞（是否把 mailbox 预留算作第 9 位），避免验收口径不一致；见 E.2 未知 2 |
| R10 | InMemory/内存状态被误当持久顺序 | `session.snapshots`（`engine.py:447,6499`）是进程内存；`_RunSession` 新字段同样内存 | 明确恢复边界（AGENTS.md：不得把 InMemory 状态称为跨进程恢复）；恢复走 Journal 事实 |

### E.2 未知点（明确未确认，需实施前核实）

1. **崩溃恢复保证级别未定**：契约 §14 要求恢复"已接受的上下文贡献"与"动态消息的有效顺序"，但现状只有 session history order digest（`engine.py:7076-7082,7147-7167`）。动态贡献顺序的可恢复载体（新增 durable fact？manifest 顺序摘要？仅受控失败？）需要 Contract/ADR 决策——**未知/待决策**。
2. **"9 positions" 的准确含义**：审计 09 F-EXT-09 与代码 8 枚举不一致；可能是把 `dynamic.append` 的默认 legacy 渲染或 mailbox 预留算作独立位置。**未知**，需与 CCO-P1 作者对齐。
3. **"首次接受"时机定义**：组件是在贡献返回时、进入 Snapshot 时、还是实际发送给 provider 时算"已接受"？若组件被 L2 丢弃后再次出现，是否算新接受（分配新 seq）还是恢复旧位置？影响 C3/C8 设计——**未定**。
4. **`provenance.py`/`index.py` 现有身份与诊断字段**：未逐行读取（文件存在：`backend/src/harness_core/context/provenance.py`、`index.py`）；C2/C9 需要先核对其现有 API，避免重复实现。**未知**。
5. **cache-v3 固定轨迹 fixture/脚本入口**：审计 03 的 probe 逻辑与数据文件位置未确认（`benchmark/cache-v3` 仅从报告推断）；D.4 的 12 次调用 fixture 需要按实际脚本接线。**未知**。
6. **失败码/告警码全量清单**：未逐一核对测试中 exact-warning 断言；新增 `context_append_order_conflict` 等码是否与现有断言冲突需 grep 验证。**未知**。
7. **summary 调用是否使用同一 builder 排序**：摘要 builder 通过 `replace(self._active_context_builder(), ...)`（`engine.py:5261-5275`）构造，其 history/refs 不同；append-only 是否也约束摘要快照未定（通常不应约束）。**部分未知**。
8. **provider 可见字节与 block 顺序的映射**：`ContextSnapshot.blocks` → adapter `messages_from_snapshot`（`builder.py:1493-1507`）→ provider 消息；`STATIC_SYSTEM_BEFORE` 多个 SYSTEM 消息的合并规则在 adapter（`harness_adapters/model/chat_completions.py:828-848`，见 `CONTRACTS.md:537`）；adapter 合并是否可能改变前缀相对顺序需在实现前确认。**未知**。
9. **同 Run 内规则集注册是否可能"同名不同实例"**：`lifecycle_registry_digest` 校验保证 digest 不变，但 digest 是否覆盖 rule 全部字段（point/order/update）未逐行确认（`kernel.py:313-323`；`lifecycle/rules.py` digest 实现未读）。**未知**。
10. **真实并发/子 Run/assist builder**：`build_inference`（`builder.py:433-465`）与 review builder（`engine.py:9276`）是否复用主排序/是否受影响未逐行确认。**未知**。

### E.3 建议验收（实施方）

- 功能：P-APPEND-1/2 固定 fixture 指标；冻结键后 F-APP-04 场景通过。
- 契约：`test_context_management_v1.py`（to_dict 字节兼容）、`test_core_v2_context_provenance.py`（manifest 持久化/恢复）、`test_core_v2_reasoning_context.py`（顺序/hash）、`test_batch08_snapshot.py`（确定性/round-trip/冻结元数据）全 PASS 或按 D.3 明确更新。
- 安全：撤销/过期/权限收缩场景 fail-closed；`invalid_context_sources` 恢复路径；不新增原始内容泄漏（`MODEL_STARTED` payload 仍不含正文）。
- 架构：`backend/src/harness_core` 依赖方向不变（不引入 adapters/Web/ORM/SDK）；`AGENTS.md` 的 uv 门禁 + Ruff/mypy/pytest（本次只读调查未运行，记 NOT RUN）。

---

## 附录：本次调查读取/核对的文件（行号均指当前工作树）

- `backend/src/harness_core/context/builder.py`（1-1627 相关区段：60-164、455-559、780-984、1358-1412、1464-1524）
- `backend/src/harness_core/contracts/context.py`（1-470、650-1052、1055-1828 相关区段）
- `backend/src/harness_core/lifecycle/kernel.py`（130-558、572-713、1184-1222）
- `backend/src/harness_core/lifecycle/registry.py`（全文 1-469）
- `backend/src/harness_core/runtime/engine.py`（相关区段：410-514、556-764、956-1026、2076-2225、3363-3494、5036-5108、5240-5495、6032-6208、6209-6376、6377-6674、6755-7213、9276、10213-10295）
- `backend/src/harness_core/context/trace.py`（49、236）
- `backend/src/harness_core/context/projection.py`（405-474 `model_started`）
- `backend/src/harness_core/runtime/recovery.py`（101-147）
- `docs/contracts/context-management-v1.md`（§6/§9/§10/§13/§14/§19 相关行）
- 根 `CONTRACTS.md`（§7.12 L452-469、§8.4 L523-541）
- `ARCHITECTURE.md`（§六 L550-573；模块行 L79、L388-390 见上下文摘要）
- `docs/adr/ADR-0038.md`（决策 2-13、Ctx-P2…P7 补记）
- 审计：`docs/audits/context-cache-optimization/03-dynamic-append-audit.md`、`09-extension-compatibility.md`、`10-findings-and-priorities.md`、`11-proposed-implementation-plan.md`
- 测试/夹具：`backend/tests/harness/context/test_context_management_v1_slots.py`、`backend/tests/harness/lifecycle/test_context_contributor.py`、`backend/tests/harness/contracts/test_context_management_v1.py`、`test_core_v2_context_provenance.py`、`test_batch08_snapshot.py`、`backend/tests/harness/acceptance/test_core_v2_reasoning_context.py`、`backend/tests/harness/integration/test_provider_continuation_journal.py`、`backend/tests/harness/fixtures/contracts/{vertical_slice.json,context_source_manifest_w9.json}`

> 未读取/未核对项已在 §E 列出；本文档不包含任何推测行号，所有行号来自实际读取或 grep 输出。若后续源码变动，行号需重新核对。
