# Batch09 执行报告

日期：2026-10-30

范围：Chat Completions 模型适配器；没有进入 Batch10。

## 基线与协议

开始本批前核对并读取：

- [`ARCHITECTURE.md`](../../ARCHITECTURE.md)：Core 只定义 ModelGateway Port；Provider Adapter 在 Core 外；模型输出只形成提议；原始 reasoning、密钥和 Provider payload 不进入公开事件。
- [`CONTRACTS.md`](../../CONTRACTS.md)：请求使用标准 ModelRequest/ModelResponse/ModelStreamEvent；未知 usage 保持 `null`；工具参数无身份授权能力，调用仍由 Runtime/Registry/Schema/Policy/Executor 控制。
- [`ADR-0001.md`](../../docs/adr/ADR-0001.md)：依赖由外向内、服务端拥有可信身份、不得盲目重试未知结果。
- [`MIGRATION.md`](../../docs/migration/MIGRATION.md)：当前执行以 Batch01–Batch16 计划和 `docs/reports/` 的实际证据为准；Batch09 真实 Provider smoke 未完成前不声称集成验收通过。

本实现对照官方 **OpenAI Chat Completions API** 文档：
[Chat Completions API reference](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)，接口路径为 `POST /v1/chat/completions`，核对日期 2026-10-30。文档未声明独立 API 版本号；请求/响应 fixtures 是合成数据。适配器可配置完整 endpoint URL 和可信能力 profile，不将该 Provider 的功能假设套用于其他端点。

## 实现

- 增加 HTTPX Chat Completions Adapter、显式能力 profile、SSE data-frame reader 和 Provider-neutral 安全错误分类。
- 保守 profile 默认关闭 tools/stream/structured output 和并行工具调用能力；标准 Chat Completions 请求在端点支持该参数时显式发送并行开关的 true/false，非标准兼容端点可设置参数支持为 false 以省略字段。只在 usage 声明可用时为流式请求申请 usage chunk。
- 完整解析工具参数，解析前按原始 UTF-8 字节限制；拒绝重复 JSON key、超限载荷、身份字段和不符合工具输入 Schema 的参数。预校验应用同一套 Schema `default` 规则，但提案保留模型原始参数，由 Core 负责后续规范化。参数完整有效后才产生工具提议；真实执行仍留在 Runtime 的既有控制链中。
- Structured output profile 不静默丢弃请求 Schema：Schema 请求只用 `json_schema`；无 Schema 的通用结构化请求需显式使用 `json_object`。
- 流式文本作为增量事件；完整校验的工具提案以 `proposal-json-ascii-v1` chunks 发出，每个公开事件保持 32 KiB 上限，且只有完整结束后输出 Completed。截断/断流输出安全失败事件，不输出半截调用提议。Provider reasoning 和原始错误正文不进入事件/异常。
- 凭据从服务端配置对象注入 Authorization header，配置 repr 隐去密钥；请求不自动重试。HTTP 错误分类不回显响应正文；usage 缺失保留为 `null`。
- 增加限额 smoke 脚本与运行手册。Smoke 将总输出 token 上限均分到最多 3 次模型调用，第二场景必须实际调用合成只读 Fake 工具；不满足调用/工具场景时安全失败。

## 验收结果

