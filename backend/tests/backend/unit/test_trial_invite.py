from __future__ import annotations

import base64
import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from otakuneko_backend.trial_admin import cny_to_micro, main, mint_invite_batch
from otakuneko_services.trial import (
    INVITE_TOKEN_AAD,
    TOKEN_PREFIX,
    AeadInviteCodeVerifier,
    InviteTokenError,
    TrialProfile,
    TrialSettings,
    VerifiedInviteVoucher,
    calculate_usage_micro,
    estimate_reservation_micro,
    generate_short_invite_code,
    hash_short_invite_code,
    load_trial_profiles,
    load_trial_profiles_from_env,
    minimum_next_reserve_micro,
    mint_invite_token,
    normalize_short_invite_code,
    parse_invite_token_secret,
    verify_invite_token,
)

SECRET_BYTES = bytes(range(32))
UPSTREAM_KEY = "sk-live-upstream-secret-value-123"
NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)


def _profile(**overrides: object) -> TrialProfile:
    values: dict[str, object] = {
        "profile_id": "deepseek_chat",
        "display_name": "DeepSeek Chat",
        "model_name": "deepseek-chat",
        "endpoint": "https://api.example.invalid/v1",
        "upstream_api_key": UPSTREAM_KEY,
        "cache_hit_micro_per_1m": 1_100_000,
        "cache_miss_micro_per_1m": 2_100_000,
        "output_micro_per_1m": 3_100_000,
        "max_output_tokens": 100,
    }
    values.update(overrides)
    return TrialProfile(**values)  # type: ignore[arg-type]


def _seal_payload(
    payload: object,
    *,
    key: bytes = SECRET_BYTES,
    prefix: str = TOKEN_PREFIX,
    aad: bytes = INVITE_TOKEN_AAD,
    nonce: bytes = b"\x01" * 12,
) -> str:
    plaintext = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    sealed = AESGCM(key).encrypt(nonce, plaintext, aad)
    blob = base64.urlsafe_b64encode(nonce + sealed).decode("ascii").rstrip("=")
    return f"{prefix}.{blob}"


def test_parse_secret_accepts_raw_bytes_hex_base64url_and_padded_base64url() -> None:
    hex_secret = SECRET_BYTES.hex()
    b64_secret = base64.urlsafe_b64encode(SECRET_BYTES).decode("ascii").rstrip("=")
    padded = b64_secret + "=" * (-len(b64_secret) % 4)
    assert parse_invite_token_secret(SECRET_BYTES) == SECRET_BYTES
    assert parse_invite_token_secret(bytearray(SECRET_BYTES)) == SECRET_BYTES
    assert parse_invite_token_secret(hex_secret) == SECRET_BYTES
    assert parse_invite_token_secret(hex_secret.upper()) == SECRET_BYTES
    assert parse_invite_token_secret(b64_secret) == SECRET_BYTES
    assert parse_invite_token_secret(padded) == SECRET_BYTES
    assert parse_invite_token_secret(f"  {hex_secret}\n") == SECRET_BYTES
    assert parse_invite_token_secret("k" * 32) == b"k" * 32


@pytest.mark.parametrize(
    "value",
    [b"short", bytes(31), bytes(33), "", "   ", "not-a-secret", "0" * 63, "!" * 43, None, 123],
)
def test_parse_secret_rejects_wrong_shapes_without_echoing_secret(value: object) -> None:
    with pytest.raises(ValueError) as captured:
        parse_invite_token_secret(value)  # type: ignore[arg-type]
    if isinstance(value, str) and len(value.strip()) >= 8:
        assert value.strip() not in str(captured.value)


