"""Trusted application-owned registry for immutable Profile versions."""

from __future__ import annotations

from harness_core.contracts.codec import ContractValidationError, require_non_empty_str
from harness_core.contracts.profile import Profile, ProfileRef


class ProfileRegistry:
    """Registers trusted Profiles and resolves exact versions for admission/recovery."""

    def __init__(self) -> None:
        self._profiles: dict[ProfileRef, Profile] = {}
        self._current: dict[str, ProfileRef] = {}

    def register(self, profile: Profile) -> None:
        if not isinstance(profile, Profile):
            raise ContractValidationError("only trusted Profile contracts can be registered")
        if profile.ref in self._profiles:
            raise ValueError(
                f"Profile {profile.profile_id}@{profile.version} is already registered"
            )
        self._profiles[profile.ref] = profile
        self._current[profile.profile_id] = profile.ref

    def resolve(self, ref: ProfileRef) -> Profile:
        if not isinstance(ref, ProfileRef):
            raise ContractValidationError("Profile lookup requires a ProfileRef")
        profile = self._profiles.get(ref)
        if profile is None:
            raise ContractValidationError(
                f"trusted Profile {ref.profile_id}@{ref.version} is unavailable"
            )
        return profile

    def resolve_current(self, profile_id: str) -> Profile:
        profile_id = require_non_empty_str(profile_id, "profile_id")
        ref = self._current.get(profile_id)
        if ref is None:
            raise ContractValidationError(f"trusted Profile {profile_id!r} is unavailable")
        return self._profiles[ref]

    def resolve_request_ref(self, value: str) -> Profile:
        """Resolve legacy ID refs to the current version or exact ``id@version`` refs."""

        value = require_non_empty_str(value, "agent_profile_ref")
        profile_id, separator, version = value.rpartition("@")
        if separator and profile_id and version:
            return self.resolve(ProfileRef(profile_id=profile_id, version=version))
        return self.resolve_current(value)


__all__ = ["ProfileRegistry"]
