# Batch01 报告 — 可安装、可验证的组件基础

- 日期：2026-10-28（2026-10-29 仓库整理：Harness 工程迁入 `backend/`，以下路径已按新布局更新）
- 批次：Batch01（第一阶段：独立 Harness）
- 状态：实现完成；本地离线统一门禁 PASS。`uv sync --locked` 因外部网络下载停滞后未能在本机完成，记为 NOT RUN（见第 3 节）；锁定版本工具链待联网环境或 CI 复核。
- 计划：[`docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md`](../superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md)
- 规范依据：`ARCHITECTURE.md` 第四节（依赖方向、可信身份、Reasoning/Secret 不泄露、终态不可重写）、`CONTRACTS.md` 第 0–4 节及附录 A、`ADR-0001` D02/D06/D14、`MIGRATION.md`

## 1. 范围与交付

Batch01 只建立工程基础，不包含 Runtime/Loop，因此**不声称 Agent 已可端到端执行**。

已交付：

- 可安装的 `harness-core` 分发包（`backend/src/harness_core` + `backend/src/harness_adapters`），无运行时第三方依赖。
- 8 个版本化契约模块：`execution`、`context`、`memory`、`models`、`tools`、`events`、`journal`、`codec`。
- 4 个 Port：`ModelGateway`、`CapabilityRegistry`/`ToolExecutionPort`、`MemoryReader`、`RunJournalPort`。
- Fakes：两个脚本模型（FakeModelA/B）、只读 Fake 搜索工具与静态 Registry、作用域 Fake Memory。
- InMemory Journal：CAS + 原子提交；明确不是跨进程恢复存储。
- 覆盖全部 22 个契约类型的垂直场景 fixture：`backend/tests/harness/fixtures/contracts/vertical_slice.json`。
- 统一门禁 `backend/scripts/check.py`（Ruff、格式、mypy strict、pytest + JUnit 必需测试校验、sdist/wheel 构建、隔离 venv `--no-index` 安装与仓库外导入）。
- 离线测试约束（socket 连接拒绝；Windows asyncio 自管道 socketpair 单独放行）与递归 import gate（绝对导入、相对导入、函数内导入、`TYPE_CHECKING` 分支）。
- 架构/迁移/合同入口同步；`backend/uv.lock` 锁定 25 个开发依赖。

## 2. 修改与新增文件

工程与门禁：

- `backend/pyproject.toml`、`backend/uv.lock`、`.gitignore`、`README.md`
- `.github/workflows/harness-offline.yml`
- `backend/scripts/check.py`、`backend/scripts/batches.json`

Core：

- `backend/src/harness_core/__init__.py`
- `backend/src/harness_core/contracts/{__init__,codec,execution,context,memory,models,tools,events,journal}.py`
- `backend/src/harness_core/ports/{__init__,models,tools,memory,journal}.py`

离线 Adapter：

- `backend/src/harness_adapters/__init__.py`
- `backend/src/harness_adapters/fakes/{__init__,models,tools,memory}.py`
- `backend/src/harness_adapters/state/{__init__,inmemory}.py`

测试与 fixture：

- `backend/tests/harness/conftest.py`、`backend/tests/harness/support.py`
- `backend/tests/harness/contracts/test_batch01_contracts.py`
- `backend/tests/harness/security/test_batch01_authority.py`
- `backend/tests/harness/architecture/{import_scan,test_core_dependencies}.py`
- `backend/tests/harness/fixtures/contracts/vertical_slice.json`
- 各测试包 `__init__.py`

文档与计划入口：

- `ARCHITECTURE.md`、`CONTRACTS.md`、`docs/adr/ADR-0001.md`、`docs/migration/MIGRATION.md`
- `docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md`、`docs/superpowers/specs/2026-10-28-harness-core-design.md`
- `docs/migration/archive/`、`docs/reports/Batch01.md`
- `AGENTS.md`、`CLAUDE.md`

本轮收尾修改：

