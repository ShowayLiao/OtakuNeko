# MCP 动态注册与热更新 — 实施契约与任务分工（2026-11-23）

本文件是 P1–P6 实施的唯一接口契约。多人并行时，**只修改自己负责的文件**；跨文件契约以本文为准，如需变更先在共享任务里提出并由 Lead 更新本文。

## 0. 目标与硬约束（摘要）

完整需求见用户上下文；必须满足：

- 用户从前端添加 MCP 服务（Streamable HTTP、none/bearer/headers/oauth），后端验证、加密持久化、发现工具，**不重启、不改业务代码**即可被后续 Agent Run 使用。
- 沿用现有架构：Core `CapabilityRegistry`/`ToolPolicy`/`ToolExecutor`/Journal 语义不变；业务后端持有注册管理与 OAuth；`harness_core` 不导入 MCP SDK / 业务包。
- 凭据 AES-GCM 加密、密钥在 DB 外；API/日志/Journal 永不输出 Secret 明文。
- endpoint 出站策略：Loopback HTTP/HTTPS + 公网 HTTPS 允许；非 loopback HTTP、私有/链路本地/保留/云元数据地址、userinfo、重定向绕过、任意 stdio 全部拒绝。
- 第三方工具默认保守策略：非 READ、HIGH risk、必须审批（approval_policy_ref）、不可自动重试、不可用工具名/注解推断只读或可信。
- 同一 Run 工具定义固定（快照 + 版本）；变更后旧 Run 得到 `tool_definition_changed` 类可诊断错误；删除/禁用立即阻止新调用。
- 不新增第二套工具注册表；`CachedMcpCatalog` 保留为 builtin/UI 目录缓存，动态目录以 DB + `McpCatalogService` 为唯一真相。

## 1. 文件所有权（write scope）

| 负责方 | 文件 |
| --- | --- |
| Lead | `backend/src/harness_host/mcp_composition.py`、`backend/src/otakuneko_backend/mcp/catalog_service.py`、`backend/src/otakuneko_backend/browser_agent.py`、`backend/src/otakuneko_backend/http_api.py`、`backend/src/otakuneko_backend/config.py`（如需）、本契约文档、迁移文件 `backend/migrations/{sqlite/0014,postgresql/0013}_mcp_dynamic_registration.sql`、`backend/src/otakuneko_backend/mcp/ids.py` |
| `mcp-registration` | `backend/src/otakuneko_backend/mcp/credentials.py`、`registration_store.py`、`registration_service.py`、`api.py`；测试 `backend/tests/backend/{unit,integration,security}/test_mcp_registration*.py`、`test_mcp_credentials.py` |
| `mcp-discovery` | `backend/src/harness_adapters/business/transport.py`（增强，保持现有 API 兼容）、`remote_discovery.py`、`remote_executor.py`；`backend/scripts/mcp_dynamic_fixture.py`；测试 `backend/tests/backend/{integration,security}/test_mcp_remote_*.py`、`backend/tests/harness/unit/` 下 transport 测试 |
| `mcp-frontend`（P4，后启动） | `frontend/src/**` MCP 相关 |
| `mcp-oauth`（P5，后启动） | `backend/src/otakuneko_backend/mcp/oauth_flow.py`、`backend/src/otakuneko_backend/mcp/oauth_store.py`；`backend/scripts/mcp_oauth_fixture.py`；测试 `backend/tests/backend/{unit,integration,security}/test_mcp_oauth*.py`。`api.py` 的 authorize/revoke/callback 路由由 Lead 接线，oauth 模块不 import http_api。 |

禁止：修改 `harness_core/**`（除非 Lead 明确批准最小变更）；修改他人 scope 文件；`git commit`；删除未跟踪工作；运行全局 Python。

## 2. 环境与命令

所有 Python 命令在 `backend/` 目录、使用 uv 环境：

```powershell
cd backend
uv sync --locked
uv run --locked python -c "import sys; print(sys.executable)"   # 必须指向 backend/.venv
uv run --locked python -m pytest tests/backend/... -q
uv run --locked python -m ruff check src/...
uv run --locked python -m mypy src     # 若耗时过长可只做定向；报告实际命令
```

mcp SDK 2.3.0、httpx2 2.16.0 已安装（business-mcp extra 在 dev 依赖中）。Windows 沙箱若报 Ruff `0xC0000142` 等，按 AGENTS.md 处理。

## 3. 标识、版本、descriptor 契约（`otakuneko_backend/mcp/ids.py`，Lead 已写）

```python
MCP_CAPABILITY_PREFIX = "mcp_"
def mcp_capability_id(server_id: str, tool_name: str) -> str
# 稳定、可复现、长度 <= 64（模型/OpenAI 工具名限制），字符集 [A-Za-z0-9_-]
# server 段: server_id 若匹配 ^[a-z0-9_-]{1,16}$ 则原样, 否则 "s"+sha1(server_id)[:12]
# tool 段:   若匹配 ^[A-Za-z0-9_-]{1,40}$ 则原样, 否则 "t"+sha1(tool_name)[:16]
# 结果 = "mcp_" + server段 + "_" + tool段；若超 64 用 sha1 截断兜底
def capability_version_for_revision(revision: int) -> str   # f"1.0.{revision}"
def revision_from_capability_version(version: str) -> int | None
def canonical_tool_descriptor(*, name, title, description, input_schema, read_only_hint) -> dict[str, Any]
# 规范化：只保留 name/title/description/input_schema/read_only_hint，json 可序列化，sorted dict；
# description 去空白；input_schema 深拷贝并排序键
def descriptor_digest(descriptor: Mapping[str, Any]) -> str  # sha256(canonical json, sort_keys, ensure_ascii=False)
```

- 原始 MCP `tool_name` 必须单独持久化，用于 `tools/call` 转发；不得由 capability_id 反推。
- 不同 server 同名工具 → 两个不同 capability_id（这是预期行为）。
- `capability_version` = `1.0.<revision>`，revision 从 1 开始；descriptor_digest 变化 → revision+1（store 负责）；schema 变化同时也换版本。

## 4. 数据库（Lead 已完成迁移，registration 只写 SQL 访问代码）

迁移文件（已提交到工作树，勿改）：
- sqlite `backend/migrations/sqlite/0014_mcp_dynamic_registration.sql`
- postgresql `backend/migrations/postgresql/0013_mcp_dynamic_registration.sql`

表（详见迁移文件）：
- `mcp_servers`：server_id PK、owner_id、display_name、endpoint、transport='streamable_http'、auth_type none|bearer|headers|oauth、credential_ref、header_names(JSON 数组，仅名称，不含值)、auth_status not_configured|configured|authorized|reauth_required、enabled、status pending_verification|connecting|available|degraded|reauth_required|disabled|error、timeout_seconds、config_revision、discovery_revision、last_error_code、last_checked_at、last_success_at、created_at、updated_at。
- `mcp_credentials`：credential_id PK、ciphertext、key_version、created_at、updated_at。
- `mcp_server_tools`：(server_id, tool_name, revision) PK、capability_id、capability_version、descriptor_hash(64 hex)、title、description、input_schema(JSON)、read_only_hint、descriptor(JSON)、discovered_at、is_current；**历史行保留**（旧 Run 快照可重建）；current 唯一索引 (server_id,tool_name) WHERE is_current=1；capability_id 在 current 中全局唯一。
- `mcp_catalog_state`：singleton=1、revision、descriptor_set_hash、updated_at。**只在“可调用工具集合”或可用性变化时 revision+1**。初始无行时视为 revision=0、hash=sha256("[]")。
- `mcp_run_tool_snapshots`：run_id PK、snapshot_id(64)、catalog_revision、descriptor_set_hash、snapshot(JSON)、created_at。
- `mcp_oauth_clients`、`mcp_oauth_transactions`：P5 使用。

