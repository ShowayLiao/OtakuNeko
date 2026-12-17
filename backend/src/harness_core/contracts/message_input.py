"""结构化用户输入契约 v1：正文 + 有序业务引用 + 逐条评论。

本模块只冻结“用户选择了什么”的语义信封，不解析业务对象、不产生权限：

- 正文（``text``）与引用（``references``）都不能单独授予身份、权限或审批；
- ``display`` 展示快照由服务端在发送时生成并持久化，不属于客户端可控字段；
- 引用目标（media_id / message_id / attachment_id 等）只是稳定标识，
  应用层必须按当前 actor/subject/tenant 重新授权后才能解析出内容；
- 空 ``references`` 与缺省 ``references`` 规范化成完全相同的请求，
  这样旧版纯文本客户端继续保持字节级一致的幂等指纹。

字符串长度以 Unicode 码点计数；引用 payload 上限以 canonical JSON 计。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - import cycle guard
    from .context import MessageContentPart

from .codec import (
    ContractValidationError,
    payload_size,
    reject_unknown_fields,
    require_int,
    require_mapping,
    require_non_empty_str,
    require_optional_str,
    require_sequence,
    require_str,
)

MAX_REFERENCES = 16
MAX_REFERENCE_ID_LENGTH = 64
MAX_REFERENCE_TOKEN_LENGTH = 200
MAX_ANNOTATION_CODE_POINTS = 1024
MAX_SELECTION_CODE_POINTS = 2048
MAX_UI_SELECTION_VALUES = 20
MAX_REFERENCE_PAYLOAD_BYTES = 65_536


class ReferenceType(StrEnum):
    MEDIA = "media"
    QUOTE = "quote"
    IMAGE = "image"
    FILE = "file"
    UI_SELECTION = "ui_selection"


MEDIA_REFERENCE_TYPES: frozenset[ReferenceType] = frozenset({ReferenceType.MEDIA})
QUOTE_REFERENCE_TYPES: frozenset[ReferenceType] = frozenset({ReferenceType.QUOTE})
ATTACHMENT_REFERENCE_TYPES: frozenset[ReferenceType] = frozenset(
    {ReferenceType.IMAGE, ReferenceType.FILE}
)
UI_SELECTION_REFERENCE_TYPES: frozenset[ReferenceType] = frozenset({ReferenceType.UI_SELECTION})


class MediaTargetKind(StrEnum):
    LOCAL = "local"
    EXTERNAL = "external"


def _require_bounded_token(value: Any, label: str) -> str:
    token = require_non_empty_str(value, label)
    if len(token) > MAX_REFERENCE_TOKEN_LENGTH:
        raise ContractValidationError(f"{label} is longer than {MAX_REFERENCE_TOKEN_LENGTH}")
    return token


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalMediaTarget:
    """本地目录中的稳定媒体标识（服务端解析并复验读权限）。"""

    media_id: str

    def __post_init__(self) -> None:
        _require_bounded_token(self.media_id, "reference target media_id")

    def to_dict(self) -> dict[str, Any]:
        return {"kind": MediaTargetKind.LOCAL.value, "media_id": self.media_id}


@dataclass(frozen=True, slots=True, kw_only=True)
class ExternalMediaTarget:
    """外部来源三元组；只读引用，不做远端写操作。"""

    provider: str
    entity_type: str
    external_id: str

    def __post_init__(self) -> None:
        _require_bounded_token(self.provider, "reference target provider")
        _require_bounded_token(self.entity_type, "reference target entity_type")
        _require_bounded_token(self.external_id, "reference target external_id")

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": MediaTargetKind.EXTERNAL.value,
            "provider": self.provider,
            "entity_type": self.entity_type,
            "external_id": self.external_id,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class QuoteTarget:
    """已持久化消息上的文字选区。

    ``start``/``end`` 是相对原文的 Unicode 码点半开区间 ``[start, end)``；
    ``selected_text`` 是客户端快照，服务端用它核对服务端重新切片的结果。
    ``message_id`` 是稳定 Transcript entry_id，``revision_id`` 对应消息版本
    （首版即 Transcript ``source_version``）。
    """

    message_id: str
    revision_id: str
    selected_text: str
    start: int
    end: int

    def __post_init__(self) -> None:
        _require_bounded_token(self.message_id, "reference target message_id")
        _require_bounded_token(self.revision_id, "reference target revision_id")
        if not isinstance(self.selected_text, str) or not self.selected_text:
            raise ContractValidationError("selected_text must be a non-empty string")
        start = require_int(self.start, "selection start", minimum=0)
        end = require_int(self.end, "selection end", minimum=0)
        if end <= start:
            raise ContractValidationError("selection range must be non-empty")
        if end - start > MAX_SELECTION_CODE_POINTS:
            raise ContractValidationError(
                f"selection range is longer than {MAX_SELECTION_CODE_POINTS} code points"
            )
        if len(self.selected_text) != end - start:
            raise ContractValidationError("selected_text length does not match the selection range")

    def to_dict(self) -> dict[str, Any]:
        return {
            "message_id": self.message_id,
            "revision_id": self.revision_id,
            "selected_text": self.selected_text,
            "range": {"start": self.start, "end": self.end},
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class AttachmentTarget:
    """受管上传附件标识；附件本身由服务端创建并校验归属与状态。"""

    attachment_id: str

    def __post_init__(self) -> None:
        _require_bounded_token(self.attachment_id, "reference target attachment_id")

    def to_dict(self) -> dict[str, Any]:
        return {"attachment_id": self.attachment_id}


@dataclass(frozen=True, slots=True, kw_only=True)
class UiSelectionTarget:
    """已提交 assistant 交互卡片上的选择快照。

    这里只冻结“用户点了哪张卡片的哪个控件、选了哪些值”的结构信封：
    ``message_id`` 是稳定 Transcript entry_id，``revision_id`` 必须等于该条目的
    ``source_version``；``block_index`` 只统计按 GenUI 协议解析且校验通过的块；
    控件/选项/日期/上限由应用层按已提交正文重新解析授权后才生成展示快照。
    """

    message_id: str
    revision_id: str
    block_index: int
    control_id: str
    values: tuple[str, ...]

    def __post_init__(self) -> None:
        _require_bounded_token(self.message_id, "reference target message_id")
        _require_bounded_token(self.revision_id, "reference target revision_id")
        require_int(self.block_index, "reference target block_index", minimum=0)
        _require_bounded_token(self.control_id, "reference target control_id")
        raw_values = (
            self.values
            if isinstance(self.values, tuple)
            else require_sequence(self.values, "reference target values")
        )
        if not raw_values:
            raise ContractValidationError("ui_selection values must not be empty")
        if len(raw_values) > MAX_UI_SELECTION_VALUES:
            raise ContractValidationError(
                f"ui_selection values exceeds {MAX_UI_SELECTION_VALUES} items"
            )
        values = tuple(
            _require_bounded_token(value, "reference target value") for value in raw_values
        )
        if len(set(values)) != len(values):
            raise ContractValidationError("ui_selection values must be unique")
        object.__setattr__(self, "values", values)

    def to_dict(self) -> dict[str, Any]:
        return {
            "message_id": self.message_id,
            "revision_id": self.revision_id,
            "block_index": self.block_index,
            "control_id": self.control_id,
            "values": list(self.values),
        }


ReferenceTarget = (
    LocalMediaTarget | ExternalMediaTarget | QuoteTarget | AttachmentTarget | UiSelectionTarget
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ReferenceItem:
    """单条引用：稳定 id + 类型 + 目标 + 可选评论。

    同一业务对象可在一条消息里出现多次，每次实例的 ``id`` 与 ``annotation``
    独立；数组顺序保留用户排序。
    """

    id: str
    type: ReferenceType
    target: ReferenceTarget
    annotation: str | None = None

    def __post_init__(self) -> None:
        reference_id = require_non_empty_str(self.id, "reference id")
        if len(reference_id) > MAX_REFERENCE_ID_LENGTH:
            raise ContractValidationError(f"reference id is longer than {MAX_REFERENCE_ID_LENGTH}")
        if not isinstance(self.type, ReferenceType):
            raise ContractValidationError("reference type must be a ReferenceType")
        if self.type in MEDIA_REFERENCE_TYPES:
            if not isinstance(self.target, (LocalMediaTarget, ExternalMediaTarget)):
                raise ContractValidationError("media reference requires a media target")
        elif self.type in QUOTE_REFERENCE_TYPES:
            if not isinstance(self.target, QuoteTarget):
                raise ContractValidationError("quote reference requires a quote target")
        elif self.type in UI_SELECTION_REFERENCE_TYPES:
            if not isinstance(self.target, UiSelectionTarget):
                raise ContractValidationError(
                    "ui_selection reference requires a ui_selection target"
                )
        elif not isinstance(self.target, AttachmentTarget):
            raise ContractValidationError(
                f"{self.type.value} reference requires an attachment target"
            )
        if self.annotation is not None:
            annotation = require_non_empty_str(self.annotation, "reference annotation")
            if len(annotation) > MAX_ANNOTATION_CODE_POINTS:
                raise ContractValidationError(
                    f"reference annotation is longer than {MAX_ANNOTATION_CODE_POINTS} code points"
                )

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "type": self.type.value,
            "target": self.target.to_dict(),
        }
        if self.annotation is not None:
            data["annotation"] = self.annotation
        return data


def reference_item_from_dict(data: Any) -> ReferenceItem:
    values = require_mapping(data, "reference")
    reject_unknown_fields(values, {"id", "type", "target", "annotation"})
    raw_type = require_non_empty_str(values.get("type"), "reference type")
    try:
        reference_type = ReferenceType(raw_type)
    except ValueError:
        raise ContractValidationError(f"unknown reference type: {raw_type}") from None
    return ReferenceItem(
        id=require_non_empty_str(values.get("id"), "reference id"),
        type=reference_type,
        target=_reference_target_from_dict(reference_type, values.get("target")),
        annotation=require_optional_str(values.get("annotation"), "reference annotation"),
    )


def _reference_target_from_dict(reference_type: ReferenceType, data: Any) -> ReferenceTarget:
    values = require_mapping(data, "reference target")
    if reference_type in MEDIA_REFERENCE_TYPES:
        kind = values.get("kind")
        if kind == MediaTargetKind.LOCAL.value:
            reject_unknown_fields(values, {"kind", "media_id"})
            return LocalMediaTarget(
                media_id=require_non_empty_str(values.get("media_id"), "local media_id")
            )
        if kind == MediaTargetKind.EXTERNAL.value:
            reject_unknown_fields(values, {"kind", "provider", "entity_type", "external_id"})
            return ExternalMediaTarget(
                provider=require_non_empty_str(values.get("provider"), "external provider"),
                entity_type=require_non_empty_str(
                    values.get("entity_type"), "external entity_type"
                ),
                external_id=require_non_empty_str(values.get("external_id"), "external id"),
            )
        raise ContractValidationError("media reference target kind must be local or external")
    if reference_type in QUOTE_REFERENCE_TYPES:
        reject_unknown_fields(values, {"message_id", "revision_id", "selected_text", "range"})
        raw_range = require_mapping(values.get("range"), "reference selection range")
        reject_unknown_fields(raw_range, {"start", "end"})
        return QuoteTarget(
            message_id=require_non_empty_str(values.get("message_id"), "quote message_id"),
            revision_id=require_non_empty_str(values.get("revision_id"), "quote revision_id"),
            selected_text=require_str(values.get("selected_text"), "quote selected_text"),
            start=require_int(raw_range.get("start"), "range start", minimum=0),
            end=require_int(raw_range.get("end"), "range end", minimum=0),
        )
    if reference_type in UI_SELECTION_REFERENCE_TYPES:
        reject_unknown_fields(
            values, {"message_id", "revision_id", "block_index", "control_id", "values"}
        )
        raw_values = require_sequence(values.get("values"), "ui_selection values")
        return UiSelectionTarget(
            message_id=require_non_empty_str(values.get("message_id"), "ui_selection message_id"),
            revision_id=require_non_empty_str(
                values.get("revision_id"), "ui_selection revision_id"
            ),
            block_index=require_int(
                values.get("block_index"), "ui_selection block_index", minimum=0
            ),
            control_id=require_non_empty_str(values.get("control_id"), "ui_selection control_id"),
            values=tuple(
                require_non_empty_str(value, "ui_selection value") for value in raw_values
            ),
        )
    reject_unknown_fields(values, {"attachment_id"})
    return AttachmentTarget(
        attachment_id=require_non_empty_str(values.get("attachment_id"), "attachment_id")
    )


def normalize_reference_items(value: Any) -> tuple[ReferenceItem, ...]:
    """校验并规范化引用列表：空列表等同于缺省，id 必须唯一，总量有界。"""

    if value is None:
        return ()
    items = value if isinstance(value, tuple) else require_sequence(value, "input.references")
    if len(items) > MAX_REFERENCES:
        raise ContractValidationError(f"input.references exceeds {MAX_REFERENCES} items")
    if not all(isinstance(item, ReferenceItem) for item in items):
        raise ContractValidationError("input.references must contain ReferenceItem values")
    ids = [item.id for item in items]
    if len(set(ids)) != len(ids):
        raise ContractValidationError("input.references ids must be unique")
    if items:
        serialized = [item.to_dict() for item in items]
        if payload_size(serialized) > MAX_REFERENCE_PAYLOAD_BYTES:
            raise ContractValidationError("input.references payload exceeds the serialized limit")
    return tuple(items)


def reference_items_to_dict(items: Iterable[ReferenceItem]) -> list[dict[str, Any]]:
    return [item.to_dict() for item in items]


REFERENCE_ONLY_INPUT_TEXT = (
    "(The user provided references without a message body; use the referenced material below.)"
)
"""Deterministic placeholder for a reference-only message.

