# 审计 04：Ctx-P1（Context Management 契约类型骨架）独立复核

- 审计对象：task-4「Ctx-P1 契约类型骨架」产物与实现报告 `docs/reports/Context-Management-Contract-Ctx-P1.md`
- 审计依据：`AGENTS.md`（验证规则、不 commit）、`docs/adr/ADR-0038-context-management-contract-v1.md` 决策 3/5/8/17/18、`docs/superpowers/plans/2026-12-09-context-management-v1.md` §3/§10、`docs/contracts/context-management-v1.md` §2.1/§6/§9/§19
- 工作树：HEAD `bde3333`（未提交工作树改动）
- 审计日期：2026-12-09
- 审计性质：只读复核 + 独立实测；未修改任何实现文件、未改 `check.py`、未提交 commit
- **结论摘要：PASS，建议接受 Ctx-P1。** 无阻塞缺陷。契约类型与 ADR-0038 冻结集合完全一致；新旧 `ContextBlock.to_dict` 规范化字节级一致、旧字典 `from_dict` 兼容、既有 Snapshot/Manifest/hash 输出不变；新增 44 个用例覆盖主要断言；`batches.json` 追加合法且 `check.py --batch Ctx-P1` 在审计环境全部 11 阶段 PASS（含 clean-install）。实现报告实测数据可复现、无伪报 PASS；存在 6 处报告文档笔误/陈旧计数与 1 处环境阻塞（plain pytest 目录 ACL），均非阻塞。

---

## 0. 复核范围与方法

### 0.1 已读文件

| 类别 | 文件 |
|---|---|
| 规则 | `AGENTS.md`（Batch 验证规则、Python 仅用 backend uv 环境、不 commit） |
| ADR | `docs/adr/ADR-0038-context-management-contract-v1.md` 决策 3、5、8、17、18 |
| 计划 | `docs/superpowers/plans/2026-12-09-context-management-v1.md` §3（38–48 行）、§10（97–112 行） |
| 契约 | `docs/contracts/context-management-v1.md` §1–§10、§19（798–853 行） |
| 实现 | `git diff --stat` 全文；`git diff -- backend/.../context.py .../__init__.py .../batches.json` |
| 测试 | `backend/tests/harness/contracts/test_context_management_v1.py`（381 行，20 函数，44 用例） |
| 报告 | `docs/reports/Context-Management-Contract-Ctx-P1.md`（137 行） |
| 周边 | `backend/scripts/check.py`（1–360 行）、`backend/scripts/batches.json`、`backend/src/harness_core/context/builder.py`（810–880 行）、`tests/harness/architecture/test_extension_boundaries.py`、`tests/harness/contracts/test_batch01_contracts.py`、`.gitignore` |

### 0.2 工作树状态（审计前后一致）

`git -C . diff --stat`：

```
 backend/scripts/batches.json                   |  16 ++
 backend/src/harness_core/contracts/__init__.py |  12 ++
 backend/src/harness_core/contracts/context.py  | 255 +++++++++++++++++++++++++
 3 files changed, 283 insertions(+)
```

`git status --porcelain` 仅有上述 3 个已改动文件与预期新增（新测试、ADR-0038、契约、计划、实现报告、审计目录、`how-claude-code-works/`）。`diff` 无删除行（255 行 context.py 全部为新增，`to_dict` 既有实现未被删改）。审计未触碰上述实现文件。

### 0.3 独立验证方法

1. 在 `backend/` 用仓库锁定环境（`uv run --locked`）逐条执行任务书 F 的命令并记录真实退出码；
2. 独立 HEAD 对比探针：把 `git show bde3333:backend/src/harness_core/contracts/context.py` 等文件加载为 `head_harness_core` 包，与工作树 `harness_core` 并排比较 `ContextBlock`/`ContextSourceRule`/`ContextSourceManifest`/`ContextBuildRequest`/`ContextSnapshot` 的序列化与导出面；
3. 用 Python 解析 `batches.json` 与 `.artifacts/junit/Ctx-P1.xml` 验证字段/路径/跳过项；
4. 逐行核对实现报告中的命令、退出码、计数与结论。

