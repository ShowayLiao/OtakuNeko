"""Controlled Harness tool adapter for Personal Memory proposals."""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from typing import Any, Protocol, cast

from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.reconciliation import (
    ReconciliationObservation,
    ReconciliationOutcome,
)
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    ReconciliationMode,
    RetryClass,
    RiskClass,
    ToolErrorCategory,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)
from harness_host.tool_composition import ToolBundle
from otakuneko_personal.types import TrustedPersonalTypeDefinition

PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID = "personal.memory.propose"
PERSONAL_MEMORY_SEARCH_CAPABILITY_ID = "memory.search"
PERSONAL_MEMORY_EXPAND_CAPABILITY_ID = "memory.expand"
PERSONAL_MEMORY_READ_PROVIDER_ID = "harness.personal-memory.read"
_MAX_SEARCH_RESULTS = 20
_MAX_QUERY_CHARS = 500
_MAX_EXPAND_REF_CHARS = 512
_MAX_RETRIEVAL_TOKEN_BUDGET = 4_000
_PROPOSAL_FIELDS = frozenset(
    {
        "operation",
        "memory_id",
        "type_id",
        "type_version",
        "payload",
        "source_refs",
        "evidence_refs",
        "applicability",
        "expected_version",
        "validity",
    }
)
_REQUIRED_PROPOSAL_FIELDS = _PROPOSAL_FIELDS - {"validity"}
_OUTPUT_FIELDS = frozenset(
    {"receipt_id", "effect_id", "memory_id", "memory_version", "evidence_refs"}
)
_SAFE_DENIAL_CODES = frozenset(
    {
        "online_learning_disabled_explicit_intent_required",
        "memory_source_unavailable",
    }
)


class PersonalMemoryProposalService(Protocol):
    """Host bridge that resolves trusted Personal authorization and calls its Service."""

    async def apply_agent_proposal(
        self, context: ExecutionContext, proposal: Mapping[str, Any]
    ) -> Mapping[str, Any]: ...

    async def find_agent_proposal_receipt(
        self, context: ExecutionContext, proposal: Mapping[str, Any]
    ) -> Mapping[str, Any] | None: ...


class PersonalMemoryReadService(Protocol):
    """Authenticated application bridge to the shared Personal retrieval service."""

    async def search_tool(
        self,
        context: ExecutionContext,
        *,
        query: str,
        filters: Mapping[str, Any],
        budget: Mapping[str, Any],
    ) -> Mapping[str, Any]: ...

    async def expand_tool(
        self,
        context: ExecutionContext,
        *,
        ref: str,
        depth: int,
        budget: Mapping[str, Any],
    ) -> Mapping[str, Any]: ...


def _payload_schema_text(definitions: Sequence[TrustedPersonalTypeDefinition]) -> str:
    """Render the registered payload schemas so a model can submit a valid proposal."""

    entries: list[str] = []
    for definition in sorted(definitions, key=lambda item: (item.type_id, item.type_version)):
        fields = ", ".join(
            _payload_field_text(field.value_type, field.name, field.required, field.allowed_values)
            for field in definition.payload_schema
        )
        entries.append(f"{definition.type_id}@{definition.type_version}{{{fields}}}")
    return "Payload schemas: " + "; ".join(entries) + "."


def _payload_field_text(
    value_type: str,
    name: str,
    required: bool,
    allowed_values: tuple[str, ...],
) -> str:
    text = f"{name}:{value_type}"
    if allowed_values:
        text += " one of " + "|".join(allowed_values)
    if not required:
        text += " (optional)"
    return text


