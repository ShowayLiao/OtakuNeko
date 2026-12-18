"""结构化用户输入契约测试（P1）：冻结信封、引用判别类型与旧请求兼容。"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from harness_core.contracts.codec import ContractValidationError, digest_json, payload_size
from harness_core.contracts.execution import RunRequest, UserInput
from harness_core.contracts.message_input import (
    MAX_ANNOTATION_CODE_POINTS,
    MAX_REFERENCE_ID_LENGTH,
    MAX_REFERENCE_PAYLOAD_BYTES,
    MAX_REFERENCE_TOKEN_LENGTH,
    MAX_REFERENCES,
    MAX_SELECTION_CODE_POINTS,
    ExternalMediaTarget,
    LocalMediaTarget,
    QuoteTarget,
    ReferenceItem,
    ReferenceType,
    normalize_reference_items,
    reference_item_from_dict,
)

FIXTURE_PATH = (
    Path(__file__).resolve().parents[1]
    / "fixtures"
    / "contracts"
    / "structured_message_input_v1.json"
)


@pytest.fixture(scope="session")
def fixture_data() -> dict[str, Any]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def _case(fixture_data: dict[str, Any], name: str) -> dict[str, Any]:
    return copy.deepcopy(dict(fixture_data["cases"][name]))


def _request_from_case(case: dict[str, Any]) -> RunRequest:
    raw_input = case["input"]
    return RunRequest(
        session_id=case["session_id"],
        input=UserInput.from_dict(raw_input),
        agent_profile_ref=case["agent_profile_ref"],
        client_request_id=case["client_request_id"],
    )


def _item(**overrides: Any) -> ReferenceItem:
    values: dict[str, Any] = {
        "id": "ref-1",
        "type": ReferenceType.MEDIA,
        "target": LocalMediaTarget(media_id="media-1"),
    }
    values.update(overrides)
    return ReferenceItem(**values)


def test_plain_text_request_matches_frozen_fingerprint(fixture_data: dict[str, Any]) -> None:
    case = _case(fixture_data, "legacy_plain_run_request")
    request = _request_from_case(case)

    assert request.to_dict() == case["expected_to_dict"]
    assert digest_json(request.to_dict()) == case["expected_digest"]


def test_missing_and_empty_references_are_identical(fixture_data: dict[str, Any]) -> None:
    case = _case(fixture_data, "legacy_plain_run_request")
    plain = _request_from_case(case)
    empty = RunRequest(
        session_id=case["session_id"],
        input=UserInput(text=case["input"]["text"], references=()),
        agent_profile_ref=case["agent_profile_ref"],
        client_request_id=case["client_request_id"],
    )

    assert empty.to_dict() == plain.to_dict()
    assert digest_json(empty.to_dict()) == case["expected_digest"]


def test_empty_references_array_round_trips_as_absent(fixture_data: dict[str, Any]) -> None:
    case = _case(fixture_data, "legacy_plain_run_request")
    request = RunRequest(
        session_id=case["session_id"],
        input=UserInput.from_dict({"text": case["input"]["text"], "references": []}),
        agent_profile_ref=case["agent_profile_ref"],
        client_request_id=case["client_request_id"],
    )

    assert "references" not in request.input.to_dict()
    assert digest_json(request.to_dict()) == case["expected_digest"]


def test_structured_media_reference_matches_fixture(fixture_data: dict[str, Any]) -> None:
    case = _case(fixture_data, "structured_media_reference")
    request = _request_from_case(case)

    assert request.to_dict() == case["expected_to_dict"]
    assert digest_json(request.to_dict()) == case["expected_digest"]
    assert request.input.text == ""
    assert len(request.input.references) == 1
    reference = request.input.references[0]
    assert reference.id == "ref-1"
    assert reference.type is ReferenceType.MEDIA
    assert isinstance(reference.target, LocalMediaTarget)
    assert reference.target.media_id == "media-1"
    assert reference.annotation == "重点分析镜头语言。"


def test_structured_request_survives_json_round_trip(fixture_data: dict[str, Any]) -> None:
    case = _case(fixture_data, "structured_media_reference")
    request = _request_from_case(case)
    encoded = json.loads(json.dumps(request.to_dict(), ensure_ascii=False))

    assert RunRequest.from_dict(encoded).to_dict() == request.to_dict()


def test_external_media_reference_round_trips(fixture_data: dict[str, Any]) -> None:
    target = fixture_data["media_target"]["external"]
    item = reference_item_from_dict(
        {"id": "ref-ext", "type": "media", "target": target, "annotation": "外部条目"}
    )

    assert isinstance(item.target, ExternalMediaTarget)
    assert item.target.provider == "bangumi"
    assert item.target.entity_type == "subject"
    assert item.target.external_id == "400602"
    assert reference_item_from_dict(item.to_dict()).to_dict() == item.to_dict()


def test_quote_selection_uses_unicode_code_points(fixture_data: dict[str, Any]) -> None:
    case = _case(fixture_data, "quote_reference")
    item = reference_item_from_dict(case["item"])

    assert isinstance(item.target, QuoteTarget)
    assert item.target.start == 1
    assert item.target.end == 2
    assert item.target.selected_text == "🌙"
    assert item.to_dict()["target"]["range"] == {"start": 1, "end": 2}

    source = fixture_data["selection_example"]["source_text"]
    assert source[item.target.start : item.target.end] == item.target.selected_text


def test_quote_selection_must_match_declared_range() -> None:
    with pytest.raises(ContractValidationError):
        QuoteTarget(
            message_id="run-1:assistant",
            revision_id="sha256:source-1",
            selected_text="🌙",
            start=1,
            end=3,
        )

    with pytest.raises(ContractValidationError):
        QuoteTarget(
            message_id="run-1:assistant",
            revision_id="sha256:source-1",
            selected_text="",
            start=0,
            end=0,
        )


def test_reference_order_is_preserved() -> None:
    first = _item(id="ref-b")
    second = _item(id="ref-a", target=LocalMediaTarget(media_id="media-2"))
    user_input = UserInput(text="按顺序分析", references=(first, second))

    assert [item.id for item in user_input.references] == ["ref-b", "ref-a"]
    assert user_input.to_dict()["references"][0]["id"] == "ref-b"


def test_empty_body_requires_at_least_one_reference() -> None:
    with pytest.raises(ContractValidationError):
        UserInput(text="")

    with pytest.raises(ContractValidationError):
        UserInput(text="   ")

    with pytest.raises(ContractValidationError):
        UserInput(text="", references=())

    assert UserInput(text="", references=(_item(),)).to_dict()["text"] == ""

    with pytest.raises(ContractValidationError):
        UserInput(text="   ", references=(_item(),))


def test_reference_ids_must_be_unique() -> None:
    with pytest.raises(ContractValidationError):
        UserInput(text="x", references=(_item(), _item()))


@pytest.mark.parametrize(
    "item",
    [
        {"id": "ref-1", "type": "media", "target": {"kind": "local", "media_id": "m"}},
        {
            "id": "ref-1",
            "type": "quote",
            "target": {
                "message_id": "run-1:user",
                "revision_id": "sha256:source-1",
                "selected_text": "x",
                "range": {"start": 0, "end": 1},
            },
        },
        {"id": "ref-1", "type": "image", "target": {"attachment_id": "attachment-1"}},
        {"id": "ref-1", "type": "file", "target": {"attachment_id": "attachment-2"}},
    ],
)
def test_valid_reference_shapes_round_trip(item: dict[str, Any]) -> None:
    parsed = reference_item_from_dict(item)
    assert parsed.to_dict() == item


@pytest.mark.parametrize(
    "item",
    [
        {"id": "ref-1", "type": "sticker", "target": {"media_id": "m"}},
        {"id": "ref-1", "type": "media", "target": {"kind": "remote", "media_id": "m"}},
        {
            "id": "ref-1",
            "type": "media",
            "target": {"kind": "local", "media_id": "m", "provider": "x"},
        },
        {"id": "ref-1", "type": "media", "target": {"kind": "external", "provider": "x"}},
        {
            "id": "ref-1",
            "type": "quote",
            "target": {
                "message_id": "m",
                "revision_id": "r",
                "selected_text": "x",
                "range": {"start": 0},
            },
        },
        {"id": "ref-1", "type": "image", "target": {"kind": "local", "media_id": "m"}},
        {
            "id": "ref-1",
            "type": "media",
            "target": {"kind": "local", "media_id": "m"},
            "comment": "x",
        },
        {"id": "ref-1", "type": "media"},
        {"type": "media", "target": {"kind": "local", "media_id": "m"}},
    ],
)
def test_invalid_reference_branches_are_rejected(item: dict[str, Any]) -> None:
    with pytest.raises(ContractValidationError):
        reference_item_from_dict(item)


def test_mutually_exclusive_reference_fields_are_rejected() -> None:
    with pytest.raises(ContractValidationError):
        ReferenceItem(
            id="ref-1",
            type=ReferenceType.MEDIA,
            target=QuoteTarget(
                message_id="m",
                revision_id="v",
                selected_text="x",
                start=0,
                end=1,
            ),
        )
    with pytest.raises(ContractValidationError):
        ReferenceItem(id="ref-1", type=ReferenceType.QUOTE, target=LocalMediaTarget(media_id="m"))
    with pytest.raises(ContractValidationError):
        ReferenceItem(id="ref-1", type=ReferenceType.IMAGE, target=LocalMediaTarget(media_id="m"))


def test_reference_limits_are_enforced() -> None:
    with pytest.raises(ContractValidationError):
        normalize_reference_items(
            tuple(_item(id=f"ref-{index}") for index in range(MAX_REFERENCES + 1))
        )

    with pytest.raises(ContractValidationError):
        _item(id="r" * (MAX_REFERENCE_ID_LENGTH + 1))

    with pytest.raises(ContractValidationError):
        LocalMediaTarget(media_id="m" * (MAX_REFERENCE_TOKEN_LENGTH + 1))

    with pytest.raises(ContractValidationError):
        _item(annotation="注" * (MAX_ANNOTATION_CODE_POINTS + 1))

    with pytest.raises(ContractValidationError):
        QuoteTarget(
            message_id="run-1:assistant",
            revision_id="sha256:source-1",
            selected_text="界" * (MAX_SELECTION_CODE_POINTS + 1),
            start=0,
            end=MAX_SELECTION_CODE_POINTS + 1,
        )


def test_reference_payload_budget_is_enforced(fixture_data: dict[str, Any]) -> None:
    selected_text = "界" * MAX_SELECTION_CODE_POINTS
    quotes = tuple(
        _item(
            id=f"ref-{index}",
            type=ReferenceType.QUOTE,
            target=QuoteTarget(
                message_id=f"run-{index}:assistant",
                revision_id=f"sha256:source-{index}",
                selected_text=selected_text,
                start=0,
                end=MAX_SELECTION_CODE_POINTS,
            ),
        )
        for index in range(MAX_REFERENCES)
    )
    with pytest.raises(ContractValidationError):
        normalize_reference_items(quotes)

    # 单条引用远低于总量上限。
    assert payload_size(quotes[0].to_dict()) < MAX_REFERENCE_PAYLOAD_BYTES
    assert fixture_data["limits"]["max_serialized_references_bytes"] == MAX_REFERENCE_PAYLOAD_BYTES


def test_input_from_dict_rejects_client_authority_fields() -> None:
    with pytest.raises(ContractValidationError):
        UserInput.from_dict({"text": "hi", "schemas": "x"})
    with pytest.raises(ContractValidationError):
        UserInput.from_dict(
            {
                "text": "hi",
                "references": [
                    {
                        "id": "ref-1",
                        "type": "media",
                        "target": {"kind": "local", "media_id": "m"},
                        "trust": "trusted",
                    }
                ],
            }
        )
    with pytest.raises(ContractValidationError):
        UserInput.from_dict({"input_ref": "forged"})