### 0.4 环境声明

- `backend/.venv/Scripts/python.exe`，Python 3.13.5（Anaconda packaged）。
- Windows；本审计机非受限沙箱。`$env:UV_CACHE_DIR=backend/.uv-cache`：`uv sync --locked` exit 0。
- **环境阻塞（预先声明）**：`backend/pytest-of-<USER>` 与 `backend/.pytest_cache` 存在既有 ACL 损坏（先前受限沙箱遗留，`icacls` 修复亦 Access denied），导致 task 书 F 的 plain 组合 pytest 命令以 `PermissionError: [WinError 5]` 失败。改用 `TEMP=backend/.artifacts/audit-ctxp1-temp -p no:cacheprovider --basetemp=.artifacts/audit-ctxp1-basetemp` 后精确复现报告结果。详见 §6 与 §10 问题 N1。

---

## 1. 逐项结论表

| 项 | 内容 | 结论 | 关键证据 |
|---|---|---|---|
| A | 契约一致性（枚举/规则/来源类型/MAILBOX/保留标注） | **PASS** | context.py:47–277、60–70、73–134、704–838、937–939；`__init__.py:49–62,234–264` |
| B | 零行为变更（默认 None/不进 to_dict/旧字典兼容/无删除行/无隐藏行为变化） | **PASS** | context.py:768–784 未改；独立 HEAD 对比字节一致；builder.py:815–879；全库无 `hash(` 调用；dataclasses.fields 消费者不含 ContextBlock |
| C | 测试质量（真断言/非法输入/字节级不变） | **PASS**（含 5 项非阻塞建议） | test_context_management_v1.py:163–376；44 passed（exit 0） |
| D | batches.json（末尾/字段格式/文件存在/测试可解析） | **PASS** | batches.json 末条全量解析；required_files 8/8 存在；check.py「required tests executed」PASS |
| E | 报告真实性（命令/退出码/环境阻塞标注） | **PASS**（6 处文档笔误，非阻塞） | 逐条复算见 §7；clean-install 归因环境正确 |
| F | 亲自运行（pytest / ruff / mypy / check.py） | **PASS**（plain pytest 为环境阻塞，workaround 复现） | §6 命令表：全部预期命令 PASS，退出码已记录 |
| G | 额外回归（acceptance + security） | **PASS** | 340 passed in 27.13s，exit 0 |

---

## 2. A. 契约一致性（PASS）

### 2.1 与 ADR-0038 冻结集合的逐值比对

| 契约项 | 实现（file:line） | 结果 |
|---|---|---|
| `ContextZone`：3 值 | context.py:73–78：`static` / `semi_static` / `dynamic`（docstring 明确「三区域是组织逻辑，不强制模型协议结构（ADR-0038 D2）」） | PASS；测试断言集合+长度（test:90–142） |
| `InjectionPoint`：8 值冻结 | context.py:81–96：`static.system.before`、`static.system.after`、`static.tools.extensions`、`semi_static.before_history`、`semi_static.after_history`、`dynamic.before_user_input`、`dynamic.after_user_input`、`dynamic.append`；docstring 明确「位置是内部元数据，不发送给模型」（:82） | **PASS**：与 ADR-0038 决策 2 / 契约 §6 完全一致，无多无少；`zone` property 用 `partition(".")[0]` 映射（93–96）；非法值由 `StrEnum` 构造抛 `ValueError` 拒绝 |
| `ContextLifecycleScope`：6 值 | context.py:99–107 | PASS（与契约 §9 一致） |
| `ContextUpdatePolicy`：5 值 | context.py:110–117（frozen/append/supersede/replace/remove） | PASS |
| `ContextSemanticType`：12 值含 `mailbox` | context.py:120–134（末尾 132 `MAILBOX = "mailbox"`） | PASS；测试精确断言 12 值集合（test:145–160） |
| `ContextSourceRule` | context.py:167–277 | PASS（详见 2.2） |
| `SourceKind.MAILBOX` | context.py:60–70，`MAILBOX = "mailbox"` 追加于原 9 值之后 | PASS；仅预留、无消费者（全库 grep：仅 context.py:70/132 与新测试） |
| `ContextBuildRequest` 保留标注 | context.py:938–939（class + docstring「保留契约：接线方式在 Ctx-P3 裁决（直接调用或经注册表），暂不删除。」） | PASS；测试 test:379–381 断言标注存在 |
| `ContextBlock` 新字段默认值 | context.py:717–724（`block_id/content_version/semantic_type/zone/injection_point/lifecycle/update_policy`，全部 `= None` 且 kw_only） | PASS |

