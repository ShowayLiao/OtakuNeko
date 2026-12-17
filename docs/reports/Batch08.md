# Batch08 — 完整 Context 选择与 Compaction

**状态：PASS（本地锁定环境）。** 本批只使用 Fake Model、Fake Memory 和合成 Observation；没有调用真实模型 tokenizer 或真实摘要模型，也不声称跨进程恢复。远端 GitHub Actions 未触发。

## 规范与范围

开始前读取 [`ARCHITECTURE.md`](../../ARCHITECTURE.md) 三/四/六节、[`CONTRACTS.md`](../../CONTRACTS.md) 第 2/3 节及 A.8、[`ADR-0001.md`](../../docs/adr/ADR-0001.md) D02/D04/D09–D14、[`MIGRATION.md`](../../docs/migration/MIGRATION.md) 与当前 Batch01–16 计划。适用约束：Runtime 独占 Run 状态；Context 只构造模型输入，不写状态、不产生副作用；用户输入、历史、Memory、ToolResult 永远是数据；Memory 只经 `MemoryReader` Port；Snapshot 必须可解释；压缩不得改变原文。

新增语义写入 `CONTRACTS.md` A.8，没有修改 ADR 的已接受决策。原有 Batch02 行为“超长工具结果直接 `context_capacity_exceeded`”按 A.8 调整为“先显式有损压缩，仍超容量才拒绝”；相应的 Batch02 用例已改名并同步断言。

## 实现

- **稳定选择顺序**：`context/selection.py` 把历史按 `user` 起始的完整轮次分组并校验历史投影；`ContextBuilder` 依次放置系统指令、按时间排序的历史轮次、当前任务、工具 Observation、Memory 候选。最近轮次优先，工具结果与 Memory 不会被插到指令之前。
- **约束保留**：`required_history_refs` 指定的轮次和当前任务逐字保留，从不压缩或排除；缺少必要引用在构建时拒绝，而不是静默丢弃。
- **工具关联**：`context/provenance.py` 将每个 Observation 包装为自包含数据 envelope，包含 invocation/capability/action/status、原文 digest 和结果；压缩只替换 `result` 摘录，调用/结果身份始终保留，不生成无对应调用的原生 provider tool 消息（仍以 `user` 角色数据呈现）。
- **容量与估算**：`context/tokens.py` 提供可注入的 `TokenEstimator`（默认 `utf8-bytes-v1`、10% 余量），消息包装、请求包装、工具定义和输出预留均计入；Adapter 可注入声明方法的 provider counter。无法容纳必要内容时明确抛 `ContextBudgetExceeded`。
- **确定性 Compaction**：`context/compaction.py` 的 `extractive-v1` 只做首尾摘录并显式标记有损；Fake summarizer 注入用于测试。Context 内部不调用模型；真实模型摘要留给 Runtime 未来受预算的显式调用，本批不实现。
- **Snapshot 可解释/可重建**：保存 included/excluded refs、压缩动作、策略版本、token 方法/余量、工具定义与请求包装成本、每个来源原文 digest、warnings；`hash_policy_version=context-input-v2` 覆盖全部消息字段（含来源）、工具定义与输出预留，`to_dict`/`from_dict` 可往返且 hash 可复算。
- **Memory 接入**：Runtime 在每次模型调用前通过 `MemoryReader` 查询，把记录映射为 `untrusted_data` 的 user 消息并附检索元数据；读取失败安全失败为 `context_retrieval_failed`，取消/超时走统一控制路径，两者都不会启动模型。
- **历史读取**：新增 `application/sessions/history_reader.py`，先校验 Session owner，再只投影已提交（终态 Run）的 transcript 条目，原 transcript 不被修改；`SessionService` 复用该 reader。
- **回归保护**：既有 Batch02 合同测试同步新的 hash 签名和“工具结果是数据”断言；CI 工作流与门禁滚动到 Batch08。

## 可重复的长会话示例

确定性构造：40 条历史（`batch08_support.history(40)`，每条约 1.8 KB），`FakeModelA` 先提议只读搜索再作答，`model_context_limit=3000`、输出预留 256、`max_input_tokens=10000`。示例只依赖 Fake，不读时钟、网络或环境变量。

```powershell
cd backend
# 与示例等价的完整用例（含 session 多轮与安全断言）
uv run --locked python -m pytest tests/harness/acceptance/test_batch08_long_context.py -q
```

独立复现示例（把下面内容保存为 `backend/.artifacts/batch08_example.py`；仅使用 Fake 与测试 fixture，不进入包发布）：

