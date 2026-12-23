from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit


def tenant_base_url(
    *,
    frontend_url: str,
    public_root_domain: str = "",
    tenant_slug: str | None = None,
    tenant_domain: str | None = None,
) -> str:
    """URL base del frontend para un tenant.

    Usa el dominio primario del tenant si existe; si no, deriva
    ``<slug>.<public_root_domain>``. Conserva esquema, puerto y path base
    configurados en ``FRONTEND_URL``.
    """
    base = urlsplit(frontend_url.strip())
    host = (tenant_domain or "").strip().lower().rstrip(".")
    if not host and tenant_slug:
        root = (public_root_domain or "").strip().lower().strip(".")
        if root:
            host = f"{tenant_slug.strip().lower()}.{root}"
    if not host:
        host = base.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    port = base.port
    netloc = f"{host}:{port}" if port is not None else host
    return urlunsplit((base.scheme or "https", netloc, base.path.rstrip("/"), "", ""))


def tenant_link(
    *,
    frontend_url: str,
    public_root_domain: str = "",
    tenant_slug: str | None = None,
    tenant_domain: str | None = None,
    path: str,
) -> str:
    base = tenant_base_url(
        frontend_url=frontend_url,
        public_root_domain=public_root_domain,
        tenant_slug=tenant_slug,
        tenant_domain=tenant_domain,
    )
    return f"{base}/{path.lstrip('/')}"