### 2.2 `ContextSourceRule` 细项（全部 PASS）

- `@dataclass(frozen=True, slots=True, kw_only=True)`（context.py:167）。
- 字段与默认值（176–185）：`source_id`、`semantic_type` 必填；`injection_point=InjectionPoint.DYNAMIC_APPEND`、`order=0`、`lifecycle=ContextLifecycleScope.SESSION`、`update_policy=ContextUpdatePolicy.APPEND`、`authority=TrustLabel.UNTRUSTED_DATA`、`trigger="always"`、`compression_policy="default"`、`schema_version=CURRENT_SCHEMA_VERSION`。
- 身份校验（187–209）：`require_supported_version(schema_version)`；`_require_safe_identifier(source_id)`（正则 `^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$`，137–139）；`semantic_type/injection_point/lifecycle/update_policy/authority` 依次 `isinstance` 校验（190–199，未知值/字符串拒绝）。
- **不得提权**（200–206）：仅当 `semantic_type is ContextSemanticType.INSTRUCTION` 时允许 `authority is TrustLabel.TRUSTED_INSTRUCTION`，否则抛 `ContractValidationError`；测试含 `semantic_type=USER_INPUT + authority=trusted_instruction` 与字符串 authority 两例（test:229–241）。
- `order` 界：`require_int(order, "order", minimum=0, maximum=MAX_CONTEXT_SOURCE_ORDER)`（207；常量 141，值 1000，`require_int` 拒绝 bool）；测试覆盖 -1/1001/True（test:207–226）。
- `trigger`/`compression_policy` 仅允许安全代码格式（152–156）；`to_dict` 固定键序（211–223），`from_dict` 白名单 10 键、`reject_unknown_fields`、枚举非法值拒绝（225–277）。
- 测试额外断言：`to_dict` 键序、默认值省略、from_dict 回环（test:163–174、244–260）。

### 2.3 未发现的问题

- 无「未知注入位置被静默接受」路径：所有解析入口（`InjectionPoint(str)`/`_parse_optional_enum`）均抛错。
- `authority` 只接受既有 `TrustLabel`（CONTRACTS 既有 3 值），未新造权限标签；`TrustLabel` 定义未改（context.py:47–50）。
- `ContextSourceRule` 未加入 `CONTRACT_TYPES`（`__init__.py:152–189` 显式映射），与既有 `ContextBlock` 处理一致，不改变 fixture 契约表；`test_batch01_contracts.py:134` 的集合相等断言因此不受影响（实测 PASS）。

---

## 3. B. 零行为变更（PASS）

### 3.1 独立证据（不依赖实现报告）

1. **`to_dict` 代码零改动**：`git diff` 中 context.py 全部为插入行（无 `-` 行）；工作树 `ContextBlock.to_dict`（context.py:768–784）仍只输出旧字段（`schema_version/role/content/trust/source/token_estimate` + exchange 字段 + 非空时 `parts`），7 个新字段不参与。
2. **独立 HEAD 对比探针 PASS**（`git show bde3333:.../contracts/context.py` 加载为 `head_harness_core` 整包，与工作树并排）：
   - 旧 block、新 block、新 block+7 个元数据三者的 `to_dict` 规范化 JSON **完全字节一致**：
     `{"content":"hello","role":"user","schema_version":"1.0","source":{"kind":"user_input","ref_id":"input-1","schema_version":"1.0"},"token_estimate":3,"trust":"untrusted_data"}`
     （含 `sort_keys=True` 与不排序两种比较）。
   - 旧字典 `from_dict → to_dict` 在新旧代码均字节回环；
   - 旧字段相对顺序保持：`[role, content, trust, source, token_estimate, assistant_tool_calls, tool_call_id, continuation_ref, parts, schema_version]`；
   - 新增 7 个 dataclass 字段恰好插在 `schema_version` 之前，且均为 kw_only，旧位置参数调用不受影响；
   - `SourceKind` 旧 9 值不变，`mailbox` 仅追加末尾（旧枚举成员值/顺序不受影响）；
   - `ContextSourceManifest`、`ContextBuildRequest`、`ContextSnapshot` 的 dataclass 字段集合与 HEAD 完全相同。
