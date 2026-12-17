"""Framework-independent Personal Agent domain contracts and services."""

from otakuneko_personal.goals import GOAL_TYPE, GoalService
from otakuneko_personal.schedule import SCHEDULE_TYPE, ScheduleService
from otakuneko_personal.service import PersonalMemoryService

__all__ = [
    "GOAL_TYPE",
    "SCHEDULE_TYPE",
    "GoalService",
    "PersonalMemoryService",
    "ScheduleService",
]
