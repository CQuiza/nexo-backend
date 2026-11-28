from __future__ import annotations

from typing import Any


class NexoError(Exception):
    """Error de dominio con traducción HTTP segura."""

    code: str = "nexo-error"
    status_code: int = 400
    title: str = "Error de NEXO"

    def __init__(
        self,
        detail: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
        title: str | None = None,
        errors: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(detail)
        self.detail = detail
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code
        if title is not None:
            self.title = title
        self.errors = errors


class NotFoundError(NexoError):
    code = "not-found"
    status_code = 404
    title = "Recurso no encontrado"


class ConflictError(NexoError):
    code = "conflict"
    status_code = 409
    title = "Conflicto"


class ValidationError(NexoError):
    code = "validation-error"
    status_code = 422
    title = "Error de validación"


class ForbiddenError(NexoError):
    code = "forbidden"
    status_code = 403
    title = "Acceso denegado"


class QuotaExceededError(NexoError):
    code = "quota-exceeded"
    status_code = 429
    title = "Cuota excedida"


class PayloadTooLargeError(NexoError):
    code = "payload-too-large"
    status_code = 413
    title = "Archivo demasiado grande"


class UnauthenticatedError(NexoError):
    code = "unauthenticated"
    status_code = 401
    title = "No autenticado"


class InvalidCredentialsError(UnauthenticatedError):
    code = "invalid-credentials"
    title = "Credenciales inválidas"


class InvalidCursorError(NexoError):
    code = "invalid-cursor"
    status_code = 400
    title = "Cursor inválido"


class RateLimitError(NexoError):
    code = "rate-limit"
    status_code = 429
    title = "Demasiadas solicitudes"


class UpstreamError(NexoError):
    code = "upstream-error"
    status_code = 502
    title = "Servicio externo no disponible"


class TenantNotResolvedError(NotFoundError):
    code = "tenant-not-resolved"
    title = "Tenant no resuelto"


class TenantSuspendedError(ForbiddenError):
    code = "tenant-suspended"
    title = "Tenant suspendido"


class TenantArchivedError(NotFoundError):
    code = "tenant-archived"
    title = "Tenant archivado"


class PlatformAdminRequiredError(ForbiddenError):
    code = "platform-admin-required"
    title = "Credencial de plataforma inválida"


class ImpersonationError(ForbiddenError):
    code = "impersonation-invalid"
    title = "Impersonación inválida"