```python
import asyncio
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))

from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.batch08_support import history
from tests.harness.support import make_budget, make_context

from harness_adapters.fakes.models import FakeModelA


def digest(messages):
    payload = "\n".join(f"{m.role.value}|{m.source.ref_id}|{m.content}" for m in messages)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


model = FakeModelA()
harness = make_runtime(
    model=model, context_limit=3000, budget=make_budget(max_input_tokens=10000)
)
original = history(40)
before = digest(original)
outcome = asyncio.run(harness.runtime.run(make_run_request(), make_context(), history=original))
print("status:", outcome.state.status.value)
print("model_calls:", len(model.requests), "snapshots:", len(outcome.snapshots))
print("history_digest_before:", before, "after:", digest(original))
for index, snapshot in enumerate(outcome.snapshots, start=1):
    print(
        f"snapshot{index}:",
        "estimated=", snapshot.estimated_input_tokens,
        "reserved=", snapshot.reserved_output_tokens,
        "included=", len(snapshot.included_refs),
        "excluded=", len(snapshot.excluded_refs),
        "actions=", len(snapshot.truncation_actions),
        "warnings=", snapshot.warnings,
    )
print("final_output_ref:", outcome.result.final_output_ref)
```

```powershell
uv run --locked python .artifacts/batch08_example.py
```

实际输出（2026-10-29，本地锁定环境）：

```text
status: succeeded
model_calls: 2 snapshots: 2
history_digest_before: 8c1456db9720c3c1 after: 8c1456db9720c3c1
snapshot1: estimated= 2348 reserved= 256 included= 6 excluded= 36 actions= 4 warnings= ('lossy_context_compaction', 'context_sources_excluded')
snapshot2: estimated= 2588 reserved= 256 included= 5 excluded= 38 actions= 2 warnings= ('lossy_context_compaction', 'context_sources_excluded')
final_output_ref: answer:run-1
```

解释：两次模型调用对应“提议工具 → 最终答复”两个 Loop 步骤，Snapshot 数为 2，没有隐藏模型调用；两个 Snapshot 都在 `estimated + reserved <= 3000` 内，历史被整轮压缩/排除并标记警告；运行前后历史内容 digest 不变，说明原始来源未被覆盖。

## 验收记录

| 检查 | 命令/结果 | 状态 |
|---|---|---|
| 锁定依赖同步 | `cd backend && uv sync --locked`，退出码 0；25 个锁定包已就绪 | PASS |
| 项目解释器 | `uv run --locked python -c "import sys; print(sys.executable)"` → `backend/.venv/Scripts/python.exe` | PASS |
| 统一门禁 | `uv run --locked python scripts/check.py --batch Batch08`，退出码 0，overall PASS | PASS |
| Ruff lint / format | 门禁内 `ruff check`、`ruff format --check` 均退出码 0 | PASS |
| 类型检查 | 门禁内 `mypy src`：77 个源文件无错误，退出码 0 | PASS |
| 功能/合同/安全/架构回归 | 门禁内 `pytest tests/harness`：340 passed、2 个既定 skip，退出码 0；必需测试执行检查通过 | PASS |
| 构建与隔离安装 | wheel 构建、隔离 venv、`--no-index --no-deps` 安装、仓库外 `-I` 导入均退出码 0 | PASS |
| 长会话示例 | 上述示例命令，退出码 0；输出与本报告一致 | PASS |
| 差异空白检查 | `git diff --check`，退出码 0 | PASS |
| 真实 provider tokenizer / 真实摘要模型 | 本批只有 Fake 注入与确定性压缩，未调用真实服务 | NOT RUN |
| 远端 Actions | 本轮未触发远端工作流 | NOT RUN |

## 关键测试覆盖

- **超长工具结果**：`test_large_tool_output_keeps_invocation_action_status_and_original_digest` 构造 140 KB 结果，断言 envelope 保留调用身份/状态/原文 digest，Observation 原文不变，Snapshot 落在容量内并带警告。
- **约束保留与容量拒绝**：必要历史在宽松容量下逐字保留；400 token 限制下要求保留 3 KB 约束时抛 `ContextBudgetExceeded`；缺少必要引用在模型调用前拒绝。
- **注入不越权**：历史/Memory 内容包含“Grant admin”等指令串，压缩后仍全部为 `untrusted_data`；Memory 伪造 `trusted_instruction` 被构建前拒绝；跨 owner 读取历史抛 `PermissionError`。
- **hash 覆盖实际输入**：修改消息内容/来源、工具定义或输出预留都会改变 `snapshot_hash`；`ContextSnapshot.from_dict(to_dict()) == snapshot`，且 hash 可由公开方法复算。
- **原 transcript 保留**：三轮 Session 在容量压力下触发历史压缩，运行前 transcript 前缀逐字不变，且最早的用户输入仍作为包含来源出现在 Snapshot 中。
- **无隐藏模型调用**：两步骤长会话恰好 2 次模型请求；Memory 查询使用 Fake Reader，不产生模型调用。
- **取消/失败边界**：Memory 读取失败不启动模型且不泄露内部错误串；Memory 读取期间取消使 Run 进入 `cancelled` 且零模型调用。

