"""Plain SMTP sending (any provider: Gmail app password, Brevo, Resend, Amazon SES, Mailgun...).

The platform's own emails use the server settings (`platform_config()`); a customer's outreach goes through their
own mailbox (services/outreach_mail.py), passed in as an `SmtpConfig` and only ever dialled on a public address.
"""

import asyncio
import logging
import smtplib
import socket
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import make_msgid

from app.core.config import get_settings

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SmtpConfig:
    host: str
    port: int
    security: str  # ssl | starttls | none
    username: str | None
    password: str | None
    from_addr: str
    # Customer-supplied hosts: dial only the public address they were checked to resolve to (no internal services).
    pinned_ip: str | None = None


def platform_config() -> SmtpConfig:
    s = get_settings()
    return SmtpConfig(
        host=s.smtp_host or "",
        port=s.smtp_port,
        security=s.smtp_security,
        username=s.smtp_username,
        password=s.smtp_password,
        from_addr=s.smtp_from or "",
    )


def configured() -> bool:
    s = get_settings()
    return bool(s.smtp_host and s.smtp_from)


class _PinnedMixin:
    """Connect to a validated IP while TLS still checks the certificate against the host name."""

    pinned_ip: str | None = None

    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        return super()._get_socket(self.pinned_ip or host, port, timeout)  # type: ignore[misc]


class _SMTP(_PinnedMixin, smtplib.SMTP):
    pass


class _SMTPSSL(_PinnedMixin, smtplib.SMTP_SSL):
    pass


def _send_sync(msg: EmailMessage, cfg: SmtpConfig | None = None) -> None:
    cfg = cfg or platform_config()
    context = ssl.create_default_context()
    server: smtplib.SMTP
    if cfg.security == "ssl":
        server = _SMTPSSL(timeout=20, context=context)
    else:
        server = _SMTP(timeout=20)
    server.pinned_ip = cfg.pinned_ip
    # smtplib only sets the TLS server name in the constructor; set it to the host name, not the dialled IP.
    server._host = cfg.host  # noqa: SLF001
    with server:
        server.connect(cfg.host, cfg.port)  # TLS (ssl or starttls) verifies the certificate against cfg.host
        if cfg.security == "starttls":
            server.starttls(context=context)
        if cfg.username:
            server.login(cfg.username, cfg.password or "")
        server.send_message(msg)


async def deliver(msg: EmailMessage, cfg: SmtpConfig) -> None:
    """Send through `cfg`; raises the SMTP/network error so the caller can record why it failed."""
    await asyncio.to_thread(_send_sync, msg, cfg)


async def send_email(
    to: str, subject: str, text: str, html: str | None = None, headers: dict[str, str] | None = None
) -> bool:
    """Send one platform email; True when the SMTP server accepted it. Never raises (callers run it in the
    background)."""
    s = get_settings()
    if not configured():
        if s.environment == "production":
            log.error("SMTP is not configured; email to %s not sent: %s", to, subject)
        else:
            log.warning("SMTP is not configured; email not sent.\nTo: %s\nSubject: %s\n\n%s", to, subject, text)
        return False
    try:
        msg = EmailMessage()
        msg["From"] = s.smtp_from
        msg["To"] = to
        msg["Subject"] = _one_line(subject)
        msg["Message-ID"] = make_msgid()
        for name, value in (headers or {}).items():
            msg[name] = _one_line(value)
        msg.set_content(text)
        if html:
            msg.add_alternative(html, subtype="html")
        await asyncio.to_thread(_send_sync, msg)
    except Exception:  # noqa: BLE001 - bad address or header, SMTP or network error: report, never raise
        log.exception("Sending email to %s failed", to)
        return False
    return True


def _one_line(value: str) -> str:
    """Header values come from user input (names, companies): a line break would be rejected or inject a header."""
    return " ".join(str(value).split())
