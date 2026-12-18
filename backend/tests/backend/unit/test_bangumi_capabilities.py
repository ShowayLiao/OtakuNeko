from __future__ import annotations

from harness_core.contracts.tools import (
    EffectClass,
    IdempotencyRequirement,
    RetryClass,
    RiskClass,
)
from otakuneko_backend.mcp.bangumi_capabilities import (
    BANGUMI_API_CAPABILITY_ID,
    BANGUMI_REVIEWS_CAPABILITY_ID,
    bangumi_api_definition,
    bangumi_reviews_definition,
)


def test_bangumi_mcp_exposes_only_two_read_only_capabilities() -> None:
    api = bangumi_api_definition()
    reviews = bangumi_reviews_definition()

    assert {api.capability_id, reviews.capability_id} == {
        BANGUMI_API_CAPABILITY_ID,
        BANGUMI_REVIEWS_CAPABILITY_ID,
    }
    for definition in (api, reviews):
        assert definition.effect_class == EffectClass.READ
        assert definition.risk_class == RiskClass.LOW
        assert definition.permission_requirements == ("catalog.read",)
        assert definition.retry_class == RetryClass.READ_ONLY_RETRY
        assert definition.idempotency_requirement == IdempotencyRequirement.NONE


def test_bangumi_capability_contracts_keep_endpoint_and_feedback_bounds() -> None:
    api = bangumi_api_definition()
    reviews = bangumi_reviews_definition()

    api_input = api.input_schema
    assert tuple(api_input["required"]) == ("endpoint", "params")
    assert api_input["additionalProperties"] is False
    assert api_input["properties"]["endpoint"]["enum"]

    reviews_input = reviews.input_schema
    assert tuple(reviews_input["required"]) == ("subject_id",)
    assert tuple(reviews_input["properties"]["section"]["enum"]) == (
        "comments",
        "reviews",
    )
    assert reviews_input["properties"]["limit"]["maximum"] == 50
    assert reviews_input["additionalProperties"] is False
    assert "has_more" in reviews.output_schema["required"]