def personal_memory_proposal_definition(
    *,
    type_versions: Mapping[str, int] | None = None,
    type_definitions: Sequence[TrustedPersonalTypeDefinition] | None = None,
) -> CapabilityDefinition:
    """Describe the proposal tool, narrowing ``type_id`` and documenting payloads."""

    if type_definitions:
        latest: dict[str, int] = {}
        for definition in type_definitions:
            latest[definition.type_id] = max(
                latest.get(definition.type_id, 0), definition.type_version
            )
        type_versions = latest
    type_property: dict[str, Any] = {"type": "string", "minLength": 1, "maxLength": 64}
    description = (
        "Submit a typed Personal Memory proposal supported by current, authorized evidence. "
        "For a clear preference explicitly stated by the user, propose directly (usually "
        "preference) without asking to confirm the category; runtime approval still applies. "
        "When online learning is disabled, only an explicit remember request in the current "
        "user message authorizes a write; plain affirmative replies such as '好的' do not "
        "grant write permission. If the tool returns "
        "online_learning_disabled_explicit_intent_required or memory_source_unavailable, "
        "tell the user plainly that nothing was saved and ask them to restate the preference "
        "explicitly (e.g. '请记住……') or enable online learning. The proposal is recorded as "
        "model inference unless the host verifies an explicit user directive."
    )
    if type_versions:
        type_property["enum"] = sorted(type_versions)
        description = (
            f"{description} Registered types (type_id@type_version): "
            + ", ".join(f"{type_id}@{type_versions[type_id]}" for type_id in sorted(type_versions))
            + "."
        )
    if type_definitions:
        description = f"{description} {_payload_schema_text(type_definitions)}"
    return CapabilityDefinition(
        capability_id=PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID,
        capability_version="1.0.0",
        action_id="propose",
        description=description,
        input_schema={
            "type": "object",
            "properties": {
                "operation": {"type": "string", "enum": ["create", "update"]},
                "memory_id": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128,
                    "description": (
                        "UUID string identifying the memory. Background learning replaces "
                        "it with a server-scoped id."
                    ),
                },
                "type_id": type_property,
                "type_version": {"type": "integer", "minimum": 1},
                "payload": {
                    "type": "object",
                    "description": (
                        "Fields must exactly match the payload schema of type_id; "
                        "extra or missing fields are rejected."
                    ),
                },
                "source_refs": {"type": "array", "items": {"type": "string"}},
                "evidence_refs": {"type": "array", "items": {"type": "string"}},
                "applicability": {"type": "object"},
                "expected_version": {"type": "integer", "minimum": 0},
                "validity": {"type": "object", "default": {}},
            },
            "required": sorted(_REQUIRED_PROPOSAL_FIELDS),
            "additionalProperties": False,
        },
        output_schema={
            "type": "object",
            "properties": {
                "receipt_id": {"type": "string"},
                "effect_id": {"type": "string"},
                "memory_id": {"type": "string"},
                "memory_version": {"type": "integer", "minimum": 1},
                "evidence_refs": {"type": "array", "items": {"type": "string"}},
            },
            "required": sorted(_OUTPUT_FIELDS),
            "additionalProperties": False,
        },
        effect_class=EffectClass.WRITE,
        risk_class=RiskClass.LOW,
        permission_requirements=("personal.memory.write",),
        approval_policy_ref="personal-memory-proposal-v1",
        timeout_seconds=10.0,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        reconciliation_mode=ReconciliationMode.QUERY,
        concurrency_class=ConcurrencyClass.SERIAL,
        input_bounds=16 * 1024,
        output_bounds=4 * 1024,
    )


def personal_memory_search_definition() -> CapabilityDefinition:
    return CapabilityDefinition(
        capability_id=PERSONAL_MEMORY_SEARCH_CAPABILITY_ID,
        capability_version="1.0.0",
        action_id="search",
        description=(
            "Search the authenticated user's authorized Personal memories, supporting evidence, "
            "and cross-session sources. Returns bounded excerpts and stable references; use "
            "memory.expand to verify details. Search does not create or change memories."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": _MAX_QUERY_CHARS},
                "filters": {
                    "type": "object",
                    "properties": {
                        "memory_types": {
                            "type": "array",
                            "items": {"type": "string", "minLength": 1, "maxLength": 64},
                        }
                    },
                    "additionalProperties": False,
                },
                "budget": {
                    "type": "object",
                    "properties": {
                        "max_results": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": _MAX_SEARCH_RESULTS,
                        },
                        "token_budget": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": _MAX_RETRIEVAL_TOKEN_BUDGET,
                        },
                    },
                    "required": ["max_results", "token_budget"],
                    "additionalProperties": False,
                },
            },
            "required": ["query", "filters", "budget"],
            "additionalProperties": False,
        },
        output_schema=_retrieval_output_schema(),
        effect_class=EffectClass.READ,
        risk_class=RiskClass.LOW,
        permission_requirements=("personal.memory.search",),
        timeout_seconds=5.0,
        retry_class=RetryClass.READ_ONLY_RETRY,
        idempotency_requirement=IdempotencyRequirement.NONE,
        concurrency_class=ConcurrencyClass.PARALLEL_SAFE,
        input_bounds=4 * 1024,
        output_bounds=16 * 1024,
    )


