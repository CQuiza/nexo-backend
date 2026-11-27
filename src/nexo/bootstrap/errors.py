from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import JSONResponse

from nexo.bootstrap.logging import get_logger, get_request_id
from nexo.shared.domain.errors import NexoError

logger = get_logger(__name__)


class FieldError(BaseModel):
    field: str
    code: str
    message: str


class ProblemDetail(BaseModel):
    type: str = "about:blank"
    title: str
    status: int
    detail: str | None = None
    instance: str | None = None
    request_id: str | None = None
    errors: list[FieldError] | None = None


def problem_response(
    request: Request,
    *,
    status: int,
    title: str,
    detail: str | None = None,
    code: str = "about:blank",
    errors: list[FieldError] | None = None,
) -> JSONResponse:
    problem = ProblemDetail(
        type=f"https://nexo.dev/problems/{code}" if code != "about:blank" else "about:blank",
        title=title,
        status=status,
        detail=detail,
        instance=request.url.path,
        request_id=get_request_id(),
        errors=errors,
    )
    return JSONResponse(
        status_code=status,
        content=problem.model_dump(exclude_none=True),
        media_type="application/problem+json",
    )


def _validation_errors(exc: RequestValidationError) -> list[FieldError]:
    result: list[FieldError] = []
    for error in exc.errors():
        location = [
            str(part) for part in error.get("loc", ()) if part not in {"body", "query", "path"}
        ]
        result.append(
            FieldError(
                field=".".join(location) or "body",
                code=str(error.get("type", "invalid")),
                message=str(error.get("msg", "Valor inválido")),
            )
        )
    return result


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(NexoError)
    async def nexo_error_handler(request: Request, exc: NexoError) -> JSONResponse:
        return problem_response(
            request,
            status=exc.status_code,
            title=exc.title,
            detail=exc.detail,
            code=exc.code,
            errors=[FieldError(**item) for item in exc.errors] if exc.errors else None,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return problem_response(
            request,
            status=422,
            title="Error de validación",
            detail="La solicitud contiene datos inválidos.",
            code="validation-error",
            errors=_validation_errors(exc),
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        detail = exc.detail if isinstance(exc.detail, str) else None
        response = problem_response(
            request,
            status=exc.status_code,
            title="Error HTTP",
            detail=detail,
            code="http-error",
        )
        if exc.headers:
            response.headers.update(exc.headers)
        return response

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled_exception", path=request.url.path)
        return problem_response(
            request,
            status=500,
            title="Error interno",
            detail="Ocurrió un error inesperado. Usa el request_id para soporte.",
            code="internal-error",
        )


def error_payload(exc: NexoError) -> dict[str, Any]:
    """Utilidad para pruebas y tareas que necesitan el payload sin HTTP."""
    return {
        "type": f"https://nexo.dev/problems/{exc.code}",
        "title": exc.title,
        "status": exc.status_code,
        "detail": exc.detail,
        "errors": exc.errors,
    }