SQL 访问约定：
- 用 `SqliteDatabase.transaction()` / `PostgresDatabase.transaction()` + `SqlExecutor`（`backend/src/otakuneko_infrastructure/database.py`）。占位符统一 `?`，`SqlExecutor.execute` 自动转换；时间参数用 `SqlExecutor.date_value(...)`（传入 ISO8601 字符串），JSON 参数用 `json_value(...)`；`enabled`/`is_current` 在 PG 是 BOOLEAN，sqlite 是 0/1 —— 写 dialect 分支或最新行读取时归一 `bool(...)`。
- 迁移 runner 要求每个 dialect 版本从 0001 连续；本次已按方言各加一格，不要新增迁移文件。
- 所有多表写入必须单事务（create/update/delete/replace_discovery/credential 与 server 行补偿二选一，优先同事务）。

## 5. 加密凭据 `mcp/credentials.py`（registration 负责）

```python
CREDENTIAL_KEY_ENV = "OTAKUNEKO_MCP_CREDENTIAL_KEY"   # urlsafe base64 32 bytes，可选
CREDENTIAL_KEY_FILE_NAME = "mcp-credential.key"

class CredentialError(RuntimeError):
    code: Literal["credential_key_missing","credential_decrypt_failed","credential_corrupt"]

@dataclass(frozen=True, slots=True)
class CredentialCipher:
    key: bytes = field(repr=False)
    key_version: str        # sha256(key).hex()[:8]
    @classmethod
    def load(cls, config: BackendConfig) -> CredentialCipher
    # 密钥来源优先级：环境变量 OTAKUNEKO_MCP_CREDENTIAL_KEY -> 文件
    # 文件路径 = Path(config.agent_data_dir or Path(config.sqlite_path).parent / "browser-agent") / "mcp-credential.key"
    # 文件/目录不存在则创建（32 随机字节，写权限最小化尽力而为；Windows 上记录说明即可）。
    # 环境变量格式非法/文件损坏 -> CredentialError("credential_key_missing"/"credential_corrupt")
    def encrypt(self, payload: Mapping[str, Any]) -> str   # "v1.<key_version>.<base64url(nonce(12)+ciphertext)>"，AESGCM，payload 为 canonical JSON
    def decrypt(self, token: str) -> dict[str, Any]       # 坏 token/密钥不匹配 -> CredentialError("credential_decrypt_failed")

class CredentialStore:
    def __init__(self, database: SqliteDatabase | PostgresDatabase, cipher: CredentialCipher)
    def save(self, credential_id: str | None, payload: Mapping[str, Any]) -> str   # 返回 credential_id
    def load(self, credential_id: str) -> dict[str, Any]                            # 缺失 -> CredentialError("credential_corrupt")
    def delete(self, credential_id: str) -> None
```

要求：`cryptography` 包（检查 backend 依赖是否已有；若无，加进 backend `pyproject.toml` dependencies 并在报告中说明——只加这一个依赖，优先 `cryptography` 已安装则直接用）。任何异常/日志都不得包含明文密钥或 payload。payload 形状按 auth_type：
- bearer: `{"kind":"bearer","token":str}`
- headers: `{"kind":"headers","headers":[["Name","value"],...]}`
- oauth: `{"kind":"oauth","access_token","refresh_token"|None,"expires_at"|None,"scope"|None,"token_type"|None,"issuer","client_id","client_secret"|None,"authorization_endpoint","token_endpoint","resource"|None,"registration_endpoint"|None,"token_endpoint_auth_method"}`（P5 使用，P1/P2 只需能存取任意 dict）

## 6. 注册持久层 `mcp/registration_store.py`（registration 负责）

```python
STATUSES = {"pending_verification","connecting","available","degraded","reauth_required","disabled","error"}
AUTH_STATUSES = {"not_configured","configured","authorized","reauth_required"}

@dataclass(frozen=True, slots=True)
class McpServerRecord:  # 与 mcp_servers 行一一对应；header_names: tuple[str,...]
@dataclass(frozen=True, slots=True)
class McpToolRecord:
    server_id, tool_name, revision, capability_id, capability_version, descriptor_hash,
    title: str|None, description: str, input_schema: Mapping, read_only_hint: bool|None,
    descriptor: Mapping, discovered_at: str, current: bool
@dataclass(frozen=True, slots=True)
class CatalogChange: revision:int; descriptor_set_hash:str

class StaleConfigRevisionError(RuntimeError): ...   # code="stale_config_revision"

class RegistrationStore:
    def __init__(self, database: SqliteDatabase | PostgresDatabase)
    # --- servers ---
    def list_servers(self, *, owner_id: str | None = None) -> tuple[McpServerRecord, ...]
    def get_server(self, server_id: str) -> McpServerRecord | None
    def create_server(self, record: McpServerRecord, *, tools: Sequence[McpToolRecord], credential: CredentialStore | None, credential_payload: Mapping | None) -> McpServerRecord
        # 单事务：插入 server + tools(is_current=1) + 可选 credentials 行；返回带 credential_ref 的记录
    def update_server(self, server_id: str, *, fields: Mapping[str, Any], expected_config_revision: int | None) -> McpServerRecord
        # fields 仅允许白名单列；config_revision = 旧+1；expected 不匹配 -> StaleConfigRevisionError；单事务
    def update_config_with_tools(self, server_id: str, *, fields, tools, credential_action: Literal["keep","replace","clear"], credential_payload, expected_config_revision) -> tuple[McpServerRecord, CatalogChange]
        # PATCH 触发重新发现成功后：更新 config + 替换 tools + 凭据动作，单事务，自动 bump catalog state
    def set_health(self, server_id: str, *, status: str, auth_status: str | None, error_code: str | None, checked_at: str, success_at: str | None) -> CatalogChange | None
    def delete_server(self, server_id: str) -> CatalogChange   # 单事务：删 credentials+server（tools cascade），bump catalog
    # --- tools ---
    def replace_discovery(self, server_id: str, *, tools: Sequence[McpToolRecord], status: str, auth_status: str | None, error_code: str | None, now: str) -> tuple[CatalogChange | None, tuple[McpToolRecord, ...]]
        # 单事务：按 tool_name 复用(相同 descriptor) or revision+1 新增行；旧行 is_current=0；新行 is_current=1；
        # 本次未出现的旧 current 行 -> is_current=0（保留历史）；若有效工具集变化 -> bump catalog revision 并返回；失败时(status=degraded/error)不覆盖工具，仅 set health。
    def current_tools(self, *, owner_id: str | None = None, server_id: str | None = None) -> tuple[McpToolRecord, ...]
        # 只返回：server enabled=1 AND server status='available' AND tool.is_current=1
    def tool_at_revision(self, capability_id: str, revision: int) -> McpToolRecord | None   # 含历史行
    def tool_current(self, capability_id: str) -> McpToolRecord | None
    # --- catalog / run snapshots ---
    def catalog_state(self) -> CatalogChange
    def save_run_snapshot(self, run_id: str, *, snapshot: Mapping[str, Any], catalog_revision: int, descriptor_set_hash: str) -> str   # 返回 snapshot_id；已存在则原样返回既有 snapshot_id（幂等，不覆盖）
    def load_run_snapshot(self, run_id: str) -> dict[str, Any] | None
    def prune_run_snapshots(self, *, keep_after: str) -> int  # 可选保留策略，P6 用；可先不实现
```

