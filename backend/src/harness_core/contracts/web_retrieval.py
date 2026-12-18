"""Web retrieval run options, consent scopes and the confirmation policy.

The capability definition itself lives in :mod:`harness_core.tools.web_retrieval`.
This module owns the trusted data that surrounds it:

* the optional ``run_options["web_retrieval"]`` consent switch a client puts on
  ``UserInput`` (the same extension point used by retry/debug flags);
* the server-derived scope set one Run may carry (``web.execute`` and
  ``web.confirm`` together);
* authorization checks that defer to the standard Run approval route.

Nothing here grants authority by itself: the caller (Host/application layer)
must verify server policy and user authorization before deriving scopes, and the
lifecycle kernel decides the approval outcome.

Contract: ``docs/contracts/web-retrieval-v1.md`` (proposal until accepted).
Decision: ``docs/adr/ADR-0040-web-retrieval-capability-boundary.md``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .approval_policy import ApprovalPolicyDecision, ApprovalPolicyRequest
from .codec import (
    ContractValidationError,
    reject_unknown_fields,
    require_bool,
    require_int,
    require_mapping,
    require_non_empty_str,
)

WEB_RETRIEVAL_RUN_OPTION = "web_retrieval"
WEB_RETRIEVAL_CONTRACT_VERSION = "web-retrieval-v1.2"
WEB_RETRIEVAL_CAPABILITY_ID = "web-retrieval"
WEB_RETRIEVAL_CAPABILITY_VERSION = "1.0.0"
WEB_RETRIEVAL_APPROVAL_POLICY_REF = "web-retrieval-approval-v1"
WEB_SOURCE_REFERENCE_VERSION = "web-source-reference-v1"
WEB_SOURCE_URL_MAX_CHARS = 2048
WEB_SOURCE_TITLE_MAX_CHARS = 300

WEB_EXECUTE_SCOPE = "web.execute"
"""Scope required once per Run (or per call, as configured) to reach the web."""

WEB_CONFIRM_SCOPE = "web.confirm"
"""Legacy paired consent scope. The Run permission mode controls the approval route."""

WEB_RETRIEVAL_APPROVAL_POLICY_ID = "web-retrieval.confirmation"
WEB_RETRIEVAL_APPROVAL_POLICY_VERSION = "1.0.0"

WEB_RETRIEVAL_ACTIONS = ("search", "fetch")

_OPTION_FIELDS = frozenset({"enabled", "confirm_each_call"})


@dataclass(frozen=True, slots=True, kw_only=True)
class WebRetrievalRunOptions:
    """Per-run web retrieval consent, persisted inside ``UserInput.run_options``.

    ``enabled`` is implied by the option's presence: the client either asks for
    web retrieval on this Run or omits the field entirely. ``confirm_each_call``
    is retained only for compatibility with persisted requests.
    """

    confirm_each_call: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": True,
            "confirm_each_call": self.confirm_each_call,
        }


def parse_web_retrieval_options(value: object) -> WebRetrievalRunOptions | None:
    """Parse ``run_options["web_retrieval"]``; ``None`` means "not requested"."""

    if value is None:
        return None
    mapping = require_mapping(value, WEB_RETRIEVAL_RUN_OPTION)
    reject_unknown_fields(mapping, _OPTION_FIELDS)
    if "enabled" not in mapping:
        raise ContractValidationError(f"{WEB_RETRIEVAL_RUN_OPTION}.enabled is required")
    enabled = require_bool(mapping["enabled"], f"{WEB_RETRIEVAL_RUN_OPTION}.enabled")
    if not enabled:
        raise ContractValidationError(
            f"{WEB_RETRIEVAL_RUN_OPTION}.enabled must be true when present; "
            "omit the option to disable web retrieval"
        )
    confirm_each_call = require_bool(
        mapping.get("confirm_each_call", True),
        f"{WEB_RETRIEVAL_RUN_OPTION}.confirm_each_call",
    )
    return WebRetrievalRunOptions(confirm_each_call=confirm_each_call)


def web_retrieval_options_from_run_options(
    run_options: Mapping[str, Any],
) -> WebRetrievalRunOptions | None:
    """Read the web consent switch from an already-frozen ``run_options`` mapping."""

    mapping = require_mapping(run_options, "run_options")
    return parse_web_retrieval_options(mapping.get(WEB_RETRIEVAL_RUN_OPTION))


def web_retrieval_granted_scopes(
    options: WebRetrievalRunOptions | None,
    *,
    authorized: bool,
) -> frozenset[str]:
    """Scopes granted to one Run.

    ``authorized`` is the Host/application verdict (server-side feature policy and
    the user's own authorization). A disabled capability, or one the server does
    not allow, yields no scopes and therefore no visible web tool projection.

    Legacy confirmation preferences cannot change the Run permission mode.
    """

    if not isinstance(authorized, bool):
        raise TypeError("authorized must be a bool")
    if options is None or not authorized:
        return frozenset()
    return frozenset({WEB_EXECUTE_SCOPE, WEB_CONFIRM_SCOPE})


def web_retrieval_confirmation_decision(
    request: ApprovalPolicyRequest,
) -> ApprovalPolicyDecision:
    """Deterministic verdict for one ``web-retrieval`` invocation.

    Deny invalid authorization and defer valid calls to the normal approval route.
    """

    if request.capability_id != WEB_RETRIEVAL_CAPABILITY_ID:
        return ApprovalPolicyDecision.ABSTAIN
    if request.action_id not in WEB_RETRIEVAL_ACTIONS:
        return ApprovalPolicyDecision.ABSTAIN
    if request.capability_version != WEB_RETRIEVAL_CAPABILITY_VERSION:
        # The policy is bound to the capability contract version it ships with;
        # an unknown version is denied until both are updated together.
        return ApprovalPolicyDecision.DENY
    summary = request.authorization_summary
    if summary.get("capability_allowed") is not True:
        return ApprovalPolicyDecision.DENY
    scopes = summary.get("scopes")
    if not isinstance(scopes, (list, tuple, set, frozenset)):
        return ApprovalPolicyDecision.DENY
    if not all(isinstance(scope, str) for scope in scopes):
        return ApprovalPolicyDecision.DENY
    granted = frozenset(scopes)
    if WEB_EXECUTE_SCOPE not in granted:
        return ApprovalPolicyDecision.DENY
    return ApprovalPolicyDecision.ABSTAIN


@dataclass(slots=True, kw_only=True)
class WebRetrievalConfirmationPolicy:
    """Native ``approval.policy`` registered by the Host (``WEB-P2``).

    The class is a thin, deterministic adapter around
    :func:`web_retrieval_confirmation_decision` so tests and the Host can register
    one stable object.
    """

    policy_id: str = WEB_RETRIEVAL_APPROVAL_POLICY_ID
    policy_version: str = WEB_RETRIEVAL_APPROVAL_POLICY_VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.policy_id, str) or not self.policy_id:
            raise ContractValidationError("policy_id must be a non-empty string")
        if not isinstance(self.policy_version, str) or not self.policy_version:
            raise ContractValidationError("policy_version must be a non-empty string")

    async def decide(self, request: ApprovalPolicyRequest) -> ApprovalPolicyDecision:
        return web_retrieval_confirmation_decision(request)


_REFERENCE_FIELDS = frozenset(
    {
        "schema_version",
        "source_id",
        "run_id",
        "invocation_id",
        "result_ordinal",
        "url",
        "title",
    }
)


@dataclass(frozen=True, slots=True, kw_only=True)
class WebSourceReference:
    """Public citation shape derived from one committed web result.

    ``source_id`` is the server-generated short reference the model may cite; it
    is only meaningful together with the committed Run/Invocation identity it
    was derived from (``run_id`` + ``invocation_id`` + ``result_ordinal``). A
    reference whose result was never committed, or that names another Run, is
    invalid and must never be presented as a verified source. Resolving a
    reference back to the persisted result belongs to ``WEB-P4``; ``WEB-P0``
    only freezes the shape and the failure semantics.
    """

    source_id: str
    run_id: str
    invocation_id: str
    result_ordinal: int
    url: str
    title: str = ""

    def __post_init__(self) -> None:
        require_non_empty_str(self.source_id, "source_id")
        require_non_empty_str(self.run_id, "run_id")
        require_non_empty_str(self.invocation_id, "invocation_id")
        require_int(self.result_ordinal, "result_ordinal", minimum=0)
        url = require_non_empty_str(self.url, "url")
        if len(url) > WEB_SOURCE_URL_MAX_CHARS:
            raise ContractValidationError(
                f"url must be at most {WEB_SOURCE_URL_MAX_CHARS} characters"
            )
        if not isinstance(self.title, str):
            raise ContractValidationError("title must be a string")
        if len(self.title) > WEB_SOURCE_TITLE_MAX_CHARS:
            raise ContractValidationError(
                f"title must be at most {WEB_SOURCE_TITLE_MAX_CHARS} characters"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": WEB_SOURCE_REFERENCE_VERSION,
            "source_id": self.source_id,
            "run_id": self.run_id,
            "invocation_id": self.invocation_id,
            "result_ordinal": self.result_ordinal,
            "url": self.url,
            "title": self.title,
        }

    @classmethod
    def from_dict(cls, payload: object) -> WebSourceReference:
        mapping = require_mapping(payload, "web_source_reference")
        reject_unknown_fields(mapping, _REFERENCE_FIELDS)
        version = mapping.get("schema_version")
        if version != WEB_SOURCE_REFERENCE_VERSION:
            raise ContractValidationError(
                f"web_source_reference.schema_version must be {WEB_SOURCE_REFERENCE_VERSION}"
            )
        return cls(
            source_id=mapping.get("source_id"),  # type: ignore[arg-type]
            run_id=mapping.get("run_id"),  # type: ignore[arg-type]
            invocation_id=mapping.get("invocation_id"),  # type: ignore[arg-type]
            result_ordinal=mapping.get("result_ordinal"),  # type: ignore[arg-type]
            url=mapping.get("url"),  # type: ignore[arg-type]
            title=mapping.get("title", ""),
        )


__all__ = [
    "WEB_CONFIRM_SCOPE",
    "WEB_EXECUTE_SCOPE",
    "WEB_RETRIEVAL_ACTIONS",
    "WEB_RETRIEVAL_APPROVAL_POLICY_ID",
    "WEB_RETRIEVAL_APPROVAL_POLICY_REF",
    "WEB_RETRIEVAL_APPROVAL_POLICY_VERSION",
    "WEB_RETRIEVAL_CAPABILITY_ID",
    "WEB_RETRIEVAL_CAPABILITY_VERSION",
    "WEB_RETRIEVAL_CONTRACT_VERSION",
    "WEB_RETRIEVAL_RUN_OPTION",
    "WEB_SOURCE_REFERENCE_VERSION",
    "WEB_SOURCE_TITLE_MAX_CHARS",
    "WEB_SOURCE_URL_MAX_CHARS",
    "WebRetrievalConfirmationPolicy",
    "WebRetrievalRunOptions",
    "WebSourceReference",
    "parse_web_retrieval_options",
    "web_retrieval_confirmation_decision",
    "web_retrieval_granted_scopes",
    "web_retrieval_options_from_run_options",
]
