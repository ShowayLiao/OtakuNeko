"""离线、确定性、无网络的 Test Doubles。"""

from .memory import ScopedFakeMemory
from .models import FakeModelA, FakeModelB, FakeModelWrite, ScriptedModel, ScriptedTurn
from .tools import FAKE_SEARCH_CAPABILITY, FakeReadOnlySearchTool, FakeStaticRegistry

__all__ = [
    "FAKE_SEARCH_CAPABILITY",
    "FakeModelA",
    "FakeModelB",
    "FakeModelWrite",
    "FakeReadOnlySearchTool",
    "FakeStaticRegistry",
    "ScopedFakeMemory",
    "ScriptedModel",
    "ScriptedTurn",
]
