"""结构化输入 ``ui_selection`` 引用契约测试（message_input + 序列化/限额）。"""

from __future__ import annotations

import json

import pytest

from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.message_input import (
    MAX_REFERENCE_PAYLOAD_BYTES,
    MAX_REFERENCES,
    MAX_SELECTION_CODE_POINTS,
    MAX_UI_SELECTION_VALUES,
    UI_SELECTION_REFERENCE_TYPES,
    InputReferenceProjection,
    ReferenceItem,
    ReferenceType,
    UiSelectionTarget,
    normalize_reference_items,
    reference_item_from_dict,
    reference_items_to_dict,
)

REVISION = "a" * 64


def _raw(**overrides: object) -> dict[str, object]:
    target: dict[str, object] = {
        "message_id": "run-1:assistant",
        "revision_id": REVISION,
        "block_index": 0,
        "control_id": "genre",
        "values": ["mystery", "scifi"],
    }
    payload: dict[str, object] = {"id": "ref-1", "type": "ui_selection", "target": target}
    payload.update(overrides)
    return payload


def test_ui_selection_round_trips_through_contract_serialization() -> None:
    item = reference_item_from_dict(_raw())
    assert item.type is ReferenceType.UI_SELECTION
    assert isinstance(item.target, UiSelectionTarget)
    assert item.target.values == ("mystery", "scifi")
    assert reference_items_to_dict([item]) == [_raw()]
    json.dumps(reference_items_to_dict([item]))
    restored = reference_item_from_dict(reference_items_to_dict([item])[0])
    assert restored == item


def test_ui_selection_belongs_to_dedicated_reference_scope() -> None:
    assert frozenset({ReferenceType.UI_SELECTION}) == UI_SELECTION_REFERENCE_TYPES
    assert UiSelectionTarget.__name__ == "UiSelectionTarget"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda target: target.update(values=[]),
        lambda target: target.update(values=["mystery"] * (MAX_UI_SELECTION_VALUES + 1)),
        lambda target: target.update(values=["mystery", "mystery"]),
        lambda target: target.update(block_index=-1),
        lambda target: target.update(block_index=True),
        lambda target: target.update(control_id=""),
        lambda target: target.update(revision_id=""),
        lambda target: target.pop("values"),
        lambda target: target.update(style="color:red"),
    ],
)
def test_ui_selection_target_validation(mutate: object) -> None:
    raw = _raw()
    mutate(raw["target"])  # type: ignore[operator]
    with pytest.raises(ContractValidationError):
        reference_item_from_dict(raw)


def test_unknown_top_level_fields_are_rejected() -> None:
    raw = _raw()
    raw["display"] = "偷渡显示文本"
    with pytest.raises(ContractValidationError):
        reference_item_from_dict(raw)
    with pytest.raises(ContractValidationError):
        reference_item_from_dict({**_raw(), "type": "ui_choice"})


def test_ui_selection_payload_obeys_global_reference_limits() -> None:
    items = [
        reference_item_from_dict(_raw(id=f"ref-{index}")) for index in range(MAX_REFERENCES + 1)
    ]
    with pytest.raises(ContractValidationError):
        normalize_reference_items(items)
    huge = _raw(id="ref-huge")
    huge["target"]["message_id"] = "m" * MAX_REFERENCE_PAYLOAD_BYTES
    with pytest.raises(ContractValidationError):
        reference_item_from_dict(huge)


def test_reference_item_rejects_mismatched_target() -> None:
    from harness_core.contracts.message_input import ExternalMediaTarget

    with pytest.raises(ContractValidationError):
        ReferenceItem(
            id="ref-1",
            type=ReferenceType.UI_SELECTION,
            target=ExternalMediaTarget(provider="p", entity_type="t", external_id="e"),
        )
    with pytest.raises(ContractValidationError):
        ReferenceItem(
            id="ref-1",
            type=ReferenceType.UI_SELECTION,
            target=UiSelectionTarget(
                message_id="m", revision_id=REVISION, block_index=0, control_id="c", values=("v",)
            ),
            annotation="x" * (MAX_SELECTION_CODE_POINTS + 1),
        )


def test_ui_selection_projection_has_no_extra_parts() -> None:
    projection = InputReferenceProjection(
        reference_id="ref-1", type=ReferenceType.UI_SELECTION, text="电影类型：悬疑"
    )
    assert projection.to_dict()["text"] == "电影类型：悬疑"
    with pytest.raises(ContractValidationError):
        InputReferenceProjection(
            reference_id="ref-1",
            type=ReferenceType.UI_SELECTION,
            text="x",
            parts=({"kind": "image", "url": "https://example.com/a.png"},),
        )