实现注意：
- `replace_discovery` 遇到 descriptor 未变的工具：不要新增 revision（复用现有 current 行，可更新 discovered_at？不必）；旧的 current 行必须 is_current=0，但历史保留。
- 单事务中计算 catalog state：有效集合定义 = 所有 `mcp_servers.enabled=1 AND status='available'` 的 server 的 current tools，按 capability_id 排序的 (capability_id, capability_version, descriptor_hash) 列表；hash 变化才 revision+1。初始无行时 revision=0、hash=descriptor_digest 空集表示。
- `tool_at_revision` 用索引 (capability_id, revision)；返回 history 行供旧 Run 重建定义。
- 所有读方法返回 dataclass；不得在 SQL 层拼用户输入（参数化）。

## 7. 注册服务 `mcp/registration_service.py`（registration 负责）

依赖注入（构造参数，便于测试）：
```python
class McpRegistrationService:
    def __init__(self, *, store: RegistrationStore, credentials: CredentialStore,
                 discover: Callable[..., Awaitable[DiscoveryResult]] = discover_server_tools,
                 clock: Callable[[], datetime] = utcnow, allow_private_network: bool = False)
```

核心类型：
```python
@dataclass(frozen=True, slots=True)
class McpServerCandidate:   # API 输入（已由 api.py 校验基本形状）
    display_name: str
    endpoint: str
    transport: str = "streamable_http"
    auth_type: Literal["none","bearer","headers","oauth"] = "none"
    credential: Mapping[str, Any] | None = None   # 明文仅存于内存，立即加密
    headers: Mapping[str, str] = {}               # 仅 auth_type=headers 时允许；名称去重、禁止传输边界字段
    timeout_seconds: float = 10.0
    enabled: bool = True
@dataclass(frozen=True, slots=True)
class McpProbeResult:  # 不落库的探测结果
    server_name: str|None; server_version: str|None; protocol_version: str|None
    tools: tuple[McpToolView, ...]
@dataclass(frozen=True, slots=True)
class McpToolView:  # API DTO
    tool_name: str; capability_id: str; capability_version: str; title: str|None
    description: str; input_schema: Mapping; read_only_hint: bool|None
@dataclass(frozen=True, slots=True)
class McpServerView:  # API DTO（列表/详情）
    server: McpServerRecord; tools: tuple[McpToolView, ...]; auth_configured: bool
```

方法（全部 async，HTTP 层等待）：
```python
async def probe_candidate(self, *, owner_id: str, candidate: McpServerCandidate) -> McpProbeResult
    # 校验 endpoint（transport.validate_endpoint_url）与 headers；用 candidate 凭据直接发现；不落库
async def create_server(self, *, owner_id: str, candidate: McpServerCandidate) -> McpServerView
    # endpoint 校验 -> 探测 -> 成功才事务性创建（server+tools+credential）；status='available', auth_status 计算；
    # 失败：抛 McpRegistrationError(code) 且不留下任何行；零工具也算成功
async def update_server(self, *, owner_id: str, server_id: str, patch: McpServerPatch) -> McpServerView
    # 支持 display_name/enabled/endpoint/auth_type/credential(keep|replace|clear)/headers/timeout_seconds/expected_config_revision
    # 配置变化(endpoint/auth/headers/credentials) 时必须重新探测，成功后才应用；仅 enabled/display_name 变化不探测
    # enabled=False -> status='disabled'；enabled=True -> 探测成功后 available
async def delete_server(self, *, owner_id: str, server_id: str) -> None
    # owner 校验（不匹配按 not_found 处理）；删除凭据与注册
async def refresh_server(self, *, owner_id: str, server_id: str) -> McpServerView
    # 用已存凭据重新发现；失败 -> status=degraded/reauth_required/error，保留上次成功工具（current 不改），catalog 不因失败而移除工具
    # 但若 server 已 enabled 且仍 available? 失败置 degraded 后 current_tools 不再返回 -> 需要 store 语义支持"降级时工具是否可调用"。
    # 决策：失败时 status='degraded'，current 工具保留，但 catalog_service 的可用性策略把 degraded 视为不可调用（新 Run 不进入快照）；
    # 因此 replace_discovery 失败路径不 bump 成功 catalog；store.set_health 需要按 status 影响 catalog state（degraded 时有效集合排除该 server）。
async def list_servers(self, *, owner_id: str) -> tuple[McpServerView, ...]  # 读只按 owner 隔离
async def get_server(self, *, owner_id: str, server_id: str) -> McpServerView
async def tools_for_server(self, *, owner_id: str, server_id: str) -> tuple[McpToolView, ...]
```

`McpRegistrationError(code, message)` 统一错误码（API 映射 400/404/409/502/503）：
`invalid_endpoint`、`endpoint_not_allowed`、`invalid_headers`、`invalid_credential`、`authentication_required`、`network_error`、`timeout`、`protocol_error`、`schema_invalid`、`too_many_tools`、`response_too_large`、`not_found`、`stale_config_revision`、`credential_unavailable`、`internal_error`。
所有 message 不含 endpoint 的 userinfo/headers/token；发现错误来自 `DiscoveryError.code` 映射。

auth_status 计算：auth_type=none → 'configured'；bearer/headers 且 credential 存在 → 'configured'；oauth → 'authorized'（P5 前 oauth 直接拒绝：`McpRegistrationError("authentication_required")` 且提示 P5 未启用——P1/P2 不实现 oauth）。

## 8. 出站策略与 SDK 适配（discovery 负责）

### 8.1 `harness_adapters/business/transport.py`（增强，保持兼容）

保留现有 `MCPTransportError`、`valid_mcp_endpoint(url)`（旧语义/旧 path 规则不改，现有 discovery.py 依赖）、`open_mcp_client(url, bearer_token, ...)` 位置参数兼容。

