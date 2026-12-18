"""Deterministic fake for automatic approval review contract tests."""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence

from harness_core.contracts.approval_reviewer import (
    ApprovalReviewRequest,
    ApprovalReviewResult,
)


class ScriptedApprovalReviewer:
    def __init__(self, *, results: Sequence[ApprovalReviewResult]) -> None:
        self._results = deque(results)
        self.requests: list[ApprovalReviewRequest] = []
        self.reviewer_id = "scripted-reviewer"
        self.reviewer_version = "1.0"

    async def review(self, request: ApprovalReviewRequest) -> ApprovalReviewResult:
        self.requests.append(request)
        if not self._results:
            raise RuntimeError("scripted approval reviewer has no remaining result")
        return self._results.popleft()


__all__ = ["ScriptedApprovalReviewer"]