- 新增 `vertical_slice.json`（22 个契约类型全部覆盖，round-trip 由合同测试实际调用）。
- 生成 `backend/uv.lock`；增加 `.pytest_cache/`、`pytest-cache-files-*/` 忽略。
- 修复 import gate：相对导入按完整模块路径解析，区分 package `__init__.py` 与非 package 模块；注入夹具增加 package 相对导入用例。
- 修复离线 socket 拦截：保留 `connect/connect_ex` 默认拒绝，仅为 Windows asyncio `socketpair` 自管道放行内部连接。
- 修复架构门禁测试在受限 Windows 令牌下无法使用 pytest `tmp_path` 的问题（改用默认权限临时目录）。
- 修复 JSON Schema 测试：使用契约 `to_dict()` 的 JSON-safe 投影，而不是深层 `MappingProxyType`。
- 统一 Ruff 格式与 lint；mypy strict 下将 `from_dict` 的 JSON 解码入口标注为 `Any`（运行时仍由构造器和 `require_*` 校验），并为 frozenset 字段补充显式转换。
- 同步 `ARCHITECTURE.md`、`CONTRACTS.md` 附录 A、`docs/adr/ADR-0001.md`、`docs/migration/MIGRATION.md`、设计说明、`AGENTS.md`、`CLAUDE.md` 的新计划入口。

## 3. 验收命令与结果