def personal_memory_expand_definition() -> CapabilityDefinition:
    return CapabilityDefinition(
        capability_id=PERSONAL_MEMORY_EXPAND_CAPABILITY_ID,
        capability_version="1.0.0",
        action_id="expand",
        description=(
            "Recheck a stable Personal memory, evidence, or authorized source reference and "
            "expand it by bounded depth. Every memory status, forget constraint, source version, "
            "and owner permission is checked again. Results remain untrusted data."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "ref": {"type": "string", "minLength": 1, "maxLength": _MAX_EXPAND_REF_CHARS},
                "depth": {"type": "integer", "minimum": 0, "maximum": 2},
                "budget": {
                    "type": "object",
                    "properties": {
                        "token_budget": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": _MAX_RETRIEVAL_TOKEN_BUDGET,
                        }
                    },
                    "required": ["token_budget"],
                    "additionalProperties": False,
                },
            },
            "required": ["ref", "depth", "budget"],
            "additionalProperties": False,
        },
        output_schema=_retrieval_output_schema(),
        effect_class=EffectClass.READ,
        risk_class=RiskClass.LOW,
        permission_requirements=("personal.memory.read",),
        timeout_seconds=5.0,
        retry_class=RetryClass.READ_ONLY_RETRY,
        idempotency_requirement=IdempotencyRequirement.NONE,
        concurrency_class=ConcurrencyClass.PARALLEL_SAFE,
        input_bounds=2 * 1024,
        output_bounds=16 * 1024,
    )


def _retrieval_output_schema() -> dict[str, Any]:
    fragment_properties: dict[str, Any] = {
        "kind": {"type": "string", "enum": ["memory", "evidence", "source_span", "conversation"]},
        "ref": {"type": "string", "maxLength": _MAX_EXPAND_REF_CHARS},
        "excerpt": {"type": "string", "maxLength": 600},
        "verification": {
            "type": "string",
            "enum": [
                "verified",
                "unverified",
                "expired",
                "revoked",
                "review_required",
                "invalidated",
            ],
        },
        "depth": {"type": "integer", "minimum": 0, "maximum": 2},
        "memory_id": {"type": "string"},
        "evidence_id": {"type": "string"},
        "source_ref_id": {"type": "string"},
        "source_span_ref": {"type": "string"},
        "source_version": {"type": "string"},
        "role": {"type": "string", "enum": ["user", "assistant"]},
    }
    return {
        "type": "object",
        "properties": {
            "fragments": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": fragment_properties,
                    "required": ["kind", "ref", "excerpt", "verification", "depth"],
                    "additionalProperties": False,
                },
            },
            "truncated": {"type": "boolean"},
            "unverified": {"type": "boolean"},
            "warnings": {"type": "array", "items": {"type": "string", "maxLength": 64}},
            "query_strategy": {"type": "string", "maxLength": 64},
            "retrieval_policy_version": {"type": "string", "maxLength": 64},
        },
        "required": [
            "fragments",
            "truncated",
            "unverified",
            "warnings",
            "query_strategy",
            "retrieval_policy_version",
        ],
        "additionalProperties": False,
    }


