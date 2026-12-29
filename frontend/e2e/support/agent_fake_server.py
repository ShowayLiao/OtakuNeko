"""Short-lived Fake-only ASGI server for Playwright; never used by the app runtime."""

from __future__ import annotations

import atexit
import asyncio
import json
import os
import sys
import tempfile
import threading
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = REPOSITORY_ROOT / "backend"
sys.path.insert(0, str(BACKEND_ROOT))
sys.path.insert(0, str(BACKEND_ROOT / "src"))
if Path(sys.prefix).resolve() != (BACKEND_ROOT / ".venv").resolve():
    raise RuntimeError("Playwright Fake API runner must use backend/.venv")

import uvicorn  # noqa: E402
from harness_adapters.fakes.models import (  # noqa: E402
    FakeModelWrite,
    ScriptedTurn,
    scripted_response,
)
from harness_adapters.fakes.tools import FAKE_SYNTHETIC_WRITE_CAPABILITY  # noqa: E402
from harness_application.identity import AuthenticatedIdentity  # noqa: E402
from harness_application.sessions.reference_resolution import (  # noqa: E402
    SessionReferenceResolver,
)
from harness_application.sessions.service import SessionService  # noqa: E402
from harness_application.sessions.transcript import (  # noqa: E402
    InMemoryTranscript,
    TranscriptEntry,
    TranscriptReferenceDisplay,
)
from harness_core.contracts.context import MessageRole, SourceKind  # noqa: E402
from harness_core.contracts.message_input import (  # noqa: E402
    ExternalMediaTarget,
    LocalMediaTarget,
    QuoteTarget,
    ReferenceType,
)
from harness_core.contracts.models import (  # noqa: E402
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelCompleted,
    ModelDecision,
    ModelRequest,
    ModelResponse,
    ModelStreamFact,
    ModelStreamOpened,
    ModelTextDelta,
    ModelUsage,
    ToolProposal,
)
from harness_core.contracts.tools import ToolResult, ToolStatus  # noqa: E402
from harness_core.observability.projection import project_run_trace  # noqa: E402
from harness_core.context.builder import ContextBuilder  # noqa: E402
from harness_core.context.tokens import TokenEstimator  # noqa: E402
from harness_core.runtime.engine import RunOutcome  # noqa: E402
from harness_core.tools.ask_user import (  # noqa: E402
    ASK_USER_ACTION_ID,
    ASK_USER_CAPABILITY_ID,
    ASK_USER_CAPABILITY_VERSION,
    ASK_USER_DEFINITION,
)
from otakuneko_backend.config import BackendConfig  # noqa: E402
from otakuneko_backend.http_api import SESSION_COOKIE_NAME, create_app  # noqa: E402
from starlette.responses import JSONResponse  # noqa: E402
from starlette.requests import Request  # noqa: E402
from starlette.routing import Route  # noqa: E402
from tests.harness.batch02_support import make_runtime  # noqa: E402
from tests.harness.support import make_budget  # noqa: E402
from tests.harness.integration.test_core_v2_early_dispatch import _WriteTool  # noqa: E402

def _has_tool_result(request: ModelRequest) -> bool:
    return any(
        message.source.kind is SourceKind.TOOL_RESULT
        for message in request.messages
    )


def _final_usage_turn(
    *,
    usage: ModelUsage | None,
    latency_ms: int,
    first_token_latency_ms: int | None = None,
) -> ScriptedTurn:
    """Synthetic final turn whose public usage shape the spec asserts on."""

    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(
                disposition=Disposition.ANSWERED,
                content="Fake usage answer.",
            ),
        ),
        finish_reason=FinishReason.STOP,
        usage=usage,
        latency_ms=latency_ms,
        first_token_latency_ms=first_token_latency_ms,
    )


# Acceptance fixture is test data only: the fake model renders the exact blocks
# the browser spec must observe, and no product module loads this file.
_ACCEPTANCE_PATH = REPOSITORY_ROOT / "docs/frontend-qa/deepseek/v2/acceptance.json"
_ACCEPTANCE = json.loads(_ACCEPTANCE_PATH.read_text(encoding="utf-8"))
_GENUI_TURN_PROMPT: str = _ACCEPTANCE["turn"]["prompt"]


