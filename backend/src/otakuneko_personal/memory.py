from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, cast

from otakuneko_personal.contracts import MemoryRecord

InterestConfidenceLevel = Literal["极低", "低", "中", "高", "极高"]
ValidityBasis = Literal["user", "event", "model_inference", "default"]

_CONFIDENCE_LEVELS = frozenset({"极低", "低", "中", "高", "极高"})
_VALIDITY_BASES = frozenset({"user", "event", "model_inference", "default"})


def _utc_datetime(value: str, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"{field} must be an ISO-8601 timestamp") from error
    if parsed.tzinfo is None or parsed.utcoffset() != UTC.utcoffset(parsed):
        raise ValueError(f"{field} must be UTC")
    return parsed.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class MemoryValidity:
    valid_until: str | None = None
    fallback_valid_until: str | None = None
    validity_basis: ValidityBasis = "default"

    def __post_init__(self) -> None:
        if self.valid_until is not None:
            _utc_datetime(self.valid_until, "valid_until")
        if self.fallback_valid_until is not None:
            _utc_datetime(self.fallback_valid_until, "fallback_valid_until")
        if self.validity_basis not in _VALIDITY_BASES:
            raise ValueError("invalid MemoryValidity basis")
        if self.validity_basis == "event" and self.fallback_valid_until is None:
            raise ValueError("event-based validity requires a fallback deadline")

    @classmethod
    def from_data(cls, value: object) -> MemoryValidity:
        if not isinstance(value, dict):
            raise ValueError("memory validity must be an object")
        allowed = {"valid_until", "fallback_valid_until", "validity_basis"}
        if value.keys() - allowed:
            raise ValueError("memory validity contains unsupported fields")
        return cls(
            valid_until=cast(str | None, value.get("valid_until")),
            fallback_valid_until=cast(str | None, value.get("fallback_valid_until")),
            validity_basis=cast(ValidityBasis, value.get("validity_basis", "default")),
        )

    @property
    def effective_deadline(self) -> datetime | None:
        deadlines = [
            _utc_datetime(value, field)
            for value, field in (
                (self.valid_until, "valid_until"),
                (self.fallback_valid_until, "fallback_valid_until"),
            )
            if value is not None
        ]
        return min(deadlines) if deadlines else None

    def is_expired(self, now: datetime) -> bool:
        if now.tzinfo is None or now.utcoffset() != UTC.utcoffset(now):
            raise ValueError("now must be UTC")
        deadline = self.effective_deadline
        return deadline is not None and deadline <= now.astimezone(UTC)

    def as_data(self) -> dict[str, str]:
        result: dict[str, str] = {"validity_basis": self.validity_basis}
        if self.valid_until is not None:
            result["valid_until"] = self.valid_until
        if self.fallback_valid_until is not None:
            result["fallback_valid_until"] = self.fallback_valid_until
        return result


@dataclass(frozen=True, slots=True)
class InterestHypothesis:
    memory: MemoryRecord
    confidence_level: InterestConfidenceLevel
    evidence_set_version: int

    @classmethod
    def from_record(cls, memory: MemoryRecord) -> InterestHypothesis:
        if memory.type_id != "interest_hypothesis":
            raise ValueError("MemoryRecord is not an InterestHypothesis")
        confidence = memory.payload.get("confidence_level")
        evidence_set_version = memory.payload.get("evidence_set_version")
        if confidence not in _CONFIDENCE_LEVELS:
            raise ValueError("InterestHypothesis has an invalid confidence level")
        if (
            not isinstance(evidence_set_version, int)
            or isinstance(evidence_set_version, bool)
            or evidence_set_version < 1
        ):
            raise ValueError("InterestHypothesis has an invalid evidence set version")
        return cls(
            memory=memory,
            confidence_level=cast(InterestConfidenceLevel, confidence),
            evidence_set_version=evidence_set_version,
        )

    @property
    def user_confirmation_state(self) -> str:
        return self.memory.verification_state


@dataclass(frozen=True, slots=True)
class TemporaryNote:
    memory: MemoryRecord
    validity: MemoryValidity

    @classmethod
    def from_record(cls, memory: MemoryRecord) -> TemporaryNote | None:
        validity = MemoryValidity.from_data(dict(memory.validity))
        if validity.effective_deadline is None:
            return None
        return cls(memory=memory, validity=validity)

    def is_expired(self, now: datetime) -> bool:
        return self.validity.is_expired(now)
