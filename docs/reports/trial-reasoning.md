# 体验模型思考强度

基线 4e066837eac8b00ee1c0bfd0f1749551ed3493ac，分支 feat/trial-reasoning。

菜单 3 在接口地址后设置 reasoning_policy，0 关闭，1 低，2 高，3 最高。旧配置默认 off。使用 DeepSeek Flash 时模型名填 deepseek-flash，最高档对应 max。重载后，已有绑定按原档位 ID 取新配置。新增 ID 需在发码时指定。思考会占用输出额度，管理员需核对价格和预算。个人模型设置不变。

修改 scripts/manage_invites.ps1、后端 trial.py、trial_model.py、agent_http_api.py、agent_assist_api.py 和 test_cloud_foundations.py。由服务端档位控制运行和上游请求，复用既有思考协议、预算预扣和结算。

## 离线验证

在 backend 下执行，以下命令均 PASS，退出码 0。

- uv sync --locked
- uv run --locked python -c "import sys;print(sys.executable)" 确认为当前工作树 backend/.venv。
- uv run --locked python -m pytest -q tests/backend/unit/test_cloud_foundations.py tests/backend/unit/test_cloud_rfc03_04_completions.py tests/backend/integration/test_cloud_trial_http.py tests/backend/unit/test_trial_invite.py tests/backend/contracts/test_trial_service.py tests/backend/integration/test_agent_assist_api.py tests/backend/integration/test_agent_assist_tasks.py tests/backend/architecture/test_dependencies.py tests/harness/architecture --tb=short，112 passed，Starlette 有一条弃用警告。覆盖多轮推理输入预扣、模拟上游请求、旧配置、额度结算、敏感字段保护、辅助功能和架构依赖。
- uv run --locked python -m ruff check (git diff --name-only --relative -- '*.py')
- git diff --check
- PowerShell Parser.ParseFile 加载 Action-ConfigureProfile 和 Read-DefaultInput，模拟读写、输入和容器状态。逐次输入无效值再输入 0、1、2、3、空值，解析保存结果为 off、low、high、max、max。未操作实际配置。

NOT RUN 包括真实模型、容器重载、实际多轮工具调用、完整批次门禁、PostgreSQL 和部署。本次仅作本地功能验证。
