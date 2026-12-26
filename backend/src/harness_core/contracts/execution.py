"""Execution Protocol 的最小版本化契约。

所有权（``ARCHITECTURE.md`` 第三节 / ``CONTRACTS.md`` 1.1）：

- ``RunState`` 只由 Runtime 转换；本模块只定义不可变数据形状与转移规则。
- ``ExecutionContext`` 由服务端可信装配；模型、用户输入、Memory、ToolResult
  都不能构造或修改它。本模块把身份字段与业务参数彻底分离。
- ``RunRequest`` 是外部输入，只允许表达请求内容与偏好；``run_options`` 中出现
  保留身份字段会被拒绝。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

from .codec import (
    CURRENT_SCHEMA_VERSION,
    ContractValidationError,
    freeze_json_object,
    parse_schema_version,
    reject_unknown_fields,
    require_int,
    require_mapping,
    require_non_empty_str,
    require_optional_int,
    require_optional_str,
    require_sequence,
    require_str,
    require_supported_version,
    to_jsonable,
    validate_utc_timestamp,
)
from .events import assert_safe_public_payload
from .identity import normalize_identity_binding
from .message_input import (
    ReferenceItem,
    normalize_reference_items,
    reference_item_from_dict,
    reference_items_to_dict,
)
from .reasoning import ReasoningSelection, parse_reasoning_selection

#: 工具参数、请求偏好等不可信输入中禁止出现的保留身份/权限字段。
#: 资源标识（如 ``user_id``、``resource_id``、``subject_id``、``owner_id``）
#: 是合法业务字段，故意不在此列表内：领域服务必须自行校验资源所有权。
AUTHORITY_RESERVED_FIELDS: frozenset[str] = frozenset(
    {
        "principal_id",
        "principal_kind",
        "authorization_subject_ref",
        "delegation_ref",
        "tenant_id",
        "roles",
        "scopes",
        "capability_allowlist",
        "policy_version",
        "trusted_context",
        "execution_context",
        "trusted_principal_id",
        "trusted_principal_kind",
        "trusted_authorization_subject_ref",
        "trusted_delegation_ref",
        "scheduler_scope_key",
        "trusted_tenant_id",
        "trusted_scopes",
        "is_admin",
        "permissions",
        "identity",
    }
)


class AuthorityFieldError(ContractValidationError):
    """不可信输入试图携带可信身份/权限字段。"""


def find_authority_fields(value: Any, *, path: str = "$") -> tuple[str, ...]:
    """递归查找保留身份字段，返回 JSONPath 风格路径。"""
    found: list[str] = []
    if isinstance(value, Mapping):
        for key, item in value.items():
            child = f"{path}.{key}"
            if isinstance(key, str) and key in AUTHORITY_RESERVED_FIELDS:
                found.append(child)
            found.extend(find_authority_fields(item, path=child))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            found.extend(find_authority_fields(item, path=f"{path}[{index}]"))
    return tuple(found)


def assert_no_authority_fields(value: Any, *, label: str) -> None:
    polluted = find_authority_fields(value)
    if polluted:
        raise AuthorityFieldError(
            f"{label} must not contain authority fields: {', '.join(polluted)}"
        )


class PermissionMode(StrEnum):
    """Per-Run routing for operations that require a human approval gate."""

    MANUAL = "manual"
    AUTO = "auto"
    FULL_ACCESS = "full_access"


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"
    WAITING_APPROVAL = "waiting_approval"
    WAITING_INPUT = "waiting_input"
    WAITING_RECONCILIATION = "waiting_reconciliation"
    WAITING_CHILD = "waiting_child"
    WAITING_PAUSE = "waiting_pause"
    INTERRUPTED = "interrupted"
    RECOVERING = "recovering"


TERMINAL_RUN_STATUSES: frozenset[RunStatus] = frozenset(
    {RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.TIMED_OUT}
)

#: P1 实际使用；其余状态在 P2 才允许发生转换。
P1_RUN_STATUSES: frozenset[RunStatus] = frozenset(
    {
        RunStatus.QUEUED,
        RunStatus.RUNNING,
        RunStatus.SUCCEEDED,
        RunStatus.FAILED,
        RunStatus.CANCELLED,
        RunStatus.TIMED_OUT,
    }
)

_RUN_TRANSITIONS: Mapping[RunStatus, frozenset[RunStatus]] = {
    RunStatus.QUEUED: frozenset({RunStatus.RUNNING, RunStatus.CANCELLED, RunStatus.FAILED}),
    RunStatus.RUNNING: frozenset(
        {
            RunStatus.SUCCEEDED,
            RunStatus.FAILED,
            RunStatus.CANCELLED,
            RunStatus.TIMED_OUT,
            RunStatus.WAITING_APPROVAL,
            RunStatus.WAITING_INPUT,
            RunStatus.WAITING_RECONCILIATION,
            RunStatus.WAITING_CHILD,
            RunStatus.WAITING_PAUSE,
            RunStatus.INTERRUPTED,
        }
    ),
    RunStatus.WAITING_APPROVAL: frozenset(
        {RunStatus.RUNNING, RunStatus.CANCELLED, RunStatus.FAILED, RunStatus.TIMED_OUT}
    ),
    RunStatus.WAITING_INPUT: frozenset(
        {
            RunStatus.RECOVERING,
            RunStatus.CANCELLED,
            RunStatus.FAILED,
            RunStatus.TIMED_OUT,
        }
    ),
    RunStatus.WAITING_RECONCILIATION: frozenset(
        {RunStatus.RECOVERING, RunStatus.FAILED, RunStatus.CANCELLED}
    ),
    RunStatus.INTERRUPTED: frozenset({RunStatus.RECOVERING, RunStatus.CANCELLED, RunStatus.FAILED}),
    RunStatus.RECOVERING: frozenset(
        {
            RunStatus.RUNNING,
            RunStatus.WAITING_APPROVAL,
            RunStatus.WAITING_RECONCILIATION,
            RunStatus.WAITING_CHILD,
            RunStatus.WAITING_PAUSE,
            RunStatus.CANCELLED,
            RunStatus.FAILED,
            RunStatus.TIMED_OUT,
        }
    ),
    RunStatus.WAITING_CHILD: frozenset(
        {RunStatus.RUNNING, RunStatus.CANCELLED, RunStatus.FAILED, RunStatus.TIMED_OUT}
    ),
    RunStatus.WAITING_PAUSE: frozenset(
        {
            RunStatus.RECOVERING,
            RunStatus.RUNNING,
            RunStatus.CANCELLED,
            RunStatus.FAILED,
        }
    ),
    RunStatus.SUCCEEDED: frozenset(),
    RunStatus.FAILED: frozenset(),
    RunStatus.CANCELLED: frozenset(),
    RunStatus.TIMED_OUT: frozenset(),
}


class InvalidRunTransition(ContractValidationError):
    """尝试进行 CONTRACTS.md 未允许的状态转换。"""


def allowed_run_transitions(current: RunStatus) -> frozenset[RunStatus]:
    return _RUN_TRANSITIONS[current]


def validate_run_transition(current: RunStatus, target: RunStatus) -> None:
    if target not in _RUN_TRANSITIONS[current]:
        raise InvalidRunTransition(
            f"run status cannot transition {current.value} -> {target.value}"
        )


class StepKind(StrEnum):
    CONTEXT = "context"
    MODEL = "model"
    TOOL = "tool"
    APPROVAL = "approval"
    USER_INPUT = "user_input"


class StepStatus(StrEnum):
    STARTED = "started"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"


TERMINAL_STEP_STATUSES: frozenset[StepStatus] = frozenset(
    {StepStatus.SUCCEEDED, StepStatus.FAILED, StepStatus.CANCELLED, StepStatus.TIMED_OUT}
)


def _coerce_str_set(value: Any, label: str) -> frozenset[str]:
    items = require_sequence(value, label) if not isinstance(value, (set, frozenset)) else value
    result: set[str] = set()
    for item in items:
        result.add(require_non_empty_str(item, label))
    return frozenset(result)


@dataclass(frozen=True, slots=True, kw_only=True)
class SessionRef:
    """Core 对会话的引用；会话归属与历史由外部会话服务拥有。"""

    session_id: str
    owner_ref: str
    created_at: str
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.session_id, "session_id")
        require_non_empty_str(self.owner_ref, "owner_ref")
        validate_utc_timestamp(self.created_at, "created_at")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "session_id": self.session_id,
            "owner_ref": self.owner_ref,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: Any) -> SessionRef:
        reject_unknown_fields(data, {"schema_version", "session_id", "owner_ref", "created_at"})
        return cls(**dict(data))


@dataclass(frozen=True, slots=True, kw_only=True)
class UserInput:
    """外部用户输入。始终作为数据，不携带任何权限。

    ``references`` 是单条消息内的有序结构化引用（媒体/文字选区/图片/文件）。
    空数组与缺省在序列化时都规范化为“无 references 键”，
    以保持旧客户端请求字节与幂等指纹不变。
    """

    text: str
    input_ref: str | None = None
    references: tuple[ReferenceItem, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.text, str):
            raise ContractValidationError("input.text must be a string")
        references = normalize_reference_items(self.references)
        if self.text.strip():
            require_non_empty_str(self.text, "input.text")
        elif references:
            if self.text and not self.text.strip():
                raise ContractValidationError("input.text must not be whitespace-only")
        else:
            raise ContractValidationError("input.text must be a non-empty string")
        object.__setattr__(self, "references", references)
        if self.input_ref is not None:
            require_non_empty_str(self.input_ref, "input.input_ref")

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"text": self.text, "input_ref": self.input_ref}
        if self.references:
            data["references"] = reference_items_to_dict(self.references)
        return data

    @classmethod
    def from_dict(cls, data: Any) -> UserInput:
        values = require_mapping(data, "input")
        reject_unknown_fields(values, {"text", "input_ref", "references"})
        raw_references = values.get("references", ())
        references = tuple(
            reference_item_from_dict(item)
            for item in require_sequence(raw_references, "input.references")
        )
        return cls(
            text=require_str(values.get("text"), "input.text"),
            input_ref=require_optional_str(values.get("input_ref"), "input.input_ref"),
            references=references,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class RunRequest:
    """外部 Run 创建请求。Runtime 创建权威 ID；此处不含状态/审批字段。"""

    session_id: str
    input: UserInput
    agent_profile_ref: str
    client_request_id: str
    run_options: Mapping[str, Any] = field(default_factory=dict)
    reasoning: ReasoningSelection | None = None
    permission_mode: PermissionMode = PermissionMode.MANUAL
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.session_id, "session_id")
        if not isinstance(self.input, UserInput):
            raise ContractValidationError("input must be a UserInput")
        permission_mode: object = self.permission_mode
        if not isinstance(permission_mode, PermissionMode):
            if not isinstance(permission_mode, str):
                raise ContractValidationError("invalid permission_mode")
            try:
                object.__setattr__(self, "permission_mode", PermissionMode(permission_mode))
            except (TypeError, ValueError) as exc:
                raise ContractValidationError("invalid permission_mode") from exc
        require_non_empty_str(self.agent_profile_ref, "agent_profile_ref")
        require_non_empty_str(self.client_request_id, "client_request_id")
        options = require_mapping(self.run_options, "run_options")
        assert_no_authority_fields(options, label="run_options")
        object.__setattr__(self, "run_options", freeze_json_object(options, label="run_options"))

    def to_dict(self) -> dict[str, Any]:
        data = {
            "schema_version": self.schema_version,
            "session_id": self.session_id,
            "input": self.input.to_dict(),
            "agent_profile_ref": self.agent_profile_ref,
            "client_request_id": self.client_request_id,
            "run_options": to_jsonable(self.run_options),
        }
        # 只有显式提供档位才进入指纹；旧客户端请求保持字节兼容。
        if self.reasoning is not None:
            data["reasoning"] = self.reasoning.value
        if self.permission_mode is not PermissionMode.MANUAL:
            data["permission_mode"] = self.permission_mode.value
        return data

    @classmethod
    def from_dict(cls, data: Any) -> RunRequest:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "session_id",
                "input",
                "agent_profile_ref",
                "client_request_id",
                "run_options",
                "reasoning",
                "permission_mode",
            },
        )
        raw_input = require_mapping(data.get("input"), "input")
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            session_id=data.get("session_id"),
            input=UserInput.from_dict(raw_input),
            agent_profile_ref=data.get("agent_profile_ref"),
            client_request_id=data.get("client_request_id"),
            run_options=require_mapping(data.get("run_options", {}), "run_options"),
            reasoning=parse_reasoning_selection(data.get("reasoning")),
            permission_mode=PermissionMode(data.get("permission_mode", PermissionMode.MANUAL)),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ExecutionContext:
    """服务端构造的不可变可信执行身份。"""

    principal_id: str
    principal_kind: Literal["user", "system"]
    tenant_id: str
    roles: frozenset[str]
    scopes: frozenset[str]
    run_id: str
    trace_id: str
    session_id: str | None
    capability_allowlist: frozenset[str]
    policy_version: str
    run_kind: Literal["conversation", "task", "child"] = "conversation"
    task_query_id: str | None = None
    parent_run_id: str | None = None
    parent_step_id: str | None = None
    child_depth: int = 0
    profile_id: str | None = None
    profile_version: str | None = None
    source_allowlist: frozenset[str] = frozenset()
    authorization_subject_ref: str | None = None
    delegation_ref: str | None = None
    deadline: str | None = None
    scheduler_scope_key: str | None = None
    genui_spec_version: int | None = None
    """该 Run 启用的 GenUI 输出协议版本；``None`` 表示未启用（旧 Run 逐字节不变）。"""
    html_artifact_version: int | None = None
    """按 Run 协商的独立 HTML 作品格式。未启用时省略此字段。"""
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        for name in (
            "principal_id",
            "principal_kind",
            "tenant_id",
            "run_id",
            "trace_id",
            "policy_version",
        ):
            require_non_empty_str(getattr(self, name), name)
        if self.principal_kind not in {"user", "system"}:
            raise ContractValidationError("principal_kind must be user or system")
        if self.run_kind == "conversation":
            require_non_empty_str(self.session_id, "session_id")
            if self.task_query_id is not None:
                raise ContractValidationError("conversation context must not carry task_query_id")
        elif self.run_kind == "task":
            if self.session_id is not None:
                raise ContractValidationError("task context must not carry session_id")
            require_non_empty_str(self.task_query_id, "task_query_id")
            if (
                self.parent_run_id is not None
                or self.parent_step_id is not None
                or self.child_depth
            ):
                raise ContractValidationError("task context must not carry parent Run fields")
        elif self.run_kind == "child":
            if self.session_id is not None or self.task_query_id is not None:
                raise ContractValidationError("child context must not carry Session or Task Query")
            require_non_empty_str(self.parent_run_id, "parent_run_id")
            require_non_empty_str(self.parent_step_id, "parent_step_id")
            require_int(self.child_depth, "child_depth", minimum=1)
        else:
            raise ContractValidationError("run_kind must be conversation, task, or child")
        if self.run_kind == "conversation" and (
            self.parent_run_id is not None or self.parent_step_id is not None or self.child_depth
        ):
            raise ContractValidationError("conversation context must not carry parent Run fields")
        if (self.profile_id is None) != (self.profile_version is None):
            raise ContractValidationError("profile_id and profile_version must be set together")
        for name in ("profile_id", "profile_version"):
            value = getattr(self, name)
            if value is not None:
                require_non_empty_str(value, name)
        if self.parent_run_id is not None:
            require_non_empty_str(self.parent_run_id, "parent_run_id")
        if self.parent_step_id is not None:
            require_non_empty_str(self.parent_step_id, "parent_step_id")
        if not isinstance(self.source_allowlist, (set, frozenset)):
            raise ContractValidationError("source_allowlist must be a set of strings")
        object.__setattr__(
            self,
            "source_allowlist",
            frozenset(
                require_non_empty_str(item, "source_allowlist") for item in self.source_allowlist
            ),
        )
        subject_ref = normalize_identity_binding(
            principal_id=self.principal_id,
            principal_kind=self.principal_kind,
            authorization_subject_ref=self.authorization_subject_ref,
            delegation_ref=self.delegation_ref,
        )
        object.__setattr__(self, "authorization_subject_ref", subject_ref)
        object.__setattr__(self, "roles", _coerce_str_set(self.roles, "roles"))
        object.__setattr__(self, "scopes", _coerce_str_set(self.scopes, "scopes"))
        object.__setattr__(
            self,
            "capability_allowlist",
            _coerce_str_set(self.capability_allowlist, "capability_allowlist"),
        )
        if self.deadline is not None:
            validate_utc_timestamp(self.deadline, "deadline")
        if self.scheduler_scope_key is not None:
            require_non_empty_str(self.scheduler_scope_key, "scheduler_scope_key")
        if self.genui_spec_version is not None:
            require_int(self.genui_spec_version, "genui_spec_version", minimum=1)
        if self.html_artifact_version is not None:
            require_int(self.html_artifact_version, "html_artifact_version", minimum=1)
            if self.html_artifact_version != 1 or self.genui_spec_version != 2:
                raise ContractValidationError("HTML Artifact v1 requires GenUI v2")

    def allows_capability(self, capability_id: str) -> bool:
        """空 allowlist 表示全部拒绝；Registry 不是授权机关。

        条目也支持以 ``*`` 结尾的命名空间授予（例如动态注册的
        ``mcp_*``）。通配授予只由服务端可信 ExecutionContext 构造方设置，
        实际可见/可调用的工具仍由 Registry 与 Policy 决定。
        """

        if capability_id in self.capability_allowlist:
            return True
        for entry in self.capability_allowlist:
            if len(entry) > 1 and entry.endswith("*") and capability_id.startswith(entry[:-1]):
                return True
        return False

    def require_session_id(self) -> str:
        if self.run_kind != "conversation" or self.session_id is None:
            raise ContractValidationError("this operation requires a Conversation Session")
        return self.session_id

    def to_dict(self) -> dict[str, Any]:
        values: dict[str, Any] = {
            "schema_version": self.schema_version,
            "principal_id": self.principal_id,
            "principal_kind": self.principal_kind,
            "authorization_subject_ref": self.authorization_subject_ref,
            "delegation_ref": self.delegation_ref,
            "tenant_id": self.tenant_id,
            "roles": sorted(self.roles),
            "scopes": sorted(self.scopes),
            "run_id": self.run_id,
            "trace_id": self.trace_id,
            "session_id": self.session_id,
            "run_kind": self.run_kind,
            "task_query_id": self.task_query_id,
            "capability_allowlist": sorted(self.capability_allowlist),
            "policy_version": self.policy_version,
            "deadline": self.deadline,
        }
        if self.parent_run_id is not None:
            values["parent_run_id"] = self.parent_run_id
        if self.parent_step_id is not None:
            values["parent_step_id"] = self.parent_step_id
        if self.child_depth:
            values["child_depth"] = self.child_depth
        if self.profile_id is not None:
            values["profile_id"] = self.profile_id
        if self.profile_version is not None:
            values["profile_version"] = self.profile_version
        if self.source_allowlist:
            values["source_allowlist"] = sorted(self.source_allowlist)
        if self.scheduler_scope_key is not None:
            values["scheduler_scope_key"] = self.scheduler_scope_key
        if self.genui_spec_version is not None:
            values["genui_spec_version"] = self.genui_spec_version
        if self.html_artifact_version is not None:
            values["html_artifact_version"] = self.html_artifact_version
        return values

    @classmethod
    def from_dict(cls, data: Any) -> ExecutionContext:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "principal_id",
                "principal_kind",
                "authorization_subject_ref",
                "delegation_ref",
                "tenant_id",
                "roles",
                "scopes",
                "run_id",
                "trace_id",
                "session_id",
                "run_kind",
                "task_query_id",
                "parent_run_id",
                "parent_step_id",
                "child_depth",
                "profile_id",
                "profile_version",
                "source_allowlist",
                "capability_allowlist",
                "policy_version",
                "deadline",
                "scheduler_scope_key",
                "genui_spec_version",
                "html_artifact_version",
            },
        )
        if "principal_kind" not in data and any(
            field in data for field in ("authorization_subject_ref", "delegation_ref")
        ):
            raise ContractValidationError(
                "principal_kind is required when authorization subject or delegation is present"
            )
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            principal_id=data.get("principal_id"),
            # Before ADR-0008, persisted ExecutionContext payloads only represented user actors.
            principal_kind=data.get("principal_kind", "user"),
            authorization_subject_ref=data.get("authorization_subject_ref"),
            delegation_ref=data.get("delegation_ref"),
            tenant_id=data.get("tenant_id"),
            roles=frozenset(require_sequence(data.get("roles", []), "roles")),
            scopes=frozenset(require_sequence(data.get("scopes", []), "scopes")),
            run_id=data.get("run_id"),
            trace_id=data.get("trace_id"),
            session_id=data.get("session_id"),
            run_kind=data.get("run_kind", "conversation"),
            task_query_id=data.get("task_query_id"),
            parent_run_id=data.get("parent_run_id"),
            parent_step_id=data.get("parent_step_id"),
            child_depth=data.get("child_depth", 0),
            profile_id=data.get("profile_id"),
            profile_version=data.get("profile_version"),
            source_allowlist=frozenset(
                require_sequence(data.get("source_allowlist", []), "source_allowlist")
            ),
            capability_allowlist=frozenset(
                require_sequence(data.get("capability_allowlist", []), "capability_allowlist")
            ),
            policy_version=data.get("policy_version"),
            deadline=data.get("deadline"),
            scheduler_scope_key=data.get("scheduler_scope_key"),
            genui_spec_version=data.get("genui_spec_version"),
            html_artifact_version=data.get("html_artifact_version"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class RunBudget:
    """Run 级版本化预算；v2 累计已知 usage、未知估算与在途预留。

    v3 起三个累计调用上限允许为 ``None``，表示该维度没有累计 Run 上限
    （Unbounded）。``None`` 只表示不再施加累计上限，不改变单次模型调用的
    Provider 上下文窗口、输出上限或 Context Compaction；旧 v1/v2 快照仍按
    有限预算解释，不会被自动升级为 Unbounded。
    """

    max_model_calls: int | None
    max_tool_calls: int | None
    max_steps: int | None
    schema_version: str = "2.0"
    max_input_tokens: int | None = None
    max_output_tokens: int | None = None
    used_model_calls: int = 0
    used_tool_calls: int = 0
    used_steps: int = 0
    reserved_model_calls: int = 0
    reserved_tool_calls: int = 0
    used_input_tokens: int = 0
    used_output_tokens: int = 0
    estimated_unknown_input_tokens: int = 0
    estimated_unknown_output_tokens: int = 0
    reserved_input_tokens: int = 0
    reserved_output_tokens: int = 0
    token_estimator_version: str | None = None
    reserved_token_estimator_version: str | None = None

    def __post_init__(self) -> None:
        version = require_non_empty_str(self.schema_version, "schema_version")
        major, _minor = parse_schema_version(version)
        if major not in {1, 2, 3}:
            raise ContractValidationError(f"unsupported RunBudget schema major version: {major}")
        if major < 3 and (
            self.max_model_calls is None or self.max_tool_calls is None or self.max_steps is None
        ):
            raise ContractValidationError("unbounded RunBudget counts require schema version 3")
        for name in ("max_model_calls", "max_tool_calls", "max_steps"):
            if major >= 3:
                require_optional_int(getattr(self, name), name, minimum=0)
            else:
                require_int(getattr(self, name), name, minimum=0)
        for name in (
            "used_model_calls",
            "used_tool_calls",
            "used_steps",
            "reserved_model_calls",
            "reserved_tool_calls",
            "used_input_tokens",
            "used_output_tokens",
            "estimated_unknown_input_tokens",
            "estimated_unknown_output_tokens",
            "reserved_input_tokens",
            "reserved_output_tokens",
        ):
            require_int(getattr(self, name), name, minimum=0)
        for name in ("max_input_tokens", "max_output_tokens"):
            require_optional_int(getattr(self, name), name, minimum=0)
        for name in ("token_estimator_version", "reserved_token_estimator_version"):
            value = getattr(self, name)
            if value is not None:
                require_non_empty_str(value, name)
        if major == 1 and (
            self.used_input_tokens
            or self.used_output_tokens
            or self.estimated_unknown_input_tokens
            or self.estimated_unknown_output_tokens
            or self.token_estimator_version is not None
            or self.reserved_token_estimator_version is not None
        ):
            raise ContractValidationError("RunBudget v1 cannot contain v2 token ledger fields")
        if major >= 2:
            if self.reserved_model_calls == 0 and (
                self.reserved_input_tokens or self.reserved_output_tokens
            ):
                raise ContractValidationError("model token reservation has no reserved model call")
            if self.reserved_model_calls == 0 and self.reserved_token_estimator_version is not None:
                raise ContractValidationError(
                    "no reserved model call may carry an estimator version"
                )
            if self.reserved_model_calls > 0 and (
                self.reserved_token_estimator_version is None
                or self.reserved_token_estimator_version != self.token_estimator_version
            ):
                raise ContractValidationError("reserved token estimator version is inconsistent")
            if (
                self.estimated_unknown_input_tokens or self.estimated_unknown_output_tokens
            ) and self.token_estimator_version is None:
                raise ContractValidationError("estimated usage must identify its token estimator")
        for used, reserved, maximum, label in (
            (self.used_model_calls, self.reserved_model_calls, self.max_model_calls, "model calls"),
            (self.used_tool_calls, self.reserved_tool_calls, self.max_tool_calls, "tool calls"),
            (self.used_steps, 0, self.max_steps, "steps"),
        ):
            if maximum is not None and used + reserved > maximum:
                raise ContractValidationError(f"{label} exceed the run budget")
        if self.max_input_tokens is not None and self.reserved_input_tokens > self.max_input_tokens:
            raise ContractValidationError("reserved input tokens exceed max_input_tokens")
        if (
            self.max_output_tokens is not None
            and self.reserved_output_tokens > self.max_output_tokens
        ):
            raise ContractValidationError("reserved output tokens exceed max_output_tokens")
        if major >= 2:
            for used, estimated, reserved, token_maximum, label in (
                (
                    self.used_input_tokens,
                    self.estimated_unknown_input_tokens,
                    self.reserved_input_tokens,
                    self.max_input_tokens,
                    "input tokens",
                ),
                (
                    self.used_output_tokens,
                    self.estimated_unknown_output_tokens,
                    self.reserved_output_tokens,
                    self.max_output_tokens,
                    "output tokens",
                ),
            ):
                if (
                    token_maximum is not None
                    and reserved
                    and used + estimated + reserved > token_maximum
                ):
                    raise ContractValidationError(f"reserved {label} exceed the run budget")

    @property
    def remaining_model_calls(self) -> int | None:
        if self.max_model_calls is None:
            return None
        return self.max_model_calls - self.used_model_calls - self.reserved_model_calls

    @property
    def remaining_tool_calls(self) -> int | None:
        if self.max_tool_calls is None:
            return None
        return self.max_tool_calls - self.used_tool_calls - self.reserved_tool_calls

    @property
    def remaining_steps(self) -> int | None:
        if self.max_steps is None:
            return None
        return self.max_steps - self.used_steps

    @property
    def remaining_input_tokens(self) -> int | None:
        if self.max_input_tokens is None:
            return None
        if self.schema_version.startswith("1."):
            return self.max_input_tokens - self.reserved_input_tokens
        return (
            self.max_input_tokens
            - self.used_input_tokens
            - self.estimated_unknown_input_tokens
            - self.reserved_input_tokens
        )

    @property
    def remaining_output_tokens(self) -> int | None:
        if self.max_output_tokens is None:
            return None
        if self.schema_version.startswith("1."):
            return self.max_output_tokens - self.reserved_output_tokens
        return (
            self.max_output_tokens
            - self.used_output_tokens
            - self.estimated_unknown_output_tokens
            - self.reserved_output_tokens
        )

    def to_dict(self) -> dict[str, Any]:
        legacy = {
            "max_model_calls": self.max_model_calls,
            "max_tool_calls": self.max_tool_calls,
            "max_steps": self.max_steps,
            "max_input_tokens": self.max_input_tokens,
            "max_output_tokens": self.max_output_tokens,
            "used_model_calls": self.used_model_calls,
            "used_tool_calls": self.used_tool_calls,
            "used_steps": self.used_steps,
            "reserved_model_calls": self.reserved_model_calls,
            "reserved_tool_calls": self.reserved_tool_calls,
            "reserved_input_tokens": self.reserved_input_tokens,
            "reserved_output_tokens": self.reserved_output_tokens,
        }
        if self.schema_version.startswith("1."):
            return (
                legacy
                if self.schema_version == "1.0"
                else {"schema_version": self.schema_version, **legacy}
            )
        return {
            "schema_version": self.schema_version,
            **legacy,
            "used_input_tokens": self.used_input_tokens,
            "used_output_tokens": self.used_output_tokens,
            "estimated_unknown_input_tokens": self.estimated_unknown_input_tokens,
            "estimated_unknown_output_tokens": self.estimated_unknown_output_tokens,
            "token_estimator_version": self.token_estimator_version,
            "reserved_token_estimator_version": self.reserved_token_estimator_version,
        }

    @classmethod
    def from_dict(cls, data: Any) -> RunBudget:
        data = require_mapping(data, "RunBudget")
        version = data.get("schema_version", "1.0")
        major, _minor = parse_schema_version(version)
        if major not in {1, 2, 3}:
            raise ContractValidationError(f"unsupported RunBudget schema major version: {major}")
        legacy_fields = {
            "max_model_calls",
            "max_tool_calls",
            "max_steps",
            "max_input_tokens",
            "max_output_tokens",
            "used_model_calls",
            "used_tool_calls",
            "used_steps",
            "reserved_model_calls",
            "reserved_tool_calls",
            "reserved_input_tokens",
            "reserved_output_tokens",
        }
        v2_fields = {
            "schema_version",
            "used_input_tokens",
            "used_output_tokens",
            "estimated_unknown_input_tokens",
            "estimated_unknown_output_tokens",
            "token_estimator_version",
            "reserved_token_estimator_version",
        }
        reject_unknown_fields(
            data,
            legacy_fields | (v2_fields if major >= 2 else {"schema_version"}),
        )
        values = dict(data)
        values["schema_version"] = version
        return cls(**values)


@dataclass(frozen=True, slots=True, kw_only=True)
class RunState:
    """Runtime 的权威控制状态；Store 必须执行 CAS/原子提交。"""

    run_id: str
    state_version: int
    status: RunStatus
    budget_snapshot: RunBudget
    last_durable_sequence: int
    created_at: str
    updated_at: str
    current_step_id: str | None = None
    pending_invocation_ref: str | None = None
    pending_approval_ref: str | None = None
    pending_question_ref: str | None = None
    policy_version: str | None = None
    deadline: str | None = None
    terminal_error: str | None = None
    pending_child_intent_ref: str | None = None
    pending_pause_ref: str | None = None
    profile_id: str | None = None
    profile_version: str | None = None
    run_kind: Literal["conversation", "task", "child"] | None = None
    parent_run_id: str | None = None
    parent_step_id: str | None = None
    child_depth: int = 0
    reasoning_requested: ReasoningSelection | None = None
    reasoning_effective: ReasoningSelection | None = None
    permission_mode: PermissionMode = PermissionMode.MANUAL
    schema_version: str = "1.0"

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        if self.schema_version == "1.0" and (
            self.pending_child_intent_ref is not None
            or self.profile_id is not None
            or self.run_kind is not None
        ):
            object.__setattr__(self, "schema_version", "1.1")
        if self.pending_question_ref is not None:
            object.__setattr__(self, "schema_version", "1.2")
        if self.reasoning_requested is not None or self.reasoning_effective is not None:
            object.__setattr__(self, "schema_version", "1.3")
        permission_mode: object = self.permission_mode
        if not isinstance(permission_mode, PermissionMode):
            if not isinstance(permission_mode, str):
                raise ContractValidationError("invalid permission_mode")
            try:
                object.__setattr__(self, "permission_mode", PermissionMode(permission_mode))
            except (TypeError, ValueError) as exc:
                raise ContractValidationError("invalid permission_mode") from exc
        if self.permission_mode is not PermissionMode.MANUAL:
            object.__setattr__(self, "schema_version", "1.4")
        for name in ("reasoning_requested", "reasoning_effective"):
            raw = getattr(self, name)
            if raw is not None and not isinstance(raw, ReasoningSelection):
                object.__setattr__(self, name, parse_reasoning_selection(raw))
        if (self.reasoning_requested is None) != (self.reasoning_effective is None):
            raise ContractValidationError("reasoning selection fields must be set together")
        require_non_empty_str(self.run_id, "run_id")
        require_int(self.state_version, "state_version", minimum=0)
        if not isinstance(self.status, RunStatus):
            raise ContractValidationError("status must be a RunStatus")
        if not isinstance(self.budget_snapshot, RunBudget):
            raise ContractValidationError("budget_snapshot must be a RunBudget")
        require_int(self.last_durable_sequence, "last_durable_sequence", minimum=0)
        validate_utc_timestamp(self.created_at, "created_at")
        validate_utc_timestamp(self.updated_at, "updated_at")
        for name in (
            "current_step_id",
            "pending_invocation_ref",
            "pending_approval_ref",
            "pending_question_ref",
            "pending_child_intent_ref",
            "pending_pause_ref",
            "profile_id",
            "profile_version",
            "parent_run_id",
            "parent_step_id",
        ):
            value = getattr(self, name)
            if value is not None:
                require_non_empty_str(value, name)
        if self.policy_version is not None:
            require_non_empty_str(self.policy_version, "policy_version")
        if self.deadline is not None:
            validate_utc_timestamp(self.deadline, "deadline")
        if self.terminal_error is not None:
            require_non_empty_str(self.terminal_error, "terminal_error")
        if self.status is RunStatus.SUCCEEDED and self.terminal_error is not None:
            raise ContractValidationError("succeeded run must not carry terminal_error")
        if (self.profile_id is None) != (self.profile_version is None):
            raise ContractValidationError("RunState profile fields must be set together")
        if self.run_kind is not None and self.run_kind not in {"conversation", "task", "child"}:
            raise ContractValidationError("invalid RunState run_kind")
        require_int(self.child_depth, "child_depth", minimum=0)
        if self.run_kind == "child":
            if self.parent_run_id is None or self.parent_step_id is None or self.child_depth < 1:
                raise ContractValidationError("child RunState requires its parent and depth")
        elif self.parent_run_id is not None or self.parent_step_id is not None or self.child_depth:
            raise ContractValidationError("root RunState must not carry parent Run fields")
        if self.status is RunStatus.WAITING_CHILD:
            if self.pending_child_intent_ref is None:
                raise ContractValidationError(
                    "waiting_child RunState requires pending child intent"
                )
        elif self.pending_child_intent_ref is not None:
            raise ContractValidationError("pending child intent requires waiting_child status")
        if self.status is RunStatus.WAITING_INPUT:
            if self.pending_question_ref is None:
                raise ContractValidationError("waiting_input RunState requires pending question")
        elif self.pending_question_ref is not None:
            raise ContractValidationError("pending question requires waiting_input status")
        if self.status is RunStatus.WAITING_PAUSE:
            if self.pending_pause_ref is None:
                raise ContractValidationError("waiting_pause RunState requires pending pause ref")
        elif self.pending_pause_ref is not None:
            raise ContractValidationError("pending pause requires waiting_pause status")

    def to_dict(self) -> dict[str, Any]:
        data = {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "state_version": self.state_version,
            "status": self.status.value,
            "current_step_id": self.current_step_id,
            "budget_snapshot": self.budget_snapshot.to_dict(),
            "pending_invocation_ref": self.pending_invocation_ref,
            "pending_approval_ref": self.pending_approval_ref,
            "last_durable_sequence": self.last_durable_sequence,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "terminal_error": self.terminal_error,
        }
        if self.pending_child_intent_ref is not None:
            data["pending_child_intent_ref"] = self.pending_child_intent_ref
        if self.pending_question_ref is not None:
            data["pending_question_ref"] = self.pending_question_ref
        if self.pending_pause_ref is not None:
            data["pending_pause_ref"] = self.pending_pause_ref
        if self.profile_id is not None:
            data["profile_id"] = self.profile_id
            data["profile_version"] = self.profile_version
        if self.run_kind is not None:
            data["run_kind"] = self.run_kind
        if self.parent_run_id is not None:
            data["parent_run_id"] = self.parent_run_id
            data["parent_step_id"] = self.parent_step_id
            data["child_depth"] = self.child_depth
        if (
            self.pending_child_intent_ref is not None
            or self.profile_id is not None
            or self.run_kind is not None
        ):
            data["schema_version"] = "1.1"
        if self.pending_question_ref is not None:
            data["schema_version"] = "1.2"
        if self.reasoning_requested is not None and self.reasoning_effective is not None:
            data["reasoning_requested"] = self.reasoning_requested.value
            data["reasoning_effective"] = self.reasoning_effective.value
            data["schema_version"] = "1.3"
        if self.permission_mode is not PermissionMode.MANUAL:
            data["permission_mode"] = self.permission_mode.value
            data["schema_version"] = "1.4"
        if self.pending_pause_ref is not None:
            data["schema_version"] = "1.5"
        if self.policy_version is not None:
            data["policy_version"] = self.policy_version
        if self.deadline is not None:
            data["deadline"] = self.deadline
        return data

    @classmethod
    def from_dict(cls, data: Any) -> RunState:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "run_id",
                "state_version",
                "status",
                "current_step_id",
                "budget_snapshot",
                "pending_invocation_ref",
                "pending_approval_ref",
                "pending_question_ref",
                "policy_version",
                "deadline",
                "last_durable_sequence",
                "created_at",
                "updated_at",
                "terminal_error",
                "pending_child_intent_ref",
                "pending_pause_ref",
                "profile_id",
                "profile_version",
                "run_kind",
                "parent_run_id",
                "parent_step_id",
                "child_depth",
                "reasoning_requested",
                "reasoning_effective",
                "permission_mode",
            },
        )
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            run_id=data.get("run_id"),
            state_version=data.get("state_version"),
            status=RunStatus(require_non_empty_str(data.get("status"), "status")),
            budget_snapshot=RunBudget.from_dict(
                require_mapping(data.get("budget_snapshot"), "budget_snapshot")
            ),
            current_step_id=data.get("current_step_id"),
            pending_invocation_ref=data.get("pending_invocation_ref"),
            pending_approval_ref=data.get("pending_approval_ref"),
            pending_question_ref=data.get("pending_question_ref"),
            policy_version=data.get("policy_version"),
            deadline=data.get("deadline"),
            last_durable_sequence=data.get("last_durable_sequence"),
            created_at=data.get("created_at"),
            updated_at=data.get("updated_at"),
            terminal_error=data.get("terminal_error"),
            pending_child_intent_ref=data.get("pending_child_intent_ref"),
            pending_pause_ref=data.get("pending_pause_ref"),
            profile_id=data.get("profile_id"),
            profile_version=data.get("profile_version"),
            run_kind=data.get("run_kind"),
            parent_run_id=data.get("parent_run_id"),
            parent_step_id=data.get("parent_step_id"),
            child_depth=data.get("child_depth", 0),
            reasoning_requested=parse_reasoning_selection(data.get("reasoning_requested")),
            reasoning_effective=parse_reasoning_selection(data.get("reasoning_effective")),
            permission_mode=PermissionMode(data.get("permission_mode", PermissionMode.MANUAL)),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class StepRecord:
    step_id: str
    run_id: str
    kind: StepKind
    status: StepStatus
    started_at: str
    parent_step_id: str | None = None
    ended_at: str | None = None
    correlation_ref: str | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.step_id, "step_id")
        require_non_empty_str(self.run_id, "run_id")
        if not isinstance(self.kind, StepKind):
            raise ContractValidationError("kind must be a StepKind")
        if not isinstance(self.status, StepStatus):
            raise ContractValidationError("status must be a StepStatus")
        validate_utc_timestamp(self.started_at, "started_at")
        if self.ended_at is not None:
            validate_utc_timestamp(self.ended_at, "ended_at")
        if self.status in TERMINAL_STEP_STATUSES and self.ended_at is None:
            raise ContractValidationError("terminal step must have ended_at")
        if self.status is StepStatus.STARTED and self.ended_at is not None:
            raise ContractValidationError("started step must not have ended_at")
        for name in ("parent_step_id", "correlation_ref"):
            value = getattr(self, name)
            if value is not None:
                require_non_empty_str(value, name)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "step_id": self.step_id,
            "run_id": self.run_id,
            "parent_step_id": self.parent_step_id,
            "kind": self.kind.value,
            "status": self.status.value,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "correlation_ref": self.correlation_ref,
        }

    @classmethod
    def from_dict(cls, data: Any) -> StepRecord:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "step_id",
                "run_id",
                "parent_step_id",
                "kind",
                "status",
                "started_at",
                "ended_at",
                "correlation_ref",
            },
        )
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            step_id=data.get("step_id"),
            run_id=data.get("run_id"),
            parent_step_id=data.get("parent_step_id"),
            kind=StepKind(require_non_empty_str(data.get("kind"), "kind")),
            status=StepStatus(require_non_empty_str(data.get("status"), "status")),
            started_at=data.get("started_at"),
            ended_at=data.get("ended_at"),
            correlation_ref=data.get("correlation_ref"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class RunResult:
    """终态摘要；不代替 Transcript / Event。"""

    run_id: str
    status: RunStatus
    finished_at: str
    final_output_ref: str | None = None
    safe_error_code: str | None = None
    usage_summary: Mapping[str, Any] | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.run_id, "run_id")
        if not isinstance(self.status, RunStatus):
            raise ContractValidationError("status must be a RunStatus")
        if self.status not in TERMINAL_RUN_STATUSES:
            raise ContractValidationError("RunResult.status must be terminal")
        validate_utc_timestamp(self.finished_at, "finished_at")
        for name in ("final_output_ref", "safe_error_code"):
            value = getattr(self, name)
            if value is not None:
                require_non_empty_str(value, name)
        if self.usage_summary is not None:
            assert_safe_public_payload(self.usage_summary, label="run usage summary")
            object.__setattr__(
                self,
                "usage_summary",
                freeze_json_object(self.usage_summary, label="usage_summary"),
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "status": self.status.value,
            "final_output_ref": self.final_output_ref,
            "safe_error_code": self.safe_error_code,
            "usage_summary": to_jsonable(self.usage_summary),
            "finished_at": self.finished_at,
        }

    @classmethod
    def from_dict(cls, data: Any) -> RunResult:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "run_id",
                "status",
                "final_output_ref",
                "safe_error_code",
                "usage_summary",
                "finished_at",
            },
        )
        usage = data.get("usage_summary")
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            run_id=data.get("run_id"),
            status=RunStatus(require_non_empty_str(data.get("status"), "status")),
            final_output_ref=data.get("final_output_ref"),
            safe_error_code=data.get("safe_error_code"),
            usage_summary=None if usage is None else require_mapping(usage, "usage_summary"),
            finished_at=data.get("finished_at"),
        )
