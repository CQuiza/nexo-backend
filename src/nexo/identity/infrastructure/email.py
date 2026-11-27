from __future__ import annotations

import asyncio
import smtplib
from email.message import EmailMessage

from nexo.bootstrap.logging import get_logger
from nexo.bootstrap.settings import Settings

logger = get_logger(__name__)


class EmailService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def send_invitation(
        self, *, to: str, tenant_name: str, url: str, expires_hours: int
    ) -> None:
        subject = f"Invitación a {tenant_name} en NEXO"
        body = (
            f"Has sido invitado a {tenant_name} en NEXO.\n\n"
            f"Acepta la invitación aquí: {url}\n\n"
            f"El enlace expira en {expires_hours} horas.\n"
        )
        await self._send(to=to, subject=subject, body=body)

    async def send_password_reset(self, *, to: str, url: str, expires_minutes: int) -> None:
        subject = "Recuperación de contraseña — NEXO"
        body = (
            "Recibimos una solicitud para restablecer tu contraseña.\n\n"
            f"Abre este enlace: {url}\n\n"
            f"El enlace expira en {expires_minutes} minutos.\n"
            "Si no solicitaste el cambio, ignora este correo.\n"
        )
        await self._send(to=to, subject=subject, body=body)

    async def send_notification(
        self, *, to: str, subject: str, body: str, tenant_name: str
    ) -> None:
        header = f"{tenant_name} · NEXO\n\n" if tenant_name else "NEXO\n\n"
        await self._send(to=to, subject=subject, body=header + body + "\n\n— NEXO")

    async def _send(self, *, to: str, subject: str, body: str) -> None:
        smtp_host = self.settings.smtp_host
        if not smtp_host:
            logger.info("email_skipped_no_smtp", to=to, subject=subject)
            return
        await asyncio.to_thread(self._send_sync, smtp_host, to, subject, body)

    def _send_sync(self, smtp_host: str, to: str, subject: str, body: str) -> None:
        message = EmailMessage()
        message["From"] = self.settings.smtp_from or "no-reply@nexo.local"
        message["To"] = to
        message["Subject"] = subject
        message.set_content(body)
        port = self.settings.smtp_port or 587
        with smtplib.SMTP(smtp_host, port, timeout=10) as smtp:
            if self.settings.smtp_tls:
                smtp.starttls()
            if self.settings.smtp_user and self.settings.smtp_password:
                smtp.login(
                    self.settings.smtp_user,
                    self.settings.smtp_password.get_secret_value(),
                )
            smtp.send_message(message)
