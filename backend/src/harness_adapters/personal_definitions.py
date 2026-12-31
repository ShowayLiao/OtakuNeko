"""Harness capabilities for the first-party Personal MCP (goals and schedules)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    ReconciliationMode,
    RetryClass,
    RiskClass,
)

_PERSONAL_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"},
        "data": {"type": "object"},
        "error": {"type": "null"},
    },
    "required": ["ok", "data", "error"],
    "additionalProperties": False,
}

_TOOL_DESCRIPTIONS = {
    "personal_goal_list": ("List the current user's authoritative Personal goals."),
    "personal_goal_get": ("Read one authoritative Personal goal owned by the current user."),
    "personal_goal_overdue": ("List active Personal goals whose deadline has passed."),
    "personal_schedule_list": ("List the current user's authoritative Personal schedules."),
    "personal_schedule_get": (
        "Read one authoritative Personal schedule owned by the current user."
    ),
    "personal_schedule_upcoming": ("List upcoming Personal schedules within a bounded horizon."),
    "personal_goal_create": (
        "Create an authoritative Personal goal for the current user. A stable "
        "operation_key makes the write idempotent."
    ),
    "personal_goal_update": (
        "Update one authoritative Personal goal using its current version. A stale "
        "version is rejected; set clear_deadline to remove the deadline."
    ),
    "personal_schedule_create": (
        "Create an authoritative Personal schedule (stored in Personal schedules, separate "
        "from media watch plans with plan_kind=watch; viewable under the personal schedule "
        "source in the WeeklyPlan timetable). Recurrence uses the supported RRULE subset; "
        "a stable operation_key makes the write idempotent. Requesting external calendar "
        "sync only records a sync request (sync_status='requested'), not a completed sync."
    ),
    "personal_schedule_update": (
        "Update one authoritative Personal schedule (viewable under the personal schedule "
        "source in the WeeklyPlan timetable, separate from media watch plans) using its "
        "current version. A stale version is rejected; set clear_deadline to remove the "
        "deadline."
    ),
    "personal_schedule_cancel": (
        "Cancel one authoritative Personal schedule using its current version."
    ),
}

PERSONAL_DIRECTORY_ONLY_SCHEMAS = {
    "personal_memory_search": {
        "type": "object",
        "additionalProperties": False,
        "required": ["query"],
        "properties": {
            "query": {"type": "string", "minLength": 1, "maxLength": 500},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 10},
        },
    },
    "personal_memory_expand": {
        "type": "object",
        "additionalProperties": False,
        "required": ["ref"],
        "properties": {
            "ref": {"type": "string", "minLength": 1, "maxLength": 512},
            "depth": {"type": "integer", "minimum": 0, "maximum": 2, "default": 1},
            "token_budget": {"type": "integer", "minimum": 1, "maximum": 20000, "default": 4000},
        },
    },
}

_WIRE_INPUT_SCHEMAS: dict[str, dict[str, Any]] = {
    "personal_goal_list": {
        "properties": {
            "limit": {
                "default": 20,
                "maximum": 51,
                "minimum": 1,
                "title": "Limit",
                "type": "integer",
            },
            "status": {
                "anyOf": [
                    {"pattern": "^(active|paused|completed|archived)$", "type": "string"},
                    {"type": "null"},
                ],
                "default": None,
                "title": "Status",
            },
        },
        "title": "personal_goal_listArguments",
        "type": "object",
        "additionalProperties": False,
    },
    "personal_goal_get": {
        "properties": {
            "goal_id": {"maxLength": 64, "minLength": 1, "title": "Goal Id", "type": "string"}
        },
        "required": ["goal_id"],
        "title": "personal_goal_getArguments",
        "type": "object",
        "additionalProperties": False,
    },
    "personal_goal_overdue": {
        "properties": {},
        "title": "personal_goal_overdueArguments",
        "type": "object",
        "additionalProperties": False,
    },
    "personal_schedule_list": {
        "properties": {
            "limit": {
                "default": 20,
                "maximum": 51,
                "minimum": 1,
                "title": "Limit",
                "type": "integer",
            },
            "status": {
                "anyOf": [
                    {"pattern": "^(scheduled|completed|cancelled)$", "type": "string"},
                    {"type": "null"},
                ],
                "default": None,
                "title": "Status",
            },
        },
        "title": "personal_schedule_listArguments",
        "type": "object",
        "additionalProperties": False,
    },
    "personal_schedule_get": {
        "properties": {
            "schedule_id": {
                "maxLength": 64,
                "minLength": 1,
                "title": "Schedule Id",
                "type": "string",
            }
        },
        "required": ["schedule_id"],
        "title": "personal_schedule_getArguments",
        "type": "object",
        "additionalProperties": False,
    },
    "personal_schedule_upcoming": {
        "properties": {
            "horizon_days": {
                "default": 7,
                "maximum": 31,
                "minimum": 1,
                "title": "Horizon Days",
                "type": "integer",
            }
        },
        "title": "personal_schedule_upcomingArguments",
        "type": "object",
        "additionalProperties": False,
    },
    "personal_goal_create": {
        "properties": {
            "title": {"maxLength": 200, "minLength": 1, "title": "Title", "type": "string"},
            "operation_key": {
                "maxLength": 128,
                "minLength": 1,
                "title": "Operation Key",
                "type": "string",
            },
            "description": {
                "default": "",
                "maxLength": 4000,
                "title": "Description",
                "type": "string",
            },
            "progress": {
                "default": 0,
                "maximum": 100,
                "minimum": 0,
                "title": "Progress",
                "type": "integer",
            },
            "deadline_at": {
                "anyOf": [{"maxLength": 64, "minLength": 1, "type": "string"}, {"type": "null"}],
                "default": None,
                "title": "Deadline At",
            },
            "time_zone": {
                "default": "UTC",
                "maxLength": 64,
                "minLength": 1,
                "title": "Time Zone",
                "type": "string",
            },
        },
        "required": ["title", "operation_key"],
        "title": "personal_goal_createArguments",
        "type": "object",
        "additionalProperties": False,
    },
    "personal_goal_update": {
        "properties": {
            "goal_id": {"maxLength": 64, "minLength": 1, "title": "Goal Id", "type": "string"},
            "expected_version": {"minimum": 1, "title": "Expected Version", "type": "integer"},
            "operation_key": {
                "maxLength": 128,
                "minLength": 1,
                "title": "Operation Key",
                "type": "string",
            },
            "title": {
                "anyOf": [{"maxLength": 200, "minLength": 1, "type": "string"}, {"type": "null"}],
                "default": None,
                "title": "Title",
            },
            "description": {
                "anyOf": [{"maxLength": 4000, "type": "string"}, {"type": "null"}],
                "default": None,
                "title": "Description",
            },
            "status": {
                "anyOf": [
                    {"pattern": "^(active|paused|completed|archived)$", "type": "string"},
                    {"type": "null"},
                ],
                "default": None,
                "title": "Status",
            },
            "progress": {
                "anyOf": [{"maximum": 100, "minimum": 0, "type": "integer"}, {"type": "null"}],
                "default": None,
                "title": "Progress",
            },
            "deadline_at": {
                "anyOf": [{"maxLength": 64, "minLength": 1, "type": "string"}, {"type": "null"}],
                "default": None,
                "title": "Deadline At",
            },
            "time_zone": {
                "anyOf": [{"maxLength": 64, "minLength": 1, "type": "string"}, {"type": "null"}],
                "default": None,
                "title": "Time Zone",
            },
            "clear_deadline": {"default": False, "title": "Clear Deadline", "type": "boolean"},
        },
        "required": ["goal_id", "expected_version", "operation_key"],
        "title": "personal_goal_updateArguments",
        "type": "object",
        "additionalProperties": False,
    },
    "personal_schedule_create": {
        "properties": {
            "title": {"maxLength": 200, "minLength": 1, "title": "Title", "type": "string"},
            "starts_at": {"maxLength": 64, "minLength": 1, "title": "Starts At", "type": "string"},
            "operation_key": {
                "maxLength": 128,
                "minLength": 1,
                "title": "Operation Key",
                "type": "string",
            },
            "time_zone": {
                "default": "UTC",
                "maxLength": 64,
                "minLength": 1,
                "title": "Time Zone",
                "type": "string",
            },
            "duration_minutes": {
                "default": 60,
                "maximum": 1440,
                "minimum": 1,
                "title": "Duration Minutes",
                "type": "integer",
            },
            "schedule_kind": {
                "default": "once",
                "pattern": "^(once|recurring)$",
                "title": "Schedule Kind",
                "type": "string",
            },
            "repeat_rule": {
                "anyOf": [{"maxLength": 256, "minLength": 1, "type": "string"}, {"type": "null"}],
                "default": None,
                "title": "Repeat Rule",
            },
            "deadline_at": {
                "anyOf": [{"maxLength": 64, "minLength": 1, "type": "string"}, {"type": "null"}],
                "default": None,
                "title": "Deadline At",
            },
            "goal_id": {
                "anyOf": [{"maxLength": 64, "minLength": 1, "type": "string"}, {"type": "null"}],
                "default": None,
                "title": "Goal Id",
            },
        },
        "required": ["title", "starts_at", "operation_key"],
        "title": "personal_schedule_createArguments",
        "type": "object",
        "additionalProperties": False,
    },
    "personal_schedule_update": {
        "properties": {
            "schedule_id": {
                "maxLength": 64,
                "minLength": 1,
                "title": "Schedule Id",
                "type": "string",
            },
            "expected_version": {"minimum": 1, "title": "Expected Version", "type": "integer"},
            "operation_key": {
                "maxLength": 128,
                "minLength": 1,
                "title": "Operation Key",
                "type": "string",
            },
            "title": {
                "anyOf": [{"maxLength": 200, "minLength": 1, "type": "string"}, {"type": "null"}],
                "default": None,
                "title": "Title",
            },
            "starts_at": {
                "anyOf": [{"maxLength": 64, "minLength": 1, "type": "string"}, {"type": "null"}],
                "default": None,
                "title": "Starts At",
            },
            "duration_minutes": {
                "anyOf": [{"maximum": 1440, "minimum": 1, "type": "integer"}, {"type": "null"}],
                "default": None,
                "title": "Duration Minutes",
            },
            "time_zone": {
                "anyOf": [{"maxLength": 64, "minLength": 1, "type": "string"}, {"type": "null"}],
                "default": None,
                "title": "Time Zone",
            },
            "schedule_kind": {
                "anyOf": [{"pattern": "^(once|recurring)$", "type": "string"}, {"type": "null"}],
                "default": None,
                "title": "Schedule Kind",
            },
            "repeat_rule": {
                "anyOf": [{"maxLength": 256, "minLength": 1, "type": "string"}, {"type": "null"}],
                "default": None,
                "title": "Repeat Rule",
            },
            "clear_repeat": {"default": False, "title": "Clear Repeat", "type": "boolean"},
            "deadline_at": {
                "anyOf": [{"maxLength": 64, "minLength": 1, "type": "string"}, {"type": "null"}],
                "default": None,
                "title": "Deadline At",
            },
            "clear_deadline": {"default": False, "title": "Clear Deadline", "type": "boolean"},
            "goal_id": {
                "anyOf": [{"maxLength": 64, "minLength": 1, "type": "string"}, {"type": "null"}],
                "default": None,
                "title": "Goal Id",
            },
            "clear_goal": {"default": False, "title": "Clear Goal", "type": "boolean"},
        },
        "required": ["schedule_id", "expected_version", "operation_key"],
        "title": "personal_schedule_updateArguments",
        "type": "object",
        "additionalProperties": False,
    },
    "personal_schedule_cancel": {
        "properties": {
            "schedule_id": {
                "maxLength": 64,
                "minLength": 1,
                "title": "Schedule Id",
                "type": "string",
            },
            "expected_version": {"minimum": 1, "title": "Expected Version", "type": "integer"},
            "operation_key": {
                "maxLength": 128,
                "minLength": 1,
                "title": "Operation Key",
                "type": "string",
            },
        },
        "required": ["schedule_id", "expected_version", "operation_key"],
        "title": "personal_schedule_cancelArguments",
        "type": "object",
        "additionalProperties": False,
    },
}

_CORE_INPUT_SCHEMAS: dict[str, dict[str, Any]] = {
    "personal_goal_list": {
        "properties": {
            "limit": {"default": 20, "maximum": 51, "minimum": 1, "type": "integer"},
            "status": {"type": "string", "enum": ["active", "paused", "completed", "archived"]},
        },
        "type": "object",
        "additionalProperties": False,
    },
    "personal_goal_get": {
        "properties": {"goal_id": {"minLength": 1, "type": "string"}},
        "required": ["goal_id"],
        "type": "object",
        "additionalProperties": False,
    },
    "personal_goal_overdue": {"properties": {}, "type": "object", "additionalProperties": False},
    "personal_schedule_list": {
        "properties": {
            "limit": {"default": 20, "maximum": 51, "minimum": 1, "type": "integer"},
            "status": {"type": "string", "enum": ["scheduled", "completed", "cancelled"]},
        },
        "type": "object",
        "additionalProperties": False,
    },
    "personal_schedule_get": {
        "properties": {"schedule_id": {"minLength": 1, "type": "string"}},
        "required": ["schedule_id"],
        "type": "object",
        "additionalProperties": False,
    },
    "personal_schedule_upcoming": {
        "properties": {
            "horizon_days": {"default": 7, "maximum": 31, "minimum": 1, "type": "integer"}
        },
        "type": "object",
        "additionalProperties": False,
    },
    "personal_goal_create": {
        "properties": {
            "title": {"minLength": 1, "type": "string"},
            "operation_key": {"minLength": 1, "type": "string"},
            "description": {"default": "", "type": "string"},
            "progress": {"default": 0, "maximum": 100, "minimum": 0, "type": "integer"},
            "deadline_at": {"minLength": 1, "type": "string"},
            "time_zone": {"default": "UTC", "minLength": 1, "type": "string"},
        },
        "required": ["title", "operation_key"],
        "type": "object",
        "additionalProperties": False,
    },
    "personal_goal_update": {
        "properties": {
            "goal_id": {"minLength": 1, "type": "string"},
            "expected_version": {"minimum": 1, "type": "integer"},
            "operation_key": {"minLength": 1, "type": "string"},
            "title": {"minLength": 1, "type": "string"},
            "description": {"type": "string"},
            "status": {"type": "string", "enum": ["active", "paused", "completed", "archived"]},
            "progress": {"maximum": 100, "minimum": 0, "type": "integer"},
            "deadline_at": {"minLength": 1, "type": "string"},
            "time_zone": {"minLength": 1, "type": "string"},
            "clear_deadline": {"default": False, "type": "boolean"},
        },
        "required": ["goal_id", "expected_version", "operation_key"],
        "type": "object",
        "additionalProperties": False,
    },
    "personal_schedule_create": {
        "properties": {
            "title": {"minLength": 1, "type": "string"},
            "starts_at": {"minLength": 1, "type": "string"},
            "operation_key": {"minLength": 1, "type": "string"},
            "time_zone": {"default": "UTC", "minLength": 1, "type": "string"},
            "duration_minutes": {"default": 60, "maximum": 1440, "minimum": 1, "type": "integer"},
            "schedule_kind": {"default": "once", "type": "string", "enum": ["once", "recurring"]},
            "repeat_rule": {"minLength": 1, "type": "string"},
            "deadline_at": {"minLength": 1, "type": "string"},
            "goal_id": {"minLength": 1, "type": "string"},
        },
        "required": ["title", "starts_at", "operation_key"],
        "type": "object",
        "additionalProperties": False,
    },
    "personal_schedule_update": {
        "properties": {
            "schedule_id": {"minLength": 1, "type": "string"},
            "expected_version": {"minimum": 1, "type": "integer"},
            "operation_key": {"minLength": 1, "type": "string"},
            "title": {"minLength": 1, "type": "string"},
            "starts_at": {"minLength": 1, "type": "string"},
            "duration_minutes": {"maximum": 1440, "minimum": 1, "type": "integer"},
            "time_zone": {"minLength": 1, "type": "string"},
            "schedule_kind": {"type": "string", "enum": ["once", "recurring"]},
            "repeat_rule": {"minLength": 1, "type": "string"},
            "clear_repeat": {"default": False, "type": "boolean"},
            "deadline_at": {"minLength": 1, "type": "string"},
            "clear_deadline": {"default": False, "type": "boolean"},
            "goal_id": {"minLength": 1, "type": "string"},
            "clear_goal": {"default": False, "type": "boolean"},
        },
        "required": ["schedule_id", "expected_version", "operation_key"],
        "type": "object",
        "additionalProperties": False,
    },
    "personal_schedule_cancel": {
        "properties": {
            "schedule_id": {"minLength": 1, "type": "string"},
            "expected_version": {"minimum": 1, "type": "integer"},
            "operation_key": {"minLength": 1, "type": "string"},
        },
        "required": ["schedule_id", "expected_version", "operation_key"],
        "type": "object",
        "additionalProperties": False,
    },
}


def _capability(
    *,
    capability_id: str,
    scope: str,
    effect_class: EffectClass,
    risk_class: RiskClass,
    timeout_seconds: float,
    retry_class: RetryClass,
    idempotency_requirement: IdempotencyRequirement,
    input_bounds: int,
    approval_policy_ref: str | None = None,
) -> CapabilityDefinition:
    tool_name = capability_id.removeprefix("otakuneko.")
    return CapabilityDefinition(
        capability_id=capability_id,
        capability_version="1.0.0",
        action_id="read" if effect_class is EffectClass.READ else "write",
        description=f"{tool_name}: {_TOOL_DESCRIPTIONS[tool_name]}",
        input_schema=_CORE_INPUT_SCHEMAS[tool_name],
        output_schema=_PERSONAL_OUTPUT_SCHEMA,
        effect_class=effect_class,
        risk_class=risk_class,
        permission_requirements=(scope,),
        timeout_seconds=timeout_seconds,
        retry_class=retry_class,
        idempotency_requirement=idempotency_requirement,
        concurrency_class=(
            ConcurrencyClass.PARALLEL_SAFE
            if effect_class is EffectClass.READ
            else ConcurrencyClass.SERIAL
        ),
        input_bounds=input_bounds,
        output_bounds=32 * 1024,
        approval_policy_ref=approval_policy_ref,
        reconciliation_mode=ReconciliationMode.MANUAL,
    )


def _read_capability(capability_id: str, scope: str) -> CapabilityDefinition:
    return _capability(
        capability_id=capability_id,
        scope=scope,
        effect_class=EffectClass.READ,
        risk_class=RiskClass.LOW,
        timeout_seconds=8.0,
        retry_class=RetryClass.READ_ONLY_RETRY,
        idempotency_requirement=IdempotencyRequirement.NONE,
        input_bounds=4 * 1024,
    )


def _write_capability(
    capability_id: str, scope: str, *, risk_class: RiskClass, approval_policy_ref: str
) -> CapabilityDefinition:
    return _capability(
        capability_id=capability_id,
        scope=scope,
        effect_class=EffectClass.WRITE,
        risk_class=risk_class,
        timeout_seconds=15.0,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        input_bounds=64 * 1024,
        approval_policy_ref=approval_policy_ref,
    )


PERSONAL_GOAL_LIST_CAPABILITY_ID = "otakuneko.personal_goal_list"
PERSONAL_GOAL_GET_CAPABILITY_ID = "otakuneko.personal_goal_get"
PERSONAL_GOAL_OVERDUE_CAPABILITY_ID = "otakuneko.personal_goal_overdue"
PERSONAL_SCHEDULE_LIST_CAPABILITY_ID = "otakuneko.personal_schedule_list"
PERSONAL_SCHEDULE_GET_CAPABILITY_ID = "otakuneko.personal_schedule_get"
PERSONAL_SCHEDULE_UPCOMING_CAPABILITY_ID = "otakuneko.personal_schedule_upcoming"
PERSONAL_GOAL_CREATE_CAPABILITY_ID = "otakuneko.personal_goal_create"
PERSONAL_GOAL_UPDATE_CAPABILITY_ID = "otakuneko.personal_goal_update"
PERSONAL_SCHEDULE_CREATE_CAPABILITY_ID = "otakuneko.personal_schedule_create"
PERSONAL_SCHEDULE_UPDATE_CAPABILITY_ID = "otakuneko.personal_schedule_update"
PERSONAL_SCHEDULE_CANCEL_CAPABILITY_ID = "otakuneko.personal_schedule_cancel"


PERSONAL_READ_CAPABILITIES = (
    _read_capability(PERSONAL_GOAL_LIST_CAPABILITY_ID, "personal.goal.read"),
    _read_capability(PERSONAL_GOAL_GET_CAPABILITY_ID, "personal.goal.read"),
    _read_capability(PERSONAL_GOAL_OVERDUE_CAPABILITY_ID, "personal.goal.read"),
    _read_capability(PERSONAL_SCHEDULE_LIST_CAPABILITY_ID, "personal.schedule.read"),
    _read_capability(PERSONAL_SCHEDULE_GET_CAPABILITY_ID, "personal.schedule.read"),
    _read_capability(PERSONAL_SCHEDULE_UPCOMING_CAPABILITY_ID, "personal.schedule.read"),
)


PERSONAL_WRITE_CAPABILITIES = (
    _write_capability(
        PERSONAL_GOAL_CREATE_CAPABILITY_ID,
        "personal.goal.write",
        risk_class=RiskClass.MEDIUM,
        approval_policy_ref="personal-goal-write-v1",
    ),
    _write_capability(
        PERSONAL_GOAL_UPDATE_CAPABILITY_ID,
        "personal.goal.write",
        risk_class=RiskClass.MEDIUM,
        approval_policy_ref="personal-goal-write-v1",
    ),
    _write_capability(
        PERSONAL_SCHEDULE_CREATE_CAPABILITY_ID,
        "personal.schedule.write",
        risk_class=RiskClass.MEDIUM,
        approval_policy_ref="personal-schedule-write-v1",
    ),
    _write_capability(
        PERSONAL_SCHEDULE_UPDATE_CAPABILITY_ID,
        "personal.schedule.write",
        risk_class=RiskClass.MEDIUM,
        approval_policy_ref="personal-schedule-write-v1",
    ),
    _write_capability(
        PERSONAL_SCHEDULE_CANCEL_CAPABILITY_ID,
        "personal.schedule.write",
        risk_class=RiskClass.HIGH,
        approval_policy_ref="personal-schedule-cancel-v1",
    ),
)


PERSONAL_MCP_CAPABILITIES = (
    *PERSONAL_READ_CAPABILITIES,
    *PERSONAL_WRITE_CAPABILITIES,
)


WIRE_INPUT_SCHEMAS_BY_CAPABILITY: Mapping[str, Mapping[str, Any]] = {
    definition.capability_id: _WIRE_INPUT_SCHEMAS[
        definition.capability_id.removeprefix("otakuneko.")
    ]
    for definition in PERSONAL_MCP_CAPABILITIES
}

TOOL_NAME_BY_CAPABILITY = {
    definition.capability_id: definition.capability_id.removeprefix("otakuneko.")
    for definition in PERSONAL_MCP_CAPABILITIES
}

CAPABILITIES_BY_ID = {
    definition.capability_id: definition for definition in PERSONAL_MCP_CAPABILITIES
}

__all__ = [
    "PERSONAL_MCP_CAPABILITIES",
    "PERSONAL_READ_CAPABILITIES",
    "PERSONAL_WRITE_CAPABILITIES",
    "WIRE_INPUT_SCHEMAS_BY_CAPABILITY",
    "TOOL_NAME_BY_CAPABILITY",
    "CAPABILITIES_BY_ID",
    "PERSONAL_GOAL_LIST_CAPABILITY_ID",
    "PERSONAL_GOAL_GET_CAPABILITY_ID",
    "PERSONAL_GOAL_OVERDUE_CAPABILITY_ID",
    "PERSONAL_SCHEDULE_LIST_CAPABILITY_ID",
    "PERSONAL_SCHEDULE_GET_CAPABILITY_ID",
    "PERSONAL_SCHEDULE_UPCOMING_CAPABILITY_ID",
    "PERSONAL_GOAL_CREATE_CAPABILITY_ID",
    "PERSONAL_GOAL_UPDATE_CAPABILITY_ID",
    "PERSONAL_SCHEDULE_CREATE_CAPABILITY_ID",
    "PERSONAL_SCHEDULE_UPDATE_CAPABILITY_ID",
    "PERSONAL_SCHEDULE_CANCEL_CAPABILITY_ID",
]