新增：
```python
MCP_ENDPOINT_MAX_LENGTH = 2048
MAX_CUSTOM_HEADERS = 16
MAX_HEADER_VALUE_LENGTH = 1024
FORBIDDEN_HEADER_NAMES = {"host","content-length","content-type","transfer-encoding","connection","keep-alive","proxy-authorization","proxy-connection","te","trailer","upgrade","accept","accept-encoding","user-agent"}  # 传输边界/由 SDK 控制的字段一律拒绝

class McpEndpointError(ValueError):
    code: Literal["invalid_endpoint","insecure_scheme","forbidden_address","invalid_headers","credentials_in_url"]

@dataclass(frozen=True, slots=True)
class McpEndpoint:
    url: str; host: str; port: int|None; loopback: bool

def validate_endpoint_url(url: str, *, allow_private_network: bool = False) -> McpEndpoint
# 规则：仅 http/https；长度<=2048；禁止 userinfo/query/fragment；host 必填；端口合法；
# http 仅允许 loopback（127.0.0.1/::1/localhost/[::1]）；https 禁止 loopback?? 允许 https loopback；
# 禁止 0.0.0.0、link-local 169.254/fe80、云元数据 169.254.169.254/100.100.100.200、多播、保留/文档地址、
# 非 loopback 私网(10/8,172.16/12,192.168/16,fc00::/7) 默认禁止（allow_private_network=False 扩展点）；
# 公网 HTTPS 任意主机名允许，但连接前做 DNS 解析校验（见下）。
def validate_custom_headers(headers: Mapping[str,str]) -> tuple[tuple[str,str],...]
# 名称去重(大小写不敏感)、RFC token、禁止 FORBIDDEN_HEADER_NAMES(大小写不敏感)、值长度、禁止控制字符/CRLF
async def resolve_and_validate(host: str, port: int|None, *, allow_private_network: bool = False) -> None
# getaddrinfo(host) 解析；所有解析结果必须通过地址分类（公网 HTTPS 不允许私网/回环/保留；loopback 仅允许 loopback 地址）；
# 解析失败 -> McpEndpointError("invalid_endpoint")
@asynccontextmanager
async def open_mcp_client(url: str, bearer_token: str | None = None, *, headers: Sequence[tuple[str,str]] = (), timeout: float = 10.0, mode: str = "auto", follow_redirects: bool = False, allow_private_network: bool = False)
```

`open_mcp_client` 必须：`follow_redirects=False`；调用 `validate_endpoint_url` + `resolve_and_validate`（DNS rebinding 防护）；headers 合并（自定义在前，Authorization 由 bearer 注入且不允许被自定义覆盖）；使用 `Client(transport, mode=mode)`（`mode="auto"` 支持新协议协商 + legacy 回退；现有内置调用保持 `mode="legacy"` 语义或默认 auto 时确认内置 media 兼容——由 discovery 验证 test_mcp_catalog.py 不回归）。

### 8.2 `harness_adapters/business/remote_discovery.py`（discovery 负责）

```python
MCP_DISCOVERY_TIMEOUT_SECONDS = 10.0
MCP_DISCOVERY_MAX_TOOLS = 200
MAX_TOOL_NAME_LENGTH = 120
MAX_TOOL_DESCRIPTION_LENGTH = 4_000
MAX_TOOL_TITLE_LENGTH = 200
MAX_TOOL_SCHEMA_BYTES = 65_536
MAX_DESCRIPTOR_SET_BYTES = 512_000

@dataclass(frozen=True, slots=True)
class McpAuthMaterial:
    auth_type: Literal["none","bearer","headers","oauth"]
    bearer_token: str|None = None
    headers: tuple[tuple[str,str], ...] = ()

@dataclass(frozen=True, slots=True)
class DiscoveredTool:
    name: str; title: str|None; description: str
    input_schema: Mapping[str, Any]; read_only_hint: bool|None
    descriptor: Mapping[str, Any]; descriptor_hash: str

@dataclass(frozen=True, slots=True)
class DiscoveryResult:
    server_name: str|None; server_version: str|None; protocol_version: str|None
    tools: tuple[DiscoveredTool, ...]

class DiscoveryError(RuntimeError):
    code: Literal["network_error","timeout","authentication_required","protocol_error","schema_invalid","too_many_tools","response_too_large","internal_error"]
    # message 已脱敏（不得含 header/token/userinfo；可含 host）
    detail: Mapping[str, Any] = {}   # 少量可诊断字段，如 {"http_status": 401}；不得含秘密

async def discover_server_tools(endpoint: str, auth: McpAuthMaterial, *, timeout_seconds: float = 10.0, allow_private_network: bool = False) -> DiscoveryResult
```

要求：
- 只做 connect/initialize + `list_tools`（含分页，直到 cursor 空；每页后去重）；**绝不调用 tools/call 或任何有副作用方法**。
- 用 SDK `Client`（`mcp.client.client.Client`）连接；`list_tools` 结果取 `tool.name/title/description/inputSchema/annotations.readOnlyHint`（不存在字段容忍）。
- 校验：name 非空、str、长度<=120、无重复；description/title 截断到上限；inputSchema 必须是 JSON object（`{"type":"object"}` 或至少 Mapping），逐工具序列化 > MAX_TOOL_SCHEMA_BYTES → schema_invalid；工具数 > 200 → too_many_tools；descriptor 集合总字节 > 512KB → response_too_large。
- 401/403 或 SDK 抛认证类错误 → `DiscoveryError("authentication_required")`（P5 依赖；detail 可含 `www_authenticate` 头原文？**不得**包含 header 值以外的秘密，www-authenticate 可放）。
- 超时/连接失败 → network_error/timeout；协议握手/解码错误 → protocol_error；其余内部错误 → internal_error。
- 使用 `ids.py` 的 `canonical_tool_descriptor` + `descriptor_digest` 生成 descriptor/hash（保持与 store/catalog 一致）。
- 连接使用独立短生命周期 client，上下文管理器退出必须关闭；不得常驻连接（P6 通知监听另议）。

### 8.3 `harness_adapters/business/remote_executor.py`（discovery 负责）

```python
class McpInvocationUnavailable(RuntimeError):
    code: Literal["tool_definition_changed","tool_removed","tool_server_disabled","tool_server_deleted","tool_auth_required","tool_registration_unknown"]

@dataclass(frozen=True, slots=True)
class ResolvedMcpCall:
    server_id: str; tool_name: str; endpoint: str
    auth: McpAuthMaterial; timeout_seconds: float
    expected_descriptor_hash: str

class McpCallResolver(Protocol):
    async def resolve_mcp_call(self, invocation: ToolInvocation, context: ExecutionContext) -> ResolvedMcpCall

class RemoteMcpToolExecutor:
    def __init__(self, resolver: McpCallResolver) -> None
    async def invoke(self, invocation: ToolInvocation, context: ExecutionContext) -> ToolResult
```

`invoke` 语义：
- 解析成功 → `open_mcp_client`（mode="auto"，timeout）→ `call_tool(tool_name, arguments)`；成功 → `ToolResult(SUCCEEDED, output={"content":[...text/结构化裁剪...],"structured_content":...}, output_projection_version="observation-projection-v2", latency_ms=...)`；输出上限 `MAX_TOOL_OUTPUT_BYTES`（裁剪/超限 → FAILED VALIDATION "output_too_large"，由 Core 再兜底）。
- `tools/call` 返回 `is_error=True`（远端工具执行失败）→ `ToolResult(FAILED, error_code="upstream_tool_error", error_category=PROVIDER_ERROR, retryable=False)`；Core 会把非 READ FAILED 转 UNKNOWN_OUTCOME（这是现有语义，接受；Journal 记录 body 摘要不含秘密）。
- 解析阶段 `McpInvocationUnavailable`：**必须在调用前被策略拦截**（见 §9）；若仍到达此处 → 返回 `ToolResult(FAILED, error_code=code, error_category=NOT_FOUND, retryable=False)`（Core 对非 READ 会转 UNKNOWN，属兜底，不是主路径）。
- 连接/握手失败（未发出 tools/call）→ FAILED PROVIDER_ERROR "upstream_unavailable"；已发出后超时/网络异常 → UNKNOWN_OUTCOME（error_code "mcp_call_outcome_unknown"）；异常 message 脱敏。
- 并发/取消：asyncio.CancelledError 原样抛；wait_for 超时按“是否已发送”区分（实现时以 try/finally 标记 sent）。

