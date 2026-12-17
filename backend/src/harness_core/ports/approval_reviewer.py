"""Port for bounded automatic review of an exact proposed tool invocation."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from harness_core.contracts.approval_reviewer import (
    ApprovalReviewRequest,
    ApprovalReviewResult,
)


@runtime_checkable
class ApprovalReviewer(Protocol):
    @property
    def reviewer_id(self) -> str: ...

    @property
    def reviewer_version(self) -> str: ...

    async def review(self, request: ApprovalReviewRequest) -> ApprovalReviewResult: ...


__all__ = ["ApprovalReviewer"]