def _genui_block_line(block: dict[str, object]) -> str:
    """Render one canonical GenUI v1 line: prefix + compact JSON + newline."""

    spec = block if "specVersion" in block else {"specVersion": 1, "root": block}
    return f":::otaku-ui-v1 {json.dumps(spec, separators=(',', ':'), ensure_ascii=False)}\n"


def _genui_turn_deltas() -> tuple[str, ...]:
    """Stream chunk sequence for the two-card first round, text and blocks ordered."""

    chunks: list[str] = []
    for part in _ACCEPTANCE["turn"]["parts"]:
        if "text" in part:
            chunks.append(part["text"])
        else:
            chunks.append(_genui_block_line(_ACCEPTANCE["blocks"][part["block"]]))
    return tuple(chunks)


# R3 rich-content v2 fixture: a normal user prompt (no special token) makes the
# fake model answer with explanatory text, one valid v2 block line, then more
# text. Fixture data mirrors docs/frontend-qa/deepseek/v3/fixtures/rich-positive.json.
_RICH_TURN_PROMPT = "推荐几部适合周末看的科幻电影，用卡片展示。"
_RICH_INTRO = "先给你挑了三部适合周末一口气看完的科幻片。\n"
_RICH_TRAILER = "如果想要更轻松一点的，也可以换成《火星救援》。"
_RICH_BLOCK: dict[str, object] = {
    "specVersion": 2,
    "root": {
        "type": "MediaCollection",
        "layout": "grid",
        "title": "周末科幻推荐",
        "items": [
            {
                "provider": "tmdb",
                "provider_id": "603",
                "media_type": "movie",
                "title": "黑客帝国",
                "original_title": "The Matrix",
                "year": 1999,
                "genres": ["科幻", "动作"],
                "poster_url": "https://image.tmdb.org/t/p/w500/f89U3ADr1oiB1s9GkdPOEpXUk5H.jpg",
                "rating": {"value": 8.7, "scale": 10, "source": "TMDB"},
                "overview": "程序员尼奥发现自己身处一个由机器构建的虚拟世界。",
                "recommendation": "赛博朋克入门必看，动作与哲思并重。",
                "source_name": "TMDB",
                "source_url": "https://www.themoviedb.org/movie/603",
            },
            {
                "provider": "tmdb",
                "provider_id": "157336",
                "media_type": "movie",
                "title": "星际穿越",
                "original_title": "Interstellar",
                "year": 2014,
                "genres": ["科幻", "冒险"],
                "poster_url": "https://image.tmdb.org/t/p/w500/gEU2QniE6E77NI6lCU6MxlNBvIx.jpg",
                "rating": {"value": 8.6, "scale": 10, "source": "TMDB"},
                "overview": "在粮食危机中，一队宇航员穿越虫洞寻找人类新家园。",
                "recommendation": "硬科幻与亲情的平衡，适合大屏观看。",
                "source_name": "TMDB",
                "source_url": "https://www.themoviedb.org/movie/157336",
            },
            {
                "provider": "tmdb",
                "provider_id": "27205",
                "media_type": "movie",
                "title": "盗梦空间",
                "original_title": "Inception",
                "year": 2010,
                "genres": ["科幻", "悬疑"],
                "poster_url": "https://image.tmdb.org/t/p/w500/oYuLEt3zVCKq57qu2F8dT7NIa6f.jpg",
                "rating": {"value": 8.4, "scale": 10, "source": "TMDB"},
                "overview": "盗梦者进入他人梦境，在层层梦境中植入一个想法。",
                "recommendation": "结构精巧，适合二刷。",
                "source_name": "TMDB",
                "source_url": "https://www.themoviedb.org/movie/27205",
            },
        ],
    },
}
_RICH_FOLLOWUP_MARKER = "就按这三部来安排周末"