## 9. Catalog 与组合（Lead 负责，其他模块按此消费）

`otakuneko_backend/mcp/catalog_service.py`：
```python
class McpCatalogService:
    def __init__(self, *, store: RegistrationStore, credentials: CredentialStore, executor: RemoteMcpToolExecutor,
                 clock=utcnow, ttl_seconds: float = 300.0, allow_private_network: bool = False)
    # CapabilityRegistry 动态部分
    def get_definition(self, capability_id: str, capability_version: str, action_id: str) -> CapabilityDefinition | None
    def visible_definitions(self, context: ExecutionContext) -> tuple[CapabilityDefinition, ...]   # 绑定/读取 run 快照，过滤 capability_allowlist
    def current_capability_ids(self, owner_id: str) -> frozenset[str]                              # resolver 用
    # 可用性策略（ToolPolicy 前置门）
    def blocking_reason(self, definition: CapabilityDefinition, context: ExecutionContext) -> str | None
    # 执行端口
    async def invoke(self, invocation: ToolInvocation, context: ExecutionContext) -> ToolResult
    # P6 刷新/健康（先用 store 与 discovery 实现最小版）
    async def refresh_due(self, *, ttl_seconds: float | None = None) -> None
```

`harness_host/mcp_composition.py`（不能 import mcp SDK/业务包的 Core-adjacent 薄层）：
```python
class McpToolSource(Protocol):
    def get_definition(self, capability_id, capability_version, action_id) -> CapabilityDefinition|None
    def visible_definitions(self, context: ExecutionContext) -> tuple[CapabilityDefinition, ...]
    def blocking_reason(self, definition: CapabilityDefinition, context: ExecutionContext) -> str|None
    async def invoke(self, invocation: ToolInvocation, context: ExecutionContext) -> ToolResult

class McpAugmentedRegistry:  # 包装现有 CapabilityRegistry，静态部分优先、mcp_ 前缀委托 source
    def get(...); def list_visible(context) -> tuple[ToolDefinitionProjection, ...]
class AvailabilityGatedToolPolicy:  # 包装 ToolPolicy，blocking_reason 非空 -> 对应 reason_code 的 deny
    def authorize(definition, context, *, approved=False) -> PolicyDecision
class McpRoutingToolExecutor:  # 包装静态 ToolExecutionPort；capability_id 以 mcp_ 开头 -> source.invoke，否则 inner.invoke
```

接线（Lead）：
- `browser_agent.build_browser_agent(..., mcp_tools: McpCatalogService|None = None)`：registry/executor/policy 用上述包装；`mcp_tools=None` 时行为完全不变（现有测试必须通过）。
- `http_api.create_app`：构建 mcp runtime（`_build_mcp_runtime(config, runtime_services)`），owner 判定沿用 `_dataset_context` 的 MANAGE_SCOPE 逻辑；`agent_identity` 的 `agent_capability_resolver` 注入 `lambda ctx: builtin_caps | catalog.current_capability_ids(owner_ref)`；lifespan 传 `mcp_tools` 给 build_browser_agent；`McpHttpDeps` 注入 `mcp/api.py` 路由。
- 现有 `GET /api/v2/mcp/servers` 的 builtin directory 行为保持不变（CachedMcpCatalog + builtin media 仍由原逻辑产出，作为 `builtin_servers`/兼容 `servers` 字段）；注册服务提供 `registered_servers` 字段（见 §10 契约）。P4 前端消费新字段。

## 10. HTTP API（/api/v2/mcp 前缀）— `mcp/api.py` + http_api 接线（registration 负责 api.py，Lead 注入）

约定：所有 POST/PATCH/DELETE 需可信 session + same-origin（由注入的 `deps.owner_context`/`deps.require_write` 完成）；owner 只能来自服务端主体，不接受 body 中的 owner_id。所有响应 `Cache-Control: no-store`；错误响应沿用 http_api 现有 ServiceError 映射格式（读 http_api `_error_response`/`ServiceError` 后保持一致），错误 body 至少 `{"error":{"code","message"}}`；永不返回 endpoint 中 userinfo/headers 值/token。

路由：
- `GET /servers` — 保留现有结构并增加：`{"core": {...}, "servers": [builtin 旧快照], "builtin_servers": [...], "registered_servers": [ServerView...]}`（新增字段不破坏旧前端）。
- `POST /servers/probe` — body: `{display_name?, endpoint, transport, auth_type, credential?, headers?, timeout_seconds?}` → `{server:{...}, tools:[...], tool_count}`；只读探测，不落库。
- `POST /servers` — 同 body → 201 `ServerView`；失败错误码映射。
- `GET /servers/{server_id}` — ServerView（含 tools/input_schema/健康/错误/时间戳）。
- `PATCH /servers/{server_id}` — body 白名单字段 + `credential`: 缺省=keep、null=clear、object=replace；`expected_config_revision?`；成功 200 ServerView；409 stale_config_revision。
- `DELETE /servers/{server_id}` — 204；不存在 404。
- `POST /servers/{server_id}/probe`、`POST /servers/{server_id}/refresh` — 200 ServerView（探测/刷新并更新健康与目录）。
- `GET /servers/{server_id}/tools` — `{"server_id","tools":[...]}`。

ServerView JSON 字段（P4 前端契约，snake_case）：
```json
{"server_id","display_name","origin":"user_registered","endpoint","transport","auth_type",
 "auth_status","auth_configured":bool,"enabled":bool,
 "status":"pending_verification|connecting|available|degraded|reauth_required|disabled|error",
 "tool_count":int,"tools":[{"tool_name","capability_id","capability_version","title","description","input_schema","read_only_hint"}],
 "last_error_code":str|null,"last_checked_at":str|null,"last_success_at":str|null,
 "config_revision":int,"discovery_revision":int,"created_at","updated_at"}
```
builtin server 条目（列表内）沿用旧 snapshot 形状，但前端会额外识别 `origin:"builtin"` 与统一 status 映射（P4 负责）。

`McpHttpDeps`（Lead 在 http_api 构造）：
```python
@dataclass(frozen=True, slots=True)
class McpHttpDeps:
    owner_context: Callable[[Request], ServiceRequestContext]      # 非本机 Owner 抛 ServiceError(403)
    request_context: Callable[[Request], ServiceRequestContext]
    require_write: Callable[[Request], None]                       # same-origin
    read_payload: Callable[[Request], Awaitable[Mapping[str, Any]]]
    json_response: Callable[..., Response]
    no_content_response: Callable[[], Response]
```
（具体签名以实现时 http_api 实际辅助函数为准，api.py 只用这些依赖，不 import http_api，避免循环导入。）

