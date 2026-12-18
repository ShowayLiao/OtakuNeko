# Context Management Contract — Ctx-P1 报告

- 批次：Ctx-P1（Context Management Contract v1 契约扩展）
- 执行者：ctx-implementer
- 日期：2026-12-09
- 工作目录：`.`
- 状态：**实现与定向验证完成**；统一门禁 `check.py` 除 clean-install（沙箱环境限制）外全部 PASS，`check.py` 整体因该环境阶段报 FAIL（见 §5）

## 1. 任务与范围

按 `docs/superpowers/plans/2026-12-09-context-management-v1.md` / `docs/contracts/context-management-v1.md` / ADR-0038 的 Ctx-P1 行推进：只做契约层扩展，不改 Runtime、Context Engine、Hash Policy、Fixtures 与既有序列化输出。

本批明确不做：

- 不接线 `ContextSourceRule` / `ContextBuildRequest` 到 Builder（Ctx-P3 裁决）。
- 不持久化 `ContextBlock` 新增投影元数据（持久化边界 Ctx-P6）。
- 不改 `ContextBlock.to_dict()` 输出，不改既有 Hash / Fixture 输入。

## 2. 变更清单

### 2.1 `backend/src/harness_core/contracts/context.py`

| 位置 | 变更 |
| --- | --- |
| `context.py:70` | `SourceKind` 追加 `MAILBOX = "mailbox"`（仅预留，不接线；原 9 个值逐一保留） |
| `context.py:73` | 新增 `ContextZone(StrEnum)`：`static` / `semi_static` / `dynamic` |
| `context.py:81` | 新增 `InjectionPoint(StrEnum)`：8 个值，`static.system.before`、`static.system.after`、`static.tools.extensions`、`semi_static.before_history`、`semi_static.after_history`、`dynamic.before_user_input`、`dynamic.after_user_input`、`dynamic.append`；`zone` 属性（`context.py:94`）按 value 的 `principal` 前缀派生 `ContextZone` |
| `context.py:99` | 新增 `ContextLifecycleScope(StrEnum)`：`global` / `profile` / `session` / `run` / `task` / `call` |
| `context.py:110` | 新增 `ContextUpdatePolicy(StrEnum)`：`frozen` / `append` / `supersede` / `replace` / `remove` |
| `context.py:120` | 新增 `ContextSemanticType(StrEnum)`：12 个值，含 `mailbox` |
| `context.py:138-165` | 新增校验辅助：`_CONTEXT_IDENTIFIER_PATTERN`、`_RULE_CODE_PATTERN`、`MAX_CONTEXT_SOURCE_ORDER = 1000`、`_require_safe_identifier`、`_require_rule_code`、`_parse_optional_enum`（PEP 695 泛型函数；`Any` 读取旧字典后按枚举构造） |
| `context.py:168` | 新增 `ContextSourceRule`（frozen + slots + kw_only），字段：`source_id`、`semantic_type`（必填）、`injection_point=dynamic.append`、`order=0`、`lifecycle=session`、`update_policy=APPEND`、`authority=UNTRUSTED_DATA`、`trigger="always"`、`compression_policy="default"`、`schema_version=1.0` |
| `context.py:187-209` | `ContextSourceRule.__post_init__`：schema_version、`source_id` 标识符、枚举类型、`order ∈ [0,1000]`、trigger/compression_policy 代码格式；`authority` 复用既有 `TrustLabel`，且仅 `semantic_type=INSTRUCTION` 允许 `TRUSTED_INSTRUCTION`（否则 `ContractValidationError`，防提权） |
| `context.py:211-278` | `ContextSourceRule.to_dict`（固定键序）/ `from_dict`（白名单校验，省略可选键取默认，未知键拒绝） |
| `context.py:718-724` | `ContextBlock` 新增 7 个可选字段：`block_id` / `content_version` / `semantic_type` / `zone` / `injection_point` / `lifecycle` / `update_policy`，默认全 `None` |
| `context.py:768-786` | `ContextBlock.to_dict()` **未改动**：新字段不参与序列化，旧字典字节级不变 |
| `context.py:787-840` | `ContextBlock.from_dict` 白名单新增 7 键，可选回环；旧字典（无新键）仍可解析 |
| `context.py:938-939` | `ContextBuildRequest` 保留，补 docstring：`保留契约：接线方式在 Ctx-P3 裁决（直接调用或经注册表），暂不删除。` |

### 2.2 `backend/src/harness_core/contracts/__init__.py`

