"""OtakuNeko business feature registry and capability-discovery route.

The registry belongs to the OtakuNeko application layer (``otakuneko_backend``)
and is filled only while the HTTP application is assembled.  The generic
Harness Core and the Harness Host never import this module and never learn a
business feature identifier.

Ownership rules:
- registration is driven by the same branch that mounts the business routes;
- runtime state of a provider (login, credentials, downloaded archives, external
  reachability) never decides whether a feature exists;
- the registry is identity-independent: login/logout never registers or
  unregisters a feature;
- discovery advertises identifiers and a coarse access state only; resource
  permissions stay on the real business routes.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

FEATURE_API_PATH = "/api/v2/features"

#: Feature exposed by the data-source HTTP module (provider + dataset routes).
DATA_SOURCES_FEATURE_ID = "data_sources"

#: Coarse page-level access state reported by capability discovery.
#:
#: ``available`` means "the current verified identity may enter the feature
#: page"; it never grants fine-grained operations inside the feature.  Those
#: are still checked by the real business APIs.
FeatureAccess = Literal["available", "authentication_required", "forbidden"]

#: Resolves the access state for one verified request context (``None`` when
#: anonymous).  Returning ``None`` hides the feature from this identity.
FeatureAccessResolver = Callable[[object | None], FeatureAccess | None]


@dataclass(frozen=True, slots=True)
class FeatureDescriptor:
    """One business capability exposed by the current backend assembly."""

    id: str
    version: int = 1

    def __post_init__(self) -> None:
        if not self.id or not self.id.strip():
            raise ValueError("feature id must be a non-empty string")
        if self.version < 1:
            raise ValueError("feature version must be a positive integer")


class FeatureRegistry:
    """Minimal registry: register, reject duplicates, query, enumerate, unregister."""

    def __init__(self) -> None:
        self._features: dict[str, FeatureDescriptor] = {}

    def register(self, descriptor: FeatureDescriptor) -> None:
        if descriptor.id in self._features:
            raise ValueError(f"feature already registered: {descriptor.id}")
        self._features[descriptor.id] = descriptor

    def unregister(self, feature_id: str) -> bool:
        """Remove a feature; returns whether it was registered."""
        return self._features.pop(feature_id, None) is not None

    def has(self, feature_id: str) -> bool:
        return feature_id in self._features

    def descriptors(self) -> tuple[FeatureDescriptor, ...]:
        """Stable enumeration ordered by feature id."""
        return tuple(sorted(self._features.values(), key=lambda feature: feature.id))


class FeatureAccessPolicy:
    """Per-identity discoverability/access decisions for registered features.

    The policy lives in the application/API layer and reuses the same verified
    request context as the business APIs.  It is deliberately independent from
    :class:`FeatureRegistry`: registration answers "does this backend expose the
    module?", the policy answers "may this identity see/enter it?".

    A feature without an explicit policy gets the safe default: anonymous
    callers are told authentication is required, authenticated callers are
    reported as ``forbidden`` rather than silently granted access.
    """

    def __init__(self) -> None:
        self._resolvers: dict[str, FeatureAccessResolver] = {}

    def register(self, feature_id: str, resolver: FeatureAccessResolver) -> None:
        if not feature_id or not feature_id.strip():
            raise ValueError("feature id must be a non-empty string")
        if feature_id in self._resolvers:
            raise ValueError(f"feature access policy already registered: {feature_id}")
        self._resolvers[feature_id] = resolver

    def access_for(self, feature_id: str, context: object | None) -> FeatureAccess | None:
        resolver = self._resolvers.get(feature_id)
        if resolver is None:
            return "authentication_required" if context is None else "forbidden"
        return resolver(context)


def create_feature_routes(
    registry: FeatureRegistry,
    *,
    access_policy: FeatureAccessPolicy,
    context_factory: Callable[[Request], object | None],
    deployment_capabilities: Callable[[], dict[str, object]] | None = None,
) -> list[Route]:
    """Build capability discovery for one assembled application.

    ``context_factory`` returns the *verified* request context, or ``None`` for
    anonymous callers.  It must not raise for missing/invalid sessions: invalid
    credentials are treated as anonymous here and the real business routes keep
    enforcing authentication.
    """

    async def list_features(request: Request) -> JSONResponse:
        context = context_factory(request)
        features: list[dict[str, object]] = []
        for feature in registry.descriptors():
            access = access_policy.access_for(feature.id, context)
            if access is None:
                # Not discoverable for this identity: omit instead of leaking existence.
                continue
            features.append({"id": feature.id, "version": feature.version, "access": access})
        payload: dict[str, object] = {"features": features}
        if deployment_capabilities is not None:
            payload.update(deployment_capabilities())
        return JSONResponse(
            payload,
            headers={"Cache-Control": "no-store"},
        )

    return [Route(FEATURE_API_PATH, list_features, methods=["GET"])]