| 检查 | 命令/方式 | 结果 |
|---|---|---|
| 依赖同步（最终复核） | `uv sync --locked` | FAIL；exit 1；uv 报告当前 `pyproject.toml` 与既有 `uv.lock` 不一致，需要更新锁文件；本次未修改这两项既有依赖文件 |
| Python 环境 | `uv run --locked --no-sync python -c "import sys; print(sys.executable)"` | PASS；确认执行环境为 `backend/.venv/Scripts/python.exe` |
| 功能/合同/流式/安全定向测试 | `uv run --locked --no-sync python -m pytest -p no:cacheprovider tests/harness/contracts/test_batch09_model_adapter.py tests/harness/integration/test_batch09_streaming.py tests/harness/security/test_batch09_provider_payload.py -q` | PASS；30 passed |
| Smoke CLI 安全预检（初始 Batch09 验收） | `uv run --locked python scripts/provider_smoke.py --help`；用 `--max-model-calls 2` 运行参数拒绝路径 | PASS；帮助 exit 0；非法限额按预期 exit 2，在读配置/凭据前退出，没有发出 Provider 请求 |
| Ruff（本次文件） | `uv run --locked --no-sync python -m ruff check src/harness_adapters/model tests/harness/contracts/test_batch09_model_adapter.py tests/harness/integration/test_batch09_streaming.py` | PASS；exit 0 |
| 格式（本次文件） | `uv run --locked --no-sync python -m ruff format --check src/harness_adapters/model tests/harness/contracts/test_batch09_model_adapter.py tests/harness/integration/test_batch09_streaming.py` | PASS；7 files already formatted |
| 类型（本次 adapter） | `uv run --locked --no-sync python -m mypy src/harness_adapters/model` | PASS；5 source files |
| 累计离线门禁复核 | `uv run --locked --no-sync python scripts/check.py --batch Batch09` | FAIL；pytest PASS（372 passed、2 个既定 skip）；全仓 Ruff/格式/mypy 因未纳入本次范围的 `otakuneko_services`、`otakuneko_infrastructure` Batch11 工作区代码及未安装的 `psycopg` 失败。此前 368 passed 的统一门禁是本次 review 修复前的结果，不能代替当前复核 |
| Provider 实际端点 Smoke | `scripts/provider_smoke.py` | NOT RUN；本次没有获准使用真实 Provider 凭据/调用。按计划，真实端点集成验收仍待完成 |
| 锁定依赖同步（2026-11-03） | `uv sync --locked` | PASS，exit 0；Resolved 34 packages |
| 累计离线门禁复核（2026-11-03） | `uv run --locked python scripts/check.py --batch Batch09` | PASS，exit 0；Ruff、格式、mypy 111 个源文件、pytest 394 passed / 2 个既定 skip、构建、隔离安装与仓库外导入均通过 |
| Provider 实际端点 Smoke（2026-11-03） | `uv run --locked --env-file .env python scripts/provider_smoke.py --config .local/harness-provider.json --max-model-calls 3 --max-output-tokens 256` | PASS，exit 0；plain succeeded（1 次模型调用），fake-read-tool succeeded（2 次模型调用、1 次真实 Fake 工具调用），total 3/3 |
| 远程 CI | GitHub Actions | NOT RUN |

本次修复没有修改依赖定义或锁文件。uv 的 locked 同步最终因现有 `pyproject.toml` 与 `uv.lock` 不一致而失败；为保留该工作区依赖改动，复核命令使用同一 `backend/.venv` 并加 `--no-sync`。Batch09 定向代码检查通过；累计 pytest 通过。全仓 lint/type 当前会检查同一工作区中尚未完成的 Batch11 文件，因此该复核不能记录为统一门禁 PASS。统一门禁创建的 pytest 临时目录位于 `backend/.artifacts` 并完成清理。2026-11-03 在锁文件已修复、psycopg 已安装后复跑统一门禁并通过，见上表新行；本段保留当时结论。

## 独立 Review 修复（2026-10-30）

- 明确区分模型是否允许并行工具调用与端点是否接受 `parallel_tool_calls` 请求参数；兼容端点可显式禁用参数。
- Adapter 用 `normalize_arguments` 的副本校验 Schema 默认值，但不修改 `ToolProposal.arguments`。
- 更新 `CONTRACTS.md` A.5：规范已校验工具提案的 ASCII JSON 分块载荷、序号重组规则、单事件载荷上限和中断时丢弃规则。
- 回归覆盖请求参数 true/false/省略、Schema 默认值，以及 40 KiB 工具参数的流事件重组；定向测试 30 passed。

## 已知限制

- 2026-11-03 已通过 DeepSeek `deepseek-flash` 的真实端点 smoke（3 次调用）；其他 Provider 仍需按各自服务文档设置 feature profile 并单独验证，不能由本次结果外推。
- 不支持 Chat Completions 之外的接口、非标准工具调用格式或自动重试。
- 本次 smoke 只覆盖 plain 回答与一次合成只读工具调用，不等同于所有模型能力/错误路径的端点验证。

## 真实 Provider smoke 补录（2026-11-03）

- 目标：DeepSeek Chat Completions，`https://api.deepseek.com/chat/completions`，模型 `deepseek-flash`。官方文档核对日期 2026-11-03：[首次调用 API](https://api-docs.deepseek.com/zh-cn/)、[Chat Completions API](https://api-docs.deepseek.com/zh-cn/api/create-chat-completion)。
- 能力声明：`supports_tools=true`、`supports_stream=true`、`supports_parallel_tool_calls_parameter=false`（DeepSeek 文档未声明 `parallel_tool_calls` 请求参数，适配器省略该字段）、`usage_availability=unknown`、`max_output_tokens_parameter=max_tokens`。
- 凭据：API key 只放在 Git 忽略的 `backend/.env`，通过 `uv run --env-file` 注入；没有写入 JSON、命令行参数或日志，报告不回显。
- 结果：plain succeeded（1 次模型调用）；fake-read-tool succeeded（2 次模型调用、1 次真实 Fake 只读工具调用）；total 3/3，exit 0。未自动重试，未打印回答、密钥或原始 Provider payload。
- 限制：只证明该 DeepSeek 端点/模型组合；其他端点仍需自己的配置与验证。