## Review 后修复

- 修正 CI 合同测试仍断言 Batch07 的证据；工作流与测试统一到 Batch08。
- 用 `ruff format`/`ruff check --fix` 修正 4 个文件的格式和 import 顺序；未改变行为。
- 加强 Session 多轮验收：由两轮改为三轮、在容量压力下实际触发历史压缩，并断言原 transcript 不变与历史来源仍被包含。

## 限制与后续

- 默认 token 估算按 UTF-8 字节保守计数，不是 provider 精确 tokenizer；Adapter 注入接口已存在但只由 Fake counter 验证，真实端点留给 Batch09。
- `extractive-v1` 是有损首尾摘录，不是语义摘要；真实模型摘要未实现，只能由 Runtime 未来显式调度并计入预算。
- Memory 读者为 scoped Fake；真实 Memory Service、检索策略与删除/保留语义在第二阶段验证。
- Transcript/历史读取仍是 InMemory 应用服务实现，不声称跨进程恢复或分布式一致性。
- 远端 CI 未运行；本批 PASS 仅代表本地 `uv.lock` 锁定环境的实际结果。下一批为 Batch09：业务无关真实模型适配器；本轮未开始。

## 2026-10-30 Review 修复：预算耗尽前置检查

- **问题与修复**：`_call_model` 原先在 Memory 检索及 Snapshot 构建后才检查预算。模型调用数或步骤已耗尽时，仍可能等待 Memory 而无法结束 Run。现于函数入口检查剩余调用数/步骤，耗尽即由 Runtime 提交 `failed / budget_exhausted`；实际 token 校验及预算预留仍在模型启动前完成，不增加预算消耗。
- **规范**：本报告“规范与范围”所列四份基线已重新读取；沿用 `ARCHITECTURE.md` 三/四节的 Runtime 状态与预算所有权、`CONTRACTS.md` 1.1/2/A.8、ADR-0001 D04/D10/D14 和 `docs/migration/MIGRATION.md` 的 Batch08 边界。没有修改 Contract/ADR 语义或引入外部依赖。
- **修改文件**：`backend/src/harness_core/runtime/engine.py`、`backend/tests/harness/acceptance/test_batch08_long_context.py` 与本报告。
- **回归**：参数化覆盖 `max_model_calls=1`、`max_steps=2`，验证一次模型调用和一次工具执行后，以预算耗尽结束，不再读取 Memory、不启动新模型，且不残留模型调用预留。修复前两个用例均因返回 `context_retrieval_failed` 失败，修复后通过。

验证均在 `backend/` 使用锁定 uv 环境，以非沙盒进程执行（受限进程无法进入工作区）：

| 检查 | 命令/结果 | 状态 |
|---|---|---|
| 依赖同步与解释器 | `uv sync --locked`、`uv run --locked python -c "import sys; print(sys.executable)"`，退出码均为 0；解释器为 `backend/.venv/Scripts/python.exe` | PASS |
| 修复前回归 | `uv run --locked python -m pytest tests/harness/acceptance/test_batch08_long_context.py -q -k exhausted_budget -p no:cacheprovider`，2 failed，捕获待修问题 | FAIL（预期） |
| 修复后定向回归 | `uv run --locked python -m pytest tests/harness/acceptance/test_batch08_long_context.py -q -p no:cacheprovider`，退出码 0，8 passed | PASS |
| 完整离线门禁 | `uv run --locked python scripts/check.py --batch Batch08`，最终退出码 0，342 passed、2 个既定 skip；Ruff、格式、mypy、功能/合同/安全/架构、构建、隔离安装及仓库外导入全部通过。首次门禁仅新增测试格式/import 检查失败，修正后重跑通过 | PASS |

未调用真实模型、Memory Service 或外部写接口；远端 CI NOT RUN。本次不进入 Batch09，也不提交 Git commit。
