from __future__ import annotations


class PersonalError(Exception):
    """Base class for Personal domain failures."""


class UnregisteredPersonalType(PersonalError):
    pass


class PersonalTypeConflict(PersonalError):
    pass


class PersonalAccessDenied(PersonalError):
    pass


class InvalidPersonalPayload(PersonalError):
    pass


class PersonalNotFound(PersonalError):
    pass


class UnsupportedPersonalContractVersion(PersonalError):
    pass


class VersionConflict(PersonalError):
    def __init__(self, *, current_version: int | None) -> None:
        super().__init__("personal memory version conflict")
        self.current_version = current_version


class IdempotencyConflict(PersonalError):
    pass


class SourceConflict(PersonalError):
    pass


class EvidenceConflict(PersonalError):
    pass


class OutOfOrderSourceEvent(PersonalError):
    pass


class SourceEventConflict(PersonalError):
    pass


class ForgetConflict(PersonalError):
    pass


class ForgetBlocked(PersonalError):
    pass


class ForgetClarificationRequired(PersonalError):
    pass
