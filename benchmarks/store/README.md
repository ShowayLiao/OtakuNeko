# 供应商密钥存储

`store/` 用于集中管理 benchmark 真实模型调用的供应商配置与密钥。

- `providers.example.json`：模板，可提交；`api_key` 留空，靠 `api_key_env` 从环境变量读取。
- `local/providers.json`：你的真实配置，**已 gitignore**，不会进入仓库。

## 使用

1. 复制模板：`Copy-Item benchmarks\store\providers.example.json benchmarks\store\local\providers.json`
2. 填好 `endpoint` / `model` / `provider_id`；密钥二选一：
   - 推荐：只填 `api_key_env`（如 `DEEPSEEK_API_KEY`），把 key 放到用户级环境变量：
     `setx DEEPSEEK_API_KEY "sk-..."`
   - 或仅在本地文件 `local/providers.json` 中填 `api_key`（绝不提交）。
3. 运行：`.\benchmarks\run-context.ps1 -Suite cache-v1 -Mode live -Provider deepseek -AllowPaid`

脚本把 profile 映射为 `HARNESS_MODEL_*` 环境变量并只在本进程内生效；不会打印密钥。
环境变量名与 `backend/src/harness_host/model_injection.py` 读取的配置一致：
`HARNESS_MODEL_ENDPOINT` / `HARNESS_MODEL_NAME` / `HARNESS_MODEL_PROVIDER` / `HARNESS_MODEL_API_KEY`，
可选 `HARNESS_MODEL_MAX_CONTEXT_TOKENS` / `HARNESS_MODEL_TIMEOUT_SECONDS` 等。

## 设计建议

- 密钥与测试集分离：测试集/基线可提交，密钥只在 store/local 或环境变量。
- 绝不把 key 写入 `dataset.json`、命令行参数或报告；报告中只记录 provider/model/host。
- 需要更强保护时，可把 `local/providers.json` 的读取替换为 Windows DPAPI
  （`ProtectedData.Protect`）密文；接口已隔离在脚本的 `Resolve-ProviderProfile` 内。
