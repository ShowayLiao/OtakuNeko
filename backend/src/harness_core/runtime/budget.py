"""Runtime 独占的 Run 预算计量。

先 reserve 再执行，执行结束后 settle；被拒绝、未启动的调用不能消耗工具预算。
"""

from __future__ import annotations

from dataclasses import replace

from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.execution import RunBudget
from harness_core.contracts.models import ModelUsage


class BudgetExhausted(RuntimeError):
    def __init__(self, resource: str) -> None:
        self.resource = resource
        super().__init__(f"run budget exhausted: {resource}")


class RunBudgetTracker:
    def __init__(self, budget: RunBudget) -> None:
        self._budget = budget

    @property
    def budget(self) -> RunBudget:
        return self._budget

    def start_model(
        self,
        *,
        input_tokens: int,
        output_tokens: int,
        estimator_version: str,
    ) -> None:
        remaining_calls = self._budget.remaining_model_calls
        if remaining_calls is not None and remaining_calls <= 0:
            raise BudgetExhausted("model_calls")
        remaining_steps = self._budget.remaining_steps
        if remaining_steps is not None and remaining_steps <= 0:
            raise BudgetExhausted("steps")
        if self._budget.schema_version.startswith("1."):
            try:
                self._budget = replace(
                    self._budget,
                    used_steps=self._budget.used_steps + 1,
                    reserved_model_calls=self._budget.reserved_model_calls + 1,
                    reserved_input_tokens=input_tokens,
                    reserved_output_tokens=output_tokens,
                )
            except ContractValidationError as exc:
                raise BudgetExhausted("tokens") from exc
            return
        if self._budget.reserved_model_calls:
            raise BudgetExhausted("model_calls")
        if (
            self._budget.token_estimator_version is not None
            and self._budget.token_estimator_version != estimator_version
        ):
            raise BudgetExhausted("token_estimator_version")
        remaining_input = self._budget.remaining_input_tokens
        if remaining_input is not None and input_tokens > remaining_input:
            raise BudgetExhausted("tokens")
        remaining_output = self._budget.remaining_output_tokens
        if remaining_output is not None and output_tokens > remaining_output:
            raise BudgetExhausted("tokens")
        try:
            self._budget = replace(
                self._budget,
                used_steps=self._budget.used_steps + 1,
                reserved_model_calls=self._budget.reserved_model_calls + 1,
                reserved_input_tokens=self._budget.reserved_input_tokens + input_tokens,
                reserved_output_tokens=self._budget.reserved_output_tokens + output_tokens,
                token_estimator_version=(self._budget.token_estimator_version or estimator_version),
                reserved_token_estimator_version=estimator_version,
            )
        except ContractValidationError as exc:
            raise BudgetExhausted("tokens") from exc

    def finish_model(self, *, usage: ModelUsage | None) -> None:
        if self._budget.reserved_model_calls < 1:
            raise BudgetExhausted("model_calls")
        if self._budget.schema_version.startswith("1."):
            self._budget = replace(
                self._budget,
                used_model_calls=self._budget.used_model_calls + 1,
                reserved_model_calls=self._budget.reserved_model_calls - 1,
                reserved_input_tokens=0,
                reserved_output_tokens=0,
            )
            return
        if self._budget.reserved_model_calls != 1:
            raise BudgetExhausted("model_calls")

        input_usage = None if usage is None else usage.input_tokens
        output_usage = None if usage is None else usage.output_tokens
        self._budget = replace(
            self._budget,
            used_model_calls=self._budget.used_model_calls + 1,
            reserved_model_calls=self._budget.reserved_model_calls - 1,
            used_input_tokens=self._budget.used_input_tokens + (input_usage or 0),
            used_output_tokens=self._budget.used_output_tokens + (output_usage or 0),
            estimated_unknown_input_tokens=self._budget.estimated_unknown_input_tokens
            + (self._budget.reserved_input_tokens if input_usage is None else 0),
            estimated_unknown_output_tokens=self._budget.estimated_unknown_output_tokens
            + (self._budget.reserved_output_tokens if output_usage is None else 0),
            reserved_input_tokens=0,
            reserved_output_tokens=0,
            reserved_token_estimator_version=None,
        )

    def start_tool(self) -> None:
        remaining_calls = self._budget.remaining_tool_calls
        if remaining_calls is not None and remaining_calls <= 0:
            raise BudgetExhausted("tool_calls")
        remaining_steps = self._budget.remaining_steps
        if remaining_steps is not None and remaining_steps <= 0:
            raise BudgetExhausted("steps")
        self._budget = replace(
            self._budget,
            used_steps=self._budget.used_steps + 1,
            reserved_tool_calls=self._budget.reserved_tool_calls + 1,
        )

    def start_approval(self) -> None:
        remaining_steps = self._budget.remaining_steps
        if remaining_steps is not None and remaining_steps <= 0:
            raise BudgetExhausted("steps")
        self._budget = replace(self._budget, used_steps=self._budget.used_steps + 1)

    def finish_tool(self) -> None:
        if self._budget.reserved_tool_calls < 1:
            raise BudgetExhausted("tool_calls")
        self._budget = replace(
            self._budget,
            used_tool_calls=self._budget.used_tool_calls + 1,
            reserved_tool_calls=self._budget.reserved_tool_calls - 1,
        )

    def release_tool(self) -> None:
        if self._budget.reserved_tool_calls < 1:
            raise BudgetExhausted("tool_calls")
        self._budget = replace(
            self._budget,
            reserved_tool_calls=self._budget.reserved_tool_calls - 1,
        )

    def settle_child(self, child: RunBudget) -> None:
        """把子 Run 的 durable 实际消耗结算进父 Run（同一任务树预算）。

        只有终止且已持久化的子 Run 才结算；已发生的消耗不会因失败/取消而退还。
        计数字段受父级上限约束（父级 used + reserved 不得超过 max），
        token 维度只累计子 Run 已知的真实 usage，不把子 Run 的未知 usage
        估算当作父级事实混入（估算只属于子 Run 自己的账本）。
        """

        parent = self._budget

        def bounded(base: int, delta: int, limit: int | None, reserved: int) -> int:
            total = base + delta
            if limit is None:
                return total
            cap = max(limit - reserved, base)
            return min(total, cap)

        known_tokens = child.used_input_tokens + child.used_output_tokens
        estimator_version = parent.token_estimator_version
        if estimator_version is None and known_tokens:
            estimator_version = child.token_estimator_version
        if parent.schema_version.startswith("1."):
            self._budget = replace(
                parent,
                used_model_calls=bounded(
                    parent.used_model_calls,
                    child.used_model_calls,
                    parent.max_model_calls,
                    parent.reserved_model_calls,
                ),
                used_tool_calls=bounded(
                    parent.used_tool_calls,
                    child.used_tool_calls,
                    parent.max_tool_calls,
                    parent.reserved_tool_calls,
                ),
                used_steps=bounded(
                    parent.used_steps,
                    child.used_steps,
                    parent.max_steps,
                    0,
                ),
            )
            return
        self._budget = replace(
            parent,
            used_model_calls=bounded(
                parent.used_model_calls,
                child.used_model_calls,
                parent.max_model_calls,
                parent.reserved_model_calls,
            ),
            used_tool_calls=bounded(
                parent.used_tool_calls,
                child.used_tool_calls,
                parent.max_tool_calls,
                parent.reserved_tool_calls,
            ),
            used_steps=bounded(
                parent.used_steps,
                child.used_steps,
                parent.max_steps,
                0,
            ),
            used_input_tokens=parent.used_input_tokens + child.used_input_tokens,
            used_output_tokens=parent.used_output_tokens + child.used_output_tokens,
            token_estimator_version=estimator_version,
        )


__all__ = ["BudgetExhausted", "RunBudgetTracker"]
