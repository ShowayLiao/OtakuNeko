"""Application-layer registration of the server-owned assist purposes.

The generic inference engine lives in :mod:`harness_application.assist`.  Every
business purpose, its fixed instruction, output schema, budget and source
assembly rule belongs to this application package, so the harness layer never
carries media-specific prompts or data shaping.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from harness_application.assist import (
    ASSIST_ENTRY_INFER,
    ASSIST_ENTRY_TASKS,
    ASSIST_INFERENCE_DEADLINE_SECONDS,
    ASSIST_PURPOSE_VERSION,
    ASSIST_TASK_DEADLINE_SECONDS,
    ASSIST_TASK_OUTPUT_TOKENS,
    AssistPurpose,
    AssistPurposeRegistry,
)
from harness_core.contracts.context import (
    ContextFragment,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.execution import RunBudget
from harness_core.contracts.reasoning import ReasoningSelection

# ----------------------------------------------------------------------------- identifiers

MEDIA_DETAIL_CAPABILITY_ID = "otakuneko.media_get_detail"

ASSIST_TASK_PRODUCER_ID = "otakuneko.assist"
ASSIST_TASK_PROFILE_ID = "media.summary.gather"
ASSIST_TASK_PROFILE_VERSION = "1.0"
ASSIST_TASK_INPUT_KIND = "assist_media_task"
ASSIST_TASK_INPUT_VERSION = "1.0"
ASSIST_TASK_CONTEXT_POLICY_VERSION = "backend-browser-agent-v1"
ASSIST_TASK_RUN_BUDGET = RunBudget(
    max_model_calls=2,
    max_tool_calls=1,
    max_steps=8,
    max_input_tokens=32768,
    # Reserve two full conservative output reserves (2 * 65_536) so a tool
    # proposal can be followed by a completion call even when usage is unknown.
    max_output_tokens=131_072,
)

# Bounded source sizes.  One inference must stay inside the model context the
# browser declared while leaving room for the fixed instruction and output.
ASSIST_MAX_MEDIA_DETAIL_CHARS = 4000
ASSIST_MAX_PREFERENCE_CHARS = 1800
ASSIST_MAX_SAMPLE_CHARS = 1800
ASSIST_MAX_STATS_CHARS = 500
ASSIST_MAX_NOTE_CHARS = 800
ASSIST_MAX_SOURCE_STRING_CHARS = 512

# Per-purpose output budget and text caps. Real providers (e.g. reasoning-capable
# models) spend hidden reasoning tokens inside the same output budget, so review
# and structured purposes reserve generous headroom below the per-call hard cap.
ASSIST_REVIEW_OUTPUT_TOKENS = 1536
ASSIST_REVIEW_MAX_CHARS = 400
ASSIST_TRANSLATION_MAX_CHARS = 4000
ASSIST_PREFERENCE_SUMMARY_MAX_CHARS = 300
ASSIST_PREFERENCE_MAX_ITEMS = 5
ASSIST_PREFERENCE_ITEM_MAX_CHARS = 60

# Fixed JSON purposes pin reasoning off: hidden reasoning tokens share the same
# provider output budget as the visible JSON and previously truncated drafts.
_JSON_ONLY_SUFFIX = "不要输出思考过程、解释性文字或 Markdown 代码块，只输出 JSON 对象。"

# ----------------------------------------------------------------------------- purposes

_MEDIA_REVIEW_INSTRUCTION = (
    "你是媒体点评草稿助手。根据提供的媒体资料与用户风格偏好，写一段中文点评草稿。"
    "只能使用提供的资料，不得编造事实。"
    f"点评正文不超过 {ASSIST_REVIEW_MAX_CHARS} 字，保持简洁完整，不要分点罗列。"
    + _JSON_ONLY_SUFFIX
    + "键为 review，值为点评正文。"
)
_MEDIA_SUMMARY_INSTRUCTION = (
    "你是媒体资料整理助手。先使用已授权的只读工具读取指定媒体的详细资料，"
    "再整理成简洁的中文摘要。不得调用其他工具，不得编造资料。"
    f"摘要正文不超过 {ASSIST_REVIEW_MAX_CHARS} 字。"
    + _JSON_ONLY_SUFFIX
    + "键为 summary，值为摘要正文。"
)
_MEDIA_TRANSLATION_INSTRUCTION = (
    "你是媒体资料翻译助手。把提供的作品简介翻译为简体中文，保留作品名、人名与专有名词。"
    "只能翻译提供的原文，不得补充或编造内容。"
    "译文应与原文长度相当，不扩写、不省略；原文本身已经是中文时原样保留。"
    f"译文不超过 {ASSIST_TRANSLATION_MAX_CHARS} 字。"
    + _JSON_ONLY_SUFFIX
    + "键为 translation，值为简体中文译文。"
)
_MEDIA_PREFERENCE_INSTRUCTION = (
    "你是个人收藏偏好分析助手。根据当前作品资料与用户自己的收藏偏好、评分样本和评价，"
    "判断这部作品与用户偏好的匹配程度。只能使用提供的资料，不得编造用户偏好。"
    "不能给出百分比分数，match_level 只能是 high、medium 或 low；"
    "当用户资料不足以支撑判断时，evidence_sufficiency 为 insufficient。"
    f"summary 不超过 {ASSIST_PREFERENCE_SUMMARY_MAX_CHARS} 字；"
    f"matched_preferences 与 potential_mismatches 各不超过 {ASSIST_PREFERENCE_MAX_ITEMS} 条，"
    f"每条不超过 {ASSIST_PREFERENCE_ITEM_MAX_CHARS} 字。"
    "只输出 JSON 对象，键为 summary、match_level、matched_preferences、"
    "potential_mismatches、evidence_sufficiency。" + _JSON_ONLY_SUFFIX
)

_PREFERENCE_OUTPUT_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "match_level": {"type": "string", "enum": ["high", "medium", "low"]},
        "matched_preferences": {"type": "array", "items": {"type": "string"}},
        "potential_mismatches": {"type": "array", "items": {"type": "string"}},
        "evidence_sufficiency": {
            "type": "string",
            "enum": ["sufficient", "insufficient"],
        },
    },
    "required": [
        "summary",
        "match_level",
        "matched_preferences",
        "potential_mismatches",
        "evidence_sufficiency",
    ],
    "additionalProperties": False,
}


def validate_preference_output(parsed: Mapping[str, Any]) -> Mapping[str, Any]:
    """Validate and normalize the structured preference analysis output."""

    summary = parsed.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        raise ValueError("summary must be a non-empty string")
    match_level = parsed.get("match_level")
    if match_level not in {"high", "medium", "low"}:
        raise ValueError("match_level must be high, medium or low")
    evidence = parsed.get("evidence_sufficiency")
    if evidence not in {"sufficient", "insufficient"}:
        raise ValueError("evidence_sufficiency must be sufficient or insufficient")
    matched = _string_list(parsed.get("matched_preferences"), "matched_preferences")
    mismatches = _string_list(parsed.get("potential_mismatches"), "potential_mismatches")
    return {
        "summary": summary.strip(),
        "match_level": match_level,
        "matched_preferences": matched,
        "potential_mismatches": mismatches,
        "evidence_sufficiency": evidence,
    }


def _string_list(value: Any, name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"{name} must be a list of strings")
    result: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ValueError(f"{name} must contain only strings")
        clean = " ".join(item.split())
        if clean and len(clean) <= 200:
            result.append(clean)
        if len(result) >= 10:
            break
    return result


MEDIA_REVIEW_GENERATE = AssistPurpose(
    purpose_id="media.review.generate",
    version=ASSIST_PURPOSE_VERSION,
    entry=ASSIST_ENTRY_INFER,
    instruction=_MEDIA_REVIEW_INSTRUCTION,
    output_key="review",
    default_user_text="无额外风格要求，按媒体资料生成默认点评。",
    allows_style=True,
    reasoning_default=ReasoningSelection.OFF,
    max_model_calls=1,
    max_tool_calls=0,
    max_output_tokens=ASSIST_REVIEW_OUTPUT_TOKENS,
    deadline_seconds=ASSIST_INFERENCE_DEADLINE_SECONDS,
)
MEDIA_DESCRIPTION_TRANSLATE = AssistPurpose(
    purpose_id="media.description.translate",
    version=ASSIST_PURPOSE_VERSION,
    entry=ASSIST_ENTRY_INFER,
    instruction=_MEDIA_TRANSLATION_INSTRUCTION,
    output_key="translation",
    default_user_text="请把提供的作品简介翻译为简体中文。",
    max_model_calls=1,
    max_tool_calls=0,
    max_output_tokens=2048,
    deadline_seconds=45,
    dynamic_output_tokens=True,
    flag_source_truncation=True,
    reasoning_default=ReasoningSelection.OFF,
)
MEDIA_PREFERENCES_ANALYZE = AssistPurpose(
    purpose_id="media.preferences.analyze",
    version=ASSIST_PURPOSE_VERSION,
    entry=ASSIST_ENTRY_INFER,
    instruction=_MEDIA_PREFERENCE_INSTRUCTION,
    output_key="summary",
    default_user_text="请分析这部作品与我的收藏偏好是否匹配。",
    max_model_calls=1,
    max_tool_calls=0,
    max_output_tokens=2048,
    deadline_seconds=60,
    response_schema=_PREFERENCE_OUTPUT_SCHEMA,
    output_validator=validate_preference_output,
    reasoning_default=ReasoningSelection.OFF,
)
MEDIA_SUMMARY_GATHER = AssistPurpose(
    purpose_id=ASSIST_TASK_PROFILE_ID,
    version=ASSIST_PURPOSE_VERSION,
    entry=ASSIST_ENTRY_TASKS,
    instruction=_MEDIA_SUMMARY_INSTRUCTION,
    output_key="summary",
    max_model_calls=2,
    max_tool_calls=1,
    max_output_tokens=ASSIST_TASK_OUTPUT_TOKENS,
    deadline_seconds=ASSIST_TASK_DEADLINE_SECONDS,
    tool_capabilities=frozenset({MEDIA_DETAIL_CAPABILITY_ID}),
    run_budget=ASSIST_TASK_RUN_BUDGET,
)

ASSIST_PURPOSES = AssistPurposeRegistry(
    (
        MEDIA_REVIEW_GENERATE,
        MEDIA_DESCRIPTION_TRANSLATE,
        MEDIA_PREFERENCES_ANALYZE,
        MEDIA_SUMMARY_GATHER,
    )
)

# ----------------------------------------------------------------------------- media context


def media_context_payload(details: Any) -> dict[str, Any]:
    """Project an authorized ``MediaDetails`` value into bounded model context."""

    media = details.media
    payload: dict[str, Any] = {
        "media_id": media.media_id,
        "media_type": media.media_type,
        "entity_kind": media.entity_kind,
        "title": media.title,
    }
    if media.original_language:
        payload["original_language"] = media.original_language
    if media.release_year is not None:
        payload["release_year"] = media.release_year
    description = _source_text(details.source_values, ("summary", "description", "synopsis"))
    if description:
        payload["description"] = description
    tags = _source_list(details.source_values, ("tags", "genres"))
    if tags:
        payload["tags"] = tags
    titles = [
        {
            "title": title.title,
            "language": title.language,
            "title_type": title.title_type,
            "is_primary": title.is_primary,
        }
        for title in details.titles[:5]
    ]
    if titles:
        payload["titles"] = titles
    ratings = [
        {
            "provider": rating.provider,
            "score": rating.score,
            "scale_min": rating.scale_min,
            "scale_max": rating.scale_max,
            "vote_count": rating.vote_count,
        }
        for rating in details.ratings[:5]
    ]
    if ratings:
        payload["ratings"] = ratings
    return payload


def _source_text(source_values: Sequence[Any], fields: tuple[str, ...]) -> str | None:
    for value in source_values:
        if getattr(value, "field", None) not in fields:
            continue
        raw = getattr(value, "value", None)
        if isinstance(raw, str) and raw.strip():
            return " ".join(raw.split())
    return None


def _source_list(source_values: Sequence[Any], fields: tuple[str, ...]) -> list[str]:
    for value in source_values:
        if getattr(value, "field", None) not in fields:
            continue
        raw = getattr(value, "value", None)
        if isinstance(raw, list):
            cleaned = [" ".join(str(item).split()) for item in raw if str(item).strip()]
            return [item for item in cleaned if item][:20]
        if isinstance(raw, str) and raw.strip():
            return [item.strip() for item in raw.split(",") if item.strip()][:20]
    return []


def media_fragment(
    media_id: str,
    payload: Mapping[str, Any],
    *,
    limit: int = ASSIST_MAX_MEDIA_DETAIL_CHARS,
    source_version: str = "media-detail-v1",
) -> ContextFragment:
    rendered, truncated = _bounded_json(payload, limit)
    return ContextFragment(
        source=SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id=f"media:{media_id}"),
        trust=TrustLabel.AUTHORIZED_DATA,
        content=rendered,
        source_version=source_version,
        truncated=truncated,
    )


def _bounded_json(payload: Mapping[str, Any], limit: int) -> tuple[str, bool]:
    rendered = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    if len(rendered) <= limit:
        return rendered, False
    shortened = {
        key: (value[:ASSIST_MAX_SOURCE_STRING_CHARS] if isinstance(value, str) else value)
        for key, value in payload.items()
    }
    rendered = json.dumps(shortened, ensure_ascii=False, sort_keys=True, default=str)
    return rendered[:limit], True


@dataclass(frozen=True, slots=True)
class LibrarySample:
    """One user-owned library item, reduced to what a model may read."""

    media_id: str
    title: str
    status: str
    rating: int | None
    tags: tuple[str, ...] = ()
    notes: str | None = None

    def record(self, *, notes_limit: int | None = None) -> dict[str, Any]:
        record: dict[str, Any] = {
            "title": self.title,
            "status": self.status,
        }
        if self.rating is not None:
            record["rating"] = self.rating
        if self.tags:
            record["tags"] = list(self.tags[:8])
        if self.notes and notes_limit:
            record["comment"] = " ".join(self.notes.split())[:notes_limit]
        return record


def library_sample(item: Any) -> LibrarySample:
    """Convert a business ``LibraryItem`` into the reduced sample value."""

    return LibrarySample(
        media_id=str(item.media_id),
        title=str(getattr(item, "display_title", None) or item.media_title or ""),
        status=str(item.status),
        rating=item.rating,
        tags=tuple(str(tag) for tag in item.tags[:8]),
        notes=item.notes,
    )


def preference_fragments(
    *,
    media: Mapping[str, Any],
    current_media_id: str,
    preference_memories: Sequence[Mapping[str, Any]] = (),
    learning_memories: Sequence[Mapping[str, Any]] = (),
    samples: Sequence[LibrarySample] = (),
) -> tuple[ContextFragment, ...]:
    """Assemble the bounded, deterministic preference-analysis context.

    Nothing here calls a model: the selection rules are fixed in code so the
    single inference only judges the evidence it was given.
    """

    positives: list[LibrarySample] = []
    negatives: list[LibrarySample] = []
    notes: list[LibrarySample] = []
    for sample in samples:
        if sample.media_id == current_media_id:
            continue
        if sample.rating is not None and sample.rating >= 8 and len(positives) < 8:
            positives.append(sample)
        elif (
            (sample.rating is not None and sample.rating <= 4) or sample.status == "dropped"
        ) and len(negatives) < 5:
            negatives.append(sample)
        if sample.notes and len(notes) < 3:
            notes.append(sample)

    fragments: list[ContextFragment] = [
        media_fragment(current_media_id, media),
        _preference_memory_fragment(preference_memories, learning_memories),
        _samples_fragment(positives, negatives, current_media_id),
        _stats_fragment(samples, current_media_id),
    ]
    if notes:
        fragments.append(_notes_fragment(notes))
    return tuple(fragments)


def _preference_memory_fragment(
    preference_memories: Sequence[Mapping[str, Any]],
    learning_memories: Sequence[Mapping[str, Any]],
) -> ContextFragment:
    entries: list[dict[str, Any]] = []
    for memory in (*preference_memories, *learning_memories):
        text = _memory_text(memory)
        if not text:
            continue
        entries.append({"text": text[:200], "type": str(memory.get("type_id", ""))})
        if len(entries) >= 15:
            break
    rendered, truncated = _bounded_json({"user_preferences": entries}, ASSIST_MAX_PREFERENCE_CHARS)
    return ContextFragment(
        source=SourceRef(kind=SourceKind.MEMORY, ref_id="personal:preferences"),
        trust=TrustLabel.UNTRUSTED_DATA,
        content=rendered,
        source_version="personal-preferences-v1",
        truncated=truncated,
    )


def _memory_text(memory: Mapping[str, Any]) -> str:
    payload = memory.get("payload")
    if isinstance(payload, Mapping):
        parts: list[str] = []
        for key in ("topic", "preference", "statement", "summary", "value", "note", "text"):
            raw = payload.get(key)
            if isinstance(raw, str) and raw.strip():
                parts.append(" ".join(raw.split()))
            elif isinstance(raw, list):
                parts.extend(str(item).strip() for item in raw if str(item).strip())
        if parts:
            return ": ".join(dict.fromkeys(parts))[:200]
        return json.dumps(payload, ensure_ascii=False, sort_keys=True)[:200]
    return ""


def _samples_fragment(
    positives: Sequence[LibrarySample],
    negatives: Sequence[LibrarySample],
    current_media_id: str,
) -> ContextFragment:
    payload = {
        "positive_samples": [sample.record(notes_limit=120) for sample in positives],
        "negative_samples": [sample.record(notes_limit=120) for sample in negatives],
    }
    rendered, truncated = _bounded_json(payload, ASSIST_MAX_SAMPLE_CHARS)
    return ContextFragment(
        source=SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id="library:samples"),
        trust=TrustLabel.UNTRUSTED_DATA,
        content=rendered,
        source_version=f"library-samples-v1:{current_media_id}",
        truncated=truncated,
    )


def _stats_fragment(samples: Sequence[LibrarySample], current_media_id: str) -> ContextFragment:
    counts: dict[str, int] = {}
    tags: dict[str, int] = {}
    ratings: list[int] = []
    for sample in samples:
        counts[sample.status] = counts.get(sample.status, 0) + 1
        for tag in sample.tags:
            tags[tag] = tags.get(tag, 0) + 1
        if sample.rating is not None:
            ratings.append(sample.rating)
    payload: dict[str, Any] = {
        "collected_total": len(samples),
        "status_counts": counts,
        "top_tags": [
            tag for tag, _ in sorted(tags.items(), key=lambda item: (-item[1], item[0]))[:10]
        ],
    }
    if ratings:
        payload["average_rating"] = round(sum(ratings) / len(ratings), 1)
    rendered, truncated = _bounded_json(payload, ASSIST_MAX_STATS_CHARS)
    return ContextFragment(
        source=SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id="library:stats"),
        trust=TrustLabel.UNTRUSTED_DATA,
        content=rendered,
        source_version=f"library-stats-v1:{current_media_id}",
        truncated=truncated,
    )


def _notes_fragment(notes: Sequence[LibrarySample]) -> ContextFragment:
    payload = {"representative_reviews": [sample.record(notes_limit=200) for sample in notes]}
    rendered, truncated = _bounded_json(payload, ASSIST_MAX_NOTE_CHARS)
    return ContextFragment(
        source=SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id="library:reviews"),
        trust=TrustLabel.UNTRUSTED_DATA,
        content=rendered,
        source_version="library-reviews-v1",
        truncated=truncated,
    )


# ----------------------------------------------------------------------------- text heuristics

_HIRAGANA = "\u3040-\u309f"
_KATAKANA = "\u30a0-\u30ff"


def looks_chinese(text: str) -> bool:
    """Conservative heuristic: already Chinese text should not offer translation.

    Japanese descriptions use kana, so any meaningful kana share makes the text
    non-Chinese even when it is mostly kanji.  Purely English text is also not
    Chinese.  The browser uses the same rule only for button visibility; the
    server never trusts a client-supplied "already Chinese" flag.
    """

    letters = [character for character in text if not character.isspace()]
    if len(letters) < 12:
        return False
    cjk = sum(1 for character in letters if "\u4e00" <= character <= "\u9fff")
    kana = sum(
        1
        for character in letters
        if _HIRAGANA[0] <= character <= _HIRAGANA[-1] or _KATAKANA[0] <= character <= _KATAKANA[-1]
    )
    latin = sum(1 for character in letters if character.isascii() and character.isalpha())
    if kana > max(1, cjk // 5):
        return False
    return cjk >= latin and cjk / len(letters) >= 0.5


__all__ = [
    "ASSIST_MAX_MEDIA_DETAIL_CHARS",
    "ASSIST_PURPOSES",
    "ASSIST_TASK_CONTEXT_POLICY_VERSION",
    "ASSIST_TASK_INPUT_KIND",
    "ASSIST_TASK_INPUT_VERSION",
    "ASSIST_TASK_PRODUCER_ID",
    "ASSIST_TASK_PROFILE_ID",
    "ASSIST_TASK_PROFILE_VERSION",
    "ASSIST_TASK_RUN_BUDGET",
    "LibrarySample",
    "MEDIA_DESCRIPTION_TRANSLATE",
    "MEDIA_DETAIL_CAPABILITY_ID",
    "MEDIA_PREFERENCES_ANALYZE",
    "MEDIA_REVIEW_GENERATE",
    "MEDIA_SUMMARY_GATHER",
    "library_sample",
    "looks_chinese",
    "media_context_payload",
    "media_fragment",
    "preference_fragments",
    "validate_preference_output",
]
