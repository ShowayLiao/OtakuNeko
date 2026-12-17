"""Host-layer tool composition: bind capability definitions to executors.

A ``ToolBundle`` is the single registration unit for native and MCP tools. The
Host validates every bundle before exposing anything, then builds the
``CapabilityRegistry`` and the execution/reconciliation routes from the same
result, so a definition can never become visible without a pinned executor.

Registry semantics stay in Core: the registry is pure data, keyed by
``(capability_id, capability_version, action_id)``, and never grants authority.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from harness_core.contracts.codec import digest_json
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.reconciliation import (
    ReconciliationObservation,
    ReconciliationOutcome,
)
from harness_core.contracts.tools import (
    CapabilityDefinition,
    EffectClass,
    ReconciliationMode,
    RetryClass,
    ToolErrorCategory,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)
from harness_core.ports.tools import (
    CapabilityRegistry,
    ToolExecutionPort,
    ToolReconciliationPort,
)
from harness_core.tools.ask_user import ASK_USER_CAPABILITY_ID
from harness_core.tools.registry import StaticCapabilityRegistry

CATALOG_SNAPSHOT_VERSION = "tool-catalog-v1"
_CATALOG_KEY_SEPARATOR = "@"
_CATALOG_ACTION_SEPARATOR = "/"


class ToolCompositionError(ValueError):
    """A bundle set cannot be composed into one coherent tool view."""


def catalog_key(definition: CapabilityDefinition) -> str:
    """Stable catalog key, matching the Core capability-fingerprint key format."""

    return (
        f"{definition.capability_id}{_CATALOG_KEY_SEPARATOR}{definition.capability_version}"
        f"{_CATALOG_ACTION_SEPARATOR}{definition.action_id}"
    )


def definition_fingerprint(definition: CapabilityDefinition) -> str:
    return digest_json(definition.to_dict())


def executor_kind(executor: ToolExecutionPort) -> str:
    """Stable, non-serializing identity for the bound executor implementation."""

    kind = type(executor)
    return f"{kind.__module__}.{kind.__qualname__}"


class DeferredToolExecutor:
    """Placeholder executor for a Host composition cycle.

    Some adapters need a service that is itself built from the Runtime, so their
    bundle is composed before the adapter exists. Calls that arrive before
    ``bind`` fail closed instead of running with partial wiring.
    """

    def __init__(self) -> None:
        self._executor: ToolExecutionPort | None = None

    @property
    def bound(self) -> bool:
        return self._executor is not None

    def bind(self, executor: ToolExecutionPort) -> None:
        if self._executor is not None:
            raise ToolCompositionError("deferred tool executor is already bound")
        self._executor = executor

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        executor = self._executor
        if executor is None:
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.REJECTED,
                attempt=invocation.attempt,
                error_category=ToolErrorCategory.NOT_FOUND,
                error_code="tool_adapter_unavailable",
            )
        return await executor.invoke(invocation, context)

    async def query_outcome(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ReconciliationObservation:
        executor = self._executor
        query = None if executor is None else getattr(executor, "query_outcome", None)
        if query is None:
            return ReconciliationObservation(
                invocation_id=invocation.invocation_id,
                outcome=ReconciliationOutcome.UNKNOWN,
            )
        try:
            observation: ReconciliationObservation = await query(invocation, context)
            return observation
        except Exception:
            return ReconciliationObservation(
                invocation_id=invocation.invocation_id,
                outcome=ReconciliationOutcome.UNKNOWN,
            )


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolBundle:
    """One provider's definitions plus the executor that serves them."""

    provider_id: str
    definitions: tuple[CapabilityDefinition, ...]
    executor: ToolExecutionPort | None = None
    reconciler: ToolReconciliationPort | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.provider_id, str) or not self.provider_id:
            raise ToolCompositionError("tool bundle provider_id must be a non-empty string")
        if not self.definitions:
            raise ToolCompositionError(
                f"tool bundle {self.provider_id!r} must declare at least one capability"
            )
        if not isinstance(self.definitions, tuple):
            raise ToolCompositionError(
                f"tool bundle {self.provider_id!r} definitions must be a tuple"
            )
        _validate_bundle_definitions(self)


