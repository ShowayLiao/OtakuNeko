from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from otakuneko_personal.contracts import MemoryChangeProposal
from otakuneko_personal.errors import (
    InvalidPersonalPayload,
    PersonalTypeConflict,
    UnregisteredPersonalType,
)

JsonFieldType = Literal["string", "integer", "number", "boolean", "object", "array"]


@dataclass(frozen=True, slots=True)
class PayloadField:
    name: str
    value_type: JsonFieldType
    required: bool = True
    allowed_values: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TrustedPersonalTypeDefinition:
    type_id: str
    type_version: int
    owner_service: Literal["memory", "goal", "schedule"]
    payload_schema: tuple[PayloadField, ...]
    allowed_operations: frozenset[str]
    schema_version: str = "1.0"

    def __post_init__(self) -> None:
        if self.schema_version != "1.0":
            raise ValueError("unsupported Personal type schema_version")
        if not self.type_id.strip() or self.type_version < 1:
            raise ValueError("invalid trusted Personal type identity")
        if not self.payload_schema or not self.allowed_operations:
            raise ValueError("trusted Personal types require a schema and operations")
        names = [field.name for field in self.payload_schema]
        if len(names) != len(set(names)) or not all(names):
            raise ValueError("Personal type payload fields must be unique and named")

    def schema_data(self) -> list[dict[str, Any]]:
        return [
            {
                "name": field.name,
                "type": field.value_type,
                "required": field.required,
                "allowed_values": list(field.allowed_values),
            }
            for field in self.payload_schema
        ]

    def operations_data(self) -> list[str]:
        return sorted(self.allowed_operations)

    def validate_payload(self, payload: Mapping[str, Any]) -> None:
        if not isinstance(payload, Mapping):
            raise InvalidPersonalPayload("memory payload must be an object")
        fields = {field.name: field for field in self.payload_schema}
        unknown = payload.keys() - fields.keys()
        missing = {name for name, field in fields.items() if field.required and name not in payload}
        if unknown or missing:
            raise InvalidPersonalPayload("memory payload does not match the registered type schema")
        for name, value in payload.items():
            field = fields[name]
            if not _matches_json_type(value, field.value_type) or (
                field.allowed_values and value not in field.allowed_values
            ):
                raise InvalidPersonalPayload(
                    "memory payload does not match the registered type schema"
                )


def _matches_json_type(value: Any, expected: JsonFieldType) -> bool:
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "object":
        return isinstance(value, Mapping)
    return isinstance(value, list)


BUILTIN_PERSONAL_TYPES = (
    TrustedPersonalTypeDefinition(
        "personal_fact",
        1,
        "memory",
        (PayloadField("statement", "string"),),
        frozenset({"create", "update"}),
    ),
    TrustedPersonalTypeDefinition(
        "preference",
        1,
        "memory",
        (PayloadField("topic", "string"), PayloadField("preference", "string")),
        frozenset({"create", "update"}),
    ),
    TrustedPersonalTypeDefinition(
        "temporary_note",
        1,
        "memory",
        (PayloadField("statement", "string"),),
        frozenset({"create", "update"}),
    ),
    TrustedPersonalTypeDefinition(
        "habit",
        1,
        "memory",
        (PayloadField("habit", "string"),),
        frozenset({"create", "update"}),
    ),
    TrustedPersonalTypeDefinition(
        "interest_hypothesis",
        1,
        "memory",
        (
            PayloadField("topic", "string"),
            PayloadField(
                "confidence_level", "string", allowed_values=("极低", "低", "中", "高", "极高")
            ),
            PayloadField("evidence_set_version", "integer"),
        ),
        frozenset({"create", "update"}),
    ),
)


class PersonalInformationTypeRegistry:
    """Runtime registry populated only from trusted, versioned type definitions."""

    def __init__(self, definitions: tuple[TrustedPersonalTypeDefinition, ...] = ()) -> None:
        self._definitions: dict[tuple[str, int], TrustedPersonalTypeDefinition] = {}
        for definition in definitions:
            self.register(definition)

    def register(self, definition: TrustedPersonalTypeDefinition) -> None:
        if not isinstance(definition, TrustedPersonalTypeDefinition):
            raise TypeError("only trusted Personal type definitions can be registered")
        key = (definition.type_id, definition.type_version)
        current = self._definitions.get(key)
        if current is not None and current != definition:
            raise PersonalTypeConflict("a registered type version is immutable")
        self._definitions[key] = definition

    def find(self, type_id: str, type_version: int) -> TrustedPersonalTypeDefinition | None:
        return self._definitions.get((type_id, type_version))

    def require(self, type_id: str, type_version: int) -> TrustedPersonalTypeDefinition:
        try:
            return self._definitions[(type_id, type_version)]
        except KeyError as error:
            raise UnregisteredPersonalType(
                f"unregistered Personal type {type_id}@{type_version}"
            ) from error

    def validate(self, proposal: MemoryChangeProposal) -> TrustedPersonalTypeDefinition:
        if not isinstance(proposal, MemoryChangeProposal):
            raise TypeError("Personal Memory Service requires a structured MemoryChangeProposal")
        definition = self.require(proposal.type_id, proposal.type_version)
        if proposal.operation not in definition.allowed_operations:
            raise InvalidPersonalPayload("operation is not allowed for the registered type")
        definition.validate_payload(proposal.payload)
        return definition