- `__init__.py:49-62`：`from .context import` 增加 `ContextLifecycleScope`、`ContextSemanticType`、`ContextSourceRule`、`ContextUpdatePolicy`、`ContextZone`、`InjectionPoint`（保持既有字母序风格）。
- `__init__.py:234-264`：`__all__` 同步增加 6 个导出。`CONTRACT_TYPES` 未新增（与既有 `ContextBlock` 等同类类型处理一致）。

### 2.3 `backend/tests/harness/contracts/test_context_management_v1.py`（新增，381 行，20 个测试函数 → 44 个用例）

覆盖：

1. `ContextZone` / `ContextLifecycleScope` / `ContextUpdatePolicy` / `ContextSemanticType` 成员集合（含 mailbox）。
2. `InjectionPoint` 8 个值逐个断言，并参数化断言 `InjectionPoint → ContextZone` 派生映射。
3. `ContextSourceRule` 默认值；`INSTRUCTION` 可声明 `TRUSTED_INSTRUCTION`；参数化非法输入（非法 injection point、order 越界 `-1/1001`、非标识符 source_id、空 source_id、非 `TrustLabel` authority、非 `INSTRUCTION` 提权）拒绝；`to_dict/from_dict` 回环与省略可选键取默认。
4. 旧 `ContextBlock` 字典 `from_dict` 兼容；`to_dict` 与升级前**规范化 JSON 字面量基准**（`_OLD_BLOCK_CANONICAL_JSON`，键序 `schema_version,role,content,trust,source,token_estimate`）逐字节一致；新字段回环且 `to_dict` 仍等于旧字典；显式 `null` 新字段与省略等价；非法新字段拒绝。
5. `SourceKind` 旧 9 值集合不变且 `MAILBOX` 存在（共 10 值）。
6. `ContextSnapshot` / `ContextSourceManifest` 在 block 携带新元数据时可构造、序列化幂等（快照 `to_dict` 不含新字段，恢复后新元数据为 `None`，符合本批“不持久化”边界）；`ContextBuildRequest` docstring 含 `Ctx-P3`。

### 2.4 `backend/scripts/batches.json`

- 末尾追加 `Ctx-P1` 条目（`id="Ctx-P1"`），`required_files`：`scripts/batches.json`、`src/harness_core/contracts/context.py`、`src/harness_core/contracts/__init__.py`、`tests/harness/contracts/test_context_management_v1.py`、`docs/contracts/context-management-v1.md`、`docs/adr/ADR-0038-context-management-contract-v1.md`、`docs/superpowers/plans/2026-12-09-context-management-v1.md`、`docs/reports/Context-Management-Contract-Ctx-P1.md`。
- `required_tests`：`tests/harness/contracts/test_context_management_v1.py`。
  - 与任务书差异：任务书写 dot path（`tests.harness...`），但 `scripts/check.py` 的 `_required_path` 对 `required_tests` 同样按文件路径解析（与 `required_files` 共用逻辑，`check.py:82-100,135-141`），仓库内既有 34 个批次条目全部为斜杠路径。按仓库实际解析规则采用斜杠路径，语义等价。

## 3. 零行为变更证据

1. `ContextBlock.to_dict()` 代码路径未修改：新增字段全部默认 `None` 且不出现在输出字典中；测试用升级前字面量基准 `_OLD_BLOCK_CANONICAL_JSON` 断言规范化后 JSON **完全一致**（`test_context_block_to_dict_is_byte_identical_to_upgrade_baseline`）。
2. 新增字段不参与 Hash / Fixture：未修改 `hash policy`、`builder.py`、`engine.py`、fixtures；`ContextSnapshot.to_dict()` 仍只序列化旧字段。
3. `ContextSourceManifest`、`ContextSnapshot`、`ContextBuildRequest` 构造与序列化未改动（新增测试覆盖带新元数据 block 的快照构造/序列化）。
4. 契约回归 724 passed / 2 skipped（2 skip 为 `batches.json` `allowed_skips` 中既有 `test_batch01_contracts.py` 用例，非本批引入）。

## 4. 定向验证（backend/ 显式 cd，`UV_CACHE_DIR=backend/.uv-cache`，全部 `uv run --locked`）