## 11. 测试与验收（各阶段）

通用：真实 SQLite 临时库 + 迁移（`SqliteRepositorySet(tmp_path/...).migrate()` 或直接 `SqliteDatabase` + 同 runner）；不联网、不调收费模型；用 `scripts/mcp_dynamic_fixture.py` 起真实本机 HTTP MCP server。

P1（registration）：
- 凭据：AES-GCM 往返、错误密钥/缺失密钥报错、DB 中无明文 token、API DTO 无 token、明文不落日志。
- store：create/list/get/update/delete、owner 隔离、config_revision 冲突、事务回滚（非法 tool 行不留 server）、重启（新 store 实例读回）、catalog state bump 逻辑。
- 回归：`test_mcp_catalog.py`/`test_mcp_directory_api.py` 不破。

P2（discovery）：
- transport：合法/非法 endpoint 矩阵（loopback http ok、公网 https ok、私网 http 拒绝、userinfo 拒绝、重定向、header 校验、DNS 校验用 monkeypatch）。保持现有 transport 测试通过。
- 真实 fixture：none/bearer/headers 连接成功、错误 token → authentication_required、分页（>1 页）、零工具成功、坏 schema → schema_invalid、工具名重复 → schema_invalid、200 上限、probe 不调用 tools/call（fixture 记录调用计数断言）。
- executor：成功调用返回 SUCCEEDED；不可用 code 映射；连接失败/超时分类；不泄露 token。

P3（Lead）：注册→catalog→resolver→run 快照→agent 调用（Scripted/Fake model 或现有测试用的脚本化部署方式）→policy/approval→executor→journal；变更/删除/禁用场景；重启重建目录。

P6 测试用 fixture 动态改 tools/list + 通知（可后置）。

## 12. 报告要求（每个 shared task 完成时）

在任务完成消息中给出：修改文件列表、关键接口/契约实现说明、实际执行命令与退出码、PASS/FAIL/NOT RUN、已知风险/未决问题。不要 commit。

## 13. P5 OAuth（`mcp-oauth` 负责；Lead 接线 api.py / registration_service / catalog_service）

SDK mcp==2.3.0 **没有** OAuth 客户端模块，必须用 httpx2 自行实现最小 MCP Client OAuth；不复刻 SDK 不存在的抽象。不新增依赖。

### 13.1 文件与结构

- `backend/src/otakuneko_backend/mcp/oauth_store.py`：OAuth 持久层（用 `database` + `SqlExecutor`，不依赖 SQLAlchemy），只访问迁移中已有的 `mcp_oauth_clients`、`mcp_oauth_transactions` 两张表（schema 见 sqlite 0014 / postgresql 0013，**不改迁移**；若确需列变更，先找 Lead）。
- `backend/src/otakuneko_backend/mcp/oauth_flow.py`：元数据发现、DCR、PKCE 授权开始/回调、token 交换、refresh、本地撤销；不 import `http_api`/Starlette。
- `backend/scripts/mcp_oauth_fixture.py`：本机 Mock OAuth + MCP server（P5 测试用）。
- 测试：`backend/tests/backend/{unit,integration,security}/test_mcp_oauth*.py`。

### 13.2 类型与接口（严格按此命名；其他模块按此消费）

```python
OAUTH_REDIRECT_PATH = "/api/v2/mcp/oauth/callback"
OAUTH_TRANSACTION_TTL_SECONDS = 600.0
OAUTH_REFRESH_SKEW_SECONDS = 60.0

class OAuthError(Exception):
    code: str  # oauth_not_supported | oauth_metadata_unavailable | oauth_registration_failed
               # | oauth_configuration_invalid | oauth_authorization_denied | oauth_state_invalid
               # | oauth_transaction_expired | oauth_token_exchange_failed
               # | oauth_refresh_failed | oauth_reauth_required
    message: str  # 可展示，禁含 token/client_secret/code_verifier

@dataclass(frozen=True, slots=True)
class OAuthAuthorizationServer:
    issuer: str; authorization_endpoint: str; token_endpoint: str
    registration_endpoint: str | None; scopes_supported: tuple[str, ...]
    resource: str; client_id: str; client_secret: str | None
    token_endpoint_auth_method: str  # "none" | "client_secret_post"

@dataclass(frozen=True, slots=True)
class OAuthAuthorizationStart:
    server_id: str; authorization_url: str; state: str; expires_at: str

@dataclass(frozen=True, slots=True)
class OAuthCallbackResult:
    server_id: str; owner_id: str; credential_ref: str

class OAuthStore:
    def __init__(self, database: SqliteDatabase | PostgresDatabase) -> None: ...
    def save_client(self, *, server_id, record: OAuthAuthorizationServer) -> None:  # upsert mcp_oauth_clients
    def get_client(self, server_id) -> OAuthAuthorizationServer | None: ...
    def delete_client(self, server_id) -> None: ...
    def create_transaction(self, *, state, server_id, owner_id, code_verifier, redirect_uri,
                           client: OAuthAuthorizationServer, expires_at) -> None: ...
    def get_transaction(self, state) -> Mapping[str, Any] | None: ...
    def consume_transaction(self, state, *, now: str) -> bool:  # 单事务：仅未消费且未过期才置 consumed_at
    def purge_expired(self, *, before: str) -> int: ...

class McpOAuthService:
    def __init__(self, *, store: OAuthStore, credentials: CredentialStore,
                 redirect_uri: str, clock=utcnow, allow_private_network: bool = False,
                 timeout_seconds: float = 10.0) -> None: ...
    async def discover_authorization_server(self, *, server_id: str, endpoint: str) -> OAuthAuthorizationServer: ...
    async def begin_authorization(self, *, server_id: str, owner_id: str, endpoint: str) -> OAuthAuthorizationStart: ...
    async def complete_authorization(self, *, state: str, code: str | None, error: str | None = None) -> OAuthCallbackResult: ...
    async def credential_payload(self, server_id: str) -> dict[str, Any]:
        """返回最新 oauth 凭据 payload（kind=oauth）；临近过期先 refresh；refresh 失败抛 oauth_reauth_required。"""
    async def refresh(self, server_id: str) -> dict[str, Any]: ...
    async def revoke(self, server_id: str) -> None:  # 删本地 credential + oauth client 保留（远程撤销不做）
```

### 13.3 发现与授权流程