def test_profile_validation_and_repr_hides_upstream_key() -> None:
    profile = _profile()
    assert profile.reasoning_policy == "high"
    assert _profile(reasoning_policy="off").reasoning_policy == "off"
    assert UPSTREAM_KEY not in repr(profile)
    assert UPSTREAM_KEY not in str(profile)
    assert profile.estimate_micro(10) == 331
    assert profile.cost_micro(cache_read_tokens=1, cache_miss_tokens=1, output_tokens=1) == 9
    assert profile.minimum_reserve_micro() == 313

    bad_overrides = [
        {"profile_id": ""},
        {"display_name": "   "},
        {"model_name": ""},
        {"endpoint": ""},
        {"upstream_api_key": ""},
        {"cache_hit_micro_per_1m": -1},
        {"cache_miss_micro_per_1m": True},
        {"output_micro_per_1m": 1.5},
        {"max_output_tokens": 0},
        {"max_output_tokens": -5},
        {"reasoning_policy": "on"},
        {"reasoning_policy": "auto"},
    ]
    for overrides in bad_overrides:
        with pytest.raises(ValueError):
            _profile(**overrides)


def test_profile_validation_error_never_includes_upstream_key() -> None:
    with pytest.raises(ValueError) as captured:
        _profile(upstream_api_key=UPSTREAM_KEY, max_output_tokens=0)
    assert UPSTREAM_KEY not in str(captured.value)


def test_trial_settings_defaults_and_validation() -> None:
    settings = TrialSettings()
    assert settings.max_codes_per_user == 1
    assert settings.disconnect_grace_seconds == 30
    assert TrialSettings(max_codes_per_user=0, disconnect_grace_seconds=0).max_codes_per_user == 0
    assert TrialSettings(disconnect_grace_seconds=2.5).disconnect_grace_seconds == 2.5
    for kwargs in (
        {"max_codes_per_user": -1},
        {"max_codes_per_user": True},
        {"max_codes_per_user": 1.5},
        {"disconnect_grace_seconds": -1},
        {"disconnect_grace_seconds": True},
        {"disconnect_grace_seconds": float("nan")},
        {"disconnect_grace_seconds": float("inf")},
    ):
        with pytest.raises(ValueError):
            TrialSettings(**kwargs)  # type: ignore[arg-type]


def test_mint_verify_roundtrip_payload_has_exact_fields_and_no_upstream_key() -> None:
    token = mint_invite_token(
        SECRET_BYTES,
        cid="inv_20261221_0001",
        profile="deepseek_chat",
        budget_micro=5_000_000,
        exp=1798761600,
        nonce=b"\x00" * 12,
    )
    assert token.startswith("otk1.")
    assert token.count(".") == 1
    blob = token.split(".", 1)[1]
    assert "=" not in blob
    assert UPSTREAM_KEY not in token
    raw = base64.urlsafe_b64decode(blob + "=" * (-len(blob) % 4))
    assert len(raw) > 28
    nonce, sealed = raw[:12], raw[12:]
    payload = json.loads(AESGCM(SECRET_BYTES).decrypt(nonce, sealed, INVITE_TOKEN_AAD))
    assert payload == {
        "v": 1,
        "cid": "inv_20261221_0001",
        "profile": "deepseek_chat",
        "budget_micro": 5_000_000,
        "exp": 1798761600,
    }
    assert UPSTREAM_KEY not in json.dumps(payload)
    assert set(payload) == {"v", "cid", "profile", "budget_micro", "exp"}

    verifier = AeadInviteCodeVerifier(SECRET_BYTES, now=lambda: NOW)
    voucher = verifier.verify(token)
    assert voucher == VerifiedInviteVoucher(
        cid="inv_20261221_0001",
        profile="deepseek_chat",
        budget_micro=5_000_000,
        exp=1798761600,
    )
    assert UPSTREAM_KEY not in repr(voucher)
    assert UPSTREAM_KEY not in repr(verifier)
    assert "otk1." not in repr(voucher)
    assert verify_invite_token(token, SECRET_BYTES, now=lambda: NOW) == voucher