_RICH_V3_TURN_PROMPT = "帮我总结本周追番进度、排期并给出模型设置入口（v3 验收）。"
_RICH_V3_FOLLOWUP_MARKER = "按这份 v3 摘要继续"
_RICH_V3_INTRO = "这是你的 v3 综合看板。\n"
_RICH_V3_TRAILER = "以上内容全部按 v3 协议渲染。"
_RICH_V3_NAV_BLOCK: dict[str, object] = {
    "specVersion": 3,
    "root": {
        "type": "Navigate",
        "target": "settings",
        "params": {"section": "ai.models"},
    },
}
_RICH_V3_SCHEDULE_BLOCK: dict[str, object] = {
    "specVersion": 3,
    "root": {
        "type": "ScheduleTimeline",
        "title": "本周观影安排",
        # Deliberately spoofed `committed` / `confirmed` with ZERO server receipt:
        # backend & UI must fail-closed downgrade to `plan_preview` / `unconfirmed`.
        "provenance": "committed",
        "days": [
            {
                "date": "2026-12-28",
                "items": [{"title": "葬送的芙莉莲", "status": "confirmed"}],
            }
        ],
    },
}
_RICH_V3_REPORT_BLOCK: dict[str, object] = {
    "specVersion": 3,
    "root": {
        "type": "PeriodicReport",
        "period": "weekly",
        "title": "本周追番周报",
        "dateRange": "2026-12-22 至 2026-12-28",
        "source": "local_library",
        "summary": "本周完成 3 集追番进度。",
        "children": [
            {
                "type": "WatchProgressBar",
                "label": "葬送的芙莉莲",
                "completed": 12,
                "total": 28,
                "unit": "集",
            }
        ],
    },
}


def _rich_block_line(block: dict[str, object]) -> str:
    """Render one canonical rich-content v2 line: prefix + compact JSON + newline."""

    return f":::otaku-ui-v2 {json.dumps(block, separators=(',', ':'), ensure_ascii=False)}\n"


def _rich_v3_block_line(block: dict[str, object]) -> str:
    """Render one canonical rich-content v3 line: prefix + compact JSON + newline."""

    return f":::otaku-ui-v3 {json.dumps(block, separators=(',', ':'), ensure_ascii=False)}\n"


def _rich_turn_deltas() -> tuple[str, ...]:
    """First-round chunks: intro text, one v2 block line, trailing text."""

    return (_RICH_INTRO, _rich_block_line(_RICH_BLOCK), _RICH_TRAILER)


def _rich_v3_turn_deltas() -> tuple[str, ...]:
    """v3 acceptance chunks: intro text, Nav + Schedule + Report blocks, trailing text."""

    blocks = "".join(
        _rich_v3_block_line(block)
        for block in (_RICH_V3_NAV_BLOCK, _RICH_V3_SCHEDULE_BLOCK, _RICH_V3_REPORT_BLOCK)
    )
    return (_RICH_V3_INTRO, blocks, _RICH_V3_TRAILER)


