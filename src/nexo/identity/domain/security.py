from __future__ import annotations

import base64
import hashlib
import io
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import jwt
import pyotp
import qrcode
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

from nexo.shared.domain.errors import InvalidCredentialsError, ValidationError

ACCESS = "access"
MFA = "mfa"
TOTP_SETUP = "totp_setup"

_hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)


@dataclass(frozen=True)
class SecurityConfig:
    secret_key: str
    jwt_issuer: str
    jwt_audience: str
    access_token_minutes: int
    mfa_token_minutes: int
    totp_setup_minutes: int
    totp_issuer: str
    password_min_length: int
    refresh_token_days: int
    invitation_hours: int
    password_reset_minutes: int
    login_rate_limit: int
    login_rate_window_seconds: int
    mfa_rate_limit: int = 5
    mfa_rate_window_seconds: int = 300
    totp_reset_rate_limit: int = 5
    totp_reset_rate_window_seconds: int = 900
    totp_encryption_key: str | None = None


@dataclass(frozen=True)
class TokenPayload:
    user_id: UUID
    tenant_id: UUID | None
    membership_id: UUID | None
    is_org_admin: bool
    is_platform_admin: bool
    session_id: UUID | None
    amr: list[str]
    kind: str
    email: str


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False


def validate_password(password: str, config: SecurityConfig) -> None:
    if len(password) < config.password_min_length:
        raise ValidationError(
            f"La contraseña debe tener al menos {config.password_min_length} caracteres.",
            errors=[{"field": "password", "code": "too_short", "message": "contraseña corta"}],
        )
    if len(password) > 256:
        raise ValidationError(
            "La contraseña es demasiado larga.",
            errors=[{"field": "password", "code": "too_long", "message": "contraseña larga"}],
        )


def _base_payload(
    config: SecurityConfig,
    *,
    user_id: UUID,
    email: str,
    tenant_id: UUID | None,
    membership_id: UUID | None,
    is_org_admin: bool,
    is_platform_admin: bool,
    session_id: UUID | None,
    amr: list[str],
    kind: str,
    minutes: int,
) -> dict[str, Any]:
    now = datetime.now(UTC)
    return {
        "sub": str(user_id),
        "email": email,
        "tid": str(tenant_id) if tenant_id else None,
        "mid": str(membership_id) if membership_id else None,
        "org": is_org_admin,
        "plat": is_platform_admin,
        "sid": str(session_id) if session_id else None,
        "amr": amr,
        "typ": kind,
        "iss": config.jwt_issuer,
        "aud": config.jwt_audience,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=minutes)).timestamp()),
        "jti": uuid4().hex,
    }


def issue_access_token(
    config: SecurityConfig,
    *,
    user_id: UUID,
    email: str,
    tenant_id: UUID | None,
    membership_id: UUID | None,
    is_org_admin: bool,
    is_platform_admin: bool,
    session_id: UUID,
    amr: list[str],
) -> str:
    payload = _base_payload(
        config,
        user_id=user_id,
        email=email,
        tenant_id=tenant_id,
        membership_id=membership_id,
        is_org_admin=is_org_admin,
        is_platform_admin=is_platform_admin,
        session_id=session_id,
        amr=amr,
        kind=ACCESS,
        minutes=config.access_token_minutes,
    )
    return jwt.encode(payload, config.secret_key, algorithm="HS256")


def issue_mfa_token(
    config: SecurityConfig,
    *,
    user_id: UUID,
    email: str,
    tenant_id: UUID | None,
    membership_id: UUID | None,
    is_org_admin: bool,
    is_platform_admin: bool,
) -> str:
    payload = _base_payload(
        config,
        user_id=user_id,
        email=email,
        tenant_id=tenant_id,
        membership_id=membership_id,
        is_org_admin=is_org_admin,
        is_platform_admin=is_platform_admin,
        session_id=None,
        amr=["pwd"],
        kind=MFA,
        minutes=config.mfa_token_minutes,
    )
    return jwt.encode(payload, config.secret_key, algorithm="HS256")


def issue_totp_setup_token(
    config: SecurityConfig,
    *,
    user_id: UUID,
    email: str,
    tenant_id: UUID | None,
    membership_id: UUID | None,
    is_org_admin: bool,
    is_platform_admin: bool,
) -> str:
    payload = _base_payload(
        config,
        user_id=user_id,
        email=email,
        tenant_id=tenant_id,
        membership_id=membership_id,
        is_org_admin=is_org_admin,
        is_platform_admin=is_platform_admin,
        session_id=None,
        amr=["pwd"],
        kind=TOTP_SETUP,
        minutes=config.totp_setup_minutes,
    )
    return jwt.encode(payload, config.secret_key, algorithm="HS256")


