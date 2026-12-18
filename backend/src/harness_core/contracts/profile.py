"""Trusted, immutable execution Profile contracts."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from harness_core.contracts.codec import (
    ContractValidationError,
    check_payload_limit,
    freeze_json_object,
    reject_unknown_fields,
    require_bool,
    require_int,
    require_mapping,
    require_non_empty_str,
    require_sequence,
    require_supported_version,
    to_jsonable,
)
from harness_core.contracts.execution import RunBudget


@dataclass(frozen=True, slots=True, kw_only=True)
class ProfileRef:
    profile_id: str
    version: str
    schema_version: str = "1.0"

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.profile_id, "profile_id")
        require_non_empty_str(self.version, "profile version")

    def to_dict(self) -> dict[str, str]:
        return {
            "schema_version": self.schema_version,
            "profile_id": self.profile_id,
            "version": self.version,
        }

    @classmethod
    def from_dict(cls, data: Any) -> ProfileRef:
        values = require_mapping(data, "ProfileRef")
        reject_unknown_fields(values, {"schema_version", "profile_id", "version"})
        return cls(
            schema_version=values.get("schema_version", "1.0"),
            profile_id=require_non_empty_str(values.get("profile_id"), "profile_id"),
            version=require_non_empty_str(values.get("version"), "version"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ProfileContextPolicy:
    source_allowlist: frozenset[str] = frozenset()
    include_session_history: bool = False
    max_history_messages: int = 0
    schema_version: str = "1.0"

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        sources = (
            frozenset(
                require_non_empty_str(value, "context source")
                for value in require_sequence(self.source_allowlist, "source_allowlist")
            )
            if not isinstance(self.source_allowlist, (set, frozenset))
            else frozenset(
                require_non_empty_str(value, "context source") for value in self.source_allowlist
            )
        )
        require_bool(self.include_session_history, "include_session_history")
        require_int(self.max_history_messages, "max_history_messages", minimum=0)
        if not self.include_session_history and self.max_history_messages:
            raise ContractValidationError("history limit requires include_session_history")
        object.__setattr__(self, "source_allowlist", sources)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "source_allowlist": sorted(self.source_allowlist),
            "include_session_history": self.include_session_history,
            "max_history_messages": self.max_history_messages,
        }

    @classmethod
    def from_dict(cls, data: Any) -> ProfileContextPolicy:
        values = require_mapping(data, "ProfileContextPolicy")
        reject_unknown_fields(
            values,
            {
                "schema_version",
                "source_allowlist",
                "include_session_history",
                "max_history_messages",
            },
        )
        return cls(
            schema_version=values.get("schema_version", "1.0"),
            source_allowlist=frozenset(
                require_sequence(values.get("source_allowlist", []), "source_allowlist")
            ),
            include_session_history=values.get("include_session_history", False),
            max_history_messages=values.get("max_history_messages", 0),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ChildDelegationPolicy:
    allowed_profiles: tuple[ProfileRef, ...] = ()
    capability_allowlist: frozenset[str] = frozenset()
    source_allowlist: frozenset[str] = frozenset()
    budget_limit: RunBudget | None = None
    allow_recursive: bool = False
    max_depth: int = 0
    max_duration_seconds: int | None = None
    schema_version: str = "1.0"

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        profiles = tuple(self.allowed_profiles)
        if not all(isinstance(ref, ProfileRef) for ref in profiles):
            raise ContractValidationError("allowed_profiles must contain ProfileRef")
        if len(set(profiles)) != len(profiles):
            raise ContractValidationError("allowed_profiles must be unique")
        capabilities = frozenset(
            require_non_empty_str(value, "delegated capability")
            for value in self.capability_allowlist
        )
        sources = frozenset(
            require_non_empty_str(value, "delegated source") for value in self.source_allowlist
        )
        require_bool(self.allow_recursive, "allow_recursive")
        require_int(self.max_depth, "max_depth", minimum=0)
        if self.max_duration_seconds is not None:
            require_int(self.max_duration_seconds, "max_duration_seconds", minimum=1)
        if self.allow_recursive and self.max_depth < 2:
            raise ContractValidationError("recursive delegation requires max_depth of at least two")
        if not self.allow_recursive and self.max_depth > 1:
            raise ContractValidationError("multi-level delegation requires allow_recursive")
        if self.budget_limit is not None and not isinstance(self.budget_limit, RunBudget):
            raise ContractValidationError("budget_limit must be a RunBudget")
        object.__setattr__(self, "allowed_profiles", profiles)
        object.__setattr__(self, "capability_allowlist", capabilities)
        object.__setattr__(self, "source_allowlist", sources)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "allowed_profiles": [profile.to_dict() for profile in self.allowed_profiles],
            "capability_allowlist": sorted(self.capability_allowlist),
            "source_allowlist": sorted(self.source_allowlist),
            "budget_limit": None if self.budget_limit is None else self.budget_limit.to_dict(),
            "allow_recursive": self.allow_recursive,
            "max_depth": self.max_depth,
            "max_duration_seconds": self.max_duration_seconds,
        }

    @classmethod
    def from_dict(cls, data: Any) -> ChildDelegationPolicy:
        values = require_mapping(data, "ChildDelegationPolicy")
        reject_unknown_fields(
            values,
            {
                "schema_version",
                "allowed_profiles",
                "capability_allowlist",
                "source_allowlist",
                "budget_limit",
                "allow_recursive",
                "max_depth",
                "max_duration_seconds",
            },
        )
        raw_budget = values.get("budget_limit")
        return cls(
            schema_version=values.get("schema_version", "1.0"),
            allowed_profiles=tuple(
                ProfileRef.from_dict(item)
                for item in require_sequence(values.get("allowed_profiles", []), "allowed_profiles")
            ),
            capability_allowlist=frozenset(
                require_sequence(values.get("capability_allowlist", []), "capability_allowlist")
            ),
            source_allowlist=frozenset(
                require_sequence(values.get("source_allowlist", []), "source_allowlist")
            ),
            budget_limit=(
                None
                if raw_budget is None
                else RunBudget.from_dict(require_mapping(raw_budget, "budget_limit"))
            ),
            allow_recursive=values.get("allow_recursive", False),
            max_depth=values.get("max_depth", 0),
            max_duration_seconds=values.get("max_duration_seconds"),
        )


def _validate_schema_value(value: Any, schema: Mapping[str, Any], *, label: str) -> None:
    expected = schema.get("type")
    if expected is not None:
        valid = {
            "object": isinstance(value, Mapping),
            "array": isinstance(value, list),
            "string": isinstance(value, str),
            "integer": isinstance(value, int) and not isinstance(value, bool),
            "number": isinstance(value, (int, float)) and not isinstance(value, bool),
            "boolean": isinstance(value, bool),
            "null": value is None,
        }.get(expected)
        if valid is None:
            raise ContractValidationError(f"unsupported JSON Schema type in {label}: {expected!r}")
        if not valid:
            raise ContractValidationError(f"{label} does not match schema type {expected!r}")
    if "enum" in schema and value not in schema["enum"]:
        raise ContractValidationError(f"{label} is not one of the allowed values")
    if isinstance(value, Mapping):
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        if not isinstance(properties, Mapping) or not isinstance(required, (list, tuple)):
            raise ContractValidationError(f"invalid object schema for {label}")
        missing = set(required) - set(value)
        if missing:
            raise ContractValidationError(
                f"{label} is missing required fields: {', '.join(sorted(missing))}"
            )
        if schema.get("additionalProperties") is False:
            extra = set(value) - set(properties)
            if extra:
                raise ContractValidationError(
                    f"{label} has unexpected fields: {', '.join(sorted(extra))}"
                )
        for key, item in value.items():
            child_schema = properties.get(key)
            if isinstance(child_schema, Mapping):
                _validate_schema_value(item, child_schema, label=f"{label}.{key}")
    if isinstance(value, list) and isinstance(schema.get("items"), Mapping):
        for index, item in enumerate(value):
            _validate_schema_value(item, schema["items"], label=f"{label}[{index}]")


@dataclass(frozen=True, slots=True, kw_only=True)
class Profile:
    profile_id: str
    version: str
    input_schema: Mapping[str, Any]
    output_schema: Mapping[str, Any]
    system_instruction: str
    context_policy: ProfileContextPolicy
    required_capabilities: frozenset[str] = frozenset()
    capability_allowlist: frozenset[str] = frozenset()
    child_delegation: ChildDelegationPolicy = ChildDelegationPolicy()
    budget_limit: RunBudget | None = None
    max_duration_seconds: int | None = None
    schema_version: str = "1.0"

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.profile_id, "profile_id")
        require_non_empty_str(self.version, "profile version")
        require_non_empty_str(self.system_instruction, "system_instruction")
        if not isinstance(self.context_policy, ProfileContextPolicy):
            raise ContractValidationError("context_policy must be a ProfileContextPolicy")
        if not isinstance(self.child_delegation, ChildDelegationPolicy):
            raise ContractValidationError("child_delegation must be a ChildDelegationPolicy")
        for name in ("input_schema", "output_schema"):
            schema = freeze_json_object(require_mapping(getattr(self, name), name), label=name)
            if not isinstance(schema.get("type"), str):
                raise ContractValidationError(f"{name} must declare a JSON Schema type")
            object.__setattr__(self, name, schema)
        capabilities = frozenset(
            require_non_empty_str(value, "required capability")
            for value in self.required_capabilities
        )
        allowed = frozenset(
            require_non_empty_str(value, "allowed capability")
            for value in self.capability_allowlist
        )
        if not capabilities <= allowed:
            raise ContractValidationError("required capabilities must be in the Profile allowlist")
        object.__setattr__(self, "required_capabilities", capabilities)
        object.__setattr__(self, "capability_allowlist", allowed)
        if self.budget_limit is not None and not isinstance(self.budget_limit, RunBudget):
            raise ContractValidationError("budget_limit must be a RunBudget")
        if self.max_duration_seconds is not None:
            require_int(self.max_duration_seconds, "max_duration_seconds", minimum=1)
        check_payload_limit(self.to_dict(), limit=262_144, label="Profile")

    @property
    def ref(self) -> ProfileRef:
        return ProfileRef(profile_id=self.profile_id, version=self.version)

    def validate_input(self, value: Any) -> None:
        _validate_schema_value(value, self.input_schema, label="Profile input")

    def validate_output(self, value: Any) -> None:
        _validate_schema_value(value, self.output_schema, label="Profile output")

    def validate_input_text(self, text: str) -> Any:
        require_non_empty_str(text, "Profile input text")
        return self._validate_text(text, self.input_schema, label="Profile input")

    def validate_output_text(self, text: str) -> Any:
        require_non_empty_str(text, "Profile output text")
        return self._validate_text(text, self.output_schema, label="Profile output")

    @staticmethod
    def _validate_text(text: str, schema: Mapping[str, Any], *, label: str) -> Any:
        expected = schema["type"]
        value: Any = text
        if expected != "string":
            try:
                value = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ContractValidationError(f"{label} must contain valid JSON") from exc
        _validate_schema_value(value, schema, label=label)
        return value

    def to_dict(self) -> dict[str, Any]:
        result = {
            "schema_version": self.schema_version,
            "profile_id": self.profile_id,
            "version": self.version,
            "input_schema": to_jsonable(self.input_schema),
            "output_schema": to_jsonable(self.output_schema),
            "system_instruction": self.system_instruction,
            "context_policy": self.context_policy.to_dict(),
            "required_capabilities": sorted(self.required_capabilities),
            "capability_allowlist": sorted(self.capability_allowlist),
            "child_delegation": self.child_delegation.to_dict(),
        }
        if self.budget_limit is not None:
            result["budget_limit"] = self.budget_limit.to_dict()
        if self.max_duration_seconds is not None:
            result["max_duration_seconds"] = self.max_duration_seconds
        return result

    @classmethod
    def from_dict(cls, data: Any) -> Profile:
        values = require_mapping(data, "Profile")
        reject_unknown_fields(
            values,
            {
                "schema_version",
                "profile_id",
                "version",
                "input_schema",
                "output_schema",
                "system_instruction",
                "context_policy",
                "required_capabilities",
                "capability_allowlist",
                "child_delegation",
                "budget_limit",
                "max_duration_seconds",
            },
        )
        raw_budget = values.get("budget_limit")
        return cls(
            schema_version=values.get("schema_version", "1.0"),
            profile_id=require_non_empty_str(values.get("profile_id"), "profile_id"),
            version=require_non_empty_str(values.get("version"), "version"),
            input_schema=require_mapping(values.get("input_schema"), "input_schema"),
            output_schema=require_mapping(values.get("output_schema"), "output_schema"),
            system_instruction=require_non_empty_str(
                values.get("system_instruction"), "system_instruction"
            ),
            context_policy=ProfileContextPolicy.from_dict(
                require_mapping(values.get("context_policy"), "context_policy")
            ),
            required_capabilities=frozenset(
                require_sequence(values.get("required_capabilities", []), "required_capabilities")
            ),
            capability_allowlist=frozenset(
                require_sequence(values.get("capability_allowlist", []), "capability_allowlist")
            ),
            child_delegation=ChildDelegationPolicy.from_dict(
                require_mapping(values.get("child_delegation", {}), "child_delegation")
            ),
            budget_limit=(
                None
                if raw_budget is None
                else RunBudget.from_dict(require_mapping(raw_budget, "budget_limit"))
            ),
            max_duration_seconds=values.get("max_duration_seconds"),
        )


__all__ = ["ChildDelegationPolicy", "Profile", "ProfileContextPolicy", "ProfileRef"]