class PlaywrightFakeModel(FakeModelWrite):
    """Scripted fake with deterministic chat, approval, and cancellation cases."""

    def __init__(self) -> None:
        super().__init__()
        self.cancel_release = threading.Event()
        self.stream_releases = (asyncio.Event(), asyncio.Event())
        # Browser usage scenarios release their completion only when the spec asks,
        # so the page can be observed while the first model call is still unsettled.
        self.usage_releases = {
            name: asyncio.Event()
            for name in (
                "usage-complete",
                "usage-tool",
                "usage-partial",
                "usage-missing",
            )
        }
        self.retry_attempts: dict[str, int] = {}
        # GenUI first round: one gate per text/block chunk boundary so the spec
        # can observe the first card before later parts arrive (no sleeps).
        self.genui_releases = tuple(
            asyncio.Event() for _ in range(len(_genui_turn_deltas()) - 1)
        )
        # Model-facing conversation snapshots captured for the second round; the
        # spec asserts on what the model actually received, not on client state.
        self.captured_model_requests: list[dict[str, object]] = []
        # R3 rich-content first round: one gate per chunk boundary so the spec can
        # observe the media cards before the trailing text arrives (no sleeps).
        self.rich_releases = tuple(
            asyncio.Event() for _ in range(len(_rich_turn_deltas()) - 1)
        )
        # v3 acceptance first round: gated chunk boundaries for streaming checks.
        self.rich_v3_releases = tuple(
            asyncio.Event() for _ in range(len(_rich_v3_turn_deltas()) - 1)
        )

    def release_genui(self, index: int) -> bool:
        if not 1 <= index <= len(self.genui_releases):
            return False
        self.genui_releases[index - 1].set()
        return True

    def release_rich(self, index: int) -> bool:
        if not 1 <= index <= len(self.rich_releases):
            return False
        self.rich_releases[index - 1].set()
        return True

    def release_rich_v3(self, index: int) -> bool:
        if not 1 <= index <= len(self.rich_v3_releases):
            return False
        self.rich_v3_releases[index - 1].set()
        return True

    def capture_model_request(self, request: ModelRequest) -> None:
        self.captured_model_requests.append(
            {
                "model_call_id": request.model_call_id,
                "run_id": request.run_id,
                "messages": [
                    {
                        "role": str(message.role),
                        "content": message.content,
                        "source_kind": str(message.source.kind),
                    }
                    for message in request.messages
                ],
            }
        )

    @staticmethod
    def _last_user_content(request: ModelRequest) -> str:
        """Return the newest human message content.

        The context engine appends `[referenced ...]` projections as separate user
        messages after the typed text, so they must be skipped when deciding what
        the user actually asked for.
        """
        for message in reversed(request.messages):
            if message.role is not MessageRole.USER:
                continue
            if message.content.startswith("[referenced "):
                continue
            return message.content
        return ""

    @classmethod
    def _is_genui_followup(cls, request: ModelRequest) -> bool:
        return _ACCEPTANCE["turn"]["note"] in cls._last_user_content(request)

    @classmethod
    def _is_rich_followup(cls, request: ModelRequest) -> bool:
        return _RICH_FOLLOWUP_MARKER in cls._last_user_content(request)

    @classmethod
    def _is_rich_v3_followup(cls, request: ModelRequest) -> bool:
        return _RICH_V3_FOLLOWUP_MARKER in cls._last_user_content(request)

    def release_usage(self, name: str) -> bool:
        release = self.usage_releases.get(name)
        if release is None:
            return False
        release.set()
        return True

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        prompt = self._last_user_content(request)
        if prompt == _GENUI_TURN_PROMPT:
            async for fact in self._stream_genui_turn(request):
                yield fact
            return
        if prompt == _RICH_TURN_PROMPT:
            async for fact in self._stream_rich_turn(request):
                yield fact
            return
        if prompt == _RICH_V3_TURN_PROMPT:
            async for fact in self._stream_rich_v3_turn(request):
                yield fact
            return
        if prompt != "stream in controlled parts":
            async for fact in super().stream_control(request):
                yield fact
            return
        model_call_id = request.model_call_id
        yield ModelStreamOpened(
            model_call_id=model_call_id,
            provider_id="playwright-fake",
            ordered_offset=0,
        )
        yield ModelTextDelta(
            model_call_id=model_call_id, text="Fake browser", ordered_offset=1
        )
        await self.stream_releases[0].wait()
        yield ModelTextDelta(
            model_call_id=model_call_id, text=" answer", ordered_offset=2
        )
        await self.stream_releases[1].wait()
        yield ModelCompleted(
            model_call_id=model_call_id,
            ordered_offset=3,
            response=ModelResponse(
                model_call_id=model_call_id,
                provider_id="playwright-fake",
                model_id="scripted-browser-fake",
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="Fake browser answer.",
                    ),
                ),
                finish_reason=FinishReason.STOP,
            ),
        )

    async def _stream_genui_turn(
        self, request: ModelRequest
    ) -> AsyncIterator[ModelStreamFact]:
        """Stream the acceptance turn one part at a time, gated between parts."""

        self.capture_model_request(request)
        model_call_id = request.model_call_id
        chunks = _genui_turn_deltas()
        yield ModelStreamOpened(
            model_call_id=model_call_id,
            provider_id="playwright-fake",
            ordered_offset=0,
        )
        content: list[str] = []
        for index, chunk in enumerate(chunks):
            content.append(chunk)
            yield ModelTextDelta(
                model_call_id=model_call_id,
                text=chunk,
                ordered_offset=index + 1,
            )
            if index < len(chunks) - 1:
                await self.genui_releases[index].wait()
        yield ModelCompleted(
            model_call_id=model_call_id,
            ordered_offset=len(chunks) + 1,
            response=ModelResponse(
                model_call_id=model_call_id,
                provider_id="playwright-fake",
                model_id="scripted-browser-fake",
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="".join(content),
                    ),
                ),
                finish_reason=FinishReason.STOP,
            ),
        )

    async def _stream_rich_turn(
        self, request: ModelRequest
    ) -> AsyncIterator[ModelStreamFact]:
        """Stream the rich-content first round part by part, gated between parts."""

        self.capture_model_request(request)
        model_call_id = request.model_call_id
        chunks = _rich_turn_deltas()
        yield ModelStreamOpened(
            model_call_id=model_call_id,
            provider_id="playwright-fake",
            ordered_offset=0,
        )
        content: list[str] = []
        for index, chunk in enumerate(chunks):
            content.append(chunk)
            yield ModelTextDelta(
                model_call_id=model_call_id,
                text=chunk,
                ordered_offset=index + 1,
            )
            if index < len(chunks) - 1:
                await self.rich_releases[index].wait()
        yield ModelCompleted(
            model_call_id=model_call_id,
            ordered_offset=len(chunks) + 1,
            response=ModelResponse(
                model_call_id=model_call_id,
                provider_id="playwright-fake",
                model_id="scripted-browser-fake",
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="".join(content),
                    ),
                ),
                finish_reason=FinishReason.STOP,
            ),
        )

    async def _stream_rich_v3_turn(
        self, request: ModelRequest
    ) -> AsyncIterator[ModelStreamFact]:
        """Stream the rich-content v3 acceptance turn part by part, gated between parts."""

        self.capture_model_request(request)
        model_call_id = request.model_call_id
        chunks = _rich_v3_turn_deltas()
        yield ModelStreamOpened(
            model_call_id=model_call_id,
            provider_id="playwright-fake",
            ordered_offset=0,
        )
        content: list[str] = []
        for index, chunk in enumerate(chunks):
            content.append(chunk)
            yield ModelTextDelta(
                model_call_id=model_call_id,
                text=chunk,
                ordered_offset=index + 1,
            )
            if index < len(chunks) - 1:
                await self.rich_v3_releases[index].wait()
        yield ModelCompleted(
            model_call_id=model_call_id,
            ordered_offset=len(chunks) + 1,
            response=ModelResponse(
                model_call_id=model_call_id,
                provider_id="playwright-fake",
                model_id="scripted-browser-fake",
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="".join(content),
                    ),
                ),
                finish_reason=FinishReason.STOP,
            ),
        )

    async def infer(self, request: ModelRequest) -> ModelResponse:
        if self._is_genui_followup(request):
            self.capture_model_request(request)
            return ModelResponse(
                model_call_id=request.model_call_id,
                provider_id="playwright-fake",
                model_id="scripted-browser-fake",
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="已按你选的类型和备注整理了一份短片清单。",
                    ),
                ),
                finish_reason=FinishReason.STOP,
            )
        if self._is_rich_followup(request):
            self.capture_model_request(request)
            return ModelResponse(
                model_call_id=request.model_call_id,
                provider_id="playwright-fake",
                model_id="scripted-browser-fake",
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="已按你选的科幻片单排好周末观影顺序。",
                    ),
                ),
                finish_reason=FinishReason.STOP,
            )
        if self._is_rich_v3_followup(request):
            self.capture_model_request(request)
            return ModelResponse(
                model_call_id=request.model_call_id,
                provider_id="playwright-fake",
                model_id="scripted-browser-fake",
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="已收到你的 v3 摘要追问。",
                    ),
                ),
                finish_reason=FinishReason.STOP,
            )
        prompt = "\n".join(message.content for message in request.messages).casefold()
        if "usage complete only" in prompt:
            return await self._released_usage_answer(
                request,
                "usage-complete",
                _final_usage_turn(
                    usage=ModelUsage(
                        input_tokens=100,
                        output_tokens=20,
                        total_tokens=120,
                        cache_read_tokens=64,
                        cache_miss_tokens=36,
                    ),
                    latency_ms=800,
                    first_token_latency_ms=120,
                ),
            )
        if "usage tool complete" in prompt:
            if not _has_tool_result(request):
                # The proposal call intentionally settles without usage, so the page
                # can show an incomplete summary before the approval round.
                return await super().infer(request)
            return await self._released_usage_answer(
                request,
                "usage-tool",
                _final_usage_turn(
                    usage=ModelUsage(
                        input_tokens=96,
                        output_tokens=12,
                        total_tokens=108,
                        cache_read_tokens=64,
                        cache_miss_tokens=32,
                    ),
                    latency_ms=8,
                    first_token_latency_ms=2,
                ),
            )
        if "usage partial" in prompt:
            return await self._released_usage_answer(
                request,
                "usage-partial",
                _final_usage_turn(
                    usage=ModelUsage(input_tokens=50, cache_read_tokens=0),
                    latency_ms=42,
                ),
            )
        if "usage missing" in prompt:
            return await self._released_usage_answer(
                request,
                "usage-missing",
                _final_usage_turn(usage=None, latency_ms=30),
            )
        if "retry-once" in prompt:
            return self._retry_once_answer(request)
        if "ask user" in prompt:
            has_tool_result = any(
                message.source.kind is SourceKind.TOOL_RESULT
                for message in request.messages
            )
            if has_tool_result:
                return self._ask_user_final(request)
            return self._ask_user_proposal(request, prompt)
        if "approval" in prompt:
            return await super().infer(request)
        if "cancel" in prompt:
            await asyncio.to_thread(self.cancel_release.wait, 5)
        elif "reconnect" in prompt:
            await asyncio.sleep(10)
        else:
            await asyncio.sleep(10)
        return ModelResponse(
            model_call_id=request.model_call_id,
            provider_id="playwright-fake",
            model_id="scripted-browser-fake",
            decision=ModelDecision(
                kind=DecisionKind.FINAL,
                final=FinalAnswer(
                    disposition=Disposition.ANSWERED,
                    content="Fake browser answer.",
                ),
            ),
            finish_reason=FinishReason.STOP,
        )

    async def _released_usage_answer(
        self,
        request: ModelRequest,
        release_name: str,
        turn: ScriptedTurn,
    ) -> ModelResponse:
        await self.usage_releases[release_name].wait()
        return scripted_response(
            request=request,
            turn=turn,
            provider_id="playwright-fake",
            model_id="scripted-browser-fake",
        )

    def _retry_once_answer(self, request: ModelRequest) -> ModelResponse:
        attempts = self.retry_attempts.get("retry-once", 0) + 1
        self.retry_attempts["retry-once"] = attempts
        if attempts == 1:
            return ModelResponse(
                model_call_id=request.model_call_id,
                provider_id="playwright-fake",
                model_id="scripted-browser-fake",
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="Discarded failed attempt answer.",
                    ),
                ),
                finish_reason=FinishReason.ERROR,
                safe_error="provider_unavailable",
            )
        return ModelResponse(
            model_call_id=request.model_call_id,
            provider_id="playwright-fake",
            model_id="scripted-browser-fake",
            decision=ModelDecision(
                kind=DecisionKind.FINAL,
                final=FinalAnswer(
                    disposition=Disposition.ANSWERED,
                    content="Fake retry answer.",
                ),
            ),
            finish_reason=FinishReason.STOP,
        )

    def _ask_user_proposal(
        self, request: ModelRequest, prompt: str
    ) -> ModelResponse:
        if "ask user text" in prompt:
            arguments = {"question": "请输入作品名称", "kind": "text"}
        else:
            arguments = {
                "question": "请选择要使用的模型",
                "kind": "choice",
                "options": ["快速模型", "精确模型"],
            }
        return ModelResponse(
            model_call_id=request.model_call_id,
            provider_id="playwright-fake",
            model_id="scripted-browser-fake",
            decision=ModelDecision(
                kind=DecisionKind.INVOKE,
                proposals=(
                    ToolProposal(
                        proposal_id="proposal-ask-user",
                        capability_id=ASK_USER_CAPABILITY_ID,
                        capability_version=ASK_USER_CAPABILITY_VERSION,
                        action_id=ASK_USER_ACTION_ID,
                        arguments=arguments,
                    ),
                ),
            ),
            finish_reason=FinishReason.TOOL_PROPOSALS,
        )

    def _ask_user_final(self, request: ModelRequest) -> ModelResponse:
        return ModelResponse(
            model_call_id=request.model_call_id,
            provider_id="playwright-fake",
            model_id="scripted-browser-fake",
            decision=ModelDecision(
                kind=DecisionKind.FINAL,
                final=FinalAnswer(
                    disposition=Disposition.ANSWERED,
                    content="Fake browser answer after user input.",
                ),
            ),
            finish_reason=FinishReason.STOP,
        )