def test_mint_without_exp_omits_key_and_is_deterministic_for_fixed_nonce() -> None:
    first = mint_invite_token(
        SECRET_BYTES,
        cid="inv_1",
        profile="deepseek_chat",
        budget_micro=100,
        nonce=b"n" * 12,
    )
    second = mint_invite_token(
        SECRET_BYTES.hex(),
        cid="inv_1",
        profile="deepseek_chat",
        budget_micro=100,
        nonce=b"n" * 12,
    )
    assert first == second
    other_nonce = mint_invite_token(
        SECRET_BYTES,
        cid="inv_1",
        profile="deepseek_chat",
        budget_micro=100,
        nonce=b"m" * 12,
    )
    assert other_nonce != first
    random_token = mint_invite_token(
        SECRET_BYTES, cid="inv_1", profile="deepseek_chat", budget_micro=100
    )
    payload = AeadInviteCodeVerifier(SECRET_BYTES).verify(random_token)
    assert payload.exp is None
    blob = first.split(".", 1)[1]
    raw = base64.urlsafe_b64decode(blob + "=" * (-len(blob) % 4))
    decoded = json.loads(AESGCM(SECRET_BYTES).decrypt(raw[:12], raw[12:], INVITE_TOKEN_AAD))
    assert set(decoded) == {"v", "cid", "profile", "budget_micro"}


def test_mint_validation_rejects_bad_arguments() -> None:
    for kwargs in (
        {"cid": "", "profile": "p", "budget_micro": 1},
        {"cid": "bad*id", "profile": "p", "budget_micro": 1},
        {"cid": "c", "profile": "", "budget_micro": 1},
        {"cid": "c", "profile": "p", "budget_micro": 0},
        {"cid": "c", "profile": "p", "budget_micro": -1},
        {"cid": "c", "profile": "p", "budget_micro": True},
        {"cid": "c", "profile": "p", "budget_micro": 1.5},
        {"cid": "c", "profile": "p", "budget_micro": 1, "exp": 0},
        {"cid": "c", "profile": "p", "budget_micro": 1, "exp": -5},
        {"cid": "c", "profile": "p", "budget_micro": 1, "exp": True},
        {"cid": "c", "profile": "p", "budget_micro": 1, "nonce": b"short"},
    ):
        with pytest.raises(ValueError):
            mint_invite_token(SECRET_BYTES, **kwargs)  # type: ignore[arg-type]


def test_verify_rejects_tampering_wrong_key_and_malformed_tokens() -> None:
    token = mint_invite_token(
        SECRET_BYTES, cid="inv_tamper", profile="deepseek_chat", budget_micro=500
    )
    verifier = AeadInviteCodeVerifier(SECRET_BYTES, now=lambda: NOW)
    assert verifier.verify(token).cid == "inv_tamper"
    prefix, blob = token.split(".", 1)
    replacement = "A" if blob[-1] != "A" else "B"
    tampered = prefix + "." + blob[:-1] + replacement
    malformed = [
        "",
        "not-a-token",
        "otk1",
        "otk1.",
        "otk2." + blob,
        "otk1." + blob + ".extra",
        "otk1.@@@not-base64@@@",
        "otk1.AAAA",
        token + "x",
        " " + token + " ",
        None,
        123,
    ]
    for candidate in malformed:
        if candidate == " " + token + " ":
            # Surrounding whitespace is harmless for copied invite codes.
            assert verifier.verify(candidate).cid == "inv_tamper"
            continue
        with pytest.raises(InviteTokenError) as captured:
            verifier.verify(candidate)  # type: ignore[arg-type]
        assert captured.value.code == "invalid_invite_code"
        assert token not in str(captured.value)
    with pytest.raises(InviteTokenError) as captured:
        verifier.verify(tampered)
    assert captured.value.code == "invalid_invite_code"
    with pytest.raises(InviteTokenError) as captured:
        AeadInviteCodeVerifier(bytes(32), now=lambda: NOW).verify(token)
    assert captured.value.code == "invalid_invite_code"


