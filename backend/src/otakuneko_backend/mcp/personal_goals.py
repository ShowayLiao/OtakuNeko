"""Personal Goal and Schedule MCP tools: scope-checked, receipt-backed domain access."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import Field

from otakuneko_backend.mcp.identity import MCPIdentityMapper
from otakuneko_backend.mcp.tool_results import MCPToolEnvelope, make_tool_result
from otakuneko_backend.mcp.tools import MCPBusinessToolFailure
from otakuneko_backend.personal_context import (
    ServicePersonalAccessAuthority,
    personal_context,
)
from otakuneko_personal.errors import (
    IdempotencyConflict,
    InvalidPersonalPayload,
    PersonalAccessDenied,
    PersonalError,
    PersonalNotFound,
    VersionConflict,
)
from otakuneko_personal.goals import (
    MAX_GOAL_LIMIT,
    Goal,
    GoalOperationReceipt,
    GoalService,
)
from otakuneko_personal.schedule import (
    MAX_SCHEDULE_LIMIT,
    MAX_UPCOMING_DAYS,
    Schedule,
    ScheduleOperationReceipt,
    ScheduleService,
)
from otakuneko_services.contracts import ServiceError

MAX_PERSONAL_TOOL_GOALS = MAX_GOAL_LIMIT
MAX_PERSONAL_TOOL_SCHEDULES = MAX_SCHEDULE_LIMIT


def register_personal_goal_tools(server: MCPServer, services: Any) -> None:
    """Register read and write Goal/Schedule tools for the Personal catalog."""

    tools = MCPPersonalGoalTools(services, MCPIdentityMapper(services.identity))
    read_annotations = ToolAnnotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    )
    write_annotations = ToolAnnotations(
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    )

    async def call_tool(
        operation: Callable[..., Awaitable[CallToolResult]],
        *args: Any,
        **kwargs: Any,
    ) -> CallToolResult:
        token = get_access_token()
        if token is None:
            raise MCPBusinessToolFailure("authentication_required")
        try:
            return await operation(token, *args, **kwargs)
        except ServiceError as error:
            raise MCPBusinessToolFailure(error.code) from None
        except PersonalAccessDenied:
            raise MCPBusinessToolFailure("permission_denied") from None
        except PersonalNotFound:
            raise MCPBusinessToolFailure("not_found") from None
        except VersionConflict:
            raise MCPBusinessToolFailure("conflict") from None
        except IdempotencyConflict:
            raise MCPBusinessToolFailure("conflict") from None
        except (InvalidPersonalPayload, PersonalError):
            raise MCPBusinessToolFailure("invalid_arguments") from None

    @server.tool(
        name="personal_goal_list",
        title="List personal goals",
        description="List the current user's authoritative Personal goals.",
        annotations=read_annotations,
        structured_output=False,
    )
    async def personal_goal_list(
        limit: Annotated[int, Field(ge=1, le=MAX_GOAL_LIMIT)] = 20,
        status: Annotated[str, Field(pattern="^(active|paused|completed|archived)$")] | None = None,
    ) -> CallToolResult:
        return await call_tool(tools.list_goals, limit=limit, status=status)

    @server.tool(
        name="personal_goal_get",
        title="Get a personal goal",
        description="Read one authoritative Personal goal owned by the current user.",
        annotations=read_annotations,
        structured_output=False,
    )
    async def personal_goal_get(
        goal_id: Annotated[str, Field(min_length=1, max_length=64)],
    ) -> CallToolResult:
        return await call_tool(tools.get_goal, goal_id=goal_id)

    @server.tool(
        name="personal_goal_overdue",
        title="List overdue personal goals",
        description="List active Personal goals whose deadline has passed.",
        annotations=read_annotations,
        structured_output=False,
    )
    async def personal_goal_overdue() -> CallToolResult:
        return await call_tool(tools.overdue_goals)

    @server.tool(
        name="personal_goal_create",
        title="Create a personal goal",
        description=(
            "Create an authoritative Personal goal for the current user. "
            "A stable operation_key makes the write idempotent."
        ),
        annotations=write_annotations,
        structured_output=False,
    )
    async def personal_goal_create(
        title: Annotated[str, Field(min_length=1, max_length=200)],
        operation_key: Annotated[str, Field(min_length=1, max_length=128)],
        description: Annotated[str, Field(max_length=4_000)] = "",
        progress: Annotated[int, Field(ge=0, le=100)] = 0,
        deadline_at: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        time_zone: Annotated[str, Field(min_length=1, max_length=64)] = "UTC",
    ) -> CallToolResult:
        return await call_tool(
            tools.create_goal,
            title=title,
            operation_key=operation_key,
            description=description,
            progress=progress,
            deadline_at=deadline_at,
            time_zone=time_zone,
        )

    @server.tool(
        name="personal_goal_update",
        title="Update a personal goal",
        description=(
            "Update one authoritative Personal goal using its current version. "
            "A stale version is rejected; set clear_deadline to remove the deadline."
        ),
        annotations=write_annotations,
        structured_output=False,
    )
    async def personal_goal_update(
        goal_id: Annotated[str, Field(min_length=1, max_length=64)],
        expected_version: Annotated[int, Field(ge=1)],
        operation_key: Annotated[str, Field(min_length=1, max_length=128)],
        title: Annotated[str, Field(min_length=1, max_length=200)] | None = None,
        description: Annotated[str, Field(max_length=4_000)] | None = None,
        status: Annotated[str, Field(pattern="^(active|paused|completed|archived)$")] | None = None,
        progress: Annotated[int, Field(ge=0, le=100)] | None = None,
        deadline_at: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        time_zone: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        clear_deadline: bool = False,
    ) -> CallToolResult:
        return await call_tool(
            tools.update_goal,
            goal_id=goal_id,
            expected_version=expected_version,
            operation_key=operation_key,
            title=title,
            description=description,
            status=status,
            progress=progress,
            deadline_at=deadline_at,
            time_zone=time_zone,
            clear_deadline=clear_deadline,
        )

    @server.tool(
        name="personal_schedule_list",
        title="List personal schedules",
        description="List the current user's authoritative Personal schedules.",
        annotations=read_annotations,
        structured_output=False,
    )
    async def personal_schedule_list(
        limit: Annotated[int, Field(ge=1, le=MAX_SCHEDULE_LIMIT)] = 20,
        status: Annotated[str, Field(pattern="^(scheduled|completed|cancelled)$")] | None = None,
    ) -> CallToolResult:
        return await call_tool(tools.list_schedules, limit=limit, status=status)

    @server.tool(
        name="personal_schedule_get",
        title="Get a personal schedule",
        description="Read one authoritative Personal schedule owned by the current user.",
        annotations=read_annotations,
        structured_output=False,
    )
    async def personal_schedule_get(
        schedule_id: Annotated[str, Field(min_length=1, max_length=64)],
    ) -> CallToolResult:
        return await call_tool(tools.get_schedule, schedule_id=schedule_id)

    @server.tool(
        name="personal_schedule_upcoming",
        title="List upcoming personal schedules",
        description="List upcoming Personal schedules within a bounded horizon.",
        annotations=read_annotations,
        structured_output=False,
    )
    async def personal_schedule_upcoming(
        horizon_days: Annotated[int, Field(ge=1, le=MAX_UPCOMING_DAYS)] = 7,
    ) -> CallToolResult:
        return await call_tool(tools.upcoming_schedules, horizon_days=horizon_days)

    @server.tool(
        name="personal_schedule_create",
        title="Create a personal schedule",
        description=(
            "Create an authoritative Personal schedule (stored in Personal schedules, "
            "separate from media watch plans; viewable under the personal schedule source "
            "in the WeeklyPlan timetable). Recurrence uses the supported RRULE subset; "
            "a stable operation_key makes the write idempotent. External calendar sync "
            "requests only record sync_status='requested', not a completed sync."
        ),
        annotations=write_annotations,
        structured_output=False,
    )
    async def personal_schedule_create(
        title: Annotated[str, Field(min_length=1, max_length=200)],
        starts_at: Annotated[str, Field(min_length=1, max_length=64)],
        operation_key: Annotated[str, Field(min_length=1, max_length=128)],
        time_zone: Annotated[str, Field(min_length=1, max_length=64)] = "UTC",
        duration_minutes: Annotated[int, Field(ge=1, le=1_440)] = 60,
        schedule_kind: Annotated[str, Field(pattern="^(once|recurring)$")] = "once",
        repeat_rule: Annotated[str, Field(min_length=1, max_length=256)] | None = None,
        deadline_at: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        goal_id: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
    ) -> CallToolResult:
        return await call_tool(
            tools.create_schedule,
            title=title,
            starts_at=starts_at,
            operation_key=operation_key,
            time_zone=time_zone,
            duration_minutes=duration_minutes,
            schedule_kind=schedule_kind,
            repeat_rule=repeat_rule,
            deadline_at=deadline_at,
            goal_id=goal_id,
        )

    @server.tool(
        name="personal_schedule_update",
        title="Update a personal schedule",
        description=(
            "Update one authoritative Personal schedule (viewable under the personal "
            "schedule source in the WeeklyPlan timetable, separate from media watch "
            "plans) using its current version. A stale version is rejected; set "
            "clear_deadline to remove the deadline."
        ),
        annotations=write_annotations,
        structured_output=False,
    )
    async def personal_schedule_update(
        schedule_id: Annotated[str, Field(min_length=1, max_length=64)],
        expected_version: Annotated[int, Field(ge=1)],
        operation_key: Annotated[str, Field(min_length=1, max_length=128)],
        title: Annotated[str, Field(min_length=1, max_length=200)] | None = None,
        starts_at: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        duration_minutes: Annotated[int, Field(ge=1, le=1_440)] | None = None,
        time_zone: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        schedule_kind: Annotated[str, Field(pattern="^(once|recurring)$")] | None = None,
        repeat_rule: Annotated[str, Field(min_length=1, max_length=256)] | None = None,
        clear_repeat: bool = False,
        deadline_at: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        clear_deadline: bool = False,
        goal_id: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        clear_goal: bool = False,
    ) -> CallToolResult:
        return await call_tool(
            tools.update_schedule,
            schedule_id=schedule_id,
            expected_version=expected_version,
            operation_key=operation_key,
            title=title,
            starts_at=starts_at,
            duration_minutes=duration_minutes,
            time_zone=time_zone,
            schedule_kind=schedule_kind,
            repeat_rule=repeat_rule,
            clear_repeat=clear_repeat,
            deadline_at=deadline_at,
            clear_deadline=clear_deadline,
            goal_id=goal_id,
            clear_goal=clear_goal,
        )

    @server.tool(
        name="personal_schedule_cancel",
        title="Cancel a personal schedule",
        description="Cancel one authoritative Personal schedule using its current version.",
        annotations=write_annotations,
        structured_output=False,
    )
    async def personal_schedule_cancel(
        schedule_id: Annotated[str, Field(min_length=1, max_length=64)],
        expected_version: Annotated[int, Field(ge=1)],
        operation_key: Annotated[str, Field(min_length=1, max_length=128)],
    ) -> CallToolResult:
        return await call_tool(
            tools.cancel_schedule,
            schedule_id=schedule_id,
            expected_version=expected_version,
            operation_key=operation_key,
        )


class MCPPersonalGoalTools:
    """Bounded tool adapters over the authoritative Goal and Schedule services."""

    def __init__(self, services: Any, identity_mapper: MCPIdentityMapper) -> None:
        self._services = services
        self._identity_mapper = identity_mapper

    async def list_goals(
        self,
        token: Any,
        *,
        limit: int = 20,
        status: str | None = None,
    ) -> CallToolResult:
        service, personal = self._goal_service(token)
        goals = service.list(personal, limit=limit, status=status)
        return _goals_result(goals)

    async def get_goal(self, token: Any, *, goal_id: str) -> CallToolResult:
        service, personal = self._goal_service(token)
        return _goal_result(service.get(personal, goal_id))

    async def overdue_goals(self, token: Any) -> CallToolResult:
        service, personal = self._goal_service(token)
        return _goals_result(service.overdue(personal))

    async def create_goal(
        self,
        token: Any,
        *,
        title: str,
        operation_key: str,
        description: str = "",
        progress: int = 0,
        deadline_at: str | None = None,
        time_zone: str = "UTC",
    ) -> CallToolResult:
        service, personal = self._goal_service(token)
        goal, receipt = service.create(
            personal,
            title=title,
            operation_key=operation_key,
            description=description,
            progress=progress,
            deadline_at=deadline_at,
            time_zone=time_zone,
        )
        return _goal_write_result(goal, receipt)

    async def update_goal(
        self,
        token: Any,
        *,
        goal_id: str,
        expected_version: int,
        operation_key: str,
        title: str | None = None,
        description: str | None = None,
        status: str | None = None,
        progress: int | None = None,
        deadline_at: str | None = None,
        time_zone: str | None = None,
        clear_deadline: bool = False,
    ) -> CallToolResult:
        changes: dict[str, object] = {}
        if title is not None:
            changes["title"] = title
        if description is not None:
            changes["description"] = description
        if status is not None:
            changes["status"] = status
        if progress is not None:
            changes["progress"] = progress
        if clear_deadline:
            changes["deadline_at"] = None
        elif deadline_at is not None:
            changes["deadline_at"] = deadline_at
        if time_zone is not None:
            changes["time_zone"] = time_zone
        service, personal = self._goal_service(token)
        goal, receipt = service.update(
            personal,
            goal_id=goal_id,
            expected_version=expected_version,
            changes=changes,
            operation_key=operation_key,
        )
        return _goal_write_result(goal, receipt)

    async def list_schedules(
        self,
        token: Any,
        *,
        limit: int = 20,
        status: str | None = None,
    ) -> CallToolResult:
        service, personal = self._schedule_service(token)
        return _schedules_result(service.list(personal, limit=limit, status=status))

    async def get_schedule(self, token: Any, *, schedule_id: str) -> CallToolResult:
        service, personal = self._schedule_service(token)
        return _schedule_result(service.get(personal, schedule_id))

    async def upcoming_schedules(self, token: Any, *, horizon_days: int = 7) -> CallToolResult:
        service, personal = self._schedule_service(token)
        return _schedules_result(service.upcoming(personal, horizon_days=horizon_days))

    async def create_schedule(
        self,
        token: Any,
        *,
        title: str,
        starts_at: str,
        operation_key: str,
        time_zone: str = "UTC",
        duration_minutes: int = 60,
        schedule_kind: str = "once",
        repeat_rule: str | None = None,
        deadline_at: str | None = None,
        goal_id: str | None = None,
    ) -> CallToolResult:
        service, personal = self._schedule_service(token)
        schedule, receipt = service.create(
            personal,
            title=title,
            starts_at=starts_at,
            operation_key=operation_key,
            time_zone=time_zone,
            duration_minutes=duration_minutes,
            schedule_kind=schedule_kind,
            repeat_rule=repeat_rule,
            deadline_at=deadline_at,
            goal_id=goal_id,
        )
        return _schedule_write_result(schedule, receipt)

    async def update_schedule(
        self,
        token: Any,
        *,
        schedule_id: str,
        expected_version: int,
        operation_key: str,
        title: str | None = None,
        starts_at: str | None = None,
        duration_minutes: int | None = None,
        time_zone: str | None = None,
        schedule_kind: str | None = None,
        repeat_rule: str | None = None,
        clear_repeat: bool = False,
        deadline_at: str | None = None,
        clear_deadline: bool = False,
        goal_id: str | None = None,
        clear_goal: bool = False,
    ) -> CallToolResult:
        changes: dict[str, object] = {}
        if title is not None:
            changes["title"] = title
        if starts_at is not None:
            changes["starts_at"] = starts_at
        if duration_minutes is not None:
            changes["duration_minutes"] = duration_minutes
        if time_zone is not None:
            changes["time_zone"] = time_zone
        if schedule_kind is not None:
            changes["schedule_kind"] = schedule_kind
        if clear_repeat:
            changes["repeat_rule"] = None
        elif repeat_rule is not None:
            changes["repeat_rule"] = repeat_rule
        if clear_deadline:
            changes["deadline_at"] = None
        elif deadline_at is not None:
            changes["deadline_at"] = deadline_at
        if clear_goal:
            changes["goal_id"] = None
        elif goal_id is not None:
            changes["goal_id"] = goal_id
        service, personal = self._schedule_service(token)
        schedule, receipt = service.update(
            personal,
            schedule_id=schedule_id,
            expected_version=expected_version,
            changes=changes,
            operation_key=operation_key,
        )
        return _schedule_write_result(schedule, receipt)

    async def cancel_schedule(
        self,
        token: Any,
        *,
        schedule_id: str,
        expected_version: int,
        operation_key: str,
    ) -> CallToolResult:
        service, personal = self._schedule_service(token)
        schedule, receipt = service.cancel(
            personal,
            schedule_id=schedule_id,
            expected_version=expected_version,
            operation_key=operation_key,
        )
        return _schedule_write_result(schedule, receipt)

    def _goal_service(self, token: Any) -> tuple[GoalService, Any]:
        trusted_service_context = self._identity_mapper.context_for(token)
        personal = personal_context(trusted_service_context)
        service = GoalService(
            self._services.personal_goals,
            access_authority=ServicePersonalAccessAuthority(
                self._services.repositories,
                trusted_service_context,
            ),
        )
        return service, personal

    def _schedule_service(self, token: Any) -> tuple[ScheduleService, Any]:
        trusted_service_context = self._identity_mapper.context_for(token)
        personal = personal_context(trusted_service_context)
        service = ScheduleService(
            self._services.personal_goals,
            access_authority=ServicePersonalAccessAuthority(
                self._services.repositories,
                trusted_service_context,
            ),
        )
        return service, personal


def _goal_json(goal: Goal) -> dict[str, Any]:
    return {
        "goal_id": goal.goal_id,
        "title": goal.title,
        "description": goal.description,
        "status": goal.status,
        "progress": goal.progress,
        "deadline_at": goal.deadline_at,
        "local_deadline": goal.local_deadline(),
        "time_zone": goal.time_zone,
        "version": goal.version,
        "created_at": goal.created_at,
        "updated_at": goal.updated_at,
    }


def _schedule_json(schedule: Schedule) -> dict[str, Any]:
    return {
        "schedule_id": schedule.schedule_id,
        "title": schedule.title,
        "schedule_kind": schedule.schedule_kind,
        "starts_at": schedule.starts_at,
        "local_start": schedule.local_start(),
        "duration_minutes": schedule.duration_minutes,
        "time_zone": schedule.time_zone,
        "repeat_rule": schedule.repeat_rule,
        "deadline_at": schedule.deadline_at,
        "local_deadline": schedule.local_deadline(),
        "status": schedule.status,
        "goal_id": schedule.goal_id,
        "version": schedule.version,
        "created_at": schedule.created_at,
        "updated_at": schedule.updated_at,
    }


def _receipt_json(receipt: GoalOperationReceipt | ScheduleOperationReceipt) -> dict[str, Any]:
    return {
        "receipt_id": receipt.receipt_id,
        "operation_key": receipt.operation_key,
        "submitted_at": receipt.submitted_at,
        "audit_ref": receipt.audit_ref,
    }


def _goal_result(goal: Goal) -> CallToolResult:
    return make_tool_result(
        MCPToolEnvelope(ok=True, data={"goal": _goal_json(goal)}),
        is_error=False,
    )


def _goals_result(goals: tuple[Goal, ...]) -> CallToolResult:
    return make_tool_result(
        MCPToolEnvelope(
            ok=True,
            data={"goals": [_goal_json(goal) for goal in goals]},
        ),
        is_error=False,
    )


def _goal_write_result(goal: Goal, receipt: GoalOperationReceipt) -> CallToolResult:
    return make_tool_result(
        MCPToolEnvelope(
            ok=True,
            data={
                "goal": _goal_json(goal),
                "receipt": _receipt_json(receipt) | {"goal_version": receipt.goal_version},
            },
        ),
        is_error=False,
    )


def _schedule_result(schedule: Schedule) -> CallToolResult:
    return make_tool_result(
        MCPToolEnvelope(ok=True, data={"schedule": _schedule_json(schedule)}), is_error=False
    )


def _schedules_result(schedules: tuple[Schedule, ...]) -> CallToolResult:
    return make_tool_result(
        MCPToolEnvelope(
            ok=True,
            data={"schedules": [_schedule_json(schedule) for schedule in schedules]},
        ),
        is_error=False,
    )


def _schedule_write_result(
    schedule: Schedule,
    receipt: ScheduleOperationReceipt,
) -> CallToolResult:
    return make_tool_result(
        MCPToolEnvelope(
            ok=True,
            data={
                "schedule": _schedule_json(schedule),
                "receipt": _receipt_json(receipt) | {"schedule_version": receipt.schedule_version},
            },
        ),
        is_error=False,
    )


__all__ = ["MCPPersonalGoalTools", "register_personal_goal_tools"]
