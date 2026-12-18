"""仅从可信本地配置构造 Host 身份与 loopback 控制凭据。"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from harness_application.identity import AuthenticatedIdentity

MAX_CONFIG_BYTES = 16_384
_TOKEN_ENV_PATTERN = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")
_ENVIRONMENTS = frozenset({"production", "development", "test"})
_BUDGET_MODES = frozenset({"bounded", "unbounded"})
_CONFIG_FIELDS = {
    "data_dir",
    "port",
    "principal_id",
    "tenant_id",
    "roles",
    "scopes",
    "capability_allowlist",
    "policy_version",
    "model_profile",
    "token_env",
    "environment",
    "budget_mode",
    "tool_scheduler_max_active_tools",
    "max_active_root_runs",
    "max_active_interactive_runs",
    "max_active_background_runs",
    "max_in_flight_model_calls",
    "max_in_flight_tool_calls",
}


class HostConfigError(ValueError):
    """Host configuration is missing or invalid; messages never include values."""


@dataclass(frozen=True, slots=True)
class HostConfig:
    data_dir: Path
    control_token: str = field(repr=False)
    port: int = 8765
    principal_id: str = "local-operator"
    tenant_id: str = "local"
    roles: frozenset[str] = frozenset({"operator"})
    scopes: frozenset[str] = frozenset({"anime:read", "synthetic:write"})
    capability_allowlist: frozenset[str] = frozenset({"anime", "synthetic"})
    policy_version: str = "local-v1"
    model_profile: str = "fake-a"
    environment: str = "production"
    # Unbounded cumulative Run budgets are the default: production is no longer
    # capped by an artificial finite template. "bounded" restores the finite
    # offline template (8 model / 16 tool / 16 steps) for deployments that want
    # a hard cumulative ceiling.
    budget_mode: str = "unbounded"
    # Process-wide cap on concurrently executing tools. This is a concurrency
    # limit owned by the Host, never a cumulative per-Run call budget.
    tool_scheduler_max_active_tools: int = 4
    # Host concurrency limits. ``None`` means unlimited (the development default):
    # these bound how many Runs may be admitted and how many provider/tool calls
    # may be in flight simultaneously. They never cap cumulative per-Run calls.
    max_active_root_runs: int | None = None
    max_active_interactive_runs: int | None = None
    max_active_background_runs: int | None = None
    max_in_flight_model_calls: int | None = None
    max_in_flight_tool_calls: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "data_dir", Path(self.data_dir).expanduser())
        if not isinstance(self.control_token, str) or len(self.control_token) < 32:
            raise HostConfigError("control token must contain at least 32 characters")
        if any(char in self.control_token for char in "\r\n"):
            raise HostConfigError("control token contains invalid characters")
        if type(self.port) is not int or not 0 <= self.port <= 65535:
            raise HostConfigError("port must be an integer from 0 through 65535")
        if self.model_profile not in {"fake-a", "fake-b", "fake-write"}:
            raise HostConfigError("model_profile must select a supported offline Fake")
        if self.environment not in _ENVIRONMENTS:
            raise HostConfigError("environment must be production, development, or test")
        if self.budget_mode not in _BUDGET_MODES:
            raise HostConfigError("budget_mode must be bounded or unbounded")
        if (
            type(self.tool_scheduler_max_active_tools) is not int
            or self.tool_scheduler_max_active_tools < 1
        ):
            raise HostConfigError("tool_scheduler_max_active_tools must be a positive integer")
        for name in (
            "max_active_root_runs",
            "max_active_interactive_runs",
            "max_active_background_runs",
            "max_in_flight_model_calls",
            "max_in_flight_tool_calls",
        ):
            value = getattr(self, name)
            if value is None:
                continue
            if type(value) is not int or value < 1:
                raise HostConfigError(f"{name} must be a positive integer or null")
        try:
            AuthenticatedIdentity(
                principal_id=self.principal_id,
                principal_kind="user",
                tenant_id=self.tenant_id,
                roles=self.roles,
                scopes=self.scopes,
                capability_allowlist=self.capability_allowlist,
                policy_version=self.policy_version,
            )
        except (TypeError, ValueError) as error:
            raise HostConfigError("trusted identity configuration is invalid") from error

    @property
    def identity(self) -> AuthenticatedIdentity:
        return AuthenticatedIdentity(
            principal_id=self.principal_id,
            principal_kind="user",
            tenant_id=self.tenant_id,
            roles=self.roles,
            scopes=self.scopes,
            capability_allowlist=self.capability_allowlist,
            policy_version=self.policy_version,
        )

    @classmethod
    def load(
        cls,
        path: str | Path,
        *,
        environ: Mapping[str, str] | None = None,
    ) -> HostConfig:
        config_path = Path(path).expanduser().resolve()
        try:
            raw = config_path.read_bytes()
        except OSError as error:
            raise HostConfigError("Host configuration file cannot be read") from error
        if len(raw) > MAX_CONFIG_BYTES:
            raise HostConfigError("Host configuration exceeds its size limit")
        try:
            document = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
        except (UnicodeDecodeError, json.JSONDecodeError, HostConfigError) as error:
            raise HostConfigError("Host configuration must be valid UTF-8 JSON") from error
        if not isinstance(document, dict) or set(document) - _CONFIG_FIELDS:
            raise HostConfigError("Host configuration contains unsupported fields")

        env_name = document.get("token_env", "HARNESS_CONTROL_TOKEN")
        if not isinstance(env_name, str) or not _TOKEN_ENV_PATTERN.fullmatch(env_name):
            raise HostConfigError("token_env must name an environment variable")
        token = (os.environ if environ is None else environ).get(env_name)
        if token is None:
            raise HostConfigError("control token environment variable is not set")

        data_dir_value = document.get("data_dir", ".local/harness")
        if not isinstance(data_dir_value, str) or not data_dir_value.strip():
            raise HostConfigError("data_dir must be a non-empty path")
        data_dir = Path(data_dir_value).expanduser()
        if not data_dir.is_absolute():
            data_dir = config_path.parent / data_dir

        return cls(
            data_dir=data_dir,
            control_token=token,
            port=_integer(document.get("port", 8765), "port"),
            principal_id=_string(document.get("principal_id", "local-operator"), "principal_id"),
            tenant_id=_string(document.get("tenant_id", "local"), "tenant_id"),
            roles=_strings(document.get("roles", ["operator"]), "roles"),
            scopes=_strings(document.get("scopes", ["anime:read", "synthetic:write"]), "scopes"),
            capability_allowlist=_strings(
                document.get("capability_allowlist", ["anime", "synthetic"]),
                "capability_allowlist",
            ),
            policy_version=_string(document.get("policy_version", "local-v1"), "policy_version"),
            model_profile=_string(document.get("model_profile", "fake-a"), "model_profile"),
            environment=_string(document.get("environment", "production"), "environment"),
            budget_mode=_string(document.get("budget_mode", "unbounded"), "budget_mode"),
            tool_scheduler_max_active_tools=_integer(
                document.get("tool_scheduler_max_active_tools", 4),
                "tool_scheduler_max_active_tools",
            ),
            max_active_root_runs=_optional_integer(
                document.get("max_active_root_runs"), "max_active_root_runs"
            ),
            max_active_interactive_runs=_optional_integer(
                document.get("max_active_interactive_runs"), "max_active_interactive_runs"
            ),
            max_active_background_runs=_optional_integer(
                document.get("max_active_background_runs"), "max_active_background_runs"
            ),
            max_in_flight_model_calls=_optional_integer(
                document.get("max_in_flight_model_calls"), "max_in_flight_model_calls"
            ),
            max_in_flight_tool_calls=_optional_integer(
                document.get("max_in_flight_tool_calls"), "max_in_flight_tool_calls"
            ),
        )


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise HostConfigError("Host configuration contains a duplicate field")
        result[key] = value
    return result


def _string(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise HostConfigError(f"{name} must be a non-empty string")
    return value


def _integer(value: object, name: str) -> int:
    if type(value) is not int:
        raise HostConfigError(f"{name} must be an integer")
    return value


def _optional_integer(value: object, name: str) -> int | None:
    if value is None:
        return None
    if type(value) is not int:
        raise HostConfigError(f"{name} must be an integer or null")
    if value < 1:
        raise HostConfigError(f"{name} must be a positive integer or null")
    return value


def _strings(value: object, name: str) -> frozenset[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise HostConfigError(f"{name} must be an array of strings")
    if any(not item.strip() for item in value):
        raise HostConfigError(f"{name} entries must be non-empty")
    return frozenset(value)


__all__ = ["HostConfig", "HostConfigError"]
