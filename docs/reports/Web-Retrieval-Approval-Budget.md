# 联网检索审批与额度修复 · 2026-12-15

## 变更范围

依据 ARCHITECTURE.md §4、CONTRACTS.md §1.10 和 §7.8、docs/adr/ADR-0001.md、docs/migration/MIGRATION.md，以及 docs/superpowers/plans/2026-12-14-web-retrieval-r1.md。此次权限语义修订见 docs/adr/ADR-0050-web-retrieval-dynamic-deployment-and-credentials.md 和 docs/contracts/web-retrieval-v1.md v1.2。

- 后端 web_retrieval 模块保留单次发送的联网意愿、授权复核与通用 Run 预算。手动逐次批准，自动使用已有模型审核并可转人工，完全允许直接执行已授权调用。旧 confirm_each_call 不改变模式。
- 历史 *_per_run 字段沿用已保存的数值。搜索和抓取按同一 run_id 及 model_call_id 共享次数，抓取按 URL 去重。下一次模型调用重新计数，单次发送总费用可能增加。服务商 402 计入尝试，本地拒绝不计。成功遵循通用 ToolResult 契约省略 effect_started。
- Runtime engine.py 保留流中后续提案到达时已有的审批记录和调用意图。手动模式双提案争用一个名额、重启恢复和流失败撤权均已回归。
- 设置、聊天输入和审批面板同步更新。限制实际返回条数，接通响应字节上限及超时配置。最近结果按部署及版本写回，换钥清空旧结果。公开引用去除查询和片段，截断正文无原文存档时不标为已读。

## 离线验证

使用 backend/.venv/Scripts/python.exe。默认 uv 缓存写入受限，改用工作区缓存。初次回归暴露成功结果字段冲突、SQL 参数不匹配和旧断言，扩展评测发现流式审批检查点错误，修复后结果如下。定向回归与扩展集有重叠，数量分开记录。

| 检查 | 退出码 | 结果 |
| --- | --- | --- |
| uv sync --locked 和解释器路径 | 0 | PASS |
| 联网检索、审批、早派发、架构依赖、离线评测与双进程冷重放 | 0 | PASS，222 项，Starlette 弃用警告 1 条 |
| 补充模型审批调用次数、正文存档失败、配置写入检查 | 0 | PASS，5 项 |
| web-external-v1 模拟服务商评测 | 0 | PASS，10/10，14 次模拟外呼 |
| Ruff 与 7 个相关后端源文件 mypy | 0 | PASS |
| 全量 mypy src | 1 | FAIL，未修改的 otakuneko_services 与 otakuneko_infrastructure 下 8 个文件共 22 个错误 |
| 前端 TypeScript 和 5 个 Vitest 文件 | 0 | PASS，124 项 |
| 真实服务商、计费、浏览器 E2E、PostgreSQL | — | NOT RUN |

## 复验命令

在仓库根目录分别启动 PowerShell。前端使用本地安装的工具。pnpm 启动器尝试获取包管理器失败，默认系统临时目录下 Vitest 重命名失败，改用工作区临时目录后通过。

```powershell
Set-Location backend; (Get-Location).Path; $env:UV_CACHE_DIR="$PWD\.artifacts\uv-review"; $env:UV_OFFLINE="1"; uv sync --locked; if($LASTEXITCODE){exit $LASTEXITCODE}; uv run --locked python -c "import sys; print(sys.executable);assert sys.prefix.lower().endswith(r'backend\.venv')"; if($LASTEXITCODE){exit $LASTEXITCODE}; $tests=Get-ChildItem tests/harness/*/test_web_*.py; uv run --locked python -m pytest -p no:cacheprovider -q --tb=short @tests tests/harness/architecture tests/harness/contracts/test_model_approval_reviewer.py tests/harness/acceptance/test_batch06_approval.py tests/harness/integration/test_core_v2_early_dispatch.py tests/harness/security/test_core_v2_early_dispatch.py
uv run --locked python -m pytest -p no:cacheprovider -q --tb=short tests/harness/integration/test_web_retrieval_run.py tests/harness/integration/test_web_retrieval_p4.py tests/harness/integration/test_web_r1_acceptance.py -k "legacy_flag or without_saved_original or http_save"
uv run --locked python -m ruff check --no-cache --output-format concise src/harness_core/runtime/engine.py src/harness_adapters/web_retrieval.py src/harness_adapters/web_retrieval_budget.py src/harness_core/contracts/web_retrieval.py src/harness_core/tools/web_retrieval.py src/otakuneko_backend/web_retrieval_access.py src/otakuneko_backend/web_retrieval_deployment.py tests/harness/contracts/test_web_retrieval.py tests/harness/contracts/test_web_retrieval_adapter.py tests/harness/contracts/test_web_retrieval_budget.py tests/harness/integration/test_web_retrieval_run.py tests/harness/integration/test_web_retrieval_ui_config.py tests/harness/integration/test_web_retrieval_p4.py tests/harness/integration/test_web_retrieval_deployment.py tests/harness/integration/test_web_r1_acceptance.py tests/harness/integration/test_web_external_v1.py benchmark/web_external_v1.py;Write-Output "ruff exit $LASTEXITCODE";uv run --locked python -m mypy --cache-dir=.artifacts/mypy-web-review --follow-imports=silent src/harness_core/runtime/engine.py src/harness_adapters/web_retrieval.py src/harness_adapters/web_retrieval_budget.py src/harness_core/contracts/web_retrieval.py src/harness_core/tools/web_retrieval.py src/otakuneko_backend/web_retrieval_access.py src/otakuneko_backend/web_retrieval_deployment.py;Write-Output "targeted mypy exit $LASTEXITCODE";uv run --locked python -m mypy --cache-dir=.artifacts/mypy-web-review src
```

```powershell
Set-Location frontend; $env:TEMP="$PWD\node_modules\.cache\web-review";$env:TMP=$env:TEMP; node node_modules/typescript/bin/tsc --noEmit --incremental false;Write-Output "tsc exit $LASTEXITCODE";node node_modules/vitest/vitest.mjs run src/features/Settings/WebRetrievalSettings.test.tsx src/services/agent/client.test.ts src/components/chat/MessageSources.test.tsx src/components/chat/index.test.tsx src/components/chat/ChatInput.test.tsx
```

后续建议单独处理全量类型检查问题。未提交 Git commit，未启动其他批次。