def _validate_bundle_definitions(bundle: ToolBundle) -> None:
    for definition in bundle.definitions:
        if not isinstance(definition, CapabilityDefinition):
            raise ToolCompositionError(
                f"tool bundle {bundle.provider_id!r} contains a non-capability definition"
            )
        if definition.effect_class is EffectClass.INTERACTION:
            if definition.capability_id != ASK_USER_CAPABILITY_ID:
                raise ToolCompositionError(
                    f"capability {definition.capability_id!r} cannot declare interaction: "
                    "only the built-in ask_user capability may"
                )
            continue
        if bundle.executor is None:
            raise ToolCompositionError(
                f"tool bundle {bundle.provider_id!r} has no executor for "
                f"capability {definition.capability_id!r}"
            )
        _validate_effect_policy(definition)
        if definition.reconciliation_mode is ReconciliationMode.QUERY and bundle.reconciler is None:
            raise ToolCompositionError(
                f"capability {catalog_key(definition)} declares query reconciliation "
                "but its bundle has no reconciler"
            )


def _validate_effect_policy(definition: CapabilityDefinition) -> None:
    if (
        definition.effect_class is not EffectClass.READ
        and definition.retry_class is RetryClass.READ_ONLY_RETRY
    ):
        raise ToolCompositionError(
            f"capability {catalog_key(definition)} is not read-only "
            "and must not declare read-only retry"
        )
    if definition.effect_class is EffectClass.READ and (
        definition.retry_class is RetryClass.RECONCILE_ONLY
        or definition.reconciliation_mode is ReconciliationMode.QUERY
    ):
        raise ToolCompositionError(
            f"capability {catalog_key(definition)} is read-only and cannot declare reconciliation"
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class CatalogEntry:
    """One capability in the composed tool catalog."""

    capability_id: str
    capability_version: str
    action_id: str
    provider_id: str
    executor_kind: str
    definition_fingerprint: str

    @property
    def key(self) -> str:
        return (
            f"{self.capability_id}{_CATALOG_KEY_SEPARATOR}{self.capability_version}"
            f"{_CATALOG_ACTION_SEPARATOR}{self.action_id}"
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolCatalogSnapshot:
    """The exact tool view one composition produced.

    ``entries`` binds each pinned capability to the provider identity that
    serves it; ``snapshot_id`` covers the whole view. Nothing here is an
    executable object, so the snapshot is safe to persist.
    """

    snapshot_id: str
    entries: tuple[CatalogEntry, ...]
    schema_version: str = CATALOG_SNAPSHOT_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != CATALOG_SNAPSHOT_VERSION:
            raise ToolCompositionError("unsupported tool catalog snapshot version")
        keys = [entry.key for entry in self.entries]
        if len(keys) != len(set(keys)):
            raise ToolCompositionError("tool catalog snapshot has duplicate capabilities")
        expected = catalog_snapshot_id(self.entries)
        if self.snapshot_id != expected:
            raise ToolCompositionError("tool catalog snapshot id does not match its entries")

    @property
    def fingerprints(self) -> dict[str, str]:
        return {entry.key: entry.definition_fingerprint for entry in self.entries}

    @property
    def provider_bindings(self) -> dict[str, str]:
        return {entry.key: f"{entry.provider_id}:{entry.executor_kind}" for entry in self.entries}


def catalog_snapshot_id(entries: Sequence[CatalogEntry]) -> str:
    return digest_json(
        {
            "schema_version": CATALOG_SNAPSHOT_VERSION,
            "entries": [
                [
                    entry.capability_id,
                    entry.capability_version,
                    entry.action_id,
                    entry.provider_id,
                    entry.executor_kind,
                    entry.definition_fingerprint,
                ]
                for entry in entries
            ],
        }
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class _Binding:
    definition: CapabilityDefinition
    provider_id: str
    executor: ToolExecutionPort


class ComposedToolRouter(ToolExecutionPort, ToolReconciliationPort):
    """Route an already-authorized invocation to its composed binding."""

    def __init__(
        self,
        *,
        routers: dict[tuple[str, str, str], _Binding],
        reconcilers: dict[tuple[str, str, str], ToolReconciliationPort],
    ) -> None:
        self._routers = routers
        self._reconcilers = reconcilers

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        binding = self._routers.get(
            (invocation.capability_id, invocation.capability_version, invocation.action_id)
        )
        if binding is None:
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.REJECTED,
                attempt=invocation.attempt,
                error_category=ToolErrorCategory.NOT_FOUND,
                error_code="tool_adapter_unavailable",
            )
        return await binding.executor.invoke(invocation, context)

    async def query_outcome(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ReconciliationObservation:
        reconciler = self._reconcilers.get(
            (invocation.capability_id, invocation.capability_version, invocation.action_id)
        )
        if reconciler is None:
            return ReconciliationObservation(
                invocation_id=invocation.invocation_id,
                outcome=ReconciliationOutcome.UNKNOWN,
            )
        return await reconciler.query_outcome(invocation, context)


@dataclass(frozen=True, slots=True, kw_only=True)
class ComposedTools:
    """Registry, executor route, reconciliation route and catalog from one input."""

    registry: CapabilityRegistry
    executor: ToolExecutionPort
    reconciliation_port: ToolReconciliationPort | None
    catalog: ToolCatalogSnapshot


def compose_tools(bundles: Sequence[ToolBundle]) -> ComposedTools:
    """Bind bundles atomically; any invalid input raises before a Registry exists."""

    provider_ids: set[str] = set()
    for bundle in bundles:
        if not isinstance(bundle, ToolBundle):
            raise ToolCompositionError("tool composition accepts only ToolBundle values")
        if bundle.provider_id in provider_ids:
            raise ToolCompositionError(f"duplicate tool provider {bundle.provider_id!r}")
        provider_ids.add(bundle.provider_id)

    definitions: list[CapabilityDefinition] = []
    routers: dict[tuple[str, str, str], _Binding] = {}
    reconcilers: dict[tuple[str, str, str], ToolReconciliationPort] = {}
    catalog_entries: list[CatalogEntry] = []
    seen_keys: set[str] = set()
    visible_actions: dict[tuple[str, str], str] = {}

    for bundle in bundles:
        for definition in bundle.definitions:
            key = catalog_key(definition)
            if key in seen_keys:
                raise ToolCompositionError(f"duplicate capability definition {key}")
            seen_keys.add(key)
            action_key = (definition.capability_id, definition.action_id)
            previous = visible_actions.get(action_key)
            if previous is not None:
                raise ToolCompositionError(
                    f"capability {definition.capability_id!r} action {definition.action_id!r} "
                    f"is defined in both {previous} and {definition.capability_version}"
                )
            visible_actions[action_key] = definition.capability_version
            definitions.append(definition)

            executor = bundle.executor
            if definition.effect_class is EffectClass.INTERACTION:
                # The Runtime owns INTERACTION; it never reaches an execution port.
                executor_kind_name = "runtime.builtin.interaction"
            else:
                assert executor is not None
                executor_kind_name = executor_kind(executor)
                routers[
                    (definition.capability_id, definition.capability_version, definition.action_id)
                ] = _Binding(
                    definition=definition,
                    provider_id=bundle.provider_id,
                    executor=executor,
                )
                if bundle.reconciler is not None:
                    reconcilers[
                        (
                            definition.capability_id,
                            definition.capability_version,
                            definition.action_id,
                        )
                    ] = bundle.reconciler

            catalog_entries.append(
                CatalogEntry(
                    capability_id=definition.capability_id,
                    capability_version=definition.capability_version,
                    action_id=definition.action_id,
                    provider_id=bundle.provider_id,
                    executor_kind=executor_kind_name,
                    definition_fingerprint=definition_fingerprint(definition),
                )
            )

    try:
        registry = StaticCapabilityRegistry(tuple(definitions))
    except ValueError as error:
        raise ToolCompositionError(str(error)) from None

    entries = tuple(sorted(catalog_entries, key=lambda entry: entry.key))
    catalog = ToolCatalogSnapshot(
        snapshot_id=catalog_snapshot_id(entries),
        entries=entries,
    )
    router = ComposedToolRouter(routers=routers, reconcilers=reconcilers)
    return ComposedTools(
        registry=registry,
        executor=router,
        reconciliation_port=router if reconcilers else None,
        catalog=catalog,
    )


__all__ = [
    "CATALOG_SNAPSHOT_VERSION",
    "CatalogEntry",
    "ComposedToolRouter",
    "ComposedTools",
    "DeferredToolExecutor",
    "ToolBundle",
    "ToolCatalogSnapshot",
    "ToolCompositionError",
    "catalog_key",
    "catalog_snapshot_id",
    "compose_tools",
    "definition_fingerprint",
    "executor_kind",
]