class PersonalMemoryReadAdapter:
    """Route read-only memory search/expand through the unified Tool Executor."""

    def __init__(self, service: PersonalMemoryReadService) -> None:
        self._service = service

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        started = time.perf_counter()
        if invocation.capability_id == PERSONAL_MEMORY_SEARCH_CAPABILITY_ID:
            action_id = "search"
            scope = "personal.memory.search"
        elif invocation.capability_id == PERSONAL_MEMORY_EXPAND_CAPABILITY_ID:
            action_id = "expand"
            scope = "personal.memory.read"
        else:
            return _failed(invocation, "unsupported", ToolErrorCategory.VALIDATION)
        if invocation.capability_version != "1.0.0" or invocation.action_id != action_id:
            return _failed(invocation, "unsupported", ToolErrorCategory.VALIDATION)
        if not _read_authorized(invocation, context, scope):
            return _failed(invocation, "permission_denied", ToolErrorCategory.AUTHORIZATION)
        try:
            if action_id == "search":
                arguments = invocation.arguments
                if set(arguments) != {"query", "filters", "budget"}:
                    return _failed(invocation, "invalid_arguments", ToolErrorCategory.VALIDATION)
                query = arguments.get("query")
                filters = arguments.get("filters")
                budget = arguments.get("budget")
                if (
                    not isinstance(query, str)
                    or not 1 <= len(query.strip()) <= _MAX_QUERY_CHARS
                    or not isinstance(filters, Mapping)
                    or not isinstance(budget, Mapping)
                    or set(budget) != {"max_results", "token_budget"}
                    or not _bounded_int(budget.get("max_results"), 1, _MAX_SEARCH_RESULTS)
                    or not _bounded_int(budget.get("token_budget"), 1, _MAX_RETRIEVAL_TOKEN_BUDGET)
                ):
                    return _failed(invocation, "invalid_arguments", ToolErrorCategory.VALIDATION)
                result = await self._service.search_tool(
                    context,
                    query=query,
                    filters=filters,
                    budget=budget,
                )
            else:
                arguments = invocation.arguments
                if set(arguments) != {"ref", "depth", "budget"}:
                    return _failed(invocation, "invalid_arguments", ToolErrorCategory.VALIDATION)
                ref = arguments.get("ref")
                depth = arguments.get("depth")
                budget = arguments.get("budget")
                if (
                    not isinstance(ref, str)
                    or not 1 <= len(ref) <= _MAX_EXPAND_REF_CHARS
                    or not _bounded_int(depth, 0, 2)
                    or not isinstance(budget, Mapping)
                    or set(budget) != {"token_budget"}
                    or not _bounded_int(budget.get("token_budget"), 1, _MAX_RETRIEVAL_TOKEN_BUDGET)
                ):
                    return _failed(invocation, "invalid_arguments", ToolErrorCategory.VALIDATION)
                result = await self._service.expand_tool(
                    context,
                    ref=ref,
                    depth=cast(int, depth),
                    budget=budget,
                )
        except PermissionError:
            return _failed(invocation, "permission_denied", ToolErrorCategory.AUTHORIZATION)
        except ValueError:
            return _failed(invocation, "invalid_arguments", ToolErrorCategory.VALIDATION)
        except Exception:
            return _failed(invocation, "internal_error", ToolErrorCategory.INTERNAL)
        if not _valid_retrieval_projection(result):
            return _failed(invocation, "invalid_service_response", ToolErrorCategory.INTERNAL)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output=dict(result),
            output_projection_version="observation-projection-v2",
            latency_ms=max(0, int((time.perf_counter() - started) * 1000)),
        )


def personal_memory_read_definitions() -> tuple[CapabilityDefinition, CapabilityDefinition]:
    """Return the versioned native read surface from the shared Personal contract."""

    return personal_memory_search_definition(), personal_memory_expand_definition()


def _read_authorized(
    invocation: ToolInvocation,
    context: ExecutionContext,
    scope: str,
) -> bool:
    return (
        context.principal_kind == "user"
        and invocation.trusted_principal_id == context.principal_id
        and invocation.trusted_principal_kind == context.principal_kind
        and invocation.trusted_authorization_subject_ref == context.authorization_subject_ref
        and invocation.trusted_delegation_ref == context.delegation_ref
        and invocation.trusted_tenant_id == context.tenant_id
        and scope in invocation.trusted_scopes
        and scope in context.scopes
        and context.allows_capability(invocation.capability_id)
    )