The placeholder is model-facing only. It never becomes the committed user text in
the Session Transcript, so history keeps the real (empty) body.
"""


@dataclass(frozen=True, slots=True, kw_only=True)
class InputReferenceProjection:
    """Application-resolved text for one input reference, for one model call.

    Core never resolves a reference target itself: the Session application verifies
    authorization and source versions and passes this projection for the Run's
    current input. The same reference can project different text only if the
    application re-authorized it, so this is deliberately not part of the
    persisted ``RunRequest`` fingerprint.
    """

    reference_id: str
    type: ReferenceType
    text: str
    title: str | None = None
    parts: tuple[MessageContentPart, ...] = ()
    """Additional current-input parts this reference contributes (images/documents).

    Only attachment references (``image``/``file``) may contribute parts; the
    bytes stay with the managed attachment store, the model adapter resolves
    them at call time.
    """

    def __post_init__(self) -> None:
        from .context import parse_message_parts

        reference_id = require_non_empty_str(self.reference_id, "reference projection id")
        if len(reference_id) > MAX_REFERENCE_ID_LENGTH:
            raise ContractValidationError("reference projection id is too long")
        if not isinstance(self.type, ReferenceType):
            raise ContractValidationError("reference projection type must be a ReferenceType")
        require_non_empty_str(self.text, "reference projection text")
        if self.title is not None:
            require_non_empty_str(self.title, "reference projection title")
        parts = parse_message_parts(self.parts)
        if parts and self.type not in ATTACHMENT_REFERENCE_TYPES:
            raise ContractValidationError("only attachment references may project message parts")
        object.__setattr__(self, "parts", parts)

    def to_dict(self) -> dict[str, Any]:
        from .context import message_parts_to_dict

        data: dict[str, Any] = {
            "reference_id": self.reference_id,
            "type": self.type.value,
            "text": self.text,
        }
        if self.title is not None:
            data["title"] = self.title
        if self.parts:
            data["parts"] = message_parts_to_dict(self.parts)
        return data


__all__ = [
    "ATTACHMENT_REFERENCE_TYPES",
    "AttachmentTarget",
    "ExternalMediaTarget",
    "InputReferenceProjection",
    "LocalMediaTarget",
    "MAX_ANNOTATION_CODE_POINTS",
    "MAX_REFERENCES",
    "MAX_REFERENCE_ID_LENGTH",
    "MAX_REFERENCE_PAYLOAD_BYTES",
    "MAX_REFERENCE_TOKEN_LENGTH",
    "MAX_SELECTION_CODE_POINTS",
    "MAX_UI_SELECTION_VALUES",
    "MEDIA_REFERENCE_TYPES",
    "MediaTargetKind",
    "QUOTE_REFERENCE_TYPES",
    "QuoteTarget",
    "ReferenceItem",
    "ReferenceTarget",
    "ReferenceType",
    "UI_SELECTION_REFERENCE_TYPES",
    "UiSelectionTarget",
    "normalize_reference_items",
    "reference_item_from_dict",
    "reference_items_to_dict",
]
