"""Stable ids shared by background learning tasks and the memories they write."""

from __future__ import annotations

from uuid import NAMESPACE_URL, uuid5


def personal_task_memory_id(task_id: str) -> str:
    """Return the server-scoped memory id owned by one background Personal task.

    The id is derived from the task, so a retried task updates the same memory
    instead of creating duplicates.
    """

    return str(uuid5(NAMESPACE_URL, ":".join(("otakuneko", "personal-task-memory", task_id))))


__all__ = ["personal_task_memory_id"]