1. `discover_authorization_server`：GET `endpoint`（`/mcp`）无 token → 读 401 `WWW-Authenticate` 的 `resource_metadata=`（缺失时用 `{origin}/.well-known/oauth-protected-resource{path}`）；GET Protected Resource Metadata → 取 `authorization_servers[0]`、`resource`、`scopes_supported`；GET AS metadata：`{issuer}/.well-known/oauth-authorization-server` 失败回退 `{issuer}/.well-known/openid-configuration`；校验 `issuer`/`authorization_endpoint`/`token_endpoint`/`registration_endpoint` 全部经 `validate_endpoint_url` + `resolve_and_validate`（`allow_private_network` 透传），**每次 HTTP 请求前都校验当前 URL**，禁止自动跟随跨主机重定向（`follow_redirects=False` 或手动校验 Location）。DCR：优先 `token_endpoint_auth_method` 为服务端 metadata 声明的 `none`，否则 `client_secret_post`；client_secret 用 credentials 加密存储（oauth client 行只存 `client_secret_ref`，secret payload 复用 CredentialStore，kind 可为 `oauth_client`）。
2. `begin_authorization`：生成 state（`secrets.token_urlsafe(32)`）与 PKCE verifier（`secrets.token_urlsafe(64)`，S256 challenge），写 transaction（TTL 600s），返回 authorization URL：`response_type=code&client_id=&redirect_uri=&scope=...&state=&code_challenge=&code_challenge_method=S256&resource=...`。若既有 client 可直接复用（不必每次 DCR）。
3. `complete_authorization`：按 state 查 transaction → 不存在/已消费/过期 → 对应 OAuthError；校验 `error` 参数 → oauth_authorization_denied；`consume_transaction` 成功后才交换 token（单次使用、防重放）；POST token endpoint `grant_type=authorization_code, code, redirect_uri, client_id, code_verifier, resource`（+`client_secret` 当 client_secret_post），不跟随重定向；响应必须含 `access_token`（Bearer）、可选 `refresh_token/expires_in/scope/token_type`；access token 记为 `expires_at = now + expires_in`（缺省 3600s）；CredentialStore.save(kind=oauth, access_token, refresh_token, expires_at, scope, token_type, issuer, client_id, client_secret, authorization_endpoint, token_endpoint, resource, registration_endpoint, token_endpoint_auth_method)；返回 `OAuthCallbackResult`。异常一律脱敏。
4. `credential_payload` / `refresh`：本地解密 payload；`expires_at - now > OAUTH_REFRESH_SKEW_SECONDS` 直接返回；否则 `grant_type=refresh_token` 交换，成功原子替换 credential（保留旧 refresh_token 若响应未返回新值），失败抛 `oauth_reauth_required`；每 server 一个 `asyncio.Lock` 防并发重复刷新；不无限重试（单次）。
5. `revoke`：删除本地 credential（不假定远程撤销），清 oauth client 行可选，注册保持但 `auth_status=none`。OAuth 用户重新授权时复用/重建 client。

### 13.4 HTTP 接线（Lead 在 `mcp/api.py`/`http_api` 完成，oauth 模块只提供 service）

- `POST /api/v2/mcp/servers/{server_id}/authorize` → 可信 Owner 校验 → `{authorization_url,state,expires_at}`（no-store；不回显 token/client_secret）。
- `GET /api/v2/mcp/oauth/callback?state=&code=&error=`：固定入口、无 cookie 也能到达；成功/失败后 302 到前端 `{frontend_origin}/console/integrations/mcp/{server_id}?mcp_authorization=success|error&error_code=...`（只带状态码，不带 token/state）；失败响应不泄露 OAuth 内部细节。
- `POST /api/v2/mcp/servers/{server_id}/revoke` → 删本地凭据、`auth_status=none`、状态 `reauth_required`，catalog 立即移除工具（P5 验收）。
- 回调完成后 Lead 调 `McpRegistrationService` 的重新发现入口（现成 refresh 方法）→ tools/list → 激活 → catalog revision 更新。失败不影响已保存注册，标记 reauth_required/error。
- 首次 401 不直接判定注册无效；已有 OAuth 凭据的 server 在 probe/refresh/invoke 遇到 401 → `oauth_reauth_required` 分支。`McpRegistrationService` 目前对 `auth_type=oauth` 返回 authentication_required；P5 接线时 Lead 改为使用 `McpOAuthService.credential_payload`（oauth 未配置时仍拒绝）。

### 13.5 测试（Mock OAuth fixture 必须真实 HTTP）

`scripts/mcp_oauth_fixture.py` 起本机 server：`/mcp`（无 Bearer 时 401 + `WWW-Authenticate: Bearer resource_metadata="http://127.0.0.1:{port}/.well-known/oauth-protected-resource"`，有合法 Bearer 才 tools/list）、`/.well-known/oauth-protected-resource`、`/.well-known/oauth-authorization-server`、`/register`（DCR，返回 client_id 与 token_endpoint_auth_method）、`/authorize`（校验 redirect_uri/state/PKCE challenge/scope，重定向 `redirect_uri?code&state`；可注入 error）、`/token`（校验 code/redirect_uri/code_verifier/client_id；发 access_token+refresh_token+expires_in；grant_type=refresh_token 支持轮换）、`/tools`（真实 tools/list）。
覆盖：完整授权 → 后端存加密 token → 重启后可复用（新 service 实例）→ tools/list 成功并激活；state 错误/重放/过期拒绝；code 错误 → oauth_token_exchange_failed；token endpoint 500 → 脱敏；metadata 指向私网/元数据地址 → 拒绝（SSRF）；refresh 成功与失败（失败→reauth_required）；并发 refresh 只发一次请求；凭据表无明文；回调响应/日志不含 token；未授权 server 的工具不能进入 Agent 目录（P3 集成复验）。

## §14 P4 前端闭环（mcp-frontend 执行，Lead 维护契约）

### 14.1 文件所有权（只允许改这些）
- `frontend/src/services/v2/mcp.ts`（扩展只读目录服务为完整管理 API；保留 `directory()` 兼容）
- `frontend/src/features/Integrations/`：`IntegrationsListPage.tsx`、`AddMcpPage.tsx`、`McpDetailPage.tsx`、`ExternalMcpDetailPage.tsx`、`storage.ts`、`types.ts`、`validation.ts`、`data.ts` 及相关测试文件
- `frontend/src/app/console/integrations/mcp/**/page.tsx`（如路由参数需要）
- 新增测试仅放在 `frontend/src/features/Integrations/` 内或既有测试目录。
- 不得改 backend（Lead 负责）；不得新增依赖；复用 antd/antd-style/lucide-react/现有组件与样式。

### 14.2 后端 API（cookie session；写操作需 same-origin；响应 no-store；错误体 `{"error":{"code","message"[,"current_revision"]}}`）
- `GET /api/v2/mcp/servers` → `{ core:{available,business_mcp_configured,server_id}, servers:[BuiltinServer], registered_servers:[ServerView], dynamic_registration:{available:boolean} }`。
  `BuiltinServer`（来自现有 `CachedMcpCatalog` 快照）：`server_id,origin:"builtin",status:"connected"|"connecting"|"disconnected"|"error",name,description,version,icon,tool_count,tools?,last_success_at`。
- `ServerView`（registered）：`server_id,display_name,origin:"user_registered",endpoint,transport,auth_type:"none"|"bearer"|"headers"|"oauth",auth_status:"not_configured"|"configured"|"authorized"|"reauth_required",auth_configured,enabled,status:"pending_verification"|"connecting"|"available"|"degraded"|"reauth_required"|"disabled"|"error",tool_count,tools:[{tool_name,capability_id,capability_version,title,description,input_schema,read_only_hint}],last_error_code,last_checked_at,last_success_at,config_revision,discovery_revision,created_at,updated_at`。
- `POST /api/v2/mcp/servers/probe`：body Candidate → 200 `{server:{display_name,origin,endpoint,transport,auth_type,auth_status:"configured",auth_configured,enabled,status:"available",server_name,server_version,protocol_version},tools:[ToolView],tool_count}`；不落库。
  Candidate：`display_name, endpoint, transport:"streamable_http", auth_type, credential?, headers?, timeout_seconds?`；credential 形状：bearer→`{"kind":"bearer","token":"..."}`；headers→`{"kind":"headers","headers":{"X-Api-Key":"..."}}`；自定义 headers 顶层 `{"Name":"value"}`。未知字段拒绝。
