"""Core Ports：外部技术实现必须满足的边界。"""

from .admission import (
    AdmissionPhase,
    AdmissionReservation,
    AdmissionState,
    AdmissionUnavailable,
    RunAdmissionPort,
)
from .application_events import ApplicationEventSource, RunProjectionReader
from .approval_reviewer import ApprovalReviewer
from .checkpoint import CheckpointPort
from .context_contributor import ContextContributor, ContextSourceUnavailable
from .context_observer import ContextObservationObserver
from .journal import RunJournalPort
from .memory import MemoryReader
from .models import ModelCapabilityError, ModelGateway
from .profiles import ProfileReader
from .session_history import SessionHistoryAccess
from .task_input import TaskInputReader
from .task_query import TaskQueryPort, TaskQueryQueuePort
from .tools import CapabilityRegistry, ToolExecutionPort

__all__ = [
    "ApplicationEventSource",
    "ApprovalReviewer",
    "CapabilityRegistry",
    "AdmissionPhase",
    "AdmissionReservation",
    "AdmissionState",
    "AdmissionUnavailable",
    "CheckpointPort",
    "ContextContributor",
    "ContextObservationObserver",
    "ContextSourceUnavailable",
    "MemoryReader",
    "ModelCapabilityError",
    "ModelGateway",
    "ProfileReader",
    "RunJournalPort",
    "RunProjectionReader",
    "RunAdmissionPort",
    "SessionHistoryAccess",
    "ToolExecutionPort",
    "TaskQueryPort",
    "TaskQueryQueuePort",
    "TaskInputReader",
]
