"""Host assembly must survive a BYOK-only deployment with no server model."""

from harness_adapters.model.approval_reviewer import ModelGatewayApprovalReviewer
from harness_host.composition import build_approval_lifecycle
from harness_host.model_injection import ExternalModelSettings, build_external_model


def test_unbound_browser_model_still_assembles_approval_lifecycle() -> None:
    # The startup placeholder intentionally has no endpoint until a Run binds its
    # target; reviewer identity is static metadata, so host assembly must succeed.
    model = build_external_model(
        ExternalModelSettings(
            endpoint_url="",
            model="",
            provider_id="browser-byok",
            api_key="",
        )
    )

    reviewer = ModelGatewayApprovalReviewer(model)

    assert reviewer.reviewer_id == "browser-byok:approval-review"
    assert build_approval_lifecycle(reviewer) is not None