def decode_token(config: SecurityConfig, token: str, *, expected_kind: str) -> TokenPayload:
    try:
        payload = jwt.decode(
            token,
            config.secret_key,
            algorithms=["HS256"],
            audience=config.jwt_audience,
            issuer=config.jwt_issuer,
            options={"require": ["sub", "exp", "iat", "typ"]},
        )
    except jwt.PyJWTError as exc:
        raise InvalidCredentialsError("Token inválido o expirado.") from exc
    if payload.get("typ") != expected_kind:
        raise InvalidCredentialsError("Token inválido para esta operación.")
    return TokenPayload(
        user_id=UUID(str(payload["sub"])),
        tenant_id=UUID(payload["tid"]) if payload.get("tid") else None,
        membership_id=UUID(payload["mid"]) if payload.get("mid") else None,
        is_org_admin=bool(payload.get("org")),
        is_platform_admin=bool(payload.get("plat")),
        session_id=UUID(payload["sid"]) if payload.get("sid") else None,
        amr=[str(item) for item in payload.get("amr", [])],
        kind=str(payload["typ"]),
        email=str(payload.get("email", "")),
    )


def new_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)


API_KEY_SCOPES = frozenset({"catalog:read", "records:read", "stats:read"})


def generate_api_key() -> tuple[str, str, str]:
    raw = f"nexo_{secrets.token_urlsafe(32)}"
    prefix = raw[:12]
    return raw, prefix, hash_token(raw)


def _fernet_for(key: str) -> Fernet:
    derived = base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest())
    return Fernet(derived)


def _fernet(config: SecurityConfig) -> Fernet:
    return _fernet_for(config.totp_encryption_key or config.secret_key)


def encrypt_secret(config: SecurityConfig, value: str) -> str:
    return _fernet(config).encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_secret(config: SecurityConfig, value: str) -> str:
    try:
        return _fernet(config).decrypt(value.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        # Compatibilidad con secretos cifrados antes de separar TOTP_ENCRYPTION_KEY.
        if config.totp_encryption_key:
            try:
                legacy = _fernet_for(config.secret_key)
                return legacy.decrypt(value.encode("ascii")).decode("utf-8")
            except InvalidToken:
                pass
        raise InvalidCredentialsError("No se pudo verificar el segundo factor.") from exc


def generate_totp_secret() -> str:
    return pyotp.random_base32()


def totp_uri(config: SecurityConfig, secret: str, email: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name=config.totp_issuer)


def totp_qr_data_uri(uri: str) -> str:
    image = qrcode.make(uri)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def totp_step(
    secret: str,
    code: str,
    *,
    valid_window: int = 1,
    now: datetime | None = None,
) -> int | None:
    normalized = code.strip().replace(" ", "")
    if len(normalized) != 6 or not normalized.isdigit():
        return None
    current = int((now or datetime.now(UTC)).timestamp() // 30)
    totp = pyotp.TOTP(secret)
    for offset in range(-valid_window, valid_window + 1):
        step = current + offset
        if secrets.compare_digest(normalized, totp.at(step * 30)):
            return step
    return None


def verify_totp(
    secret: str,
    code: str,
    *,
    last_used_step: int | None = None,
) -> int | None:
    step = totp_step(secret, code)
    if step is None:
        return None
    if last_used_step is not None and step <= last_used_step:
        return None
    return step


def generate_recovery_codes(count: int = 8) -> list[str]:
    # 80 bits de entropía, en base32 legible y sin padding.
    return [
        base64.b32encode(secrets.token_bytes(10)).decode("ascii").rstrip("=")
        for _ in range(count)
    ]


def normalize_recovery_code(code: str) -> str:
    return code.replace("-", "").replace(" ", "").upper()


def hash_recovery_code(code: str) -> str:
    return _hasher.hash(normalize_recovery_code(code))


def _matching_recovery_hash(code: str, hashes: list[str]) -> str | None:
    normalized = normalize_recovery_code(code)
    legacy = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    for stored in hashes:
        if stored.startswith("$argon2"):
            try:
                if _hasher.verify(stored, normalized):
                    return stored
            except VerifyMismatchError:
                continue
        elif secrets.compare_digest(legacy, stored):
            return stored
    return None


def verify_recovery_code(code: str, hashes: list[str]) -> bool:
    return _matching_recovery_hash(code, hashes) is not None


def consume_recovery_code(code: str, hashes: list[str]) -> list[str] | None:
    stored = _matching_recovery_hash(code, hashes)
    if stored is None:
        return None
    return [item for item in hashes if item != stored]