| # | 命令 | 退出码 | 结果 |
| --- | --- | --- | --- |
| 1 | `python -m pytest tests/harness/contracts/test_context_management_v1.py -q` | 0 | PASS：44 passed |
| 2 | `python -m pytest tests/harness/contracts tests/harness/acceptance/test_core_v2_reasoning_context.py tests/harness/contracts/test_batch08_snapshot.py -q` | 0 | PASS：724 passed, 2 skipped |
| 3 | `python -m ruff check src tests` | 0 | PASS：All checks passed! |
| 4 | `python -m ruff format --check src tests` | 0 | PASS：784 files already formatted |
| 5 | `python -m mypy src` | 1 | **FAIL（既有问题，非本批引入）**：22 errors in 8 files，全部位于 `src/otakuneko_services/*`、`src/otakuneko_infrastructure/*` 业务包（如 `business_jobs.py:57 no-any-return`、`archive_index.py:832 arg-type`、`repository_sets.py:37 call-arg`），本批未触碰这些文件 |
| 5b | `python -m mypy src/harness_core` | 0 | PASS（本批范围证据）：no issues found in 106 source files |
| 6 | `python scripts/check.py --batch Ctx-P1` | 1 | **FAIL（仅 clean-install 阶段，沙箱环境限制）**：required files / ruff check / ruff format / mypy / pytest / required tests / build wheel / wheel 内容检查全部 PASS；`create isolated venv` exit 1（ensurepip 清理临时目录时 `os.chmod` 被沙箱拒绝）。详见 §5 |

说明：

- 任务书第 2 条命令中 `test_batch08_snapshot.py` 写作 `tests/harness/acceptance/`，仓库实际位于 `tests/harness/contracts/test_batch08_snapshot.py`（计划文本同名偏差）；按实际路径执行。
- `mypy src` 的 22 个错误在 `git status` 可见的改动之外（本次仅改 `contracts/context.py`、`contracts/__init__.py`、新增测试、`batches.json`），属 HEAD 既有业务包类型问题，不应作为 Ctx-P1 阻塞项；`scripts/check.py` 的 mypy 门禁只检查 `HARNESS_PACKAGES`（4 个 `src/harness_*` 包），该范围 PASS。

## 5. `scripts/check.py --batch Ctx-P1`

实际命令（cwd=`backend/`，`UV_CACHE_DIR=backend/.uv-cache`）：

```powershell
uv run --locked python scripts/check.py --batch Ctx-P1
```

退出码：**1**。逐阶段 summary：

```
[PASS] required files
[PASS] ruff check (exit 0)
[PASS] ruff format --check (exit 0)
[PASS] mypy (exit 0)                      # 189 source files
[PASS] pytest (exit 0)                    # 1850 passed, 4 skipped in 194.07s
[PASS] required tests executed
[PASS] build wheel (exit 0)               # harness_core-0.1.0 sdist+wheel
[PASS] harness wheel excludes business packages
[FAIL] create isolated venv (exit 1)
overall: FAIL
```

失败阶段原始错误：

```
== create isolated venv ==
$ ...\.venv\Scripts\python.exe -m venv ...\backend\.artifacts\venv-install-check
exit code: 1
Error: Command '[...\venv-install-check\Scripts\python.exe', '-m', 'ensurepip', '--upgrade', '--default-pip']
       returned non-zero exit status 1.
```

复现该 venv 内 ensurepip 以定位根因（`.artifacts\venv-probe`，退出码 1）：

```
File "C:\ProgramData\anaconda3\Lib\tempfile.py", line 275, in _dont_follow_symlinks
    func(path, *args, follow_symlinks=False)
PermissionError: [WinError 5] 拒绝访问。: '<TMP_DIR>/dsh-GYlKJO/tmpg2tary0c'
```

结论：`check.py` 的 clean-install 阶段需要 `python -m venv` 的 ensurepip 在临时目录执行 `os.chmod`，当前 workspace-write 沙箱拒绝该操作（`WinError 5`）。这是**环境限制，不是 Ctx-P1 代码或门禁缺陷**；未修改 `check.py`，未伪造 PASS。等价的离线安装验证（build wheel + 导入）无法在本沙箱内完成，建议在非沙箱终端重跑同一命令：预期 clean-install 通过后 `overall: PASS`。

其余门禁（含全量 `tests/harness` 1850 passed、mypy 189 files、ruff 447 files）均真实 PASS，退出码为 0。

## 6. 偏差与后续批次

- `ContextBlock` 新元数据本批仅作内存投影属性，不经 `to_dict` 持久化；这是为满足“旧 dict 字节级不变”的刻意取舍。Ctx-P6 若需持久化，必须在版本升级路径中显式扩展序列化，并同步 hash/fixture 契约。
- `ContextSourceRule` 的 `trigger` / `compression_policy` 目前只做代码格式校验，语义（触发表达式、压缩策略枚举）留给 Ctx-P2/P3 契约细化，避免本批引入无消费者的抽象。
- `SourceKind.MAILBOX` 与 `ContextSemanticType.MAILBOX` 仅预留，Ctx-P3 接线时再决定来源注册与注入位置。
- `ContextBuildRequest` 保留未接线，Ctx-P3 裁决直接调用或注册表路径。
- `mypy src` 全量门禁存在既有业务包错误（22 个，8 文件），建议后续由对应批次清理；本批 scoped mypy PASS。