def _bounded_int(value: Any, minimum: int, maximum: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and minimum <= value <= maximum


def _valid_retrieval_projection(value: Mapping[str, Any]) -> bool:
    required = {
        "fragments",
        "truncated",
        "unverified",
        "warnings",
        "query_strategy",
        "retrieval_policy_version",
    }
    fragments = value.get("fragments")
    return (
        value.keys() == required
        and isinstance(fragments, list)
        and len(fragments) <= _MAX_SEARCH_RESULTS
        and all(isinstance(item, Mapping) for item in fragments)
        and isinstance(value.get("truncated"), bool)
        and isinstance(value.get("unverified"), bool)
        and isinstance(value.get("warnings"), list)
        and isinstance(value.get("query_strategy"), str)
        and isinstance(value.get("retrieval_policy_version"), str)
    )


class PersonalMemoryProposalAdapter:
    """Invokes the trusted host bridge after Runtime authorization and schema checks."""

    def __init__(
        self,
        service: PersonalMemoryProposalService,
        *,
        type_versions: Mapping[str, int] | None = None,
    ) -> None:
        self._service = service
        self._type_versions = dict(type_versions) if type_versions else None

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        started = time.perf_counter()
        if (
            invocation.capability_id != PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID
            or invocation.capability_version != "1.0.0"
            or invocation.action_id != "propose"
        ):
            return _failed(invocation, "unsupported", ToolErrorCategory.VALIDATION)
        if not _authorized(invocation, context):
            return _failed(invocation, "permission_denied", ToolErrorCategory.AUTHORIZATION)
        arguments = invocation.arguments
        if (
            not arguments.keys() >= _REQUIRED_PROPOSAL_FIELDS
            or not arguments.keys() <= _PROPOSAL_FIELDS
        ):
            return _failed(invocation, "invalid_arguments", ToolErrorCategory.VALIDATION)
        if (
            self._type_versions is not None
            and self._type_versions.get(arguments["type_id"]) != (arguments["type_version"])
        ):
            # Typed memory rejects unknown types before any write; reporting that as a
            # plain validation failure lets the model retry with a registered type
            # instead of parking the Run on an outcome that can never be queried.
            return _failed(
                invocation,
                "unregistered_personal_type",
                ToolErrorCategory.VALIDATION,
            )

        proposal = dict(arguments)
        proposal.setdefault("validity", {})
        proposal["operation_key"] = invocation.idempotency_key
        try:
            receipt = await self._service.apply_agent_proposal(context, proposal)
        except PermissionError as error:
            raw_code = getattr(error, "code", None)
            code = (
                raw_code
                if isinstance(raw_code, str) and raw_code in _SAFE_DENIAL_CODES
                else "permission_denied"
            )
            return _failed(invocation, code, ToolErrorCategory.AUTHORIZATION)
        except ValueError:
            return _failed(invocation, "proposal_rejected", ToolErrorCategory.VALIDATION)
        except Exception:
            return _failed(invocation, "internal_error", ToolErrorCategory.INTERNAL)

        if not _valid_receipt_projection(receipt):
            return _failed(invocation, "invalid_service_response", ToolErrorCategory.INTERNAL)
        output = {key: receipt[key] for key in _OUTPUT_FIELDS}
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output=output,
            output_projection_version="observation-projection-v2",
            latency_ms=max(0, int((time.perf_counter() - started) * 1000)),
        )

    async def query_outcome(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ReconciliationObservation:
        if not _authorized(invocation, context):
            return ReconciliationObservation(
                invocation_id=invocation.invocation_id,
                outcome=ReconciliationOutcome.UNKNOWN,
            )
        proposal = dict(invocation.arguments)
        proposal["operation_key"] = invocation.idempotency_key
        try:
            receipt = await self._service.find_agent_proposal_receipt(context, proposal)
        except Exception:
            return ReconciliationObservation(
                invocation_id=invocation.invocation_id,
                outcome=ReconciliationOutcome.UNKNOWN,
            )
        if receipt is None:
            # The Personal service commits the operation receipt in the same transaction
            # as the effect, so a missing receipt proves the proposal was never applied.
            # Re-attempting replays the same operation key and therefore stays idempotent.
            return ReconciliationObservation(
                invocation_id=invocation.invocation_id,
                outcome=ReconciliationOutcome.CONFIRMED_NOT_APPLIED,
            )
        if not _valid_receipt_projection(receipt):
            return ReconciliationObservation(
                invocation_id=invocation.invocation_id,
                outcome=ReconciliationOutcome.UNKNOWN,
            )
        return ReconciliationObservation(
            invocation_id=invocation.invocation_id,
            outcome=ReconciliationOutcome.CONFIRMED_SUCCEEDED,
            output={key: receipt[key] for key in _OUTPUT_FIELDS},
        )


def _authorized(invocation: ToolInvocation, context: ExecutionContext) -> bool:
    required_scope = "personal.memory.write"
    background_consent = (
        context.run_kind == "task"
        and context.profile_id in {"personal.analysis", "personal.dreaming"}
        and invocation.approval_ref is None
        and bool(
            {"personal.learning.incremental", "personal.learning.dreaming"}.intersection(
                context.scopes
            )
        )
    )
    return (
        invocation.trusted_principal_id == context.principal_id
        and invocation.trusted_principal_kind == context.principal_kind
        and invocation.trusted_authorization_subject_ref == context.authorization_subject_ref
        and invocation.trusted_delegation_ref == context.delegation_ref
        and invocation.trusted_tenant_id == context.tenant_id
        and required_scope in invocation.trusted_scopes
        and required_scope in context.scopes
        and context.allows_capability(PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID)
        and (invocation.approval_ref is not None or background_consent)
    )


def _valid_receipt_projection(receipt: Mapping[str, Any]) -> bool:
    return (
        receipt.keys() >= _OUTPUT_FIELDS
        and isinstance(receipt["receipt_id"], str)
        and isinstance(receipt["effect_id"], str)
        and isinstance(receipt["memory_id"], str)
        and isinstance(receipt["memory_version"], int)
        and not isinstance(receipt["memory_version"], bool)
        and receipt["memory_version"] >= 1
        and isinstance(receipt["evidence_refs"], list | tuple)
        and all(isinstance(item, str) for item in receipt["evidence_refs"])
    )


PERSONAL_MEMORY_PROVIDER_ID = "personal.memory"


def personal_memory_proposal_bundle(
    service: PersonalMemoryProposalService,
    *,
    type_versions: Mapping[str, int] | None = None,
    type_definitions: Sequence[TrustedPersonalTypeDefinition] | None = None,
) -> ToolBundle:
    """Register the Personal Memory proposal tool through the unified bundle model."""

    adapter = PersonalMemoryProposalAdapter(service, type_versions=type_versions)
    return ToolBundle(
        provider_id=PERSONAL_MEMORY_PROVIDER_ID,
        definitions=(
            personal_memory_proposal_definition(
                type_versions=type_versions, type_definitions=type_definitions
            ),
        ),
        executor=adapter,
        # The adapter answers query reconciliation from its operation receipt.
        reconciler=adapter,
    )


def _failed(
    invocation: ToolInvocation,
    code: str,
    category: ToolErrorCategory,
) -> ToolResult:
    return ToolResult(
        invocation_id=invocation.invocation_id,
        status=ToolStatus.FAILED,
        attempt=invocation.attempt,
        error_category=category,
        error_code=code,
        output_projection_version="observation-projection-v2",
    )


__all__ = [
    "PERSONAL_MEMORY_EXPAND_CAPABILITY_ID",
    "PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID",
    "PERSONAL_MEMORY_READ_PROVIDER_ID",
    "PERSONAL_MEMORY_SEARCH_CAPABILITY_ID",
    "PERSONAL_MEMORY_PROVIDER_ID",
    "PersonalMemoryProposalAdapter",
    "PersonalMemoryProposalService",
    "PersonalMemoryReadAdapter",
    "PersonalMemoryReadService",
    "personal_memory_proposal_bundle",
    "personal_memory_proposal_definition",
    "personal_memory_expand_definition",
    "personal_memory_read_definitions",
    "personal_memory_search_definition",
]
