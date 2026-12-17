# 模型 Provider 配置与 Smoke

## 协议基线

首个适配器使用 OpenAI Chat Completions API。官方接口文档记录的路径是
`POST /v1/chat/completions`；本适配器接收包含完整路径的 endpoint URL。
文档核对日期：2026-10-30。请求/响应 fixtures 均为合成数据。

当前 token 限额参数为 `max_completion_tokens`；只有确认目标端点仍使用旧字段时，
才在可信 feature profile 中设置 `max_output_tokens_parameter` 为 `max_tokens`。
兼容端点的工具、流式、结构化输出、usage 和模型参数能力必须按目标服务单独声明。
Chat Completions 的 `parallel_tool_calls` 请求参数默认启用；`supports_parallel_tool_calls`
声明模型/端点是否可返回多个工具调用，`supports_parallel_tool_calls_parameter` 声明端点是否接受该请求参数。
适配器在参数受支持时总是发送它，包括显式发送 `false`；确认兼容端点不接受该参数时才设置后者为 `false`，让适配器省略字段。

参考：[OpenAI Chat Completions API reference](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)。

## 私有配置

将配置保存在仓库忽略的 `.local/harness-provider.json`。API Key 只放在指定环境变量，
不写入 JSON、命令行参数或日志。以下 profile 仅为示例，需按目标端点核实：

```json
{
  "endpoint_url": "https://api.openai.com/v1/chat/completions",
  "model": "replace-with-an-enabled-model",
  "provider_id": "openai",
  "api_key_env": "OPENAI_API_KEY",
  "timeout_seconds": 30,
  "feature_profile": {
    "supports_tools": true,
    "supports_stream": true,
    "supports_structured_output": true,
    "structured_output_mode": "json_schema",
    "supports_parallel_tool_calls": false,
    "supports_parallel_tool_calls_parameter": true,
    "usage_availability": "available",
    "max_output_tokens_parameter": "max_completion_tokens",
    "system_role": "system"
  }
}
```

未声明的模型 feature 默认关闭；标准 Chat Completions 参数受支持，非标准兼容端点可按上文显式关闭参数。
`usage_availability` 可取 `available`、`unavailable` 或
`unknown`；只有声明 `available` 时，流式请求才额外申请 usage chunk。不要因为一个
端点支持某能力就推断其他兼容端点也支持。带 `response_schema` 的请求要求 `json_schema`
模式；`json_object` 模式仅在未给出 Schema、但显式要求通用 JSON 对象时可用，Adapter
不会静默丢弃 Schema 约束。`feature_profile.structured_output_mode` 声明端点实际支持的
结构化输出模式（缺省 `json_schema`）；BYOK 绑定的 DeepSeek 端点由 host 按 endpoint 自动
派生为 `json_object`。Provider 声明 `json_object` 时，调用方必须只声明 `structured_output`
feature、不携带 `response_schema`，并在本地校验解析结果。

## 离线检查

在 `backend/` 目录执行：

```powershell
uv sync --locked
uv run --locked python scripts/check.py --batch Batch09
```

MockTransport 覆盖不需要 API Key 或网络写入。门禁会运行累计离线测试、合同/架构检查、
Ruff、mypy、构建和仓库外隔离导入。

## 可选真实端点 Smoke

只有在明确获准使用目标 Provider 和对应凭据后运行：

```powershell
$env:OPENAI_API_KEY = "<secret>"
uv run --locked python scripts/provider_smoke.py --config .local/harness-provider.json --max-model-calls 3 --max-output-tokens 256
```

脚本先发一个普通回答请求，再发一个必须实际调用合成只读目录 Fake 的请求；总调用上限为
3 次、总输出预算上限为 256 tokens。它将预算均分到每次可能的模型调用。Fake 不连接业务服务，不产生外部副作用。输出只包含
场景、终态、调用数和安全错误码，不包含回答、原始 Provider payload 或密钥。脚本不会
自动重试；遇到失败或未知结果时，应先核对 Provider 侧调用记录。
