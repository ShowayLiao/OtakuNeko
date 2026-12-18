# CCO-R1 独立复核｜2026-12-14

**结论为部分通过。** Memory 更新与删除、必需原文保护、Profile 裁剪降级已复现修复。连续增长、预算裁剪后的投影声明、恢复证据完整性仍有反例。建议在 R1 内收尾，再开展 R2。只做复核，未修改生产代码、历史报告及基线。

依据为 `docs/superpowers/plans/2026-12-13-context-cache-cco-r1.md`、`docs/reports/Context-Cache-Optimization-CCO-R1.md`、ADR-0047 和 `docs/contracts/context-management-v1.md` §20。HEAD 为 bde3333，包含未提交实现。下列代码路径以 backend 为根。

## 已确认的改善

| 对照 | R1 前 | R1 当前 |
| --- | --- | --- |
| 未来有效期内更新、删除后，旧记忆进入第二次请求 | 2/2 | 0/2 |
| 有效期内两次主调用的独立查询 | 1 | 2 |
| 无有效期的更新、删除，内部恢复校验 | 均拒绝 | 均通过 |
| 已压缩后转为必需的 user / assistant 原文 | 149 / 154 字符的占位符 | 412 / 417 字符的原文 |
| Profile 将 6 条历史裁到 4 条 | 错误采用 6 条投影 | 4 条可见，旧投影丢弃 |
| 1,500 窗口，连续增长最新轮引用入选 | 0/8 | 4/8，未达到对照 8/8 |
| 同一增长夹具的压缩动作 | 1 | 5，无携带对照为 9 |

## 仍需修复的三项

### 1. 连续增长时每隔一轮漏掉最新历史

`.artifacts/cco-r1/latest_check.py` 第 19–21 行先用第 n 轮历史生成快照，再把它传给同一轮历史。由此得到的 8/8 衡量相同历史重复构建。原任务要求将第 n−1 轮结果传给第 n 轮。

```python
from tests.harness.context import test_context_management_v1_compaction as c
for carry in (False, True):
    prev, hits, actions = None, [], 0
    for n in range(2, 11):
        snap = c._build(1500, history=c._history(n, 400),
                        previous_snapshot=prev if carry else None)
        actions += len(snap.build_metadata.get("compaction", {}).get("actions", []))
        if n > 2:
            refs = {b.source.ref_id for b in snap.blocks}
            hits.append({f"history-{n-1}:user", f"history-{n-1}:assistant"} <= refs)
        prev = snap
    print(carry, hits, actions)
```

带快照的第 3、5、7、9 轮缺最新引用。4 次入选也只代表 snip 占位符可见。两组块正文累计均为 2,943 字节。检查 `src/harness_core/context/builder.py` 第 402–413、1489–1527、1703–1715 行。最新轮先进入待缩短队列，旧块已缩短的表示先占据空间，下一步又因只准携带一跳而重新构建。应让新轮可行的缩短表示先于冲突的旧块参与选择。保留同历史复用测试，另加上述增长回归与必要事实正文断言。

### 2. Builder 预算排除后清单仍保留完整投影

使用原 HTML 中 `probes` 的会话构造代码，改为默认 `make_context()`，不设置 Profile 上限。每次新建 `make_runtime(model=FakeModelB(), context_limit=limit)`，向 SessionContextProjection 提交 `_history(5,400)` 生成的 10 条有序历史，传入投影和消息。三组均成功。

| 窗口 | 快照中历史块 | excluded_refs | 清单 served_refs |
| --- | ---: | ---: | ---: |
| 1,500 | 0 | 10 | 10 |
| 2,500 | 2 | 8 | 10 |
| 4,096 | 4 | 6 | 10 |

三次均只有 context_sources_excluded，未丢弃原投影。此处比较的是 served_refs 与已排除引用，未将原历史游标误作发送量。根据 ADR-0047 决策 6，检查 `runtime/engine.py` 第 6385–6393 行和 `context/builder.py` 第 757–771 行，构建计划完成后还需确认纯历史覆盖是否仍成立。丢弃时同步检查快照、Journal 和发布路径。未观察到额外历史正文被发送。

另查 `src/harness_application/sessions/service.py` 第 2786、2792、2836、2842、2950 行。已加入 SUCCEEDED 检查，但两条路径仍先发布投影，再调用 _commit_assistant_turn。报告声称的提交顺序需澄清，补助手消息提交中断时的断言。

### 3. 合法更新可恢复，但不完整证据仍可能通过内部恢复校验

以 `test_context_refresh_policy.py` 的 FakeModelA 和稳定 Memory 生成两次 model.started，在内存副本上做负向测试，不改原始事件。对第二条构造只保留 revision 的紧凑清单，移除 accepted_facts、timeline_policy_version 并设置 accepted_fact_count。

- 正常计数为 2，改为 99 后内部恢复仍接受 2 条。
- 同时移除 revision 及其序号后，内部恢复仍成功，只留下第一步的 1 条事实。
- 另一份副本保留完整清单，移除 revision 和序号，仅改同身份同版本的内容摘要，内部校验仍接受。

`src/harness_core/runtime/engine.py` 第 7281–7289 行只在有 append delta 时检查计数，第 7294–7325 行的兼容分支只比较身份顺序。应严格区分旧版和新版证据，重放后核对数量与版本，不允许缺失证据静默回退。以上为内部校验的故障注入，不证明正常写入会损坏或真实进程恢复已失败。仍需经公开恢复入口测试中断、继续和工具副作用次数。

## 数值与验证边界

- 在 backend 确认目录，临时 uv 缓存、离线模式下 `uv sync --locked` 和 `uv run --locked python` 的 .venv 校验退出码均 0。沿用上一轮本地 Windows 管道适配脚本 `.artifacts/cco-audit-1213-88660/pipe.py` 运行异步测试和离线基准。未改应用代码。
- 任务书 G1–G4 合并定向运行。首次临时目录缺父目录导致 10 个 setup 错误，目录就绪后完整重跑 142 passed，退出码 0。核对 `.artifacts/cco-r1/gate-final2.log` 中 2,232 passed、4 skipped 及 overall PASS，本次未重跑整个统一门禁。独立运行 `uv run --locked python -m mypy src` 返回 1，9 文件共 25 错误。
- cache-v3 full 离线复跑退出码 0，24/24 样本通过。输出位于 `.artifacts/cco-review-r1-8ff399bf-4457-4e45-a445-74b29f1eb3f7/full/20261214T051102Z-ae972ed1/cache-v3/`。P1、R1 报告所用结果与本次复跑按七字段配对，110 次正式调用全部归一化视图、请求摘要和状态一致。组件 283,849 B，输入估算 70,719 单位，均未下降。LONG-01、LONG-02 仅首条消息相同分别为 28/29、20/23。
- 30 轮累计分词仍为 870 次，100 轮为 9,900 次，属于后续 R3。88.25% 为脚本模拟，真实缓存、首 token 延迟与费用未测。