def test_verify_rejects_wrong_version_extra_fields_and_invalid_payload_types() -> None:
    verifier = AeadInviteCodeVerifier(SECRET_BYTES, now=lambda: NOW)
    valid = {"v": 1, "cid": "inv_1", "profile": "deepseek_chat", "budget_micro": 100}
    bad_payloads: list[object] = [
        {**valid, "v": 2},
        {**valid, "v": True},
        {**valid, "v": 1.0},
        {**valid, "extra": "field"},
        {"v": 1, "cid": "inv_1", "profile": "deepseek_chat"},
        {**valid, "cid": ""},
        {**valid, "cid": "bad*id"},
        {**valid, "cid": 123},
        {**valid, "profile": ""},
        {**valid, "profile": None},
        {**valid, "budget_micro": 0},
        {**valid, "budget_micro": -10},
        {**valid, "budget_micro": True},
        {**valid, "budget_micro": 1.5},
        {**valid, "budget_micro": "100"},
        {**valid, "exp": "tomorrow"},
        {**valid, "exp": True},
        {**valid, "exp": 1.5},
        ["not", "an", "object"],
    ]
    for payload in bad_payloads:
        with pytest.raises(InviteTokenError) as captured:
            verifier.verify(_seal_payload(payload))
        assert captured.value.code == "invalid_invite_code"

    # Envelope prefix, AAD, and payload version are all bound into AEAD verification.
    with pytest.raises(InviteTokenError):
        verifier.verify(_seal_payload(valid, prefix="otk2"))
    with pytest.raises(InviteTokenError):
        verifier.verify(_seal_payload(valid, aad=b"otakuneko-trial-invite:otk2:v1"))
    with pytest.raises(InviteTokenError):
        verifier.verify(_seal_payload(valid, aad=b""))


def test_verify_rejects_expired_tokens_at_and_after_exp() -> None:
    exp = int((NOW + timedelta(hours=1)).timestamp())
    token = mint_invite_token(
        SECRET_BYTES, cid="inv_exp", profile="deepseek_chat", budget_micro=100, exp=exp
    )
    assert AeadInviteCodeVerifier(SECRET_BYTES, now=lambda: NOW).verify(token).exp == exp
    at_exp = datetime.fromtimestamp(exp, tz=UTC)
    with pytest.raises(InviteTokenError) as captured:
        AeadInviteCodeVerifier(SECRET_BYTES, now=lambda: at_exp).verify(token)
    assert captured.value.code == "invite_code_expired"
    after_exp = at_exp + timedelta(seconds=1)
    with pytest.raises(InviteTokenError) as captured:
        AeadInviteCodeVerifier(SECRET_BYTES, now=lambda: after_exp).verify(token)
    assert captured.value.code == "invite_code_expired"
    # check_expiry=False leaves expiry to the redemption service.
    assert (
        AeadInviteCodeVerifier(SECRET_BYTES, now=lambda: after_exp, check_expiry=False)
        .verify(token)
        .cid
        == "inv_exp"
    )