3. **hash 链不受影响**：`context/builder.py:815–845` 的 `hash_inputs` 从 block 旧字段重建 `ContextMessage` 再 `digest_json`；`builder.py:847–861` 的 `messages_from_snapshot` 只读旧字段；生产代码唯一构造点 `builder.py:863–879` 只用旧字段 kwargs；全 `harness_core` 无 `hash(` 调用（grep 无结果）。`ContextSnapshot` hash/serialization 输出不变（§19 已知事项 2 满足）。
4. **无隐藏行为变化**：`dataclasses.fields` 消费者仅 `tests/harness/architecture/test_extension_boundaries.py:83–89`，对象不含 `ContextBlock`；新增 `__post_init__` 校验仅在 7 字段非 None 时触发，旧构造路径全部为 None，不产生新错误分支。
5. **旧字典兼容**：`ContextBlock.from_dict`（context.py:787–838）白名单由旧 10 键扩展为 17 键（10 旧 + 7 新，含 `block_id/content_version/semantic_type/zone/injection_point/lifecycle/update_policy`），旧字典缺省字段取 `None`，`to_dict` 仍等价原字典；测试 test:263–273 断言。

### 3.2 边界与残留风险（非阻塞）

- 若调用方传入非法 `role`/`trust`/`source.kind` 等既有枚举值，仍按原逻辑拒绝（行为未变）。
- `ContextBlock` 未提供 `__eq__/__hash__` 变更（未改动 dataclass 装饰器），新字段参与 dataclass 生成的 `__eq__`——由于新字段默认 None，旧构造的相等语义不变；本批无依赖旧对象与新对象相等的代码路径，实测全量 pytest（1850 passed / 4 skipped，见 §6）未暴露问题。**结论：不构成行为变化。**

---

## 4. C. 测试质量（PASS）

新增 `backend/tests/harness/contracts/test_context_management_v1.py`：381 行、20 个测试函数、44 个用例，`44 passed`（exit 0）。

覆盖矩阵：

| 断言目标 | 位置 | 评价 |
|---|---|---|
| 8 冻结注入位置集合+长度+zone 映射（8 参数） | test:90–142 | 强：`{p.value for p in InjectionPoint}` 集合相等 + `len(...)==8` |
| 3 Zone / 6 Lifecycle / 5 UpdatePolicy / 12 SemanticType（含 mailbox） | test:108–160 | 强：精确集合相等 |
| 规则默认值（9 项最小权限默认）；from_dict 省略键取默认并回环 | test:163–174、244–260 | 强 |
| 仅 INSTRUCTION 可 TRUSTED_INSTRUCTION（2 例，含字符串 authority） | test:177–189、229–241 | 强 |
| 非法输入：空 data、空/空白/含空格 source_id、未知 semantic_type（5 参数，`from_dict` 路径） | test:192–204 | 中强（`pytest.raises((ContractValidationError, ValueError))`） |
| 提权拒绝：USER_INPUT + TRUSTED_INSTRUCTION（消息匹配 `trusted_instruction`）、字符串 authority（匹配 `TrustLabel`） | test:229–241 | 强 |
| 未覆盖：非法 `schema_version`、from_dict 未知键、直接构造传字符串枚举 | — | 建议补（非阻塞，见下） |
| `order` -1/1001/True、非法 injection_point/lifecycle/update_policy/trigger/compression_policy | test:207–226（8 参数） | 中强 |
| 字节级不变：键序 + 规范化 JSON == 硬编码 `_OLD_BLOCK_CANONICAL_JSON` | test:46–51、276–289 | **强（核心证据）** |
| 旧字典 from_dict 兼容、新字段默认 None、to_dict 不变 | test:263–273 | 强 |
| 新元数据(7 字段) from_dict 回环但 to_dict 仍==旧字典 | test:292–304 | 强 |
| 显式 null / 非法元数据（7 参数失败矩阵） | test:307–335 | 强 |
| SourceKind 旧 9+mailbox 精确 10 值 | test:338–351 | 强 |
| 集成：带新元数据构造 ContextSnapshot、序列化幂等、恢复后 semantic_type=None | test:354–376 | 中强 |
| `ContextBuildRequest` 保留标注含 "Ctx-P3" | test:379–381 | 弱但目标明确 |