class SyntheticWriteTool(_WriteTool):
    async def invoke(self, invocation, _context):
        self.invocations.append(invocation)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            output={
                "effect_id": (
                    "playwright-memory-only-effect-REASONING_CANARY-SECRET_CANARY"
                ),
                "applied": True,
            },
        )


def _e2e_reference_display(
    entry: TranscriptEntry,
) -> tuple[TranscriptReferenceDisplay, ...]:
    """Fake-only display snapshot: the fake server has no media catalog.

    The real transcript resolver fills ``display`` from business state; the fake
    backend must still expose the server-owned snapshot shape so Playwright can
    assert history reference cards without inventing client-side titles.
    """

    display: list[TranscriptReferenceDisplay] = []
    for reference in entry.references:
        target = reference.target
        if reference.type is ReferenceType.QUOTE and isinstance(target, QuoteTarget):
            title = f"引用「{target.selected_text[:24]}」"
            subtitle = "引用消息"
        elif reference.type is ReferenceType.MEDIA and isinstance(
            target, LocalMediaTarget
        ):
            title = f"媒体 {target.media_id}"
            subtitle = "本地媒体"
        elif reference.type is ReferenceType.MEDIA and isinstance(
            target, ExternalMediaTarget
        ):
            title = f"{target.provider}:{target.external_id}"
            subtitle = f"{target.entity_type} · 外部媒体"
        else:
            title = "附件"
            subtitle = "附件引用"
        display.append(
            TranscriptReferenceDisplay(
                reference_id=reference.id,
                type=reference.type,
                title=title,
                subtitle=subtitle,
                available=True,
            )
        )
    return tuple(display)