环境：Windows、Python 3.13.5、CPython Anaconda。以下命令在 `backend/` 目录执行；2026-10-29 仓库整理后已在 `backend/` 下复跑统一门禁。

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv lock --check --offline` | 0 | PASS（25 packages，lock 与 `backend/pyproject.toml` 一致） |
| `python -m ruff check src tests/harness scripts` | 0 | PASS |
| `python -m ruff format --check src tests/harness scripts` | 0 | PASS（33 files already formatted） |
| `python -m mypy src` | 0 | PASS（22 source files） |
| `python -m pytest tests/harness -q` | 0 | PASS（110 passed, 2 skipped） |
| `python -m build --no-isolation --outdir .artifacts/dist` | 0 | PASS（sdist + wheel） |
| 隔离 venv `pip install --no-index --no-deps <wheel>` | 0 | PASS |
| 仓库外 `python -I` 导入已安装 wheel | 0 | PASS（`0.1.0`） |
| `python scripts/check.py --batch Batch01` | 0 | **overall PASS**（10/10 步骤） |
| `uv sync --locked` | — | **NOT RUN**：PyPI wheel 下载在本机网络环境停滞；未据此声称锁定工具链已在本机安装 |
| GitHub Actions `harness-offline` | — | **NOT RUN**：本次未触发远端 CI |

`backend/scripts/check.py` 的 10 个 PASS 步骤：required files、ruff check、ruff format --check、mypy、pytest、required tests executed（JUnit 实际执行校验）、build wheel、create isolated venv、install wheel without index、import installed wheel outside repo。

工具版本说明：`backend/uv.lock` 固定 `ruff 0.17.3`、`mypy 2.4.0`、`pytest 9.2.0`、`hatchling 1.33.0`。由于上述 `uv sync --locked` 未完成，本次本地门禁实际使用环境中可用的 `ruff 0.15.12`、`mypy 1.14.1`、`pytest 8.3.4` 和缓存中的 `hatchling 1.31.0`；`build 1.6.1` 与 lock 一致。功能、合同、安全、架构结果基于实际执行的测试，但精确锁定版本下的复验仍需在可联网环境或 CI 中完成。

## 4. 功能 / 合同 / 安全 / 架构结果

### 4.1 功能与合同测试

`backend/tests/harness/contracts/test_batch01_contracts.py`：87 passed，2 skipped。

- 22 个契约类型 fixture 全覆盖；`from_dict(payload).to_dict() == payload` 全部通过。
- 未知主版本抛 `SchemaVersionError`；未知次版本接受并保留版本字符串；未知字段拒绝。
- 工具参数、工具输出、事件 payload 超限分别抛 `PayloadTooLargeError`；不静默截断。
- JSON-safe：NaN/Infinity、bytes、超深嵌套、非字符串键拒绝。
- `RunStatus` 转移表：终态无出边；`ModelDecision` 的 `final`/`invoke` 形状互斥；finish_reason 与 Decision 匹配。
- 信任标签不能提升：`trusted_instruction` 只能来自 INSTRUCTION + system。
- `ToolInvocation.arguments_digest` 绑定 canonical 参数；`unknown_outcome` 不得 `retryable=True`。
- `JournalCommit`：状态版本 +1、durable 事件 sequence 严格递增、事件 ID 去重、`last_durable_sequence` 一致；InMemory Journal CAS 失败无部分写入、并发 CAS 仅一个赢家。
- 两个 Fake 模型实现同一 `ModelGateway`；请求记录、能力拒绝、脚本耗尽、流事件有序且无 reasoning 键。
- Registry 可见性按可信 allowlist；Fake Tool 在 tenant 不匹配时返回 `REJECTED/AUTHORIZATION`；Fake Memory 按 `(tenant, owner)` 隔离并返回 `truncated`。
- 2 个 skip：`RunBudget` 契约结构上没有 `schema_version`，版本参数化用例按设计跳过；不是必需测试被跳过。

`backend/tests/harness/security/test_batch01_authority.py`：20 passed。

- `RunRequest.run_options`、`ToolProposal.arguments`、`ToolInvocation.arguments` 中任意深度的保留身份字段被拒绝，错误信息给 JSONPath 且不回显值。
- `user_id`、`owner_id`、`resource_id`、`subject_id` 等合法业务字段不被误判为身份污染。
- 可信 principal/tenant/scopes 只来自 `ExecutionContext`；参数后续修改不改变已冻结的 invocation/digest。
- `MemoryQuery` 结构上没有 owner/tenant/SQL 字段；Memory 作用域只由 `ExecutionContext` 注入，跨 principal/tenant 不可见。
- 公开事件与模型流 payload 拒绝 reasoning/API key/provider payload 等键名；错误不包含 canary 内容；安全 usage 字段不被过度拦截。
- 空身份/空 tenant 拒绝；默认离线测试中任意 `connect`/`connect_ex` 被拒绝。

`backend/tests/harness/architecture/test_core_dependencies.py`：3 passed。

- 真实 `backend/src/harness_core` 递归扫描零禁止导入。
- 动态导入字符串检查通过。
- 注入夹具中的绝对导入、函数内导入、`TYPE_CHECKING` 导入、相对导入越界全部被检出；正常相对导入、stdlib 和 `__init__.py` 内相对导入不被误报；临时注入不影响真实仓库扫描结果。

### 4.2 依赖、状态所有权与隐私审查

- Core 只导入标准库与 `harness_core` 自身；未导入 Web/ORM/模型/MCP/业务包，符合 ADR-0001 D02。
- 本批没有 Runtime 状态转换实现，`RunState` 仅定义不可变形状与转移规则；不存在 Loop/Adapter 写权威状态的路径。
- InMemory Journal 明确标注单进程事件循环内原子性，不声称崩溃恢复、跨进程 CAS 或 durable sequence。
- 事件/流只接受键名级安全 payload；Projector 白名单、SSE 投影和全链路隐私 canary 留待 Batch02/10。
- 未调用真实模型、生产数据库、真实用户数据或网络写接口。

## 5. 已知限制

- 没有 Runtime、Loop、Context Engine 和真实模型/工具/持久化；本批不能执行完整 Agent 任务。
- InMemory Journal 只保证单进程事件循环内原子性，不具备崩溃恢复、跨进程 CAS 或 durable sequence 持久性。
- canonical JSON 摘要（`canonical-json-v1`）为 Batch06 审批摘要的临时实现；审批绑定与重放测试尚未存在。
- 公开事件仅做键名级敏感字段拒绝，真正的 Projector 白名单、SSE 投影与隐私 canary 全链路属于 Batch02/10。
- `uv sync --locked` 未在本机完成，锁定工具链（ruff 0.17.3 / mypy 2.4.0 / pytest 9.2.0 / hatchling 1.33.0）需在联网环境或 CI 复核；本次本地结果使用相近版本执行。
- CI workflow 已提供，但本次本地未实际触发 GitHub Actions；结论只来自本地门禁。
- `backend/uv.lock` 在 Windows/Python 3.13.5 生成并通过 `--offline` 一致性检查；未在 Linux/3.12 上实际安装验证。
- `backend/tests/harness/conftest.py` 对 Windows asyncio 自管道做了受控放行；其他 connect 仍拒绝，但该测试基础设施细节需在后续批次保持审查。

## 6. 下一批准入条件

- Batch01 统一门禁 PASS，clean wheel 安装与仓库外导入成功（已满足）。
- 在可联网环境运行 `uv sync --locked`，确认锁定工具版本下 `backend/scripts/check.py --batch Batch01` 仍 PASS；触发一次 GitHub Actions `harness-offline`。
- Batch02 已在后续完成 Runtime/Loop、Registry→Policy→Executor 链路和公开事件，见 [`Batch02.md`](Batch02.md)；Batch01 本身仍不包含 Runtime。
- 真实外部写能力仍然关闭，直到 Batch06–07 的审批、幂等与未知结果核对通过。
