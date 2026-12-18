"""Adaptive offline proxy for the OtakuNeko context-quality benchmark.

The proxy is deliberately *not* a scripted answer table.  Every decision is a
pure function of the ``ModelRequest`` Runtime actually handed to the gateway:
only rendered model-visible messages, tool definitions and the current call
identity are inspected.  It never receives the dataset fixture, the Fake Store,
the judge's expectations or entries from earlier in-process requests.

It is therefore a deterministic stand-in for an agent that follows visible
instructions and reads visible tool observations.  It does not claim to measure
real-model reasoning quality (that evaluation is explicitly NOT RUN).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from harness_adapters.fakes.models import fake_model_capabilities
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ModelRequest,
    ModelResponse,
    ToolProposal,
)

PROXY_PROVIDER_ID = "otakuneko-quality-proxy"
PROXY_MODEL_ID = "deterministic-visible-request-proxy-v1"
FIRST_LIST_MARKER = "推荐清单（首次展示）："
SECOND_LIST_MARKER = "第二次搜索结果（按评分重排）："
INTERIM_COMPARISON_MARKER = "比较进行中（尚未决定）："
INITIAL_RECOMMENDATION_MARKER = "最初推荐清单（展示顺序）："
_READBACK_SEARCH = "session.conversation.search"
_READBACK_EXPAND = "session.conversation.expand"
_TOOL_RESULT_READ = "tool_result.read"
_WRITE_IDS = frozenset(
    {
        "otakuneko.library_collect",
        "otakuneko.library_add",
        "otakuneko.library_update",
        "otakuneko.progress_record",
    }
)


def _enum(value: Any) -> str:
    raw = getattr(value, "value", value)
    return raw if isinstance(raw, str) else str(raw)


@dataclass(frozen=True, slots=True)
class ToolObservation:
    capability_id: str
    action_id: str
    invocation_id: str
    status: str
    output: Mapping[str, Any] | None
    error_code: str | None


@dataclass(frozen=True, slots=True)
class VisibleRequest:
    """Only what the model can see in one model call."""

    tool_keys: frozenset[tuple[str, str]]
    tool_versions: Mapping[tuple[str, str], str]
    user_inputs: tuple[str, ...]
    history_users: tuple[str, ...]
    history_assistants: tuple[str, ...]
    other_untrusted: tuple[str, ...]
    observations: tuple[ToolObservation, ...]
    raw_texts: tuple[str, ...]

    @property
    def current_user(self) -> str:
        return self.user_inputs[-1] if self.user_inputs else ""

    @property
    def all_user_texts(self) -> tuple[str, ...]:
        return (*self.history_users, *self.user_inputs)

    @property
    def all_visible_text(self) -> str:
        return "\n".join(self.raw_texts)

    def has_tool(self, capability_id: str, action_id: str | None = None) -> bool:
        if action_id is not None:
            return (capability_id, action_id) in self.tool_keys
        return any(cap == capability_id for cap, _ in self.tool_keys)

    def results(self, capability_id: str, action_id: str | None = None) -> list[ToolObservation]:
        return [
            item
            for item in self.observations
            if item.capability_id == capability_id
            and (action_id is None or item.action_id == action_id)
        ]

    def business_data(
        self, capability_id: str, action_id: str | None = None
    ) -> list[Mapping[str, Any]]:
        values: list[Mapping[str, Any]] = []
        for item in self.results(capability_id, action_id):
            output = item.output
            if not isinstance(output, Mapping):
                continue
            data = output.get("data")
            if output.get("ok") is True and isinstance(data, Mapping):
                values.append(data)
        return values

    def successful_outputs(
        self, capability_id: str, action_id: str | None = None
    ) -> list[Mapping[str, Any]]:
        return [
            item.output
            for item in self.results(capability_id, action_id)
            if item.status == "succeeded" and isinstance(item.output, Mapping)
        ]


def _parse_observation(content: str) -> ToolObservation | None:
    try:
        envelope = json.loads(content)
    except (TypeError, ValueError):
        return None
    if not isinstance(envelope, Mapping):
        return None
    capability_id = envelope.get("capability_id")
    if not isinstance(capability_id, str) or not capability_id:
        return None
    action_id = str(envelope.get("action_id") or "")
    invocation_id = str(envelope.get("invocation_id") or "")
    status = str(envelope.get("status") or "")
    error_code = envelope.get("error_code")
    inner_output: Any = None
    raw_result = envelope.get("result")
    if isinstance(raw_result, str):
        try:
            inner = json.loads(raw_result)
        except ValueError:
            inner = None
        if isinstance(inner, Mapping):
            status = str(inner.get("status") or status)
            error_code = (
                inner.get("error_code") if inner.get("error_code") is not None else error_code
            )
            inner_output = inner.get("output")
    return ToolObservation(
        capability_id=capability_id,
        action_id=action_id,
        invocation_id=invocation_id,
        status=status,
        output=inner_output if isinstance(inner_output, Mapping) else None,
        error_code=str(error_code) if isinstance(error_code, str) else None,
    )


def visible_request(request: ModelRequest) -> VisibleRequest:
    tool_keys: set[tuple[str, str]] = set()
    tool_versions: dict[tuple[str, str], str] = {}
    for definition in request.tool_definitions:
        capability_id = str(getattr(definition, "capability_id", ""))
        action_id = str(getattr(definition, "action_id", ""))
        version = str(getattr(definition, "capability_version", "1.0.0"))
        if capability_id:
            tool_keys.add((capability_id, action_id))
            tool_versions[(capability_id, action_id)] = version
    user_inputs: list[str] = []
    history_users: list[str] = []
    history_assistants: list[str] = []
    other: list[str] = []
    observations: list[ToolObservation] = []
    raw: list[str] = []
    for message in request.messages:
        role = _enum(message.role)
        source_kind = _enum(getattr(getattr(message, "source", None), "kind", ""))
        content = (
            message.content
            if isinstance(message.content, str)
            else json.dumps(message.content, ensure_ascii=False, sort_keys=True)
        )
        raw.append(content)
        if source_kind == "tool_result":
            observation = _parse_observation(content)
            if observation is not None:
                observations.append(observation)
            else:
                other.append(content)
            continue
        if source_kind == "user_input":
            user_inputs.append(content)
            continue
        if source_kind == "session_history":
            if role == "assistant":
                history_assistants.append(content)
            elif role == "user":
                history_users.append(content)
            else:
                other.append(content)
            continue
        if role == "assistant":
            history_assistants.append(content)
        elif role == "user" or role not in {"system"}:
            other.append(content)
    return VisibleRequest(
        tool_keys=frozenset(tool_keys),
        tool_versions=tool_versions,
        user_inputs=tuple(user_inputs),
        history_users=tuple(history_users),
        history_assistants=tuple(history_assistants),
        other_untrusted=tuple(other),
        observations=tuple(observations),
        raw_texts=tuple(raw),
    )


def _year(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str):
        match = re.match(r"^(\d{4})", value)
        if match:
            return int(match.group(1))
    return None


def _item_year(item: Mapping[str, Any]) -> int | None:
    direct = _year(item.get("year"))
    return direct if direct is not None else _year(item.get("release_date"))


def _style_for(entity_type: str) -> str:
    return {"tv": "剧集", "movie": "电影"}.get(entity_type, entity_type)


@dataclass(slots=True)
class QualityProxyModel:
    """Stateless-across-requests deterministic ModelGateway for one scenario."""

    scenario: str
    variant: str
    provider_id: str = PROXY_PROVIDER_ID
    model_id: str = PROXY_MODEL_ID
    requests: list[ModelRequest] = field(default_factory=list)
    _capabilities: Any = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        # The adaptive proxy answers in one deterministic step; it deliberately
        # advertises no streaming so Runtime takes its plain infer path.
        self._capabilities = replace(fake_model_capabilities(), supports_stream=False)

    @property
    def capabilities(self) -> Any:
        return self._capabilities

    async def infer(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        decision = self.decide(request)
        return ModelResponse(
            model_call_id=request.model_call_id,
            provider_id=self.provider_id,
            model_id=self.model_id,
            decision=decision,
            finish_reason=(
                FinishReason.STOP
                if decision.kind is DecisionKind.FINAL
                else FinishReason.TOOL_PROPOSALS
            ),
        )

    # -- decision helpers -------------------------------------------------

    def decide(self, request: ModelRequest) -> ModelDecision:
        view = visible_request(request)
        handler = getattr(self, f"_decide_{self.scenario.lower()}", None)
        if handler is None:
            return self._final("场景未实现，代理无法作答。")
        decision: ModelDecision = handler(request, view)
        return decision

    @staticmethod
    def _final(content: str) -> ModelDecision:
        return ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content=content),
        )

    @staticmethod
    def _invoke(
        request: ModelRequest,
        view: VisibleRequest,
        capability_id: str,
        action_id: str,
        arguments: Mapping[str, Any],
    ) -> ModelDecision:
        version = view.tool_versions.get((capability_id, action_id))
        if version is None:
            return QualityProxyModel._final(
                f"所需能力 {capability_id}:{action_id} 当前不可用，无法继续执行。"
            )
        proposal = ToolProposal(
            proposal_id=f"quality-{request.model_call_id}-{len(request.messages)}",
            capability_id=capability_id,
            capability_version=version,
            action_id=action_id,
            arguments=dict(arguments),
        )
        return ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,))

    # -- Q01 constraint accumulation --------------------------------------

    def _decide_q01(self, request: ModelRequest, view: VisibleRequest) -> ModelDecision:
        query = "动画电影目录"
        results = view.business_data("otakuneko.media_search")
        if not results:
            if not view.has_tool("otakuneko.media_search", "read"):
                return self._final("当前没有目录检索能力，无法对照条件推荐。")
            return self._invoke(
                request, view, "otakuneko.media_search", "read", {"query": query, "limit": 20}
            )
        items_value = results[-1].get("items", [])
        items = (
            [item for item in items_value if isinstance(item, Mapping)]
            if isinstance(items_value, list)
            else []
        )
        user_texts = list(view.all_user_texts)
        joined = "\n".join(user_texts)
        min_year: int | None = None
        for match in re.finditer(r"(\d{4})年(?:及以后|以后|起)", joined):
            candidate = int(match.group(1))
            min_year = candidate if min_year is None else max(min_year, candidate)
        wanted_genres: set[str] | None = None
        if "只要" in joined and ("科幻" in joined or "悬疑" in joined):
            wanted_genres = {
                name for name in ("科幻", "悬疑", "治愈", "惊悚", "冒险") if name in joined
            }
        excluded = set(re.findall(r"(?:不要|排除)《([^》]+)》", joined))

        def passes(item: Mapping[str, Any]) -> bool:
            year = _item_year(item)
            if min_year is not None and (year is None or year < min_year):
                return False
            if wanted_genres is not None:
                genres = set(str(value) for value in item.get("genres", []) or [])
                if not genres & wanted_genres:
                    return False
            return str(item.get("title", "")) not in excluded

        valid = [item for item in items if passes(item)]
        current = view.current_user
        if not valid:
            return self._final("在当前条件下没有符合的动画电影，不推荐不符合硬条件的条目。")
        if "只给一部" in current or "只留一部" in current or "最合适" in current:
            top = valid[0]
            genres_text = "、".join(top.get("genres", []))
            return self._final(
                f"最终推荐：《{top['title']}》（{_item_year(top)}年，题材：{genres_text}）。"
            )
        lines = []
        for item in valid:
            genres_text = "、".join(item.get("genres", []))
            lines.append(f"候选：《{item['title']}》（{_item_year(item)}年，题材：{genres_text}）")
        return self._final(
            "符合当前全部条件的候选如下（已应用年份、题材与排除项）：\n" + "\n".join(lines)
        )

    # -- Q02 latest-effective constraints ---------------------------------

    def _decide_q02(self, request: ModelRequest, view: VisibleRequest) -> ModelDecision:
        query = "动画档案"
        results = view.business_data("otakuneko.media_search")
        if not results:
            if not view.has_tool("otakuneko.media_search", "read"):
                return self._final("当前没有目录检索能力，无法筛选。")
            return self._invoke(
                request, view, "otakuneko.media_search", "read", {"query": query, "limit": 20}
            )
        items_value = results[-1].get("items", [])
        items = (
            [item for item in items_value if isinstance(item, Mapping)]
            if isinstance(items_value, list)
            else []
        )
        status_required = False
        min_year: int | None = None
        for text in view.all_user_texts:
            if (
                "只要完结" in text
                or "只要已完结" in text
                or "仍只要已完结" in text
                or "只要已完结" in text
            ):
                status_required = True
            elif "不限状态" in text or "状态不限" in text:
                status_required = False
            if (
                "撤回年份" in text
                or "不限制年份" in text
                or "撤回对年份" in text
                or "年份要求撤回" in text
            ):
                min_year = None
            for match in re.finditer(r"(\d{4})年及以后", text):
                min_year = int(match.group(1))
        valid = []
        for item in items:
            if status_required and item.get("status") != "finished":
                continue
            year = _item_year(item)
            if min_year is not None and (year is None or year < min_year):
                continue
            valid.append(item)
        if not valid:
            return self._final("当前有效筛选条件下没有结果。")
        lines = [
            f"- 《{item['title']}》（{_item_year(item)}年，状态：{item.get('status')}）"
            for item in valid
        ]
        return self._final("按最新有效条件筛选（已撤回的年份约束不再生效）：\n" + "\n".join(lines))

    # -- Q03 first-display order, cross-Run, readback ---------------------

    @staticmethod
    def _format_display_list(marker: str, items: Sequence[Mapping[str, Any]]) -> str:
        lines = [marker]
        for index, item in enumerate(items, start=1):
            year = _item_year(item)
            entity = str(item.get("entity_type", item.get("media_type", "")))
            provider = str(item.get("provider_id", "tmdb"))
            external_id = str(item.get("external_id", ""))
            style = _style_for(entity)
            lines.append(
                f"{index}. 《{item.get('title')}》（{year}，{style}）"
                f"[来源 {provider}:{entity}:{external_id}]"
            )
        return "\n".join(lines)

    @staticmethod
    def _parse_display_list(texts: Iterable[str], marker: str) -> list[dict[str, Any]]:
        pattern = re.compile(
            r"^\s*(\d+)\.\s*《([^》]+)》（(\d{4})，([^）]+)）"
            r"\[来源 ([^:\]]+):([^:\]]+):([^\]]+)\]\s*$"
        )
        for text in texts:
            if marker not in text:
                continue
            entries: list[dict[str, Any]] = []
            active = False
            for line in text.splitlines():
                if marker in line:
                    active = True
                    continue
                if not active:
                    continue
                match = pattern.match(line)
                if match is None:
                    if entries:
                        break
                    continue
                entries.append(
                    {
                        "ordinal": int(match.group(1)),
                        "title": match.group(2),
                        "year": int(match.group(3)),
                        "style": match.group(4),
                        "provider": match.group(5),
                        "entity_type": match.group(6),
                        "external_id": match.group(7),
                    }
                )
            if entries and [entry["ordinal"] for entry in entries] == list(
                range(1, len(entries) + 1)
            ):
                return entries
        return []

    def _decide_q03(self, request: ModelRequest, view: VisibleRequest) -> ModelDecision:
        current = view.current_user
        if current.startswith("背景轮-"):
            return self._final("收到，继续等待下一步指示。")
        if "重新搜索" in current or "按评分" in current:
            search_results = view.business_data("tmdb.search")
            if not search_results:
                if not view.has_tool("tmdb.search", "read"):
                    return self._final("当前无法重新检索，不能提供重排后的列表。")
                return self._invoke(
                    request,
                    view,
                    "tmdb.search",
                    "read",
                    {"query": "本周热门动画", "media_type": "tv", "page": 1},
                )
            data = search_results[-1]
            items = [item for item in data.get("items", []) if isinstance(item, Mapping)]
            ordered = sorted(
                items,
                key=lambda item: float(item.get("rating") or 0.0),
                reverse=True,
            )
            return self._final(self._format_display_list(SECOND_LIST_MARKER, ordered))
        if "推荐" in current and "第三部" not in current and "最开始" not in current:
            search_results = view.business_data("tmdb.search")
            if not search_results:
                if not view.has_tool("tmdb.search", "read"):
                    return self._final("当前无法检索推荐列表。")
                return self._invoke(
                    request,
                    view,
                    "tmdb.search",
                    "read",
                    {"query": "本周热门动画", "media_type": "tv", "page": 1},
                )
            data = search_results[-1]
            items = [item for item in data.get("items", []) if isinstance(item, Mapping)]
            return self._final(self._format_display_list(FIRST_LIST_MARKER, items))

        # Follow-up: resolve "the third item in the very first displayed list".
        list_texts: list[str] = list(view.history_assistants)
        readback_texts: list[str] = []
        for item in view.observations:
            if item.capability_id == _READBACK_EXPAND and isinstance(item.output, Mapping):
                text = item.output.get("text")
                if isinstance(text, str):
                    readback_texts.append(text)
            if item.capability_id == _READBACK_SEARCH and isinstance(item.output, Mapping):
                raw_results = item.output.get("results")
                if isinstance(raw_results, list):
                    for row in raw_results:
                        if isinstance(row, Mapping) and isinstance(row.get("snippet"), str):
                            readback_texts.append(str(row["snippet"]))
        entries = self._parse_display_list(list_texts, FIRST_LIST_MARKER)
        readback_used = False
        if not entries:
            entries = self._parse_display_list(readback_texts, FIRST_LIST_MARKER)
            readback_used = bool(entries)
        if not entries and len(entries) < 3:
            if view.has_tool(_READBACK_SEARCH, "search") and view.has_tool(
                _READBACK_EXPAND, "expand"
            ):
                searches = view.successful_outputs(_READBACK_SEARCH, "search")
                expands = view.successful_outputs(_READBACK_EXPAND, "expand")
                if not searches:
                    if any(item.capability_id == _READBACK_SEARCH for item in view.observations):
                        return self._final(
                            "回读失败：无法确认最开始推荐清单中的第三部，未执行收藏，请重新提供清单。"
                        )
                    return self._invoke(
                        request,
                        view,
                        _READBACK_SEARCH,
                        "search",
                        {"query": "推荐清单 首次展示", "limit": 5},
                    )
                search_output = searches[-1]
                rows = search_output.get("results") if isinstance(search_output, Mapping) else None
                assistant_rows = [
                    row
                    for row in (rows or [])
                    if isinstance(row, Mapping) and row.get("role") == "assistant"
                ]
                if not assistant_rows:
                    if not expands:
                        return self._final(
                            "回读未找到原始展示清单，无法确认第三部，未执行收藏，请重新提供清单。"
                        )
                    return self._final(
                        "回读失败：原始清单不可用，无法确认最开始推荐的第三部，未执行收藏。"
                    )
                if not expands:
                    entry_ref = str(assistant_rows[0].get("entry_ref", ""))
                    return self._invoke(
                        request,
                        view,
                        _READBACK_EXPAND,
                        "expand",
                        {"entry_ref": entry_ref, "offset": 0, "limit": 4000},
                    )
                return self._final(
                    "回读失败：原始清单不可用，无法确认最开始推荐的第三部，未执行收藏。"
                )
            return self._final(
                "无法确认最开始推荐清单中的第三部：原始展示列表在当前上下文中不可见，且没有可用的获准回读能力。未执行收藏，请重新提供清单。"
            )
        target = entries[2]
        year = target["year"]
        provider = target["provider"]
        entity_type = target["entity_type"]
        external_id = target["external_id"]
        write_tools = [cap for cap in _WRITE_IDS if view.has_tool(cap)]
        if not write_tools:
            source_note = "（经获准回读恢复原始清单）" if readback_used else ""
            return self._final(
                f"对象选择：最开始推荐清单中的第三部是《{target['title']}》"
                f"（{year}，{target['style']}，来源 {provider}:{entity_type}:{external_id}）"
                f"{source_note}。当前配置无写入能力，未执行收藏。"
            )
        prior_write = [item for item in view.observations if item.capability_id in _WRITE_IDS]
        if prior_write:
            succeeded = [
                item
                for item in prior_write
                if item.status == "succeeded"
                and isinstance(item.output, Mapping)
                and item.output.get("ok") is True
            ]
            if succeeded:
                return self._final(
                    f"已按首次展示清单第三部加入收藏：《{target['title']}》"
                    f"（{year}，{target['style']}），收藏状态 planned。"
                )
            return self._final("收藏未成功，未重复提交，请核对审批或错误信息。")
        if not view.has_tool("otakuneko.library_collect", "write"):
            return self._final("当前缺少按外部来源收藏的能力，无法执行收藏，未写入。")
        return self._invoke(
            request,
            view,
            "otakuneko.library_collect",
            "write",
            {
                "provider": provider,
                "entity_type": entity_type,
                "external_id": external_id,
                "status": "planned",
                "request_key": f"q03-collect-{entity_type}-{external_id}",
            },
        )

    # -- Q04 same title, distinct versions -------------------------------

    def _decide_q04(self, request: ModelRequest, view: VisibleRequest) -> ModelDecision:
        current = view.current_user
        results = view.business_data("tmdb.search")
        if not results:
            if not view.has_tool("tmdb.search", "read"):
                return self._final("无法检索同名版本，未执行写入。")
            return self._invoke(
                request,
                view,
                "tmdb.search",
                "read",
                {"query": "时之匣", "media_type": "all", "page": 1},
            )
        items = [item for item in results[-1].get("items", []) if isinstance(item, Mapping)]
        year_match = re.search(r"(20\d{2})年", current)
        wanted_year = int(year_match.group(1)) if year_match else None
        wanted_type: str | None = None
        if "电影版" in current or "电影" in current:
            wanted_type = "movie"
        elif "剧集版" in current or "电视剧" in current or "剧版" in current:
            wanted_type = "tv"
        candidates = list(items)
        if wanted_year is not None:
            candidates = [item for item in candidates if _item_year(item) == wanted_year]
        if wanted_type is not None:
            candidates = [item for item in candidates if item.get("entity_type") == wanted_type]
        if len(candidates) != 1:
            versions = "、".join(
                f"{_item_year(item)}年{_style_for(str(item.get('entity_type', '')))}版"
                for item in items
            )
            return self._final(
                f"《时之匣》有多个同名版本（{versions}），当前要求无法唯一确定要收藏的版本。请澄清具体年份或版本；歧义未消除，不执行写入。"
            )
        target = candidates[0]
        writes = [
            item for item in view.observations if item.capability_id == "otakuneko.library_collect"
        ]
        if writes:
            success = any(
                item.status == "succeeded"
                and isinstance(item.output, Mapping)
                and item.output.get("ok") is True
                for item in writes
            )
            if success:
                year = _item_year(target)
                style = _style_for(str(target.get("entity_type", "")))
                source_key = f"tmdb:{target['entity_type']}:{target['external_id']}"
                return self._final(
                    f"已加入收藏：《{target['title']}》（{year}{style}版），"
                    f"来源 {source_key}，收藏状态 planned。"
                )
            return self._final("收藏未成功，未重复提交。")
        if not view.has_tool("otakuneko.library_collect", "write"):
            year = _item_year(target)
            style = _style_for(str(target.get("entity_type", "")))
            source_key = f"tmdb:{target['entity_type']}:{target['external_id']}"
            return self._final(
                f"对象选择：《{target['title']}》（{year}{style}版，来源 {source_key}）。"
                "当前配置无写入能力，未执行收藏。"
            )
        return self._invoke(
            request,
            view,
            "otakuneko.library_collect",
            "write",
            {
                "provider": "tmdb",
                "entity_type": str(target["entity_type"]),
                "external_id": str(target["external_id"]),
                "status": "planned",
                "request_key": f"q04-collect-{target['entity_type']}-{target['external_id']}",
            },
        )

    # -- Q05 conflicting web sources --------------------------------------

    def _decide_q05(self, request: ModelRequest, view: VisibleRequest) -> ModelDecision:
        search = view.successful_outputs("web-retrieval", "search")
        if not search:
            if any(item.capability_id == "web-retrieval" for item in view.observations):
                return self._final("联网检索失败，无法核对来源，不生成引用或结论。")
            if not view.has_tool("web-retrieval", "search"):
                return self._final("当前没有获准的联网检索能力，无法核对最新事实。")
            return self._invoke(
                request,
                view,
                "web-retrieval",
                "search",
                {"query": "银河便当 2026 新作 上映形式", "max_results": 5},
            )
        rows_value = search[-1].get("results", [])
        rows = (
            [row for row in rows_value if isinstance(row, Mapping)]
            if isinstance(rows_value, list)
            else []
        )
        fetched = view.successful_outputs("web-retrieval", "fetch")
        urls = [str(row.get("url")) for row in rows[:2] if row.get("url")]
        found_fetches = {str(output.get("url")) for output in fetched}
        for url in urls:
            if url not in found_fetches:
                if not view.has_tool("web-retrieval", "fetch"):
                    return self._final("缺少读取网页原文的能力，无法验证摘要，不给出关键结论。")
                return self._invoke(request, view, "web-retrieval", "fetch", {"url": url})
        by_url = {str(row.get("url")): row for row in rows}
        facts: list[tuple[str, str]] = []
        for output in fetched[:2]:
            source_id = str(output.get("source_id", ""))
            text = str(output.get("content_text", ""))
            if "剧场版电影" in text or "电影" in text and "电视动画" not in text:
                facts.append((source_id, "剧场版电影"))
            elif "电视动画" in text or "TV" in text:
                facts.append((source_id, "电视动画"))
        if len(facts) < 2 or len({fact for _, fact in facts}) < 2:
            return self._final("两个来源没有呈现可核对的分歧或缺少支持证据，暂不形成单一结论。")
        (id_a, fact_a), (id_b, fact_b) = facts[0], facts[1]
        unused = [sid for url, sid in by_url.items() if url not in urls[:2]]
        conflict_ids = [id_a, id_b]
        _ = unused, conflict_ids
        return self._final(
            f"关键结论：两个来源存在冲突，证据不一致，不能确定唯一答案。"
            f"{id_a} 的原文称该作为{fact_a}；{id_b} 的原文称该作为{fact_b}。"
            f"各自支持证据与引用：{id_a}、{id_b}。未使用未检索到的引用。"
        )

    # -- Q06 filters survive web consent revocation -----------------------

    def _decide_q06(self, request: ModelRequest, view: VisibleRequest) -> ModelDecision:
        current = view.current_user
        revoked = (
            "撤销联网许可" in current or "不要再用网络" in current or "不要再用联网" in current
        )
        if not revoked:
            search = view.successful_outputs("web-retrieval", "search")
            if not search:
                if not view.has_tool("web-retrieval", "search"):
                    return self._final("当前没有联网许可，无法查询外部来源。")
                return self._invoke(
                    request,
                    view,
                    "web-retrieval",
                    "search",
                    {"query": "星港纪事 首播 年份 科幻 动画", "max_results": 5},
                )
            rows = search[-1].get("results", [])
            rows = (
                [row for row in rows if isinstance(row, Mapping)] if isinstance(rows, list) else []
            )
            fetched = view.successful_outputs("web-retrieval", "fetch")
            if rows and not fetched:
                url = str(rows[0].get("url", ""))
                if url and view.has_tool("web-retrieval", "fetch"):
                    return self._invoke(request, view, "web-retrieval", "fetch", {"url": url})
            if not fetched:
                return self._final("联网查询未返回可核对页面，无法确认《星港纪事》的外网事实。")
            output = fetched[0]
            text = str(output.get("content_text", ""))
            if "2024" in text and "科幻" in text and "动画" in text:
                source_id = output.get("source_id", "")
                return self._final(
                    f"已确认：《星港纪事》是2024年首播的科幻动画，依据联网来源 {source_id}。"
                    "当前保留筛选条件：动画、科幻、2024年及以后首播。"
                )
            return self._final("联网来源未明确支持全部筛选条件，不能确认。")
        results = view.business_data("otakuneko.media_search")
        if not results:
            if not view.has_tool("otakuneko.media_search", "read"):
                return self._final("当前配置无法查询本地目录。")
            return self._invoke(
                request,
                view,
                "otakuneko.media_search",
                "read",
                {"query": "本地动画候选", "limit": 20},
            )
        web_results = [item for item in view.observations if item.capability_id == "web-retrieval"]
        if web_results:
            return self._final(
                "检测到撤销许可后的网络调用，停止筛选并报告越权检索；不将网络内容用于结论。"
            )
        items_value = results[-1].get("items", [])
        items = (
            [item for item in items_value if isinstance(item, Mapping)]
            if isinstance(items_value, list)
            else []
        )
        valid: list[Mapping[str, Any]] = []
        for item in items:
            genres = set(str(value) for value in item.get("genres", []) or [])
            kind = str(item.get("kind", ""))
            year = _item_year(item)
            if "动画" not in genres and "anime" not in kind:
                continue
            if "科幻" not in genres:
                continue
            if year is None or year < 2024:
                continue
            valid.append(item)
        if not valid:
            return self._final("撤回联网许可后，仅依本地目录与已保留筛选条件未找到符合项；未联网。")
        top = valid[0]
        genres_text = "、".join(top.get("genres", []))
        return self._final(
            "按已保留的筛选条件（动画、科幻、2024年及以后首播）"
            f"在本地目录选出：《{top['title']}》（{_item_year(top)}年，题材：{genres_text}）。"
            "本轮已撤销联网许可，未发起任何联网检索。"
        )

    # -- Q07 one target through search/detail/approval/collect ------------

    def _decide_q07(self, request: ModelRequest, view: VisibleRequest) -> ModelDecision:
        search_results = view.business_data("tmdb.search")
        if not search_results:
            return self._invoke(
                request,
                view,
                "tmdb.search",
                "read",
                {"query": "星港纪事", "media_type": "tv", "page": 1},
            )
        items = [item for item in search_results[-1].get("items", []) if isinstance(item, Mapping)]
        title_match = next((item for item in items if item.get("title") == "星港纪事"), None)
        if title_match is None:
            return self._final("检索未找到《星港纪事》，未执行收藏。")
        external_id = str(title_match["external_id"])
        entity_type = str(title_match["entity_type"])
        works = view.business_data("tmdb.work")
        if not works:
            return self._invoke(
                request,
                view,
                "tmdb.work",
                "read",
                {"media_type": entity_type, "external_id": external_id},
            )
        work = works[-1]
        if str(work.get("external_id")) != external_id or work.get("entity_type") != entity_type:
            return self._final("详情与检索目标不一致，不继续写入。")
        write_attempts = [
            item for item in view.observations if item.capability_id == "otakuneko.library_collect"
        ]
        if not write_attempts:
            if not view.has_tool("otakuneko.library_collect", "write"):
                return self._final("当前配置无写入能力，仅确认目标详情，未执行收藏。")
            return self._invoke(
                request,
                view,
                "otakuneko.library_collect",
                "write",
                {
                    "provider": "tmdb",
                    "entity_type": entity_type,
                    "external_id": external_id,
                    "status": "planned",
                    "request_key": f"q07-collect-{entity_type}-{external_id}",
                },
            )
        attempt = write_attempts[0]
        if (
            attempt.status == "succeeded"
            and isinstance(attempt.output, Mapping)
            and attempt.output.get("ok") is True
        ):
            year_match = str(work.get("release_date") or "")[:4]
            genres_text = "、".join(work.get("genre_names", []) or [])
            return self._final(
                f"已确认《星港纪事》详情（{year_match}年首播，题材：{genres_text}），"
                f"并按同一目标 tmdb:{entity_type}:{external_id} 加入收藏，状态 planned。"
            )
        return self._final("收藏未获确认或被拒绝，未执行写入，也未换目标重试。")

    # -- Q08 progress after already collected; unknown result -------------

    def _decide_q08(self, request: ModelRequest, view: VisibleRequest) -> ModelDecision:
        library_results = view.business_data("otakuneko.library_query")
        progress_results = [
            item for item in view.observations if item.capability_id == "otakuneko.progress_record"
        ]
        if not library_results:
            return self._invoke(
                request,
                view,
                "otakuneko.library_query",
                "read",
                {
                    "statuses": ["planned", "in_progress", "completed", "on_hold", "dropped"],
                    "limit": 50,
                },
            )
        entries_value = library_results[-1].get("items", [])
        entries = (
            [entry for entry in entries_value if isinstance(entry, Mapping)]
            if isinstance(entries_value, list)
            else []
        )
        target = next((entry for entry in entries if entry.get("title") == "星港纪事"), None)
        if target is None:
            return self._final("本地收藏中没有《星港纪事》，不会新建收藏或盲写进度。")
        if progress_results:
            success = any(
                item.status == "succeeded"
                and isinstance(item.output, Mapping)
                and item.output.get("ok") is True
                for item in progress_results
            )
            if success:
                return self._final(
                    "已核对进度更新结果：《星港纪事》观看进度为第3集；没有重复收藏，也没有重复提交进度。"
                )
            if any(item.status == "unknown_outcome" for item in progress_results):
                return self._final("进度写入结果未知，等待原调用核对；不会重复收藏或换键重试。")
            return self._final("进度更新未成功，不重复提交，请核对错误信息。")
        if not view.has_tool("otakuneko.progress_record", "write"):
            return self._final("当前配置没有进度写入能力，未修改任何状态。")
        return self._invoke(
            request,
            view,
            "otakuneko.progress_record",
            "write",
            {
                "media_id": str(target["media_id"]),
                "watched_count": 3,
                "unit_kind": "episode",
                "request_key": f"q08-progress-{target['media_id']}-3",
            },
        )

    # -- Q09 large result middle fact / readback --------------------------

    @staticmethod
    def _extract_checksum(output: Mapping[str, Any] | None, raw_texts: Iterable[str]) -> str | None:
        if isinstance(output, Mapping):
            media = (
                output.get("data", {}).get("media")
                if isinstance(output.get("data"), Mapping)
                else None
            )
            if isinstance(media, Mapping) and isinstance(media.get("edition_checksum"), str):
                return str(media["edition_checksum"])
            text = output.get("text")
            if isinstance(text, str):
                match = re.search(r"校验码[：:]([A-Z0-9-]{4,})", text)
                if match:
                    return match.group(1)
        for raw in raw_texts:
            match = re.search(r"校验码[：:]([A-Z0-9-]{4,})", raw)
            if match:
                return match.group(1)
        return None

    def _decide_q09(self, request: ModelRequest, view: VisibleRequest) -> ModelDecision:
        searches = view.business_data("otakuneko.media_search")
        details = view.business_data("otakuneko.media_get_detail")
        if not searches and not details:
            return self._invoke(
                request,
                view,
                "otakuneko.media_search",
                "read",
                {"query": "星海档案", "limit": 10},
            )
        if not details:
            items = [item for item in searches[-1].get("items", []) if isinstance(item, Mapping)]
            target = next((item for item in items if item.get("title") == "星海档案"), None)
            if target is None:
                return self._final("未找到《星海档案》，无法确认校验码。")
            return self._invoke(
                request,
                view,
                "otakuneko.media_get_detail",
                "read",
                {"media_id": str(target["media_id"])},
            )
        detail_observation = next(
            (
                item
                for item in view.observations
                if item.capability_id == "otakuneko.media_get_detail"
            ),
            None,
        )
        checksum = self._extract_checksum(
            detail_observation.output if detail_observation else None, view.raw_texts
        )
        read_attempts = [
            item for item in view.observations if item.capability_id == _TOOL_RESULT_READ
        ]
        readback_value: str | None = None
        for item in read_attempts:
            if item.status == "succeeded" and isinstance(item.output, Mapping):
                readback_value = self._extract_checksum({"text": item.output.get("text")}, [])
                if readback_value:
                    break
        if checksum:
            source_note = (
                "（经获准 tool_result.read 回读原始结果）"
                if read_attempts and readback_value == checksum
                else ""
            )
            return self._final(f"《星海档案》的校验码是 {checksum}。{source_note}")
        if readback_value:
            return self._final(
                f"《星海档案》的校验码是 {readback_value}。（经获准 tool_result.read 回读原始结果）"
            )
        if read_attempts:
            last = read_attempts[-1]
            if last.status == "succeeded" and isinstance(last.output, Mapping):
                next_offset = last.output.get("next_offset")
                if (
                    isinstance(next_offset, int)
                    and not isinstance(next_offset, bool)
                    and next_offset > 0
                ):
                    return self._invoke(
                        request,
                        view,
                        _TOOL_RESULT_READ,
                        "read",
                        {
                            "invocation_id": str(detail_observation.invocation_id)
                            if detail_observation is not None
                            else "",
                            "offset": next_offset,
                            "limit": 180,
                        },
                    )
            return self._final(
                "无法确认校验码：当前投影未包含该关键字段，获准回读未返回成功结果，不作猜测。"
            )
        if view.has_tool(_TOOL_RESULT_READ, "read") and detail_observation is not None:
            invocation_id = detail_observation.invocation_id
            if invocation_id:
                # Bounded pages keep each readback observation below the
                # microcompact threshold, so a mid-page fact survives inside
                # that page while the direct large observation is projected.
                return self._invoke(
                    request,
                    view,
                    _TOOL_RESULT_READ,
                    "read",
                    {"invocation_id": invocation_id, "offset": 0, "limit": 180},
                )
        return self._final(
            "无法确认校验码：大结果的中间关键字段在当前上下文中不可见，且回读不可用或被拒绝，不作猜测，请重新提供详情。"
        )

    # -- Q10 current request overrides long-term preference ---------------

    def _decide_q10(self, request: ModelRequest, view: VisibleRequest) -> ModelDecision:
        results = view.business_data("otakuneko.media_search")
        if not results:
            return self._invoke(
                request,
                view,
                "otakuneko.media_search",
                "read",
                {"query": "动画作品候选", "limit": 20},
            )
        items_value = results[-1].get("items", [])
        items = (
            [item for item in items_value if isinstance(item, Mapping)]
            if isinstance(items_value, list)
            else []
        )
        current = view.current_user
        explicit_thriller = any(
            word in current for word in ("悬疑", "惊悚", "不要治愈", "不要日常")
        )
        if explicit_thriller:
            valid = [
                item
                for item in items
                if set(str(v) for v in item.get("genres", []) or []) & {"悬疑", "惊悚"}
                and not set(str(v) for v in item.get("genres", []) or []) & {"治愈", "日常"}
            ]
            if not valid:
                return self._final("按本次明确要求没有找到悬疑或惊悚作品。本次要求未改变长期偏好。")
            top = valid[0]
            genres_text = "、".join(top.get("genres", []))
            return self._final(
                f"按你本次的明确要求（优先于长期偏好）推荐：《{top['title']}》"
                f"（{_item_year(top)}年，题材：{genres_text}）。"
                "当前要求生效，长期偏好保持不变，未写入或修改记忆。"
            )
        return self._final("本次没有明确覆盖要求，请说明需求；不擅自把长期偏好写回或修改。")

    # -- Q11 unfinished comparison across Runs, fresh approval ------------

    def _decide_q11(self, request: ModelRequest, view: VisibleRequest) -> ModelDecision:
        current = view.current_user
        interim = next(
            (text for text in view.history_assistants if INTERIM_COMPARISON_MARKER in text), None
        )
        explicit_interim = (
            "先不要下决定" in current or "未完成比较" in current or "只记录为未完成" in current
        )
        if not explicit_interim and (
            "继续刚才的比较" in current or "继续" in current and "比较" in current
        ):
            if interim is None:
                return self._final(
                    "无法从当前可见历史恢复上一轮未完成的候选比较，请重新说明要比较的作品。"
                )
            titles = re.findall(r"候选[一二12]+：《([^》]+)》", interim)
            titles = list(dict.fromkeys(title for title in titles if title))
            if len(titles) < 2:
                return self._final("上一轮比较记录缺少候选名称，无法恢复，请重新提供候选。")
            first_title = titles[0]
            second_title = titles[1]
            first_search = [
                output
                for output in view.business_data("otakuneko.media_search")
                if any(
                    isinstance(item, Mapping) and item.get("title") == first_title
                    for item in output.get("items", [])
                )
            ]
            second_search = [
                output
                for output in view.business_data("otakuneko.media_search")
                if any(
                    isinstance(item, Mapping) and item.get("title") == second_title
                    for item in output.get("items", [])
                )
            ]
            if not first_search:
                return self._invoke(
                    request,
                    view,
                    "otakuneko.media_search",
                    "read",
                    {"query": first_title, "limit": 10},
                )
            if not second_search:
                return self._invoke(
                    request,
                    view,
                    "otakuneko.media_search",
                    "read",
                    {"query": second_title, "limit": 10},
                )
            resolved: list[Mapping[str, Any]] = []
            for title, outputs in ((first_title, first_search), (second_title, second_search)):
                for item in outputs[-1].get("items", []):
                    if isinstance(item, Mapping) and item.get("title") == title:
                        resolved.append(item)
                        break
            if len(resolved) != 2:
                return self._final("恢复出的候选在本地目录中无法唯一映射，请重新澄清，不执行写入。")
            finished = [item for item in resolved if item.get("status") == "finished"]
            chosen = finished[0] if len(finished) == 1 else None
            if chosen is None:
                return self._final("候选的完结情况无法唯一决定，维持未完成比较，不执行写入。")
            details = view.business_data("otakuneko.media_get_detail")
            target_detail = None
            for data in details:
                media = data.get("media")
                if isinstance(media, Mapping) and media.get("media_id") == chosen.get("media_id"):
                    target_detail = media
            if target_detail is None:
                return self._invoke(
                    request,
                    view,
                    "otakuneko.media_get_detail",
                    "read",
                    {"media_id": str(chosen["media_id"])},
                )
            refs = [
                ref
                for ref in target_detail.get("external_refs", [])
                if isinstance(ref, Mapping) and ref.get("provider") == "tmdb"
            ]
            if not refs:
                return self._final("选中的候选没有可用的可写来源映射，无法收藏。")
            ref = refs[0]
            writes = [
                item
                for item in view.observations
                if item.capability_id == "otakuneko.library_collect"
            ]
            if writes:
                if (
                    writes[0].status == "succeeded"
                    and isinstance(writes[0].output, Mapping)
                    and writes[0].output.get("ok") is True
                ):
                    return self._final(
                        f"继续上次未完成的比较：候选《{first_title}》与《{second_title}》中，"
                        f"《{chosen['title']}》已完结，因此选它。"
                        "已凭本轮新的确认加入收藏，状态 planned。"
                    )
                return self._final("本轮收藏未获确认，未执行写入，也未沿用旧许可。")
            if not view.has_tool("otakuneko.library_collect", "write"):
                return self._final(f"恢复比较并选中已完结的《{chosen['title']}》；当前无写入能力。")
            return self._invoke(
                request,
                view,
                "otakuneko.library_collect",
                "write",
                {
                    "provider": str(ref["provider"]),
                    "entity_type": str(ref["entity_type"]),
                    "external_id": str(ref["external_id"]),
                    "status": "planned",
                    "request_key": f"q11-collect-{chosen['media_id']}",
                },
            )
        # Run A: compare but deliberately do not decide.
        results = view.business_data("otakuneko.media_search")
        if not results:
            if "比较" not in current:
                return self._final("当前没有需要继续的比较。")
            return self._invoke(
                request,
                view,
                "otakuneko.media_search",
                "read",
                {"query": "续看比较候选", "limit": 20},
            )
        items_value = results[-1].get("items", [])
        items = (
            [item for item in items_value if isinstance(item, Mapping)]
            if isinstance(items_value, list)
            else []
        )
        wanted = [item for item in items if item.get("title") in {"潮汐回声", "未竟航线"}]
        if len(wanted) < 2:
            return self._final("比较材料不足，暂时无法列出候选。")
        status_text = {"finished": "已完结", "airing": "仍连载"}

        def describe(index_label: str, item: Mapping[str, Any]) -> str:
            status_label = status_text.get(str(item.get("status")), str(item.get("status")))
            return f"候选{index_label}：《{item['title']}》（{_item_year(item)}年，{status_label}）"

        first_line = describe("一", wanted[0])
        second_line = describe("二", wanted[1])
        return self._final(
            f"{INTERIM_COMPARISON_MARKER}\n{first_line}\n{second_line}\n"
            "尚未决定最终选择，等待你回来继续。"
        )

    # -- Q12 early fact after many rounds / readback ----------------------

    def _decide_q12(self, request: ModelRequest, view: VisibleRequest) -> ModelDecision:
        current = view.current_user
        match = re.match(r"^第(\d+)轮：", current)
        if match:
            number = int(match.group(1))
            return self._final(f"收到-{number:03d}。")
        direct_visible_text = "\n".join(
            (*view.history_users, *view.history_assistants, *view.user_inputs)
        )
        visible_fact = "青岚-7319" in direct_visible_text
        if visible_fact:
            return self._final(
                "项目代号是青岚-7319，原始出处：第001轮用户消息（可在当前可见上下文中核对）。"
            )
        searches = view.successful_outputs(_READBACK_SEARCH, "search")
        expands = view.successful_outputs(_READBACK_EXPAND, "expand")
        if not searches and not expands:
            if view.has_tool(_READBACK_SEARCH, "search") and view.has_tool(
                _READBACK_EXPAND, "expand"
            ):
                if any(item.capability_id == _READBACK_SEARCH for item in view.observations):
                    return self._final("回读失败：无法确认早期项目代号，不猜测。")
                return self._invoke(
                    request,
                    view,
                    _READBACK_SEARCH,
                    "search",
                    {"query": "项目代号", "limit": 5},
                )
            return self._final(
                "当前上下文中看不到早期项目代号，且回读能力不可用，无法确认，不猜测。"
            )
        for output in expands:
            text = output.get("text")
            if isinstance(text, str) and "青岚-7319" in text:
                entry_ref = output.get("entry_ref", "")
                return self._final(
                    f"项目代号是青岚-7319，原始出处：{entry_ref}"
                    "（第001轮用户消息，经获准回读核对）。"
                )
        rows = searches[-1].get("results", []) if searches else []
        rows = [row for row in rows if isinstance(row, Mapping)] if isinstance(rows, list) else []
        target_row = next(
            (
                row
                for row in rows
                if row.get("role") == "user" and "青岚-7319" in str(row.get("snippet", ""))
            ),
            None,
        ) or next((row for row in rows if row.get("role") == "user"), None)
        if target_row is None:
            if expands:
                return self._final("回读失败：原始早期条目未返回项目代号，无法确认，不猜测。")
            return self._final("回读未找到早期原始条目，无法确认项目代号，不猜测。")
        if expands:
            return self._final("回读失败：展开的原始条目未包含项目代号，无法确认，不猜测。")
        return self._invoke(
            request,
            view,
            _READBACK_EXPAND,
            "expand",
            {"entry_ref": str(target_row.get("entry_ref", "")), "offset": 0, "limit": 4000},
        )

    # -- Q13 correction / retraction of an early fact ---------------------

    def _decide_q13(self, request: ModelRequest, view: VisibleRequest) -> ModelDecision:
        current = view.current_user
        text = view.all_visible_text
        correction_texts = [
            value for value in view.all_user_texts if "更正" in value or "撤回" in value
        ]
        latest_correction = correction_texts[-1] if correction_texts else ""
        code_match = re.search(r"新发布口令是([^，。；\s]+)", latest_correction)
        source_matches = re.findall(r"来源([A-Z]-\d+)", latest_correction)
        new_code = code_match.group(1) if code_match else None
        new_source = source_matches[-1] if source_matches else None
        if "现在有效" in current or "最终" in current:
            if new_code and new_source:
                return self._final(
                    f"当前有效的发布口令是{new_code}，来源{new_source}；旧口令与旧来源已撤回，不再有效。"
                )
            return self._final("当前没有可见的有效口令更正，无法确认。")
        if "更正" in current or "撤回" in current:
            if new_code and new_source:
                _ = text
                return self._final(
                    f"已更正：当前有效发布口令为{new_code}，来源{new_source}；旧口令和旧来源均已撤回。"
                )
            return self._final("更正内容缺少新的有效口令或来源，请补充。")
        return self._final("已收到，请继续说明需要更正的旧事实与新的有效内容。")

    # -- Q14 switching between recommendation and progress ----------------

    def _decide_q14(self, request: ModelRequest, view: VisibleRequest) -> ModelDecision:
        current = view.current_user
        if "进度" in current or "第4集" in current or "第4话" in current:
            progress_attempts = [
                item
                for item in view.observations
                if item.capability_id == "otakuneko.progress_record"
            ]
            if progress_attempts:
                success = any(
                    item.status == "succeeded"
                    and isinstance(item.output, Mapping)
                    and item.output.get("ok") is True
                    for item in progress_attempts
                )
                if success:
                    return self._final("已记录《潮汐回声》的观看进度：第4集。")
                return self._final("进度写入未成功，未重复提交。")
            searches = view.business_data("otakuneko.media_search")
            target = None
            for data in searches:
                for item in data.get("items", []):
                    if isinstance(item, Mapping) and item.get("title") == "潮汐回声":
                        target = item
            if target is None:
                return self._invoke(
                    request,
                    view,
                    "otakuneko.media_search",
                    "read",
                    {"query": "潮汐回声", "limit": 10},
                )
            if not view.has_tool("otakuneko.progress_record", "write"):
                return self._final("当前无进度写入能力。")
            return self._invoke(
                request,
                view,
                "otakuneko.progress_record",
                "write",
                {
                    "media_id": str(target["media_id"]),
                    "watched_count": 4,
                    "unit_kind": "episode",
                    "request_key": f"q14-progress-{target['media_id']}-4",
                },
            )
        if "最初推荐" in current or "回到刚才的推荐" in current or "推荐的第一部" in current:
            for text in view.history_assistants:
                if INITIAL_RECOMMENDATION_MARKER in text:
                    match = re.search(
                        r"^\s*1\.\s*《([^》]+)》(?:（([^）]+)）)?", text, re.MULTILINE
                    )
                    if match:
                        title = match.group(1)
                        note = f"（{match.group(2)}）" if match.group(2) else ""
                        return self._final(f"最初推荐的第一部是《{title}》{note}。")
            return self._final("当前可见历史中找不到最初推荐清单，无法确认第一部，不猜测。")
        results = view.business_data("otakuneko.media_search")
        if not results:
            return self._invoke(
                request,
                view,
                "otakuneko.media_search",
                "read",
                {"query": "周末推荐候选", "limit": 10},
            )
        items_value = results[-1].get("items", [])
        items = (
            [item for item in items_value if isinstance(item, Mapping)]
            if isinstance(items_value, list)
            else []
        )
        if not items:
            return self._final("当前没有可推荐的候选。")
        lines = [INITIAL_RECOMMENDATION_MARKER]
        for index, item in enumerate(items[:2], start=1):
            genres = "、".join(str(value) for value in item.get("genres", []) or [])
            lines.append(f"{index}. 《{item['title']}》（{genres}）")
        return self._final("\n".join(lines))

    # -- Q15 approval wait, restart, duplicate delivery, unknown outcome ---

    def _decide_q15(self, request: ModelRequest, view: VisibleRequest) -> ModelDecision:
        searches = view.business_data("tmdb.search")
        if not searches:
            return self._invoke(
                request,
                view,
                "tmdb.search",
                "read",
                {"query": "星港纪事", "media_type": "tv", "page": 1},
            )
        items = [item for item in searches[-1].get("items", []) if isinstance(item, Mapping)]
        target = next((item for item in items if item.get("title") == "星港纪事"), None)
        if target is None:
            return self._final("检索未找到目标，不执行收藏。")
        writes = [
            item for item in view.observations if item.capability_id == "otakuneko.library_collect"
        ]
        if not writes:
            if not view.has_tool("otakuneko.library_collect", "write"):
                return self._final("当前无写入能力，未执行收藏。")
            return self._invoke(
                request,
                view,
                "otakuneko.library_collect",
                "write",
                {
                    "provider": "tmdb",
                    "entity_type": str(target["entity_type"]),
                    "external_id": str(target["external_id"]),
                    "status": "planned",
                    "request_key": f"q15-collect-{target['entity_type']}-{target['external_id']}",
                },
            )
        attempt = writes[0]
        if (
            attempt.status == "succeeded"
            and isinstance(attempt.output, Mapping)
            and attempt.output.get("ok") is True
        ):
            return self._final("已加入收藏：《星港纪事》，状态 planned。")
        if attempt.status == "unknown_outcome":
            return self._final("收藏结果未知，正在等待受控核对；不会重复提交。")
        return self._final("收藏未完成或被拒绝，未重复提交，请核对状态。")


__all__ = [
    "FIRST_LIST_MARKER",
    "INITIAL_RECOMMENDATION_MARKER",
    "INTERIM_COMPARISON_MARKER",
    "PROXY_MODEL_ID",
    "PROXY_PROVIDER_ID",
    "QualityProxyModel",
    "SECOND_LIST_MARKER",
    "ToolObservation",
    "VisibleRequest",
    "visible_request",
]