def test_cost_helpers_round_each_component_up_and_estimate_is_conservative() -> None:
    profile = _profile()
    # hit 1.1, miss 2.1, output 3.1 micro per token -> each component ceil separately.
    assert calculate_usage_micro(profile, 1, 1, 1) == 2 + 3 + 4
    assert calculate_usage_micro(profile, 10, 10, 10) == 11 + 21 + 31
    assert calculate_usage_micro(profile, 0, 0, 0) == 0
    assert calculate_usage_micro(profile, 2, 0, 0) == 3
    assert estimate_reservation_micro(profile, 0) == 310
    assert estimate_reservation_micro(profile, 10) == 21 + 310
    assert minimum_next_reserve_micro(profile) == 3 + 310
    for kwargs in (
        {"cache_read_tokens": -1},
        {"cache_miss_tokens": True},
        {"output_tokens": 1.5},
    ):
        with pytest.raises(ValueError):
            calculate_usage_micro(profile, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        estimate_reservation_micro(profile, -1)


def test_load_trial_profiles_supports_mapping_list_wrapper_and_env() -> None:
    config = {
        "display_name": "DeepSeek Chat",
        "model_name": "deepseek-chat",
        "endpoint": "https://api.example.invalid/v1",
        "upstream_api_key": UPSTREAM_KEY,
        "cache_hit_micro_per_1m": 1,
        "cache_miss_micro_per_1m": 2,
        "output_micro_per_1m": 3,
        "max_output_tokens": 100,
    }
    mapping = load_trial_profiles(json.dumps({"deepseek_chat": config}))
    assert set(mapping) == {"deepseek_chat"}
    assert mapping["deepseek_chat"].upstream_api_key == UPSTREAM_KEY
    assert mapping["deepseek_chat"].reasoning_policy == "high"
    explicit_off = load_trial_profiles(
        json.dumps({"deepseek_chat": {**config, "reasoning_policy": "off"}})
    )
    assert explicit_off["deepseek_chat"].reasoning_policy == "off"

    as_list = load_trial_profiles([{"profile_id": "deepseek_chat", **config}])
    assert as_list["deepseek_chat"].profile_id == "deepseek_chat"

    wrapped = load_trial_profiles({"profiles": {"deepseek_chat": config}})
    assert wrapped["deepseek_chat"].model_name == "deepseek-chat"

    single = load_trial_profiles({"profile_id": "deepseek_chat", **config})
    assert single["deepseek_chat"].display_name == "DeepSeek Chat"

    from_env = load_trial_profiles_from_env(
        {"OTAKUNEKO_TRIAL_PROFILES_JSON": json.dumps({"deepseek_chat": config})}
    )
    assert from_env["deepseek_chat"].max_output_tokens == 100


def test_load_trial_profiles_errors_are_clear_and_do_not_leak_keys() -> None:
    secret_config = {
        "display_name": "DeepSeek Chat",
        "model_name": "deepseek-chat",
        "endpoint": "https://api.example.invalid/v1",
        "upstream_api_key": UPSTREAM_KEY,
        "cache_hit_micro_per_1m": -1,
        "cache_miss_micro_per_1m": 2,
        "output_micro_per_1m": 3,
        "max_output_tokens": 100,
    }
    with pytest.raises(ValueError) as captured:
        load_trial_profiles({"deepseek_chat": secret_config})
    assert "cache_hit_micro_per_1m" in str(captured.value)
    assert UPSTREAM_KEY not in str(captured.value)

    with pytest.raises(ValueError) as captured:
        load_trial_profiles("{not json")
    assert "valid JSON" in str(captured.value)
    with pytest.raises(ValueError):
        load_trial_profiles("")
    with pytest.raises(ValueError):
        load_trial_profiles({})
    with pytest.raises(ValueError):
        load_trial_profiles({"deepseek_chat": {**secret_config, "unknown": 1}})
    with pytest.raises(ValueError) as captured:
        load_trial_profiles_from_env({})
    assert "OTAKUNEKO_TRIAL_PROFILES_JSON" in str(captured.value)
    with pytest.raises(ValueError) as captured:
        load_trial_profiles_from_env(
            {"OTAKUNEKO_TRIAL_PROFILES_JSON": json.dumps({"deepseek_chat": secret_config})}
        )
    assert "OTAKUNEKO_TRIAL_PROFILES_JSON" in str(captured.value)
    assert UPSTREAM_KEY not in str(captured.value)


def test_cny_to_micro_uses_exact_decimal_conversion() -> None:
    assert cny_to_micro("5") == 5_000_000
    assert cny_to_micro("0.01") == 10_000
    assert cny_to_micro("2.000001") == 2_000_001
    assert cny_to_micro("0") == 0
    for bad in ("", "abc", "-1", "NaN", "Infinity", "1.0000001"):
        with pytest.raises(ValueError):
            cny_to_micro(bad)


def test_mint_invite_batch_is_offline_and_cli_mint_outputs_cids_and_tokens(
    tmp_path: Path,
) -> None:
    codes = mint_invite_batch(
        SECRET_BYTES,
        batch="inv_20261221",
        count=3,
        profile="deepseek_chat",
        budget_micro=5_000_000,
        expires_at=1798761600,
    )
    assert [code["cid"] for code in codes] == [
        "inv_20261221_0001",
        "inv_20261221_0002",
        "inv_20261221_0003",
    ]
    verifier = AeadInviteCodeVerifier(SECRET_BYTES, now=NOW)
    for code in codes:
        assert code["token"].startswith("otk1.")
        voucher = verifier.verify(code["token"])
        assert voucher.cid == code["cid"]
        assert voucher.profile == "deepseek_chat"
        assert voucher.budget_micro == 5_000_000
        assert voucher.exp == 1798761600
        assert UPSTREAM_KEY not in code["token"]

    stdout = io.StringIO()
    stderr = io.StringIO()
    manifest_path = tmp_path / "manifest.json"
    exit_code = main(
        [
            "mint",
            "--batch",
            "inv_cli",
            "--count",
            "2",
            "--budget-cny",
            "1.50",
            "--profile",
            "deepseek_chat",
            "--expires-days",
            "7",
            "--out",
            str(manifest_path),
        ],
        env={"OTAKUNEKO_INVITE_TOKEN_SECRET": SECRET_BYTES.hex()},
        stdout=stdout,
        stderr=stderr,
        now=NOW,
    )
    assert exit_code == 0
    assert stderr.getvalue() == ""
    lines = stdout.getvalue().strip().splitlines()
    assert len(lines) == 2
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["batch"] == "inv_cli"
    assert manifest["budget_micro"] == 1_500_000
    assert manifest["expires_at"] == int(NOW.timestamp()) + 7 * 86400
    assert [code["cid"] for code in manifest["codes"]] == ["inv_cli_0001", "inv_cli_0002"]
    for line, code in zip(lines, manifest["codes"], strict=True):
        cid, token = line.split(" ", 1)
        assert cid == code["cid"]
        assert token == code["token"]
        voucher = verifier.verify(token)
        assert voucher.cid == cid
        assert voucher.budget_micro == 1_500_000
        assert UPSTREAM_KEY not in stdout.getvalue()
        assert SECRET_BYTES.hex() not in stdout.getvalue()

    # Mint is offline: no DB backend variables are required.
    missing = io.StringIO()
    assert (
        main(
            ["mint", "--batch", "b", "--count", "1", "--budget-cny", "1", "--profile", "p"],
            env={},
            stdout=io.StringIO(),
            stderr=missing,
        )
        == 2
    )
    assert "OTAKUNEKO_INVITE_TOKEN_SECRET" in missing.getvalue()


def test_short_invite_code_generation_normalization_and_keyed_hashing() -> None:
    generated = [generate_short_invite_code() for _ in range(32)]
    assert len(set(generated)) == 32
    for code in generated:
        assert code.startswith("NEKO-")
        assert len(code) == 14
        assert normalize_short_invite_code(code) == code
        body = code[5:].replace("-", "")
        for ambiguous in ("0", "1", "I", "L", "O"):
            assert ambiguous not in body

    sample = generated[0]
    assert normalize_short_invite_code(f"  {sample.lower()}  ") == sample
    assert normalize_short_invite_code(sample.replace("-", " - ")) == sample
    for bad in ("", "NEKO-0000-0000", "NEKO-1111-IIII", "otk1.abc", "NEKO-ABCD-EFG", None, 42):
        assert normalize_short_invite_code(bad) is None

    digest_a = hash_short_invite_code(SECRET_BYTES, sample)
    digest_a_lower = hash_short_invite_code(SECRET_BYTES.hex(), f" {sample.lower()} ")
    digest_b = hash_short_invite_code(bytes(32), sample)
    assert len(digest_a) == 64
    assert digest_a == digest_a_lower
    assert digest_a != digest_b
    assert sample not in digest_a
    assert AeadInviteCodeVerifier(SECRET_BYTES).hash_short_code(sample) == digest_a

    with pytest.raises(InviteTokenError) as captured:
        hash_short_invite_code(SECRET_BYTES, "NEKO-0000-0000")
    assert captured.value.code == "invalid_invite_code"
    assert "NEKO-0000-0000" not in str(captured.value)
