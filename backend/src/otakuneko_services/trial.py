"""RFC-04 managed trial provider domain: offline invite tokens and ledger service.

The module contains no upstream API keys in its persisted or returned status
payloads.  `TrialProfile.upstream_api_key` is an in-memory configuration value
with a repr-hiding field; invite tokens only carry `v`, `cid`, `profile`,
`budget_micro` and optional `exp`, encrypted with AES-256-GCM.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import math
import os
import re
import secrets
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Protocol, TypeGuard, cast
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from otakuneko_services.contracts import ServiceError, utc_now
from otakuneko_services.ports import RepositorySet

MICRO_PER_UNIT = 1_000_000
_MAX_BIGINT = 9_223_372_036_854_775_807
TOKEN_PREFIX = "otk1"
TOKEN_VERSION = 1
_NONCE_BYTES = 12
_TAG_BYTES = 16
INVITE_TOKEN_AAD = b"otakuneko-trial-invite:otk1:v1"
SHORT_CODE_PREFIX = "NEKO"
# Unambiguous uppercase characters (omits 0, 1, I, L, O) for human-friendly short codes.
SHORT_CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
SHORT_CODE_HASH_DOMAIN = b"otakuneko-trial-short-code:v1:"
_SHORT_CODE_RE = re.compile(
    rf"^{SHORT_CODE_PREFIX}-[{SHORT_CODE_ALPHABET}]{{4}}-[{SHORT_CODE_ALPHABET}]{{4}}$"
)
_BATCH_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,119}$")
_CHANNEL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_MAX_ISSUE_COUNT = 10_000
_REQUIRED_PAYLOAD_KEYS = frozenset({"v", "cid", "profile", "budget_micro"})
_ALLOWED_PAYLOAD_KEYS = _REQUIRED_PAYLOAD_KEYS | {"exp"}
_B64URL_ALPHABET = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")


def _is_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _require_text(
    value: Any,
    name: str,
    *,
    max_length: int = 128,
    allow_star: bool = True,
) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > max_length:
        raise ValueError(f"{name} must be a non-empty string of at most {max_length} characters")
    if value != value.strip():
        raise ValueError(f"{name} must not have surrounding whitespace")
    if not allow_star and "*" in value:
        raise ValueError(f"{name} must not contain '*'")
    return value


def _ceil_div(numerator: int, denominator: int) -> int:
    return -(-numerator // denominator)


def _coerce_utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def _utc_date_text(value: Any) -> str:
    if isinstance(value, datetime):
        return _coerce_utc(value).date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return _coerce_utc(parsed).date().isoformat()
    raise ValueError("timestamp is not a datetime or ISO text")


def _unique_violation(exc: BaseException) -> bool:
    if getattr(exc, "sqlstate", None) == "23505":
        return True
    text = str(exc).lower()
    return "unique" in text or "duplicate key" in text


# ---------------------------------------------------------------------------
# Profiles and settings
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TrialProfile:
    """Server-side configuration for one logical managed trial profile."""

    profile_id: str
    display_name: str
    model_name: str
    endpoint: str
    upstream_api_key: str = field(repr=False)
    cache_hit_micro_per_1m: int
    cache_miss_micro_per_1m: int
    output_micro_per_1m: int
    max_output_tokens: int
    reasoning_policy: str = "high"

    def __post_init__(self) -> None:
        _require_text(self.profile_id, "profile_id", max_length=128, allow_star=False)
        _require_text(self.display_name, "display_name", max_length=128)
        _require_text(self.model_name, "model_name", max_length=128)
        _require_text(self.endpoint, "endpoint", max_length=2048)
        if not isinstance(self.upstream_api_key, str) or not self.upstream_api_key.strip():
            raise ValueError("upstream_api_key must be a non-empty string")
        for name in (
            "cache_hit_micro_per_1m",
            "cache_miss_micro_per_1m",
            "output_micro_per_1m",
        ):
            value = getattr(self, name)
            if not _is_int(value) or value < 0 or value > _MAX_BIGINT:
                raise ValueError(f"{name} must be a non-negative integer")
        if (
            not _is_int(self.max_output_tokens)
            or self.max_output_tokens <= 0
            or self.max_output_tokens > _MAX_BIGINT
        ):
            raise ValueError("max_output_tokens must be a positive integer")
        if self.reasoning_policy not in ("off", "low", "high", "max"):
            raise ValueError("reasoning_policy must be off, low, high or max")

    def estimate_micro(self, input_tokens: int) -> int:
        return estimate_reservation_micro(self, input_tokens)

    def cost_micro(
        self,
        *,
        cache_read_tokens: int = 0,
        cache_miss_tokens: int = 0,
        output_tokens: int = 0,
    ) -> int:
        return calculate_usage_micro(
            self,
            cache_read_tokens=cache_read_tokens,
            cache_miss_tokens=cache_miss_tokens,
            output_tokens=output_tokens,
        )

    def minimum_reserve_micro(self) -> int:
        return minimum_next_reserve_micro(self)


@dataclass(frozen=True, slots=True)
class TrialSettings:
    max_codes_per_user: int = 1
    disconnect_grace_seconds: int | float = 30

    def __post_init__(self) -> None:
        if not _is_int(self.max_codes_per_user) or self.max_codes_per_user < 0:
            raise ValueError("max_codes_per_user must be a non-negative integer")
        grace = self.disconnect_grace_seconds
        if (
            isinstance(grace, bool)
            or not isinstance(grace, (int, float))
            or not math.isfinite(float(grace))
            or grace < 0
        ):
            raise ValueError("disconnect_grace_seconds must be a non-negative number")


def estimate_reservation_micro(profile: TrialProfile, input_tokens: int) -> int:
    """Conservative worst-case reservation: all input at miss rate plus max output."""

    if not _is_int(input_tokens) or input_tokens < 0:
        raise ValueError("input_tokens must be a non-negative integer")
    input_cost = _ceil_div(input_tokens * profile.cache_miss_micro_per_1m, MICRO_PER_UNIT)
    output_cost = _ceil_div(profile.max_output_tokens * profile.output_micro_per_1m, MICRO_PER_UNIT)
    return input_cost + output_cost


def calculate_usage_micro(
    profile: TrialProfile,
    cache_read_tokens: int = 0,
    cache_miss_tokens: int = 0,
    output_tokens: int = 0,
) -> int:
    """Exact micro-unit price with each component rounded up independently."""

    for name, value in (
        ("cache_read_tokens", cache_read_tokens),
        ("cache_miss_tokens", cache_miss_tokens),
        ("output_tokens", output_tokens),
    ):
        if not _is_int(value) or value < 0:
            raise ValueError(f"{name} must be a non-negative integer")
    return (
        _ceil_div(cache_read_tokens * profile.cache_hit_micro_per_1m, MICRO_PER_UNIT)
        + _ceil_div(cache_miss_tokens * profile.cache_miss_micro_per_1m, MICRO_PER_UNIT)
        + _ceil_div(output_tokens * profile.output_micro_per_1m, MICRO_PER_UNIT)
    )


def minimum_next_reserve_micro(profile: TrialProfile) -> int:
    """Smallest sensible next reserve: one miss input token plus max output."""

    return estimate_reservation_micro(profile, 1)


_PROFILE_REQUIRED_FIELDS = (
    "profile_id",
    "display_name",
    "model_name",
    "endpoint",
    "upstream_api_key",
    "cache_hit_micro_per_1m",
    "cache_miss_micro_per_1m",
    "output_micro_per_1m",
    "max_output_tokens",
)
_PROFILE_FIELDS = frozenset(_PROFILE_REQUIRED_FIELDS) | {"reasoning_policy"}


def _profile_from_mapping(
    data: Any,
    *,
    profile_id: str | None = None,
    default_upstream_api_key: str | None = None,
) -> TrialProfile:
    if not isinstance(data, Mapping):
        raise ValueError("each trial profile must be a JSON object")
    unknown = sorted(set(data) - _PROFILE_FIELDS)
    if unknown:
        raise ValueError(f"trial profile has unknown field(s): {', '.join(unknown)}")
    embedded_id = data.get("profile_id")
    if profile_id is not None and embedded_id is not None and embedded_id != profile_id:
        raise ValueError(f"trial profile key {profile_id!r} does not match its profile_id")
    resolved_id = profile_id if profile_id is not None else embedded_id
    if not isinstance(resolved_id, str) or not resolved_id.strip():
        raise ValueError("trial profile requires a non-empty profile_id")
    missing = [
        name
        for name in _PROFILE_REQUIRED_FIELDS
        if name != "profile_id"
        and name not in data
        and not (name == "upstream_api_key" and default_upstream_api_key is not None)
    ]
    if missing:
        raise ValueError(f"trial profile {resolved_id!r} is missing field(s): {', '.join(missing)}")
    values = {
        name: data[name]
        for name in _PROFILE_REQUIRED_FIELDS
        if name != "profile_id" and name in data
    }
    if "upstream_api_key" not in values and default_upstream_api_key is not None:
        values["upstream_api_key"] = default_upstream_api_key
    if "reasoning_policy" in data:
        values["reasoning_policy"] = data["reasoning_policy"]
    try:
        return TrialProfile(profile_id=resolved_id, **values)
    except (TypeError, ValueError) as exc:
        # Validation messages only mention field names, never secret values.
        raise ValueError(f"invalid trial profile {resolved_id!r}: {exc}") from None


def load_trial_profiles(
    raw: str | bytes | Mapping[str, Any] | Iterable[Any],
    *,
    default_upstream_api_key: str | None = None,
) -> dict[str, TrialProfile]:
    """Load registered profiles from the JSON stored in OTAKUNEKO_TRIAL_PROFILES_JSON.

    Accepted shapes are a mapping of `profile_id -> config`, a list of configs
    carrying `profile_id`, a single config object, or an object wrapping either
    shape under `profiles`.
    """

    if isinstance(raw, (str, bytes, bytearray)):
        try:
            text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
        except UnicodeDecodeError:
            raise ValueError("trial profiles JSON is not valid UTF-8") from None
        if not text.strip():
            raise ValueError("trial profiles JSON is empty")
        try:
            value: Any = json.loads(text)
        except json.JSONDecodeError:
            raise ValueError("trial profiles JSON is not valid JSON") from None
    else:
        value = raw

    if (
        isinstance(value, Mapping)
        and "profiles" in value
        and isinstance(value["profiles"], (Mapping, list, tuple))
    ):
        value = value["profiles"]
    elif isinstance(value, Mapping) and "profile_id" in value:
        value = [value]

    profiles: dict[str, TrialProfile] = {}
    if isinstance(value, Mapping):
        for profile_id, config in value.items():
            if not isinstance(profile_id, str) or not profile_id.strip():
                raise ValueError("trial profile ids must be non-empty strings")
            profile = _profile_from_mapping(
                config,
                profile_id=profile_id,
                default_upstream_api_key=default_upstream_api_key,
            )
            profiles[profile.profile_id] = profile
    elif isinstance(value, (list, tuple)):
        for config in value:
            profile = _profile_from_mapping(
                config, default_upstream_api_key=default_upstream_api_key
            )
            if profile.profile_id in profiles:
                raise ValueError(f"duplicate trial profile {profile.profile_id!r}")
            profiles[profile.profile_id] = profile
    else:
        raise ValueError("trial profiles JSON must be an object or list")

    if not profiles:
        raise ValueError("trial profiles configuration is empty")
    return profiles


def load_trial_profiles_from_env(
    env: Mapping[str, str] | None = None,
) -> dict[str, TrialProfile]:
    source = os.environ if env is None else env
    raw = source.get("OTAKUNEKO_TRIAL_PROFILES_JSON")
    if raw is None or not raw.strip():
        raise ValueError("OTAKUNEKO_TRIAL_PROFILES_JSON is not configured")
    try:
        default_key = (source.get("OTAKUNEKO_TRIAL_MODEL_API_KEY") or "").strip() or None
        return load_trial_profiles(raw, default_upstream_api_key=default_key)
    except ValueError as exc:
        raise ValueError(f"OTAKUNEKO_TRIAL_PROFILES_JSON is invalid: {exc}") from None


# ---------------------------------------------------------------------------
# Invite token AEAD and pluggable verification port
# ---------------------------------------------------------------------------


class InviteTokenError(ValueError):
    """Safe invite-token failure; messages never contain token text or keys."""

    def __init__(self, code: str, message: str | None = None) -> None:
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True, slots=True)
class VerifiedInviteVoucher:
    cid: str
    profile: str
    budget_micro: int
    exp: int | None = None

    def __post_init__(self) -> None:
        _require_text(self.cid, "cid", max_length=128, allow_star=False)
        _require_text(self.profile, "profile", max_length=128, allow_star=False)
        if not _is_int(self.budget_micro) or self.budget_micro <= 0:
            raise ValueError("budget_micro must be a positive integer")
        if self.exp is not None and not _is_int(self.exp):
            raise ValueError("exp must be an integer timestamp or None")


class InviteCodeVerifier(Protocol):
    def verify(self, raw_token: str) -> VerifiedInviteVoucher: ...


def parse_invite_token_secret(value: str | bytes | bytearray) -> bytes:
    """Decode a 32-byte invite secret from raw bytes, hex, or base64url text."""

    if isinstance(value, (bytes, bytearray)):
        raw = bytes(value)
        if len(raw) != 32:
            raise ValueError("invite token secret must be exactly 32 bytes")
        return raw
    if not isinstance(value, str):
        raise ValueError("invite token secret must be bytes or text")
    text = value.strip()
    if not text:
        raise ValueError("invite token secret is empty")
    if len(text) == 64:
        try:
            decoded = bytes.fromhex(text)
        except ValueError:
            decoded = b""
        if len(decoded) == 32:
            return decoded
    if len(text) == 32:
        raw_text = text.encode("utf-8")
        if len(raw_text) == 32:
            return raw_text
    try:
        padded = text + "=" * (-len(text) % 4)
        raw = base64.b64decode(padded.encode("ascii"), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError, UnicodeEncodeError):
        raise ValueError(
            "invite token secret must be 32 raw bytes, 64 hex characters, or base64url"
        ) from None
    if len(raw) != 32:
        raise ValueError("invite token secret must decode to exactly 32 bytes")
    return raw


def _mint_payload(
    *,
    cid: Any,
    profile: Any,
    budget_micro: Any,
    exp: Any,
) -> dict[str, Any]:
    cid = _require_text(cid, "cid", max_length=128, allow_star=False)
    profile = _require_text(profile, "profile", max_length=128, allow_star=False)
    if not _is_int(budget_micro) or budget_micro <= 0 or budget_micro > _MAX_BIGINT:
        raise ValueError("budget_micro must be a positive integer")
    payload: dict[str, Any] = {
        "v": TOKEN_VERSION,
        "cid": cid,
        "profile": profile,
        "budget_micro": budget_micro,
    }
    if exp is not None:
        if not _is_int(exp) or exp <= 0 or exp > _MAX_BIGINT:
            raise ValueError("exp must be a positive integer Unix timestamp")
        payload["exp"] = exp
    return payload


def mint_invite_token(
    secret: str | bytes | bytearray,
    *,
    cid: str,
    profile: str,
    budget_micro: int,
    exp: int | None = None,
    nonce: bytes | None = None,
) -> str:
    """Mint an offline `otk1.<base64url(nonce || ciphertext || tag)>` invite token.

    Passing an explicit 12-byte `nonce` makes the output deterministic for
    tests and vectors; production callers must leave it unset so every token
    gets a fresh random nonce.  The token payload never contains upstream keys.
    """

    key = parse_invite_token_secret(secret)
    try:
        payload = _mint_payload(cid=cid, profile=profile, budget_micro=budget_micro, exp=exp)
    except ValueError as exc:
        raise InviteTokenError("invalid_invite_payload", str(exc)) from None
    plaintext = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if nonce is None:
        nonce_bytes = os.urandom(_NONCE_BYTES)
    else:
        if not isinstance(nonce, (bytes, bytearray)) or len(nonce) != _NONCE_BYTES:
            raise ValueError("nonce must be exactly 12 bytes")
        nonce_bytes = bytes(nonce)
    sealed = AESGCM(key).encrypt(nonce_bytes, plaintext, INVITE_TOKEN_AAD)
    blob = base64.urlsafe_b64encode(nonce_bytes + sealed).decode("ascii").rstrip("=")
    return f"{TOKEN_PREFIX}.{blob}"


def _decrypt_invite_payload(raw_token: Any, key: bytes) -> dict[str, Any]:
    if not isinstance(raw_token, str):
        raise InviteTokenError("invalid_invite_code")
    token = raw_token.strip()
    if not token or len(token) > 8192:
        raise InviteTokenError("invalid_invite_code")
    prefix, separator, blob = token.partition(".")
    if not separator or prefix != TOKEN_PREFIX or not blob:
        raise InviteTokenError("invalid_invite_code")
    if any(character not in _B64URL_ALPHABET for character in blob):
        raise InviteTokenError("invalid_invite_code")
    try:
        padded = blob + "=" * (-len(blob) % 4)
        raw = base64.b64decode(padded.encode("ascii"), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError, UnicodeEncodeError):
        raise InviteTokenError("invalid_invite_code") from None
    if len(raw) <= _NONCE_BYTES + _TAG_BYTES:
        raise InviteTokenError("invalid_invite_code")
    nonce = raw[:_NONCE_BYTES]
    sealed = raw[_NONCE_BYTES:]
    try:
        plaintext = AESGCM(key).decrypt(nonce, sealed, INVITE_TOKEN_AAD)
    except (InvalidTag, ValueError):
        raise InviteTokenError("invalid_invite_code") from None
    try:
        payload = json.loads(plaintext.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise InviteTokenError("invalid_invite_code") from None
    if not isinstance(payload, dict):
        raise InviteTokenError("invalid_invite_code")
    return payload


def _voucher_from_payload(
    payload: Mapping[str, Any], *, now_ts: int | None = None
) -> VerifiedInviteVoucher:
    keys = set(payload)
    if not _REQUIRED_PAYLOAD_KEYS <= keys <= _ALLOWED_PAYLOAD_KEYS:
        raise InviteTokenError("invalid_invite_code")
    version = payload.get("v")
    if not _is_int(version) or version != TOKEN_VERSION:
        raise InviteTokenError("invalid_invite_code")
    try:
        cid = _require_text(payload.get("cid"), "cid", max_length=128, allow_star=False)
        profile = _require_text(payload.get("profile"), "profile", max_length=128, allow_star=False)
    except ValueError:
        raise InviteTokenError("invalid_invite_code") from None
    budget_micro = payload.get("budget_micro")
    if not _is_int(budget_micro) or budget_micro <= 0 or budget_micro > _MAX_BIGINT:
        raise InviteTokenError("invalid_invite_code")
    exp = payload.get("exp")
    if exp is not None and not _is_int(exp):
        raise InviteTokenError("invalid_invite_code")
    if now_ts is not None and exp is not None and now_ts >= exp:
        raise InviteTokenError("invite_code_expired")
    return VerifiedInviteVoucher(cid=cid, profile=profile, budget_micro=budget_micro, exp=exp)


def normalize_short_invite_code(raw_code: Any) -> str | None:
    """Normalize a human-entered short invite code (`NEKO-XXXX-XXXX`) or return None."""

    if not isinstance(raw_code, str):
        return None
    compact = re.sub(r"\s+", "", raw_code).upper()
    if not _SHORT_CODE_RE.fullmatch(compact):
        return None
    return compact


def generate_short_invite_code() -> str:
    """Generate a cryptographically random `NEKO-XXXX-XXXX` invite code."""

    part1 = "".join(secrets.choice(SHORT_CODE_ALPHABET) for _ in range(4))
    part2 = "".join(secrets.choice(SHORT_CODE_ALPHABET) for _ in range(4))
    return f"{SHORT_CODE_PREFIX}-{part1}-{part2}"


def hash_short_invite_code(secret: str | bytes | bytearray, raw_code: str) -> str:
    """Compute a keyed HMAC-SHA256 hex digest for a canonical short invite code."""

    key = parse_invite_token_secret(secret)
    canonical = normalize_short_invite_code(raw_code)
    if canonical is None:
        raise InviteTokenError("invalid_invite_code")
    return hmac.new(
        key,
        SHORT_CODE_HASH_DOMAIN + canonical.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()


class AeadInviteCodeVerifier:
    """Default InviteCodeVerifier using AES-256-GCM and `otk1` envelope."""

    def __init__(
        self,
        secret: str | bytes | bytearray,
        *,
        now: Callable[[], datetime] | datetime | None = None,
        check_expiry: bool = True,
    ) -> None:
        self._key = parse_invite_token_secret(secret)
        if isinstance(now, datetime):
            fixed_now = now
            self._now: Callable[[], datetime] = lambda: fixed_now
        else:
            self._now = now or (lambda: datetime.now(UTC))
        self._check_expiry = bool(check_expiry)

    def __repr__(self) -> str:
        return "AeadInviteCodeVerifier(<redacted>)"

    def hash_short_code(self, raw_code: str) -> str:
        return hash_short_invite_code(self._key, raw_code)

    def mint(
        self,
        *,
        cid: str,
        profile: str,
        budget_micro: int,
        exp: int | None = None,
        nonce: bytes | None = None,
    ) -> str:
        return mint_invite_token(
            self._key,
            cid=cid,
            profile=profile,
            budget_micro=budget_micro,
            exp=exp,
            nonce=nonce,
        )

    def verify(self, raw_token: str) -> VerifiedInviteVoucher:
        payload = _decrypt_invite_payload(raw_token, self._key)
        now_ts: int | None = None
        if self._check_expiry:
            now_ts = int(_coerce_utc(self._now()).timestamp())
        return _voucher_from_payload(payload, now_ts=now_ts)


def verify_invite_token(
    raw_token: str,
    secret: str | bytes | bytearray,
    *,
    now: Callable[[], datetime] | datetime | None = None,
) -> VerifiedInviteVoucher:
    return AeadInviteCodeVerifier(secret, now=now).verify(raw_token)


# ---------------------------------------------------------------------------
# Ledger service
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Reservation:
    ledger_id: str
    reserved_micro: int
    profile: str

    @property
    def profile_id(self) -> str:
        return self.profile


def _code_is_revoked(revocations: Sequence[Mapping[str, Any]], code_id: str) -> bool:
    for row in revocations:
        revoked_id = str(row["code_id"])
        if revoked_id == code_id:
            return True
        if revoked_id.endswith("*") and code_id.startswith(revoked_id[:-1]):
            return True
    return False


def _normalize_usage(
    *,
    cache_read_tokens: Any,
    cache_miss_tokens: Any,
    output_tokens: Any,
    input_tokens: Any,
) -> tuple[int, int, int]:
    for name, value in (
        ("cache_read_tokens", cache_read_tokens),
        ("cache_miss_tokens", cache_miss_tokens),
        ("output_tokens", output_tokens),
        ("input_tokens", input_tokens),
    ):
        if value is not None and (not _is_int(value) or value < 0):
            raise ServiceError("invalid_usage", message=f"{name} must be a non-negative integer")
    if input_tokens is not None:
        if cache_read_tokens is not None or cache_miss_tokens is not None:
            raise ServiceError(
                "invalid_usage",
                message="input_tokens cannot be combined with split cache token counts",
            )
        cache_read = 0
        cache_miss = int(input_tokens)
    else:
        cache_read = 0 if cache_read_tokens is None else int(cache_read_tokens)
        cache_miss = 0 if cache_miss_tokens is None else int(cache_miss_tokens)
    output = 0 if output_tokens is None else int(output_tokens)
    return cache_read, cache_miss, output


class TrialService:
    """Managed trial redemption, reservation, settlement and admin operations.

    `repository_factory` receives the transaction executor and returns a
    repository implementing the methods in
    `otakuneko_infrastructure.trial_repository.TrialRepository` (composition
    wires the concrete factory; services never import infrastructure).
    """

    def __init__(
        self,
        repositories: RepositorySet,
        repository_factory: Callable[[Any], Any],
        *,
        verifier: InviteCodeVerifier | None = None,
        profiles: Mapping[str, TrialProfile] | Iterable[TrialProfile] | None = None,
        settings: TrialSettings | None = None,
        enabled: bool = True,
        now: Callable[[], datetime] | datetime = utc_now,
    ) -> None:
        self._repositories = repositories
        self._repository_factory = repository_factory
        self._verifier = verifier
        self._settings = settings if settings is not None else TrialSettings()
        self._enabled = bool(enabled)
        if isinstance(now, datetime):
            fixed_now = now
            self._clock: Callable[[], datetime] = lambda: fixed_now
        else:
            self._clock = now
        registry: dict[str, TrialProfile] = {}
        if isinstance(profiles, Mapping):
            for key, profile in profiles.items():
                if not isinstance(profile, TrialProfile):
                    raise TypeError("profiles mapping values must be TrialProfile instances")
                if key != profile.profile_id:
                    raise ValueError("profiles mapping key must equal profile.profile_id")
                registry[key] = profile
        elif profiles is not None:
            for profile in profiles:
                if not isinstance(profile, TrialProfile):
                    raise TypeError("profiles must contain TrialProfile instances")
                registry[profile.profile_id] = profile
        self._profiles = registry

    # -- clock and repository helpers -------------------------------------
    @property
    def settings(self) -> TrialSettings:
        return self._settings

    @property
    def profiles(self) -> Mapping[str, TrialProfile]:
        return dict(self._profiles)

    def _now(self, now: datetime | None = None) -> datetime:
        return _coerce_utc(self._clock() if now is None else now)

    def _repo(self, tx: Any) -> Any:
        return self._repository_factory(tx.executor)

    def _locked_control(self, repo: Any, moment: datetime) -> dict[str, Any]:
        control = repo.get_control(for_update=True)
        if control is None:
            repo.insert_default_control("1970-01-01", moment.isoformat())
            control = repo.get_control(for_update=True)
        if control is None:
            raise RuntimeError("trial global control row is unavailable")
        return cast(dict[str, Any], control)

    @staticmethod
    def _roll_daily(control: dict[str, Any], moment: datetime) -> bool:
        today = moment.date().isoformat()
        if control["daily_date_utc"] == today:
            return False
        control["daily_date_utc"] = today
        control["daily_spent_micro"] = 0
        control["daily_reserved_micro"] = 0
        return True

    @staticmethod
    def _save_control(repo: Any, control: dict[str, Any], moment: datetime) -> None:
        control["updated_at"] = moment.isoformat()
        repo.save_control(control, moment.isoformat())

    def _status_after_balance(
        self,
        profile_id: str,
        total_granted_micro: int,
        spent_micro: int,
        reserved_micro: int,
        current_status: str,
    ) -> str:
        if current_status == "suspended":
            return "suspended"
        available = total_granted_micro - spent_micro - reserved_micro
        profile = self._profiles.get(profile_id)
        minimum = profile.minimum_reserve_micro() if profile is not None else 1
        return "active" if available >= minimum else "exhausted"

    def _status_payload(
        self,
        account: Mapping[str, Any] | None,
        paused: bool,
        *,
        redeemed_at: str | None = None,
    ) -> dict[str, Any]:
        if account is None:
            return {
                "service_enabled": self._enabled,
                "paused": bool(paused),
                "bound": False,
                "profile": None,
                "display_name": None,
                "model_name": None,
                "reasoning_policy": None,
                "granted_micro": 0,
                "spent_micro": 0,
                "reserved_micro": 0,
                "available_micro": 0,
                "status": "unbound",
                "redeemed_at": None,
                "updated_at": None,
            }
        profile_id = str(account["model_profile"])
        profile = self._profiles.get(profile_id)
        granted = int(account["total_granted_micro"])
        spent = int(account["spent_micro"])
        reserved = int(account["reserved_micro"])
        return {
            "service_enabled": self._enabled,
            "paused": bool(paused),
            "bound": True,
            "profile": profile_id,
            "display_name": profile.display_name if profile is not None else None,
            "model_name": profile.model_name if profile is not None else None,
            "reasoning_policy": profile.reasoning_policy if profile is not None else None,
            "granted_micro": granted,
            "spent_micro": spent,
            "reserved_micro": reserved,
            "available_micro": max(0, granted - spent - reserved),
            "status": str(account["status"]),
            "redeemed_at": redeemed_at,
            "updated_at": str(account["updated_at"]),
        }

    def _control_summary(self, control: Mapping[str, Any]) -> dict[str, Any]:
        total_budget = int(control["total_budget_micro"])
        total_spent = int(control["total_spent_micro"])
        total_reserved = int(control["total_reserved_micro"])
        daily_budget = int(control["daily_budget_micro"])
        daily_spent = int(control["daily_spent_micro"])
        daily_reserved = int(control["daily_reserved_micro"])
        return {
            "paused": bool(control["paused"]),
            "total_budget_micro": total_budget,
            "daily_budget_micro": daily_budget,
            "total_spent_micro": total_spent,
            "total_reserved_micro": total_reserved,
            "total_remaining_micro": max(0, total_budget - total_spent - total_reserved),
            "daily_date_utc": str(control["daily_date_utc"]),
            "daily_spent_micro": daily_spent,
            "daily_reserved_micro": daily_reserved,
            "daily_remaining_micro": max(0, daily_budget - daily_spent - daily_reserved),
            "updated_at": str(control["updated_at"]),
        }

    # -- public status / redemption ---------------------------------------
    def is_paused(self) -> bool:
        if not self._enabled:
            return False
        with self._repositories.transaction() as tx:
            control = self._repo(tx).get_control(for_update=False)
        return bool(control["paused"]) if control is not None else False

    def status(self, user_id: str) -> dict[str, Any]:
        if not isinstance(user_id, str) or not user_id.strip():
            raise ServiceError("authentication_required")
        with self._repositories.transaction() as tx:
            repo = self._repo(tx)
            control = repo.get_control(for_update=False)
            account = repo.get_account(user_id, for_update=False)
            latest = repo.get_latest_redemption_for_user(user_id) if account is not None else None
        paused = bool(control["paused"]) if control is not None else False
        redeemed_at = None if latest is None else latest["redeemed_at"]
        return self._status_payload(account, paused, redeemed_at=redeemed_at)

    def _redeem_verified_in_tx(
        self,
        repo: Any,
        *,
        user_id: str,
        cid: str,
        profile_id: str,
        budget_micro: int,
        now_iso: str,
    ) -> dict[str, Any]:
        revocations = repo.list_revoked_codes()
        if _code_is_revoked(revocations, cid):
            raise ServiceError("invite_code_revoked")
        if repo.get_redemption(cid) is not None:
            raise ServiceError("invite_code_already_used")
        if repo.count_redemptions_for_user(user_id) >= self._settings.max_codes_per_user:
            raise ServiceError("invite_code_limit_reached")
        try:
            repo.insert_redemption(cid, user_id, profile_id, budget_micro, now_iso)
        except Exception as exc:
            if _unique_violation(exc):
                raise ServiceError("invite_code_already_used") from exc
            raise
        account = repo.get_account(user_id, for_update=True)
        if account is None:
            repo.insert_account(
                user_id,
                profile_id,
                budget_micro,
                0,
                0,
                "active",
                now_iso,
            )
            account = {
                "user_id": user_id,
                "model_profile": profile_id,
                "total_granted_micro": budget_micro,
                "spent_micro": 0,
                "reserved_micro": 0,
                "status": "active",
                "updated_at": now_iso,
            }
        else:
            if account["model_profile"] != profile_id:
                raise ServiceError("trial_profile_mismatch")
            new_granted = int(account["total_granted_micro"]) + budget_micro
            status = str(account["status"])
            if status == "exhausted":
                status = self._status_after_balance(
                    profile_id,
                    new_granted,
                    int(account["spent_micro"]),
                    int(account["reserved_micro"]),
                    status,
                )
            account["total_granted_micro"] = new_granted
            account["status"] = status
            account["updated_at"] = now_iso
            repo.save_account(account, now_iso)
        control = repo.get_control(for_update=False)
        paused = bool(control["paused"]) if control is not None else False
        return self._status_payload(account, paused, redeemed_at=now_iso)

    def redeem(
        self,
        user_id: str,
        raw_code: str,
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if not self._enabled:
            raise ServiceError("trial_service_disabled")
        if self._verifier is None:
            raise ServiceError("trial_verifier_unavailable")
        if not isinstance(user_id, str) or not user_id.strip():
            raise ServiceError("authentication_required")
        if not isinstance(raw_code, str) or not raw_code.strip():
            raise ServiceError("invalid_invite_code")
        moment = self._now(now)
        now_iso = moment.isoformat()

        short_hasher = getattr(self._verifier, "hash_short_code", None)
        canonical_short = normalize_short_invite_code(raw_code)
        if canonical_short is not None and callable(short_hasher):
            try:
                code_hash = str(short_hasher(canonical_short))
            except (InviteTokenError, ValueError, TypeError) as exc:
                raise ServiceError("invalid_invite_code") from exc
            with self._repositories.transaction() as tx:
                repo = self._repo(tx)
                repo.begin_immediate()
                repo.lock_user(user_id)
                user_status = repo.get_user_status(user_id)
                if user_status is None or user_status != "active":
                    raise ServiceError("authentication_required")
                record = repo.get_invite_code_by_hash(code_hash)
                if record is None:
                    raise ServiceError("invalid_invite_code")
                cid = str(record["code_id"])
                profile_id = str(record["model_profile"])
                budget_micro = int(record["budget_micro"])
                expires_raw = record.get("expires_at")
                if expires_raw is not None:
                    expires_dt = _parse_utc_timestamp(expires_raw)
                    if moment >= expires_dt:
                        raise ServiceError("invite_code_expired")
                if profile_id not in self._profiles:
                    raise ServiceError("trial_profile_unavailable")
                return self._redeem_verified_in_tx(
                    repo,
                    user_id=user_id,
                    cid=cid,
                    profile_id=profile_id,
                    budget_micro=budget_micro,
                    now_iso=now_iso,
                )

        try:
            voucher = self._verifier.verify(raw_code)
        except InviteTokenError as exc:
            code = (
                exc.code
                if exc.code in {"invite_code_expired", "invalid_invite_code"}
                else ("invalid_invite_code")
            )
            raise ServiceError(code) from exc
        except (ValueError, TypeError) as exc:
            raise ServiceError("invalid_invite_code") from exc
        try:
            cid = voucher.cid
            profile_id = voucher.profile
            budget_micro = voucher.budget_micro
            exp = getattr(voucher, "exp", None)
        except AttributeError:
            raise ServiceError("invalid_invite_code") from None
        try:
            _require_text(cid, "cid", max_length=128, allow_star=False)
            _require_text(profile_id, "profile", max_length=128, allow_star=False)
        except ValueError:
            raise ServiceError("invalid_invite_code") from None
        if not _is_int(budget_micro) or budget_micro <= 0 or budget_micro > _MAX_BIGINT:
            raise ServiceError("invalid_invite_code")
        if exp is not None and not _is_int(exp):
            raise ServiceError("invalid_invite_code")
        if exp is not None and int(moment.timestamp()) >= exp:
            raise ServiceError("invite_code_expired")
        if profile_id not in self._profiles:
            raise ServiceError("trial_profile_unavailable")
        with self._repositories.transaction() as tx:
            repo = self._repo(tx)
            repo.begin_immediate()
            repo.lock_user(user_id)
            user_status = repo.get_user_status(user_id)
            if user_status is None or user_status != "active":
                raise ServiceError("authentication_required")
            return self._redeem_verified_in_tx(
                repo,
                user_id=user_id,
                cid=cid,
                profile_id=profile_id,
                budget_micro=budget_micro,
                now_iso=now_iso,
            )

    def issue_short_codes(
        self,
        *,
        batch: str | None = None,
        channel: str | None = None,
        count: int,
        profile: str,
        budget_micro: int,
        expires_at: datetime | int | None = None,
        allow_unconfigured_profile: bool = False,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Issue stateful `NEKO-XXXX-XXXX` invite codes and persist only their keyed hashes."""

        short_hasher = getattr(self._verifier, "hash_short_code", None)
        if not callable(short_hasher):
            raise ServiceError(
                "trial_verifier_unavailable",
                message="OTAKUNEKO_INVITE_TOKEN_SECRET is required to issue short invite codes",
            )
        if (batch is None) == (channel is None):
            raise ServiceError(
                "invalid_request",
                message="exactly one of batch or channel must be provided",
            )
        if not _is_int(count) or count < 1 or count > _MAX_ISSUE_COUNT:
            raise ServiceError(
                "invalid_request",
                message=f"count must be an integer between 1 and {_MAX_ISSUE_COUNT}",
            )
        try:
            profile_id = _require_text(profile, "profile", max_length=128, allow_star=False)
        except ValueError as exc:
            raise ServiceError("invalid_request", message=str(exc)) from None
        if not allow_unconfigured_profile and profile_id not in self._profiles:
            configured = ", ".join(sorted(self._profiles)) or "none"
            raise ServiceError(
                "trial_profile_unavailable",
                message=f"profile {profile_id!r} is not configured (available: {configured})",
            )
        if not _is_int(budget_micro) or budget_micro <= 0 or budget_micro > _MAX_BIGINT:
            raise ServiceError(
                "invalid_request",
                message="budget_micro must be a positive integer",
            )
        moment = self._now(now)
        now_iso = moment.isoformat()
        expires_iso: str | None = None
        if expires_at is not None:
            if isinstance(expires_at, datetime):
                expires_dt = _coerce_utc(expires_at)
            elif _is_int(expires_at) and expires_at > 0 and expires_at <= _MAX_BIGINT:
                expires_dt = datetime.fromtimestamp(expires_at, tz=UTC)
            else:
                raise ServiceError(
                    "invalid_request",
                    message="expires_at must be a UTC datetime or positive integer Unix timestamp",
                )
            if expires_dt <= moment:
                raise ServiceError(
                    "invalid_request",
                    message="expires_at must be in the future",
                )
            expires_iso = expires_dt.isoformat()

        normalized_batch: str | None = None
        normalized_channel: str | None = None
        if batch is not None:
            if not isinstance(batch, str) or not _BATCH_ID_RE.fullmatch(batch.strip()):
                raise ServiceError(
                    "invalid_request",
                    message="batch must match [A-Za-z0-9][A-Za-z0-9_-]{0,119}",
                )
            normalized_batch = batch.strip()
        else:
            assert channel is not None
            candidate_channel = channel.strip().lower() if isinstance(channel, str) else ""
            if not _CHANNEL_ID_RE.fullmatch(candidate_channel):
                raise ServiceError(
                    "invalid_request",
                    message="channel must match [a-z0-9][a-z0-9-]{0,31}",
                )
            normalized_channel = candidate_channel

        issued_codes: list[dict[str, str]] = []
        with self._repositories.transaction() as tx:
            repo = self._repo(tx)
            repo.begin_immediate()
            existing_redemptions = repo.list_all_redemption_code_ids()
            if normalized_batch is not None:
                batch_id = normalized_batch
                if repo.batch_exists(batch_id) or any(
                    code_id.startswith(f"{batch_id}_") for code_id in existing_redemptions
                ):
                    raise ServiceError(
                        "invite_batch_already_exists",
                        message=f"batch {batch_id!r} already exists; choose a new batch id",
                    )
            else:
                assert normalized_channel is not None
                date_stamp = moment.strftime("%Y%m%d")
                prefix = f"{normalized_channel}_{date_stamp}_"
                existing_batches = set(repo.list_batch_ids())
                seq = 1
                while True:
                    candidate = f"{prefix}{seq:02d}"
                    if candidate not in existing_batches and not any(
                        code_id.startswith(f"{candidate}_") for code_id in existing_redemptions
                    ):
                        batch_id = candidate
                        break
                    seq += 1
                    if seq > 9999:
                        raise ServiceError(
                            "invite_batch_already_exists",
                            message=f"exhausted batch sequence for {prefix}",
                        )

            width = max(4, len(str(count)))
            seen_hashes: set[str] = set()
            for index in range(1, count + 1):
                cid = f"{batch_id}_{index:0{width}d}"
                if len(cid) > 128:
                    raise ServiceError(
                        "invalid_request",
                        message="generated code_id exceeds 128 characters; use a shorter batch id",
                    )
                plaintext: str | None = None
                code_hash: str | None = None
                for _attempt in range(16):
                    candidate_code = generate_short_invite_code()
                    candidate_hash = str(short_hasher(candidate_code))
                    if (
                        candidate_hash not in seen_hashes
                        and repo.get_invite_code_by_hash(candidate_hash) is None
                    ):
                        plaintext = candidate_code
                        code_hash = candidate_hash
                        seen_hashes.add(candidate_hash)
                        break
                if plaintext is None or code_hash is None:
                    raise RuntimeError("failed to generate unique short invite code")
                try:
                    repo.insert_invite_code(
                        cid,
                        batch_id,
                        code_hash,
                        profile_id,
                        budget_micro,
                        expires_iso,
                        now_iso,
                    )
                except Exception as exc:
                    if _unique_violation(exc):
                        raise ServiceError(
                            "invite_batch_already_exists",
                            message=f"code id {cid!r} already exists",
                        ) from exc
                    raise
                issued_codes.append({"cid": cid, "code": plaintext})

            control = repo.get_control(for_update=False)
            total_budget = int(control["total_budget_micro"]) if control is not None else 0
            daily_budget = int(control["daily_budget_micro"]) if control is not None else 0

        return {
            "batch": batch_id,
            "profile": profile_id,
            "budget_micro": budget_micro,
            "expires_at": expires_iso,
            "created_at": now_iso,
            "count": count,
            "global_budget_configured": total_budget > 0 and daily_budget > 0,
            "total_budget_micro": total_budget,
            "daily_budget_micro": daily_budget,
            "codes": issued_codes,
        }

    def list_batches(
        self,
        *,
        batch_id: str | None = None,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """Return aggregate status for issued stateful short-code batches (no secrets/hashes)."""

        moment = self._now(now)
        with self._repositories.transaction() as tx:
            repo = self._repo(tx)
            rows = repo.list_invite_codes(batch_id=batch_id)
            redeemed_ids = repo.list_all_redemption_code_ids()
            revocations = repo.list_revoked_codes()
        grouped: dict[str, dict[str, Any]] = {}
        for row in rows:
            bid = str(row["batch_id"])
            entry = grouped.get(bid)
            if entry is None:
                entry = {
                    "batch": bid,
                    "profile": str(row["model_profile"]),
                    "budget_micro": int(row["budget_micro"]),
                    "expires_at": row["expires_at"],
                    "created_at": row["created_at"],
                    "issued": 0,
                    "redeemed": 0,
                    "revoked": 0,
                    "expired": 0,
                    "available": 0,
                }
                grouped[bid] = entry
            entry["issued"] += 1
            cid = str(row["code_id"])
            if cid in redeemed_ids:
                entry["redeemed"] += 1
            elif _code_is_revoked(revocations, cid):
                entry["revoked"] += 1
            elif row["expires_at"] is not None and moment >= _parse_utc_timestamp(
                row["expires_at"]
            ):
                entry["expired"] += 1
            else:
                entry["available"] += 1
        return list(grouped.values())

    # -- reservation lifecycle --------------------------------------------
    def reserve(
        self,
        user_id: str,
        run_id: str | None,
        model_call_id: str,
        profile_id: str,
        estimate_input_tokens: int,
        *,
        now: datetime | None = None,
    ) -> Reservation:
        if not isinstance(user_id, str) or not user_id.strip():
            raise ServiceError("invalid_request")
        if run_id is not None:
            if not isinstance(run_id, str) or len(run_id) > 256:
                raise ServiceError("invalid_request")
            if not run_id.strip():
                run_id = None
        if not isinstance(model_call_id, str) or not model_call_id.strip():
            raise ServiceError("invalid_request")
        if len(model_call_id) > 256:
            raise ServiceError("invalid_request")
        if not isinstance(profile_id, str) or not profile_id.strip():
            raise ServiceError("invalid_request")
        if not _is_int(estimate_input_tokens) or estimate_input_tokens < 0:
            raise ServiceError("invalid_request")
        if not self._enabled:
            raise ServiceError("trial_service_disabled")
        profile = self._profiles.get(profile_id)
        if profile is None:
            raise ServiceError("trial_profile_unavailable")
        estimate = estimate_reservation_micro(profile, estimate_input_tokens)
        moment = self._now(now)
        now_iso = moment.isoformat()
        with self._repositories.transaction() as tx:
            repo = self._repo(tx)
            repo.begin_immediate()
            control = self._locked_control(repo, moment)
            self._roll_daily(control, moment)
            if control["paused"]:
                raise ServiceError("trial_service_paused")
            if (
                control["total_spent_micro"] + control["total_reserved_micro"] + estimate
                > control["total_budget_micro"]
            ):
                raise ServiceError("trial_global_budget_exhausted")
            if (
                control["daily_spent_micro"] + control["daily_reserved_micro"] + estimate
                > control["daily_budget_micro"]
            ):
                raise ServiceError("trial_global_budget_exhausted")
            account = repo.get_account(user_id, for_update=True)
            if account is None:
                raise ServiceError("trial_not_bound")
            if account["status"] == "suspended":
                raise ServiceError("trial_account_suspended")
            user_status = repo.get_user_status(user_id)
            if user_status is None:
                raise ServiceError("trial_not_bound")
            if user_status != "active":
                raise ServiceError("trial_account_suspended")
            revocations = repo.list_revoked_codes()
            code_ids = repo.list_redemption_code_ids(user_id)
            if any(_code_is_revoked(revocations, code_id) for code_id in code_ids):
                raise ServiceError("trial_code_revoked")
            if account["status"] != "active":
                raise ServiceError("trial_quota_exhausted")
            available = (
                int(account["total_granted_micro"])
                - int(account["spent_micro"])
                - int(account["reserved_micro"])
            )
            if available < estimate:
                raise ServiceError("trial_quota_exhausted")
            if repo.get_ledger_by_model_call_id(model_call_id) is not None:
                raise ServiceError("model_call_already_reserved")
            redemption = repo.get_latest_redemption_for_user(user_id)
            code_id = None if redemption is None else str(redemption["code_id"])
            ledger_id = str(uuid4())
            account["reserved_micro"] = int(account["reserved_micro"]) + estimate
            account["updated_at"] = now_iso
            repo.save_account(account, now_iso)
            control["total_reserved_micro"] = int(control["total_reserved_micro"]) + estimate
            control["daily_reserved_micro"] = int(control["daily_reserved_micro"]) + estimate
            self._save_control(repo, control, moment)
            try:
                repo.insert_ledger(
                    ledger_id,
                    user_id,
                    code_id,
                    run_id,
                    model_call_id,
                    profile_id,
                    "reserved",
                    estimate,
                    now_iso,
                )
            except Exception as exc:
                if _unique_violation(exc):
                    raise ServiceError("model_call_already_reserved") from exc
                raise
        return Reservation(ledger_id=ledger_id, reserved_micro=estimate, profile=profile_id)

    def _settle_account_and_control(
        self,
        repo: Any,
        control: dict[str, Any],
        ledger: dict[str, Any],
        settled_micro: int,
        moment: datetime,
    ) -> None:
        now_iso = moment.isoformat()
        reserved = int(ledger["reserved_micro"])
        user_id = ledger["user_id"]
        if user_id is not None:
            account = repo.get_account(str(user_id), for_update=True)
            if account is not None:
                new_reserved = int(account["reserved_micro"]) - reserved
                if new_reserved < 0:
                    raise RuntimeError("trial account reserved balance is inconsistent")
                new_spent = int(account["spent_micro"]) + settled_micro
                account["spent_micro"] = new_spent
                account["reserved_micro"] = new_reserved
                account["status"] = self._status_after_balance(
                    str(account["model_profile"]),
                    int(account["total_granted_micro"]),
                    new_spent,
                    new_reserved,
                    str(account["status"]),
                )
                account["updated_at"] = now_iso
                repo.save_account(account, now_iso)
        if int(control["total_reserved_micro"]) < reserved:
            raise RuntimeError("trial global reserved balance is inconsistent")
        control["total_reserved_micro"] = int(control["total_reserved_micro"]) - reserved
        control["total_spent_micro"] = int(control["total_spent_micro"]) + settled_micro
        ledger_day = _utc_date_text(ledger["created_at"])
        if (
            ledger_day == str(control["daily_date_utc"])
            and int(control["daily_reserved_micro"]) >= reserved
        ):
            control["daily_reserved_micro"] = int(control["daily_reserved_micro"]) - reserved
        control["daily_spent_micro"] = int(control["daily_spent_micro"]) + settled_micro
        self._save_control(repo, control, moment)

    def _release_account_and_control(
        self,
        repo: Any,
        control: dict[str, Any],
        ledger: dict[str, Any],
        moment: datetime,
    ) -> None:
        now_iso = moment.isoformat()
        reserved = int(ledger["reserved_micro"])
        user_id = ledger["user_id"]
        if user_id is not None:
            account = repo.get_account(str(user_id), for_update=True)
            if account is not None:
                new_reserved = int(account["reserved_micro"]) - reserved
                if new_reserved < 0:
                    raise RuntimeError("trial account reserved balance is inconsistent")
                account["reserved_micro"] = new_reserved
                account["status"] = self._status_after_balance(
                    str(account["model_profile"]),
                    int(account["total_granted_micro"]),
                    int(account["spent_micro"]),
                    new_reserved,
                    str(account["status"]),
                )
                account["updated_at"] = now_iso
                repo.save_account(account, now_iso)
        if int(control["total_reserved_micro"]) < reserved:
            raise RuntimeError("trial global reserved balance is inconsistent")
        control["total_reserved_micro"] = int(control["total_reserved_micro"]) - reserved
        ledger_day = _utc_date_text(ledger["created_at"])
        if (
            ledger_day == str(control["daily_date_utc"])
            and int(control["daily_reserved_micro"]) >= reserved
        ):
            control["daily_reserved_micro"] = int(control["daily_reserved_micro"]) - reserved
        self._save_control(repo, control, moment)

    def settle(
        self,
        ledger_id: str,
        *,
        cache_read_tokens: int | None = None,
        cache_miss_tokens: int | None = None,
        output_tokens: int | None = None,
        input_tokens: int | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if not isinstance(ledger_id, str) or not ledger_id.strip():
            raise ServiceError("invalid_request")
        cache_read, cache_miss, output = _normalize_usage(
            cache_read_tokens=cache_read_tokens,
            cache_miss_tokens=cache_miss_tokens,
            output_tokens=output_tokens,
            input_tokens=input_tokens,
        )
        moment = self._now(now)
        now_iso = moment.isoformat()
        with self._repositories.transaction() as tx:
            repo = self._repo(tx)
            repo.begin_immediate()
            control = self._locked_control(repo, moment)
            rolled = self._roll_daily(control, moment)
            ledger = repo.get_ledger(ledger_id, for_update=True)
            if ledger is None:
                raise ServiceError("trial_ledger_not_found")
            status = str(ledger["status"])
            if status == "settled":
                if rolled:
                    self._save_control(repo, control, moment)
                return cast(dict[str, Any], ledger)
            if status == "released":
                raise ServiceError("trial_ledger_released")
            if status == "pending_reconciliation":
                raise ServiceError("trial_ledger_pending_reconciliation")
            profile = self._profiles.get(str(ledger["model_profile"]))
            if profile is None:
                raise ServiceError("trial_profile_unavailable")
            computed = calculate_usage_micro(
                profile,
                cache_read_tokens=cache_read,
                cache_miss_tokens=cache_miss,
                output_tokens=output,
            )
            reserved = int(ledger["reserved_micro"])
            settled = min(computed, reserved)
            self._settle_account_and_control(repo, control, ledger, settled, moment)
            ledger.update(
                status="settled",
                settled_micro=settled,
                cache_read_tokens=cache_read,
                cache_miss_tokens=cache_miss,
                output_tokens=output,
                updated_at=now_iso,
            )
            repo.save_ledger(ledger, now_iso)
            return cast(dict[str, Any], ledger)

    def release(self, ledger_id: str, *, now: datetime | None = None) -> dict[str, Any]:
        if not isinstance(ledger_id, str) or not ledger_id.strip():
            raise ServiceError("invalid_request")
        moment = self._now(now)
        now_iso = moment.isoformat()
        with self._repositories.transaction() as tx:
            repo = self._repo(tx)
            repo.begin_immediate()
            control = self._locked_control(repo, moment)
            rolled = self._roll_daily(control, moment)
            ledger = repo.get_ledger(ledger_id, for_update=True)
            if ledger is None:
                raise ServiceError("trial_ledger_not_found")
            status = str(ledger["status"])
            if status == "released":
                if rolled:
                    self._save_control(repo, control, moment)
                return cast(dict[str, Any], ledger)
            if status == "settled":
                raise ServiceError("trial_ledger_settled")
            if status == "pending_reconciliation":
                raise ServiceError("trial_ledger_pending_reconciliation")
            self._release_account_and_control(repo, control, ledger, moment)
            ledger.update(status="released", updated_at=now_iso)
            repo.save_ledger(ledger, now_iso)
            return cast(dict[str, Any], ledger)

    def mark_pending(self, ledger_id: str, *, now: datetime | None = None) -> dict[str, Any]:
        if not isinstance(ledger_id, str) or not ledger_id.strip():
            raise ServiceError("invalid_request")
        moment = self._now(now)
        now_iso = moment.isoformat()
        with self._repositories.transaction() as tx:
            repo = self._repo(tx)
            repo.begin_immediate()
            control = self._locked_control(repo, moment)
            rolled = self._roll_daily(control, moment)
            ledger = repo.get_ledger(ledger_id, for_update=True)
            if ledger is None:
                raise ServiceError("trial_ledger_not_found")
            status = str(ledger["status"])
            if status == "pending_reconciliation":
                if rolled:
                    self._save_control(repo, control, moment)
                return cast(dict[str, Any], ledger)
            if status == "settled":
                raise ServiceError("trial_ledger_settled")
            if status == "released":
                raise ServiceError("trial_ledger_released")
            if rolled:
                self._save_control(repo, control, moment)
            ledger.update(status="pending_reconciliation", updated_at=now_iso)
            repo.save_ledger(ledger, now_iso)
            return cast(dict[str, Any], ledger)

    # -- admin operations --------------------------------------------------
    def revoke_code(
        self,
        code_id: str,
        reason: str | None = None,
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        try:
            code_id = _require_text(code_id, "code_id", max_length=128, allow_star=False)
        except ValueError:
            raise ServiceError("invalid_request") from None
        cleaned_reason = self._clean_reason(reason)
        moment = self._now(now)
        now_iso = moment.isoformat()
        with self._repositories.transaction() as tx:
            repo = self._repo(tx)
            repo.begin_immediate()
            existing = _code_is_revoked(repo.list_revoked_codes(), code_id)
            row = repo.revoke_code(code_id, cleaned_reason, now_iso)
        return {
            "code_id": row["code_id"],
            "reason": row["reason"],
            "revoked_at": row["revoked_at"],
            "already_revoked": existing,
        }

    @staticmethod
    def _clean_reason(reason: Any) -> str | None:
        if reason is None:
            return None
        if not isinstance(reason, str):
            raise ServiceError("invalid_request")
        cleaned = reason.strip()
        if not cleaned:
            return None
        if len(cleaned) > 1000:
            raise ServiceError("invalid_request")
        return cleaned

    def revoke_batch(
        self,
        code_ids: Iterable[str],
        reason: str | None = None,
        *,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        if isinstance(code_ids, (str, bytes)):
            raise ServiceError("invalid_request")
        cleaned_reason = self._clean_reason(reason)
        unique_ids: list[str] = []
        for raw_id in code_ids:
            try:
                code_id = _require_text(raw_id, "code_id", max_length=128, allow_star=False)
            except ValueError:
                raise ServiceError("invalid_request") from None
            if code_id not in unique_ids:
                unique_ids.append(code_id)
        if not unique_ids:
            return []
        moment = self._now(now)
        now_iso = moment.isoformat()
        results: list[dict[str, Any]] = []
        with self._repositories.transaction() as tx:
            repo = self._repo(tx)
            repo.begin_immediate()
            for code_id in unique_ids:
                existing = _code_is_revoked(repo.list_revoked_codes(), code_id)
                row = repo.revoke_code(code_id, cleaned_reason, now_iso)
                results.append(
                    {
                        "code_id": row["code_id"],
                        "reason": row["reason"],
                        "revoked_at": row["revoked_at"],
                        "already_revoked": existing,
                    }
                )
        return results

    def revoke_batch_prefix(
        self,
        prefix: str,
        reason: str | None = None,
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Revoke every offline-minted code whose cid starts with `prefix`.

        The wildcard marker is stored inside `revoked_invite_codes.code_id` as
        `prefix + '*'.` Exact cids never contain '*', so the marker cannot
        collide with a real invitation.  This is what lets the CLI revoke an
        offline-issued batch without a manifest.
        """

        try:
            prefix = _require_text(prefix, "prefix", max_length=127, allow_star=False)
        except ValueError:
            raise ServiceError("invalid_request") from None
        cleaned_reason = self._clean_reason(reason)
        pattern = prefix + "*"
        moment = self._now(now)
        now_iso = moment.isoformat()
        with self._repositories.transaction() as tx:
            repo = self._repo(tx)
            repo.begin_immediate()
            existing = _code_is_revoked(repo.list_revoked_codes(), prefix + "probe")
            row = repo.revoke_code(pattern, cleaned_reason, now_iso)
        return {
            "prefix": prefix,
            "pattern": pattern,
            "reason": row["reason"],
            "revoked_at": row["revoked_at"],
            "already_revoked": existing,
        }

    def pause(self, *, now: datetime | None = None) -> dict[str, Any]:
        return self._set_paused(True, now=now)

    def resume(self, *, now: datetime | None = None) -> dict[str, Any]:
        return self._set_paused(False, now=now)

    def _set_paused(self, paused: bool, *, now: datetime | None) -> dict[str, Any]:
        moment = self._now(now)
        with self._repositories.transaction() as tx:
            repo = self._repo(tx)
            repo.begin_immediate()
            control = self._locked_control(repo, moment)
            self._roll_daily(control, moment)
            control["paused"] = paused
            self._save_control(repo, control, moment)
            return self._control_summary(control)

    def set_budget(
        self,
        total_micro: int,
        daily_micro: int,
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if (
            not _is_int(total_micro)
            or total_micro < 0
            or total_micro > _MAX_BIGINT
            or not _is_int(daily_micro)
            or daily_micro < 0
            or daily_micro > _MAX_BIGINT
        ):
            raise ServiceError("invalid_budget")
        moment = self._now(now)
        with self._repositories.transaction() as tx:
            repo = self._repo(tx)
            repo.begin_immediate()
            control = self._locked_control(repo, moment)
            self._roll_daily(control, moment)
            control["total_budget_micro"] = total_micro
            control["daily_budget_micro"] = daily_micro
            self._save_control(repo, control, moment)
            return self._control_summary(control)

    def reconcile(
        self,
        ledger_id: str,
        *,
        settle_micro: int | None = None,
        release: bool = False,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if not isinstance(ledger_id, str) or not ledger_id.strip():
            raise ServiceError("invalid_request")
        if release and settle_micro is not None:
            raise ServiceError("invalid_reconcile_request")
        if settle_micro is not None and (
            not _is_int(settle_micro) or settle_micro < 0 or settle_micro > _MAX_BIGINT
        ):
            raise ServiceError("invalid_reconcile_amount")
        moment = self._now(now)
        now_iso = moment.isoformat()
        with self._repositories.transaction() as tx:
            repo = self._repo(tx)
            repo.begin_immediate()
            control = self._locked_control(repo, moment)
            rolled = self._roll_daily(control, moment)
            ledger = repo.get_ledger(ledger_id, for_update=True)
            if ledger is None:
                raise ServiceError("trial_ledger_not_found")
            status = str(ledger["status"])
            if status == "settled":
                if release:
                    raise ServiceError("trial_ledger_settled")
                if rolled:
                    self._save_control(repo, control, moment)
                return cast(dict[str, Any], ledger)
            if status == "released":
                if not release:
                    raise ServiceError("trial_ledger_released")
                if rolled:
                    self._save_control(repo, control, moment)
                return cast(dict[str, Any], ledger)
            if status != "pending_reconciliation":
                raise ServiceError("trial_ledger_not_pending")
            if release:
                self._release_account_and_control(repo, control, ledger, moment)
                ledger.update(status="released", updated_at=now_iso)
                repo.save_ledger(ledger, now_iso)
                return cast(dict[str, Any], ledger)
            reserved = int(ledger["reserved_micro"])
            settled = reserved if settle_micro is None else min(int(settle_micro), reserved)
            self._settle_account_and_control(repo, control, ledger, settled, moment)
            ledger.update(
                status="settled",
                settled_micro=settled,
                updated_at=now_iso,
            )
            repo.save_ledger(ledger, now_iso)
            return cast(dict[str, Any], ledger)

    def ban_user(self, user_id: str, *, now: datetime | None = None) -> dict[str, Any]:
        if not isinstance(user_id, str) or not user_id.strip():
            raise ServiceError("invalid_request")
        moment = self._now(now)
        now_iso = moment.isoformat()
        with self._repositories.transaction() as tx:
            repo = self._repo(tx)
            repo.begin_immediate()
            repo.lock_user(user_id)
            user_status = repo.get_user_status(user_id)
            if user_status is None:
                raise ServiceError("user_not_found")
            repo.ban_account(user_id, now_iso)
            repo.disable_user_by_id(user_id, now_iso)
            revoked_sessions = repo.count_active_sessions(user_id)
            repo.revoke_user_sessions(user_id, now_iso)
            account = repo.get_account(user_id, for_update=False)
        return {
            "user_id": user_id,
            "banned": True,
            "user_status": "disabled",
            "trial_bound": account is not None,
            "trial_status": str(account["status"]) if account is not None else "unbound",
            "revoked_sessions": revoked_sessions,
        }

    def ban_code(
        self,
        code_id: str,
        reason: str | None = None,
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        try:
            code_id = _require_text(code_id, "code_id", max_length=128, allow_star=False)
        except ValueError:
            raise ServiceError("invalid_request") from None
        cleaned_reason = self._clean_reason(reason)
        moment = self._now(now)
        now_iso = moment.isoformat()
        with self._repositories.transaction() as tx:
            repo = self._repo(tx)
            repo.begin_immediate()
            existing = _code_is_revoked(repo.list_revoked_codes(), code_id)
            row = repo.revoke_code(code_id, cleaned_reason, now_iso)
            redemption = repo.get_redemption(code_id)
            user_id = None if redemption is None else redemption["user_id"]
            banned = False
            trial_status = "unbound"
            revoked_sessions = 0
            if user_id is not None:
                repo.lock_user(user_id)
                if repo.get_user_status(user_id) is not None:
                    repo.ban_account(user_id, now_iso)
                    repo.disable_user_by_id(user_id, now_iso)
                    revoked_sessions = repo.count_active_sessions(user_id)
                    repo.revoke_user_sessions(user_id, now_iso)
                    account = repo.get_account(user_id, for_update=False)
                    trial_status = str(account["status"]) if account is not None else "unbound"
                    banned = True
        return {
            "code_id": code_id,
            "revoked": True,
            "already_revoked": existing,
            "reason": row["reason"],
            "revoked_at": row["revoked_at"],
            "user_id": user_id,
            "banned": banned,
            "trial_status": trial_status,
            "revoked_sessions": revoked_sessions,
        }

    def report(self, date: str | None = None, *, now: datetime | None = None) -> dict[str, Any]:
        moment = self._now(now)
        today = moment.date().isoformat()
        report_date = today
        if date is not None:
            if not isinstance(date, str):
                raise ServiceError("invalid_date")
            try:
                parsed_date = _date_from_iso(date)
            except ValueError:
                raise ServiceError("invalid_date") from None
            report_date = parsed_date
        with self._repositories.transaction() as tx:
            repo = self._repo(tx)
            control = repo.get_control(for_update=False)
            account_counts = repo.account_counts()
            ledger_counts = repo.ledger_status_counts()
            redemptions = repo.redemption_count()
            issued_short_codes = repo.invite_code_count()
            revoked_count = len(repo.list_revoked_codes())
            historical_rows: list[dict[str, Any]] | None = None
            if date is not None and control is not None and date != control["daily_date_utc"]:
                historical_rows = repo.list_ledger_entries()
        if control is None:
            control = {
                "paused": False,
                "total_budget_micro": 0,
                "daily_budget_micro": 0,
                "total_spent_micro": 0,
                "total_reserved_micro": 0,
                "daily_date_utc": "1970-01-01",
                "daily_spent_micro": 0,
                "daily_reserved_micro": 0,
                "updated_at": None,
            }
        control_date = str(control["daily_date_utc"])
        if date is None:
            daily_spent = int(control["daily_spent_micro"]) if control_date == today else 0
            daily_reserved = int(control["daily_reserved_micro"]) if control_date == today else 0
        elif date == control_date:
            daily_spent = int(control["daily_spent_micro"])
            daily_reserved = int(control["daily_reserved_micro"])
        elif date == today:
            daily_spent = 0
            daily_reserved = 0
        else:
            daily_spent = 0
            daily_reserved = 0
            if historical_rows is not None:
                for row in historical_rows:
                    if row["status"] == "settled" and _utc_date_text(row["updated_at"]) == date:
                        daily_spent += int(row["settled_micro"] or 0)
        accounts_summary = {
            "active": int(account_counts.get("active", 0)),
            "exhausted": int(account_counts.get("exhausted", 0)),
            "suspended": int(account_counts.get("suspended", 0)),
        }
        accounts_summary["total"] = sum(accounts_summary.values())
        ledger_summary = {
            "reserved": int(ledger_counts.get("reserved", 0)),
            "settled": int(ledger_counts.get("settled", 0)),
            "released": int(ledger_counts.get("released", 0)),
            "pending_reconciliation": int(ledger_counts.get("pending_reconciliation", 0)),
        }
        ledger_summary["total"] = sum(ledger_summary.values())
        total_budget = int(control["total_budget_micro"])
        total_spent = int(control["total_spent_micro"])
        total_reserved = int(control["total_reserved_micro"])
        daily_budget = int(control["daily_budget_micro"])
        return {
            "generated_at": moment.isoformat(),
            "date": report_date,
            "service_enabled": self._enabled,
            "paused": bool(control["paused"]),
            "total_budget_micro": total_budget,
            "total_spent_micro": total_spent,
            "total_reserved_micro": total_reserved,
            "total_remaining_micro": max(0, total_budget - total_spent - total_reserved),
            "daily_date_utc": report_date,
            "daily_budget_micro": daily_budget,
            "daily_spent_micro": daily_spent,
            "daily_reserved_micro": daily_reserved,
            "daily_remaining_micro": max(0, daily_budget - daily_spent - daily_reserved),
            "accounts": accounts_summary,
            "account_counts": dict(accounts_summary),
            "redemptions": redemptions,
            "issued_short_codes": issued_short_codes,
            "revoked_codes": revoked_count,
            "ledger": ledger_summary,
        }


def _parse_utc_timestamp(value: Any) -> datetime:
    if isinstance(value, datetime):
        return _coerce_utc(value)
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return _coerce_utc(parsed)
    raise ValueError("timestamp is not a datetime or ISO text")


def _date_from_iso(value: str) -> str:
    if len(value) != 10:
        raise ValueError("date must be YYYY-MM-DD")
    return date.fromisoformat(value).isoformat()
