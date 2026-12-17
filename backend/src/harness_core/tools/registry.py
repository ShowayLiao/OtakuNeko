"""静态能力 Registry：只做发现与模型可见投影，不做授权。"""

from __future__ import annotations

from collections.abc import Sequence

from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import CapabilityDefinition, ToolDefinitionProjection


class StaticCapabilityRegistry:
    def __init__(self, definitions: Sequence[CapabilityDefinition] = ()) -> None:
        keyed: dict[tuple[str, str, str], CapabilityDefinition] = {}
        for definition in definitions:
            key = (
                definition.capability_id,
                definition.capability_version,
                definition.action_id,
            )
            if key in keyed:
                raise ValueError(f"duplicate capability definition: {key}")
            keyed[key] = definition
        self._definitions = keyed

    def get(
        self,
        capability_id: str,
        capability_version: str,
        action_id: str,
    ) -> CapabilityDefinition | None:
        return self._definitions.get((capability_id, capability_version, action_id))

    def list_visible(self, context: ExecutionContext) -> tuple[ToolDefinitionProjection, ...]:
        return tuple(
            definition.to_projection()
            for _, definition in sorted(self._definitions.items())
            if context.allows_capability(definition.capability_id)
        )


__all__ = ["StaticCapabilityRegistry"]