- `POST /api/v2/mcp/servers`：body Candidate → 201 `ServerView`（先探测成功才落库；零工具也算成功）。
- `GET /api/v2/mcp/servers/{id}` → `ServerView`；`PATCH`：body `{display_name?,endpoint?,auth_type?,credential?(缺省=保留；null=清除；对象=替换),headers?,timeout_seconds?,enabled?,expected_config_revision}` → 200 `ServerView`；409 `stale_config_revision`（带 current_revision，前端应重新拉取并提示重试）。
- `DELETE /api/v2/mcp/servers/{id}` → 204。
- `POST /api/v2/mcp/servers/{id}/probe`、`POST /{id}/refresh` → 200 `ServerView`（探测刷新状态与目录；probe 当前语义等同 refresh）。
- `GET /api/v2/mcp/servers/{id}/tools` → `{server_id,tool_count,tools:[ToolView]}`。
- P5 接线后新增（前端可先留接口、按 `dynamic_registration.available` 与 auth_type 处理）：`POST /{id}/authorize` → 200 `{authorization_url,state,expires_at}`；`POST /{id}/revoke` → 200 `ServerView`。

### 14.3 页面与交互
- 列表页：两组「内置服务」「已添加的服务」；内置展示名称/来源/工具数量/状态；用户服务展示名称/来源/工具数量/状态 + 详情/编辑/删除/刷新/（oauth 时）授权按钮。数据全部来自 GET /servers（旧 `servers` 内置 + `registered_servers` 用户服务）；**删除伪造内置数量/工具 fixture**。`dynamic_registration.available=false` 时显示「动态注册不可用」并禁用添加。
- 状态中文映射：pending_verification/connecting→「正在连接」；available→「可用」；degraded→「连接异常」；reauth_required→「需要重新授权」；disabled→「已停用」；error→「连接异常」；内置 connected→「已连接」等（沿用现有文案）。错误码按需展开（折叠详情），不得因历史成功目录在原状态非 available 时显示「可用」。
- 添加页：基础（显示名称/Endpoint/认证方式 none|bearer|headers + 按需凭据）+ 高级（额外 Header、超时秒数）。流程：填写→「测试连接」调用 probe→展示 server 名称/工具数量/少量工具名→「确认添加」调用 create→成功提示→返回列表；失败显示简洁中文错误（不显示原始 JSON/token/headers 值）。凭据只存在于表单内存与提交请求，**不写 localStorage**。
- 详情页：全部由 `ServerView` 驱动（基本信息/连接状态/认证状态/工具列表/参数 Schema 折叠/最近发现时间/最近错误）；工具增删无需前端发版；不为 Bangumi 等内置写专属组件（内置沿用现有详情或简化展示）。
- 旧 localStorage 草稿：检测 `INTEGRATIONS_STORAGE_KEY` 中的 ExternalMCPServerDraft → 一次性提示（允许查看并重新提交）；**不自动上传含凭据草稿**；用户确认后清理；正式注册启用后 AddMcpPage 不再向 localStorage 写凭据。
- 缓存/刷新：无 react-query/SWR，不新增依赖；写操作成功后本地状态立即失效并重新 GET；列表/详情页在浏览器标签可见时每 15s 轮询 GET /servers（只读后端状态，不触发上游探测），页面隐藏或卸载时清除定时器，手动刷新按钮可立即触发 refresh。
- UI 须沿用现有简洁风格，无溢出/重叠/装饰性容器；加载/错误/授权状态清晰。

### 14.4 验收与报告
- 后端 API 已由 P1–P3 实现，前端可用真实后端或现有 mock/fixture 方式联调（如无后端可用，至少完成类型与交互单元测试 + 人工检查）。
- 验证命令（frontend/，pnpm）：`pnpm typecheck`、`pnpm lint`、`pnpm test`（相关测试）、`pnpm build`（必须通过）；视觉检查实际页面（可用 dev server + 手动/Playwright 截图，但不得新增依赖）。
- 报告格式：修改文件、页面行为、API 对接、验证命令与结果（PASS/FAIL/NOT RUN）、已知问题、是否达到 §14 验收。

## §15 P6 动态更新/通知/健康（Lead 实现记录）

- `backend/src/otakuneko_backend/mcp/notifications.py`：`McpNotificationManager` 按 server 维护一个长连接 watcher；`McpWatchTarget(server_id,endpoint,auth,timeout_seconds,allow_private_network,mode="auto")`；现代协议用 `client.listen(tools_list_changed=True)` 订阅 `ToolsListChanged`，legacy 用 async `message_handler` 收 `ToolListChangedNotification`；收到后 0.5s debounce 调 `on_tools_changed(server_id)`；断线指数退避 1s→60s 重连；`sync(server_ids)` 只启停启用且 available 的 server，`aclose()` 关闭全部；`ListenNotSupportedError` 回退 handler。
- `backend/src/otakuneko_backend/mcp/runtime.py`：`McpRuntime.notifications`、`public_origin`；`sync_watchers()` 把 `store.list_servers()` 中 enabled+available 的 server id 交给 manager；watcher 的 on_tools_changed → `registration.refresh_server(owner_id, server_id)`（发现→descriptor hash 比较→catalog revision 更新，成功/降级语义同 P1/P2）；watch 凭据经 `catalog.watch_auth_material()`（oauth 走 `credential_payload` 自动 refresh）。
- `backend/src/otakuneko_backend/http_api.py`：lifespan startup 后 `sync_watchers()` 一次；后台 `_mcp_refresh_loop(runtime)` 每 60s 执行 `catalog.refresh_due()`（TTL 默认 300s，可调）与 `sync_watchers()`；shutdown 时 cancel 任务并 `notifications.aclose()`。不实现专用 SSE；页面可见性轮询由前端 15s 拉取状态列表（P4）。
- 健康语义：`available/degraded/reauth_required/disabled/error`，`refresh` 失败保留 current 工具行与 `last_success_at`，但有效 catalog 仅包含 enabled+available，因此新 Run 不把历史成功当当前可调用；`GET /servers/{id}/tools` 仍可展示缓存元数据并带 status/last_error_code。
- 已失效工具：新 Run 不可见；已启动 Run 使用冻结快照，恢复/批准后调用已移除工具时由 `AvailabilityGatedToolPolicy` 在 dispatched 前拦截（catalog 层 reason 为 `tool_removed`），Core 对“批准后策略变化”按既有语义以 `approval_policy_changed` 失败关闭，不向远端发起调用。
- 测试：`tests/backend/integration/test_mcp_notifications.py`（真实 fixture legacy 通知 + fake modern 订阅）、`test_mcp_dynamic_catalog_flow.py`（新增/删除工具→新 Run 目录与旧 Run 快照、已移除工具拒绝）、`test_mcp_dynamic_health_flow.py`（断开→degraded/缓存展示→恢复→available）。