def main() -> None:
    temporary_directory = tempfile.TemporaryDirectory(prefix="otakuneko-agent-e2e-")
    atexit.register(temporary_directory.cleanup)
    temporary_path = Path(temporary_directory.name)
    proxy_secret = "playwright-fake-proxy-secret-32-bytes-minimum"
    public_origin = os.environ.get("E2E_PUBLIC_ORIGIN", "http://127.0.0.1:3100")
    parsed_origin = urlsplit(public_origin)
    public_origin = f"{parsed_origin.scheme}://{parsed_origin.netloc}"
    config = BackendConfig(
        database_backend="sqlite",
        sqlite_path=temporary_path / "business.sqlite3",
        postgres_dsn=None,
        local_setup_secret="playwright-fake-setup-secret",
        trusted_issuers=frozenset(),
        allow_remote_registration=False,
        http_cursor_secret="playwright-fake-http-cursor-secret-32-bytes",
        public_origin=public_origin,
        frontend_proxy_secret=proxy_secret,
        allow_local_auth_via_proxy=True,
    )
    model = PlaywrightFakeModel()
    # Match the real browser host estimator/reservation so the Fake E2E exercises
    # realistic context budgets; the dedicated small-window pressure test lives in
    # tests/harness/integration/test_genui_persistence.py.
    fake_context_limit = 8192
    fake_context_builder = ContextBuilder(
        system_instruction="You are a test assistant.",
        model_context_limit=fake_context_limit,
        reserved_output_tokens=fake_context_limit // 4,
        token_estimator=TokenEstimator.calibrated(),
    )
    harness = make_runtime(
        model=model,
        definitions=(
            replace(FAKE_SYNTHETIC_WRITE_CAPABILITY, permission_requirements=()),
            replace(ASK_USER_DEFINITION, permission_requirements=()),
        ),
        tool=SyntheticWriteTool(),
        budget=make_budget(max_input_tokens=16384, max_output_tokens=4096),
        context_limit=fake_context_limit,
        context_builder=fake_context_builder,
    )
    transcript = InMemoryTranscript()
    sessions = SessionService(
        runtime=harness.runtime,
        journal=harness.journal,
        transcript=transcript,
        reference_resolver=SessionReferenceResolver(transcript),
    )
    # The fake composition wires no media reference resolver, so the transcript
    # would otherwise store references without the server-owned display
    # snapshot. Enrich only entries the real resolver left empty.
    original_get_transcript = sessions.get_transcript

    async def get_transcript_with_reference_display(identity, session_id):
        entries = await original_get_transcript(identity, session_id)
        return tuple(
            replace(entry, display=_e2e_reference_display(entry))
            if not entry.display and entry.references
            else entry
            for entry in entries
        )

    sessions.get_transcript = get_transcript_with_reference_display  # type: ignore[method-assign]
    app = create_app(
        config=config,
        agent_sessions=sessions,
        agent_writes_enabled=True,
        agent_capability_resolver=lambda _context: frozenset({"synthetic", "ask_user"}),
    )

    async def trace_for_run(request: Request):
        token = request.cookies.get(SESSION_COOKIE_NAME)
        if not token:
            return JSONResponse({"error": {"code": "unauthenticated"}}, status_code=401)
        try:
            context = app.state.backend_services.identity.context_from_session(token)
            identity = AuthenticatedIdentity(
                principal_id=context.principal_id,
                principal_kind=context.principal_kind,  # type: ignore[arg-type]
                authorization_subject_ref=context.authorization_subject_ref,
                delegation_ref=context.delegation_ref,
                tenant_id=context.tenant_id,
                roles=frozenset(),
                scopes=context.scopes,
                capability_allowlist=frozenset(),
                policy_version="playwright-trace-v1",
            )
            session_id = request.path_params["session_id"]
            run_id = request.path_params["run_id"]
            view = next(
                (
                    item
                    for item in await sessions.list_runs(identity, session_id)
                    if item.run_id == run_id and item.state is not None
                ),
                None,
            )
            if view is None:
                return JSONResponse({"error": {"code": "not_found"}}, status_code=404)
            outcome = RunOutcome(
                state=view.state,
                result=None,
                final_answer=None,
                events=await sessions.list_events(identity, session_id, run_id),
                observations=(),
                steps=view.steps,
                model_requests=(),
                snapshots=(),
            )
            return JSONResponse(project_run_trace(outcome).to_dict())
        except Exception:
            return JSONResponse({"error": {"code": "not_found"}}, status_code=404)

    app.router.routes.append(
        Route(
            "/api/v2/__e2e_trace/{session_id:str}/{run_id:str}",
            trace_for_run,
            methods=["GET"],
        )
    )

    async def test_server(scope, receive, send):
        if scope["type"] == "http":
            path = scope.get("path")
            if path == "/__e2e_readyz":
                await JSONResponse({"status": "ready"})(scope, receive, send)
                return
            if path == "/__e2e_model_requests":
                await JSONResponse(
                    {"requests": model.captured_model_requests}
                )(scope, receive, send)
                return
            if scope.get("method") == "POST":
                if path is not None and path.startswith("/__e2e_genui_release/"):
                    index = path.removeprefix("/__e2e_genui_release/")
                    if index.isdigit() and model.release_genui(int(index)):
                        await JSONResponse({"status": "released"})(scope, receive, send)
                    else:
                        await JSONResponse(
                            {"status": "unknown-genui-release"}, status_code=404
                        )(scope, receive, send)
                    return
                if path is not None and path.startswith("/__e2e_rich_release/"):
                    index = path.removeprefix("/__e2e_rich_release/")
                    if index.isdigit() and model.release_rich(int(index)):
                        await JSONResponse({"status": "released"})(scope, receive, send)
                    else:
                        await JSONResponse(
                            {"status": "unknown-rich-release"}, status_code=404
                        )(scope, receive, send)
                    return
                if path is not None and path.startswith("/__e2e_rich_v3_release/"):
                    index = path.removeprefix("/__e2e_rich_v3_release/")
                    if index.isdigit() and model.release_rich_v3(int(index)):
                        await JSONResponse({"status": "released"})(scope, receive, send)
                    else:
                        await JSONResponse(
                            {"status": "unknown-rich-v3-release"}, status_code=404
                        )(scope, receive, send)
                    return
                for index, release in enumerate(model.stream_releases, start=1):
                    if path == f"/__e2e_stream_release/{index}":
                        release.set()
                        await JSONResponse({"status": "released"})(scope, receive, send)
                        return
                if path is not None and path.startswith("/__e2e_usage_release/"):
                    name = path.removeprefix("/__e2e_usage_release/")
                    if model.release_usage(name):
                        await JSONResponse({"status": "released"})(scope, receive, send)
                    else:
                        await JSONResponse(
                            {"status": "unknown-usage-release"}, status_code=404
                        )(scope, receive, send)
                    return
        await app(scope, receive, send)

    port = int(os.environ.get("E2E_FAKE_AGENT_PORT", "8100"))
    print(f"Fake-only Agent API listening on 127.0.0.1:{port}", flush=True)
    try:
        uvicorn.run(test_server, host="127.0.0.1", port=port, log_level="warning")
    finally:
        model.cancel_release.set()


if __name__ == "__main__":
    main()