非阻塞改进建议（不影响本批验收）：
1. `pytest.raises((ContractValidationError, ValueError))` 偏宽（约 12 处），建议后续逐步收紧为 `ContractValidationError`（当前为兼容 `StrEnum` 构造路径的分层拒绝，可接受）；
2. 建议补 `ContextSourceRule` frozen 不可变性断言（`dataclasses.FrozenInstanceError`）；
3. 建议补 `order` 边界 0 与 1000 可接受用例（当前只测非法值）；
4. 建议补 rule `from_dict` 未知键拒绝用例与直接构造传字符串枚举的用例（当前字符串路径只经 from_dict 覆盖）；
5. 建议补 `AUTHORIZED_DATA` 组合合法用例（当前仅覆盖 TRUSTED_INSTRUCTION 提权拒绝，未证明 AUTHORIZED_DATA 在 rule 上可用）。

---

## 5. D. batches.json（PASS）

- Ctx-P1 位于 `batches` 数组末尾（总 35 条）；键集合 `("id", "required_files", "required_tests")` 与既有 34 条中 33 条一致（Batch16 无 `required_tests`，历史遗留）。
- `required_files` 8 条路径全部存在（脚本验证 `missing=[]`）：契约、ADR-0038、计划、context.py、`contracts/__init__.py`、新测试、`builder.py`、`scripts/batches.json`。
- `required_tests = ["tests/harness/contracts/test_context_management_v1.py"]`：斜杠路径与既有 33 条一致；`check.py:_module_names`（check.py:103）同时接受斜杠与点路径，实测「required tests executed」PASS。
- 无重复 id；`git diff` 仅 +16 行、无删除。

---

## 6. F. 亲自运行命令与真实退出码

环境：`cd backend`、`$env:UV_CACHE_DIR = backend/.uv-cache`、`uv sync --locked` exit 0、`python -c "import sys; print(sys.executable)"` → `backend\.venv\Scripts\python.exe`（Python 3.13.5）。

| # | 命令 | 退出码 | 结果 |
|---|---|---|---|
| 1 | `uv run --locked python -m pytest tests/harness/contracts/test_context_management_v1.py -q` | **0** | 44 passed, 1 warning in 9.54s |
| 2 | `uv run --locked python -m pytest tests/harness/contracts tests/harness/acceptance/test_core_v2_reasoning_context.py tests/harness/contracts/test_batch08_snapshot.py -q`（plain，任务书原样） | **1（环境阻塞）** | 701 passed, 2 skipped, **23 errors**：全部 `PermissionError: [WinError 5] 拒绝访问: ...\backend\pytest-of-<USER>`（既有 ACL 损坏；`.pytest_cache` 同样）。**非 Ctx-P1 代码问题**，见 N1 |
| 2b | 同上 + `TEMP=backend/.artifacts/audit-ctxp1-temp`、`-p no:cacheprovider`、`--basetemp=.artifacts/audit-ctxp1-basetemp` | **0** | **724 passed, 2 skipped** in 9.51s（与实现报告精确一致；2 skip 为 `test_batch01_contracts.py` 既有 skip，见 §6.1） |
| 3 | `uv run --locked python -m ruff check src tests` | **0** | All checks passed! |
| 4 | `uv run --locked python -m ruff format --check src tests` | **0** | 784 files already formatted |
| 5 | `uv run --locked python -m mypy src/harness_core` | **0** | Success: no issues found in 106 source files |
| 6 | `uv run --locked python -m mypy src`（AGENTS 要求的全量） | **1** | 22 errors in 8 files——全部位于 `src/otakuneko_services/*`、`src/otakuneko_infrastructure/*` 既有业务包；`git status` 证明这些文件本批未改动 → **既有问题，非本批引入**（报告 §3.3 已如实记录） |
| 7 | `uv run --locked python scripts/check.py --batch Ctx-P1` | **0** | **整体 PASS**，11 阶段全部 PASS：required files；ruff check；ruff format（447 files）；mypy（189 source files）；pytest tests/harness（**1850 passed, 4 skipped** in 175.25s）；required tests executed；build wheel（sdist+wheel）；wheel excludes business packages；create isolated venv；install wheel without index；import installed wheel outside repo。与报告「clean-install 因沙箱 ensurepip os.chmod 失败 → 整体 FAIL(env)」对照：**审计环境 clean-install 成功，说明报告归因为环境限制正确，非代码缺陷** |

