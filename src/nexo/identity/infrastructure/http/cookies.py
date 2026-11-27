from __future__ import annotations

from fastapi import Request, Response

from nexo.bootstrap.settings import Settings


def refresh_cookie_name(settings: Settings, *, platform: bool) -> str:
    return settings.platform_refresh_cookie_name if platform else settings.refresh_cookie_name


def refresh_cookie_path(*, platform: bool) -> str:
    return "/api/v1/platform/auth" if platform else "/api/v1/auth"


def set_auth_cookies(
    response: Response,
    settings: Settings,
    *,
    refresh_token: str,
    csrf_token: str,
    platform: bool,
) -> None:
    secure = settings.cookie_secure or settings.is_production
    max_age = settings.refresh_token_expire_days * 86400
    response.set_cookie(
        key=refresh_cookie_name(settings, platform=platform),
        value=refresh_token,
        max_age=max_age,
        path=refresh_cookie_path(platform=platform),
        httponly=True,
        secure=secure,
        samesite=settings.cookie_samesite,
    )
    response.set_cookie(
        key=settings.csrf_cookie_name,
        value=csrf_token,
        max_age=max_age,
        path="/",
        httponly=False,
        secure=secure,
        samesite=settings.cookie_samesite,
    )


def clear_auth_cookies(response: Response, settings: Settings, *, platform: bool) -> None:
    secure = settings.cookie_secure or settings.is_production
    response.delete_cookie(
        key=refresh_cookie_name(settings, platform=platform),
        path=refresh_cookie_path(platform=platform),
        secure=secure,
        samesite=settings.cookie_samesite,
    )
    response.delete_cookie(
        key=settings.csrf_cookie_name,
        path="/",
        secure=secure,
        samesite=settings.cookie_samesite,
    )


def read_refresh_cookie(request: Request, settings: Settings, *, platform: bool) -> str:
    return request.cookies.get(refresh_cookie_name(settings, platform=platform), "")
