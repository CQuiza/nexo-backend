from __future__ import annotations

import hashlib
from datetime import UTC, datetime

import pyotp
import pytest

from nexo.identity.domain.security import (
    SecurityConfig,
    decrypt_secret,
    encrypt_secret,
    generate_recovery_codes,
    hash_recovery_code,
    totp_step,
    verify_recovery_code,
    verify_totp,
)
from nexo.shared.domain.errors import InvalidCredentialsError


def config(**overrides: object) -> SecurityConfig:
    values: dict[str, object] = {
        "secret_key": "test-secret-key",
        "jwt_issuer": "nexo",
        "jwt_audience": "nexo-api",
        "access_token_minutes": 5,
        "mfa_token_minutes": 5,
        "totp_setup_minutes": 10,
        "totp_issuer": "NEXO",
        "password_min_length": 10,
        "refresh_token_days": 7,
        "invitation_hours": 72,
        "password_reset_minutes": 30,
        "login_rate_limit": 5,
        "login_rate_window_seconds": 900,
    }
    values.update(overrides)
    return SecurityConfig(**values)  # type: ignore[arg-type]


def test_recovery_codes_are_long_and_argon2_hashed() -> None:
    codes = generate_recovery_codes()
    assert len(codes) == 8
    assert all(len(code) == 16 for code in codes)
    digest = hash_recovery_code(codes[0])
    assert digest.startswith("$argon2")
    assert verify_recovery_code(codes[0], [digest]) is True
    assert verify_recovery_code("INCORRECTO", [digest]) is False


def test_legacy_recovery_hash_still_verifies() -> None:
    code = "ABCD1234"
    legacy = hashlib.sha256(code.encode()).hexdigest()
    assert verify_recovery_code(code, [legacy]) is True


def test_totp_replay_is_rejected_and_step_is_returned() -> None:
    secret = pyotp.random_base32()
    now = datetime(2026, 11, 25, 12, 0, 10, tzinfo=UTC)
    step = int(now.timestamp() // 30)
    code = pyotp.TOTP(secret).at(step * 30)
    assert totp_step(secret, code, now=now) == step
    current_step = int(datetime.now(UTC).timestamp() // 30)
    current_code = pyotp.TOTP(secret).at(current_step * 30)
    assert verify_totp(secret, current_code) == current_step
    assert verify_totp(secret, current_code, last_used_step=current_step) is None
    assert verify_totp(secret, current_code, last_used_step=current_step - 1) == current_step


def test_totp_encryption_accepts_separate_key_and_legacy_fallback() -> None:
    legacy = config()
    encrypted = encrypt_secret(legacy, "JBSWY3DPEHPK3PXP")
    modern = config(totp_encryption_key="primary-totp-key")
    assert decrypt_secret(modern, encrypted) == "JBSWY3DPEHPK3PXP"
    encrypted_modern = encrypt_secret(modern, "JBSWY3DPEHPK3PXP")
    assert decrypt_secret(modern, encrypted_modern) == "JBSWY3DPEHPK3PXP"
    with pytest.raises(InvalidCredentialsError):
        decrypt_secret(legacy, encrypted_modern)