### 6.1 全量 run 的 4 个 skip（`.artifacts/junit/Ctx-P1.xml` 解析）

| 测试 | skip 原因 |
|---|---|
| `contracts.test_batch01_contracts::test_unknown_major_version_is_rejected[run_budget]` | `contract has no schema_version` |
| `contracts.test_batch01_contracts::test_unknown_minor_version_is_accepted[run_budget]` | `contract has no schema_version` |
| `integration.test_deepseek_thinking_live::test_deepseek_thinking_tool_loop_and_cross_run_replay` | `set HARNESS_LIVE_MODEL_TESTS=1 to call the real DeepSeek API` |
| `integration.test_deepseek_thinking_live::test_deepseek_thinking_disabled_regression` | 同上 |

上述 4 项均在 `batches.json` 顶层 `allowed_skips` 配置内（`check.py:265–269` 读取；`_check_junit` 140–148 对未允许 skip 报错），因此 check.py PASS 名实相符。

---

## 7. E. 报告真实性（PASS，含 6 处文档笔误）

### 7.1 一致项（逐条复算）

| 报告声明 | 实测 | 结论 |
|---|---|---|
| 新测试 44 passed，exit 0 | 44 passed，exit 0 | 一致 |
| 组合命令 724 passed / 2 skipped，exit 0 | 2b 命令 724/2，exit 0（plain 因 ACL 阻塞） | 一致 |
| ruff check / format exit 0；format 784 files | 完全一致 | 一致 |
| mypy `src/harness_core` Success 106 files | 完全一致 | 一致 |
| mypy `src` 22 errors in 8 files（既有业务包） | 完全一致（文件未被本批修改） | 一致 |
| check.py 各阶段计数：pytest 1850/4、mypy 189、ruff 447、wheel/venv/import 通过（clean-install 前） | 审计环境 11 阶段全 PASS（clean-install 亦通过） | 一致；FAIL(env) 归因经复跑证实为环境限制而非代码缺陷 |
| 无删除行、纯新增 3 文件 | `3 files changed, 283 insertions(+)`，与 §2 描述吻合 | 一致 |
| 测试 20 个测试函数 / 44 用例 | 20 / 44 | 一致 |
| 报告如实标注 NOT RUN（真实 provider/SSE/付费）与既有 mypy 失败 | 未发现伪报 PASS | **诚实** |

### 7.2 差异（报告笔误/陈旧计数，均非阻塞）

