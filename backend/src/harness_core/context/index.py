"""Ctx-P5：确定性压缩的占位文本与原文索引推导（纯函数）。

本模块不读取 Runtime 状态、不调用模型；它只把“被替代的 ContextBlock”转换为
占位文本与 ``ContextOriginalIndexEntry``，供 ContextBuilder 在预算压力下复用。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence

from harness_core.contracts.context import ContextBlock
from harness_core.contracts.context_index import ContextOriginalIndexEntry

SNIP_POLICY_VERSION = "snip-v1"
COLLAPSE_POLICY_VERSION = "collapse-v1"
COLLAPSE_MAX_EXCERPT_CHARS = 120
_MAX_COMPRESSED_REF_CHARS = 128
_RESERVED_ALIAS_SHAPE = re.compile(r"^[he]:[0-9a-f]{64}$")
_EXCERPT_STEPS = (COLLAPSE_MAX_EXCERPT_CHARS, 80, 48, 24, 8, 0)


def _digest(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def snip_compressed_ref(original_ref: str) -> str:
    """Return a deterministic bounded ref for one snipped source.

    Short source refs remain readable (snip-v1:<ref>); refs that would push
    the derived identifier past the index contract's 128-character bound use
    a stable digest alias. The full original ref stays in original_refs.
    """

    direct = f"{SNIP_POLICY_VERSION}:{original_ref}"
    if len(direct) <= _MAX_COMPRESSED_REF_CHARS and not _RESERVED_ALIAS_SHAPE.match(original_ref):
        return direct
    if len(direct) <= _MAX_COMPRESSED_REF_CHARS:
        # A caller is allowed to use a ref that happens to look like one of our
        # digest aliases. Escape it into a separate namespace so a direct short
        # ref can never collide with a generated long-ref alias.
        return f"{SNIP_POLICY_VERSION}:e:{_digest(original_ref)}"
    return f"{SNIP_POLICY_VERSION}:h:{_digest(original_ref)}"


def snip_placeholder(original_ref: str, original_content: str) -> str:
    """One-line placeholder replacing visible text without losing traceability."""

    return (
        f"[context elided by {SNIP_POLICY_VERSION}; original_ref={original_ref}; "
        f"original_chars={len(original_content)}; digest={_digest(original_content)}]"
    )


def snip_entry(
    *,
    block: ContextBlock,
    original_content: str,
    session_id: str | None,
    run_id: str,
) -> ContextOriginalIndexEntry:
    """Index entry for a snip; the block keeps its original identity fields."""

    original_ref = block.source.ref_id
    return ContextOriginalIndexEntry(
        compressed_ref=snip_compressed_ref(original_ref),
        original_refs=(original_ref,),
        session_id=session_id,
        run_id=run_id,
        content_type=block.source.kind.value,
        strategy="snip",
        strategy_version=SNIP_POLICY_VERSION,
        chain_depth=0,
        coverage=f"component:{block.source.kind.value}:{block.role.value}",
        original_char_count=len(original_content),
    )


def _normalize_excerpt(content: str, limit: int) -> str:
    collapsed = " ".join(content.split())
    if len(collapsed) <= limit:
        return collapsed
    if limit <= 1:
        return "…"[:limit]
    return collapsed[: limit - 1].rstrip() + "…"


def collapse_content(
    originals: Sequence[tuple[str, str, str]],
) -> str | None:
    """Deterministic collapsed summary strictly smaller than covered originals.

    ``originals`` holds ``(ref_id, role, content)`` triples in expression order.
    When even the smallest excerpt form is not strictly smaller than the covered
    text the caller must skip collapsing instead of growing the projection.
    """

    if not originals:
        return None
    total_chars = sum(len(content) for _ref, _role, content in originals)
    for limit in _EXCERPT_STEPS:
        lines = [f"[context collapsed by {COLLAPSE_POLICY_VERSION}; entries={len(originals)}]"]
        for ref, role, content in originals:
            excerpt = json.dumps(_normalize_excerpt(content, limit), ensure_ascii=False)
            lines.append(f"- {ref} role={role} excerpt={excerpt}")
        text = "\n".join(lines)
        if len(text) < total_chars:
            return text
    return None


def collapse_compressed_ref(content: str) -> str:
    """``collapse:<digest>`` over the produced deterministic summary text."""

    return f"collapse:{_digest(content)}"


def collapse_entry(
    *,
    compressed_ref: str,
    originals: Sequence[ContextBlock],
    coverage: str,
    session_id: str | None,
    run_id: str,
) -> ContextOriginalIndexEntry:
    """Index entry for one L3 collapse covering every original block."""

    content_types = ".".join(sorted({block.source.kind.value for block in originals}))
    return ContextOriginalIndexEntry(
        compressed_ref=compressed_ref,
        original_refs=tuple(block.source.ref_id for block in originals),
        session_id=session_id,
        run_id=run_id,
        content_type=content_types,
        strategy="collapse",
        strategy_version=COLLAPSE_POLICY_VERSION,
        chain_depth=1,
        coverage=coverage,
        original_char_count=sum(len(block.content) for block in originals),
    )


__all__ = [
    "COLLAPSE_MAX_EXCERPT_CHARS",
    "COLLAPSE_POLICY_VERSION",
    "SNIP_POLICY_VERSION",
    "collapse_compressed_ref",
    "collapse_content",
    "collapse_entry",
    "snip_compressed_ref",
    "snip_entry",
    "snip_placeholder",
]
