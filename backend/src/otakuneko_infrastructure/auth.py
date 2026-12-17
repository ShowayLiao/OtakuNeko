from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


class ClaimsVerifier(Protocol):
    def verify(self, credential: str) -> dict[str, Any]: ...


@dataclass(frozen=True, slots=True)
class VerifiedExternalIdentity:
    issuer: str
    stable_subject: str
    auth_method: str


class ConfiguredIdentityVerifier:
    """Wraps an application supplied OIDC/OAuth verifier and pins accepted issuers."""

    def __init__(self, verifier: ClaimsVerifier, trusted_issuers: frozenset[str]) -> None:
        self.verifier = verifier
        self.trusted_issuers = trusted_issuers

    def verify(self, credential: str) -> VerifiedExternalIdentity:
        claims = self.verifier.verify(credential)
        issuer = claims.get("iss")
        subject = claims.get("sub")
        if not isinstance(issuer, str) or issuer not in self.trusted_issuers:
            raise ValueError("untrusted identity issuer")
        if not isinstance(subject, str) or not subject.strip():
            raise ValueError("identity response has no stable subject")
        return VerifiedExternalIdentity(issuer, subject, "oidc")