| # | 报告位置 | 报告内容 | 实际 | 影响 |
|---|---|---|---|---|
| N2a | §2.3 | 测试文件「373 行」 | **381 行**（`read`/Python splitlines 均 381） | 陈旧计数，无功能影响 |
| N2b | §3.1 | 引用测试 `test_context_block_to_dict_matches_pre_upgrade_canonical_json` | 不存在；实际为 `test_context_block_to_dict_is_byte_identical_to_upgrade_baseline`（test:276–289） | 引用名笔误 |
| N2c | §2.4 | 称 `check.py` 辅助函数 `_to_path` | 实际 `_required_path`（check.py:82） | 笔误 |
| N2d | §2.4 | 「既有 16 个批次条目全部为斜杠路径」 | Ctx-P1 前有 34 条（33 条含 required_tests，全部斜杠；Batch16 无 required_tests） | 计数陈旧；「斜杠与 check.py 解析一致」结论仍成立 |
| N2e | §2.1 | `__post_init__` 行号 198–209、`to_dict` 768–786 | 实际 187–209、768–784 | 行号小偏差 |
| N2f | §4 注 | `HARNESS_PACKAGES = src/harness_core + tests/harness + scripts` | 实际 4 个 src harness 包（check.py:39–44）；ruff 才追加 tests/harness、scripts | 描述不准确 |

**判定：报告实测数据可信、未伪报；笔误建议实现者修正（非阻塞），不影响 Ctx-P1 接受。**

---

## 8. G. 额外回归（PASS）

- `uv run --locked python -m pytest tests/harness/acceptance tests/harness/security -q`（TEMP/basetemp/`-p no:cacheprovider` workaround）→ **340 passed in 27.13s，exit 0**。
- 另有 check.py 全量 `tests/harness`：1850 passed / 4 skipped（见 §6 #7），未发现 Ctx-P1 引起的回归。

---

## 9. 阻塞 / 非阻塞问题

**阻塞问题：无。**

| # | 级别 | 问题 | 最小修复建议 |
|---|---|---|---|
| N1 | 环境（非阻塞） | `backend/pytest-of-<USER>`、`backend/.pytest_cache` ACL 损坏导致 plain pytest 命令 `PermissionError WinError 5`（23 errors，exit 1）。非 Ctx-P1 引入；`check.py` 自带 `.artifacts` basetemp 不受影响 | 由有权限者清理/修复该目录 ACL（如管理员 `takeown /F` + `icacls` 重置，或删除后重建）；日常定向命令建议沿用 `--basetemp` 到 `.artifacts`。不修改 `check.py` |
| N2a–f | 文档（非阻塞） | 实现报告 6 处笔误/陈旧计数（§7.2） | 实现者顺手修正 `docs/reports/Context-Management-Contract-Ctx-P1.md` 对应行；无需重跑门禁 |
| N3 | 测试增强（非阻塞） | 见 §4 的 5 条覆盖缺口 | 纳入 Ctx-P2/P4 测试加固时补齐；本批不阻塞 |
| N4 | 文档同步（非阻塞） | `docs/contracts/context-management-v1.md` §19 尚未更新 Ctx-P1 行（契约文件本身未在本批 diff 中） | 接受 Ctx-P1 后由 Lead 指定执行者按 §10 建议更新 §19 现状/备注与计划 §3 勾选 |
| N5 | 卫生（非阻塞） | 全量 run 的 4 个 skip 依赖 `allowed_skips` 才门禁 PASS（其中 2 个是真实模型测试） | 已按既有配置工作，无需改动；留档说明 |

---

## 10. §19 建议状态（接受 Ctx-P1 后）

契约 §19 是唯一追踪表；本批未改契约文件。建议 *保持状态语义不变、在「现状」列补 Ctx-P1 已落地部分与剩余批次*（不把部分完成写成已满足）：

| §19 行 | 当前状态 → 建议 | 建议现状/备注文字要点 |
|---|---|---|
| §2.1 ContextBlock 组件元数据 | 部分满足（不变，Ctx-P1 备注增强） | 「Ctx-P1 已落地：类型层可选 7 字段（默认 None、不进 `to_dict`、旧字典兼容，`context.py:704–838`）；构造/持久化接线与 `INSTRUCTION_REF_ID` 待 Ctx-P4；hash/serialization 零变更已由 HEAD 对比验证」 |
| §6 注入位置（首批 8 个） | 未满足 → 建议「部分满足（类型层）」 | 「Ctx-P1 已冻结 8 值枚举与 `zone` 映射（`context.py:81–96`）；位置解析/排序/默认 `dynamic.append` 注入在 Ctx-P2」 |
| §8 Mailbox 预留 | 未满足 → 建议「部分满足」 | 「Ctx-P1 已预留 `SourceKind.MAILBOX` 与 `ContextSemanticType.MAILBOX`（仅枚举、无消费者）；路由/去重/保留/观测在 Ctx-P6；『进入 Snapshot ≠ 已处理』不变」 |
| §9 更新策略与生命周期 | 未满足 → 建议「部分满足（类型层）」 | 「Ctx-P1 已定义 5 更新策略 + 6 生命周期枚举（`context.py:99–117`）；更新语义/执行路径在 Ctx-P5；SUPERSEDE/REMOVE 仅影响投影、不删 Journal 不变」 |
| §2.3 / §5 / §5.3（Ctx-P3 相关） | 部分满足（不变） | 备注「`ContextSourceRule` 类型已由 Ctx-P1 定义（`context.py:167–277`，含身份/默认值/防提权/order 校验）；注册映射、注入提取、压缩策略在 Ctx-P3」 |
| §19 已知事项 2（hash policy） | 已由 Ctx-P1 满足（建议加注） | 「Ctx-P1 已验证：旧/新 `ContextBlock.to_dict` 规范化字节一致、字段顺序不变、`SourceKind` 旧值不变、无 hash 链涉入」 |
| §19 已知事项 4（ContextBuildRequest 保留） | 已落实（建议加注） | 「Ctx-P1 已完成保留标注（`context.py:937–939`），接线方式 Ctx-P3 裁决」 |

注：严格按契约文字，§6/§9 只交付了枚举、未交付语义，选择「未满足（备注类型层已冻结）」亦可接受；本审计建议「部分满足」因其类型层已对下游形成冻结承诺，更利于追踪。**该选择属文档口径，不构成验收条件。**

---

## 11. 未验证项（明确声明）

1. **真实 Provider 调用 / 真实缓存命中 / 真实 SSE / 长程付费运行**：NOT RUN（Ctx-P1 计划范围外，且 §16 验收不以此为准；沿用 C1–C5/Benchmark 的 NOT RUN 口径）。
2. **实施者沙箱下 clean-install 失败的精确 traceback**：未在相同沙箱模式复现；审计环境 clean-install 全 PASS，只能确认「失败可归因环境限制、非代码缺陷」。原始 traceback 见实现报告。
3. **HEAD 上重跑 `mypy src`**：未直接执行（只读审计，不切换 checkout）。22 个错误所在文件 `git status` 均未改动，且报告在 diff 前工作树运行亦得相同错误，判断为既有问题；属强推断而非 HEAD 直接实测。
4. **Windows ACL 修复**：未执行（超出只读复核范围），仅记录处理建议。
5. **`uv run --locked python scripts/check.py --suite full` / benchmark / 前端 Inspector**：NOT RUN（不在 Ctx-P1 验收范围）。
6. **旧 OtakuNeko worktree**：未访问、未修改（本批无需旧实现参考）。

---

## 12. 验收结论与下一步建议

- **Ctx-P1：可接受（PASS）。** 契约类型与 ADR-0038 冻结集合一致；零行为变更在代码、独立 HEAD 对比、旧字典兼容、hash 链四条证据下成立；测试真实覆盖关键断言；batches.json 合法；check.py 在审计环境 11 阶段全 PASS；报告实测数据可复现且无伪报。
- **建议下一步**：
  1. Lead 接受 Ctx-P1，并指定执行者按 §10 建议更新 `docs/contracts/context-management-v1.md` §19 现状/备注与计划 §3 勾选（纯文档、可另行授权）；
  2. 实现者顺手修正实现报告 6 处笔误（N2a–f，非阻塞）；
  3. ACL 环境问题（N1）建议清理，避免后续审计的 plain pytest 误判；
  4. 进入 **Ctx-P2**（注入位置解析/排序/默认 `dynamic.append` 注入）前，先确认 §19/§10 文档同步与 hash policy 计划（Ctx-P2 预计升 `context-input` hash policy，§19 已知事项 2）。

- 未提交 commit、未修改实现文件、未进入下一 Batch（遵循 AGENTS.md 与任务边界）。
