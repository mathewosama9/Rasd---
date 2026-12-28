"""The customer's own sending mailbox: settings stored Fernet-encrypted per workspace, and one-at-a-time sending.

Messages always leave from the customer's mailbox, never from the platform's: the settings are read with
`workspace_only=True`, so there is no fallback to the platform row or the server's env.
"""

import logging
import re
import uuid
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import format_datetime, formataddr, make_msgid

from sqlalchemy import func, select
from sqlalchemy import text as sql
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.ratelimit import TooManyRequests, enforce
from app.core.safe_http import UnsafeURLError, public_addresses
from app.models import Business, OutreachActivity
from app.services import credits as credit_svc
from app.services import mailer, sent_folder
from app.services import providers as provider_svc
from app.services.outreach import EMAIL_FAILED, SENT_EMAIL

log = logging.getLogger(__name__)

KEY = "outreach_smtp"
FIELDS = ("host", "port", "security", "username", "password", "from_name", "from_email")
# State kept next to the settings: when a test message last went through, and why automatic sending stopped
# (only "auth" today: the mailbox refused our login). Both are cleared whenever the settings change.
STATE = ("verified_at", "paused")
SECURITY = ("ssl", "starttls", "none")
PORTS = (25, 465, 587, 2525)  # the SMTP submission ports; anything else could reach a non-mail service
PER_MINUTE = 5

# Added under every message (once: a body that already ends with it is left alone).
OPT_OUT = {
    "ar": 'إذا كنتم لا ترغبون في تلقي رسائل منا، يُرجى الرد بكلمة "إلغاء".',
    "en": 'If you\'d prefer not to hear from us, just reply "unsubscribe".',
}
_ARABIC = re.compile(r"[؀-ۿ]")


class NoMailbox(AppError):
    status_code = 409

    def __init__(self) -> None:
        super().__init__("Connect your sending mailbox in Settings first", code="no_mailbox")


class SendFailed(AppError):
    status_code = 502

    def __init__(self, reason: str) -> None:
        super().__init__("Your mailbox did not accept the message", code="send_failed", details={"reason": reason})
        self.reason = reason


async def stored(db: AsyncSession, workspace_id: uuid.UUID) -> dict[str, str]:
    creds, _ = await provider_svc.credentials_for(db, workspace_id, KEY, workspace_only=True)
    return creds


def connected(creds: dict[str, str]) -> bool:
    return bool(creds.get("host") and creds.get("port") and creds.get("from_email"))


def public_view(creds: dict[str, str]) -> dict:
    """What the browser may see: everything but the password, which is only reported as set or not."""
    return {
        "connected": connected(creds),
        "host": creds.get("host") or "",
        "port": int(creds["port"]) if creds.get("port") else 587,
        "security": creds.get("security") or "starttls",
        "username": creds.get("username") or "",
        "from_name": creds.get("from_name") or "",
        "from_email": creds.get("from_email") or "",
        "password_set": bool(creds.get("password")),
        "verified": bool(creds.get("verified_at")),
        "paused": creds.get("paused") or None,
    }


async def save(db: AsyncSession, workspace_id: uuid.UUID, values: dict) -> dict[str, str]:
    """Store the settings in the workspace's own row. An empty password keeps the saved one."""
    data = {k: ("" if values.get(k) is None else str(values[k]).strip()) for k in FIELDS if k in values}
    if not data.get("password"):
        data.pop("password", None)
    data.update(dict.fromkeys(STATE, ""))  # new settings have not been tested yet
    await provider_svc.save_credentials(db, workspace_id, KEY, data)
    return await stored(db, workspace_id)


async def disconnect(db: AsyncSession, workspace_id: uuid.UUID) -> None:
    await provider_svc.save_credentials(db, workspace_id, KEY, dict.fromkeys(FIELDS + STATE, ""))


async def mark_verified(db: AsyncSession, workspace_id: uuid.UUID) -> None:
    """A test message went through: automatic sending may use this mailbox (and resumes if it was paused)."""
    await provider_svc.save_credentials(
        db, workspace_id, KEY, {"verified_at": datetime.now(UTC).isoformat(), "paused": ""}
    )


async def pause(db: AsyncSession, workspace_id: uuid.UUID, reason: str) -> None:
    """Stop automatic sending from this mailbox until the customer fixes it and sends a test again."""
    await provider_svc.save_credentials(db, workspace_id, KEY, {"paused": reason, "verified_at": ""})


def can_auto_send(creds: dict[str, str]) -> bool:
    return connected(creds) and bool(creds.get("verified_at")) and not creds.get("paused")


async def smtp_config(creds: dict[str, str]) -> mailer.SmtpConfig:
    """The mailbox as a connection, pinned to a public address of its host (never an internal service)."""
    if not connected(creds):
        raise NoMailbox()
    port = int(creds["port"])
    if port not in PORTS:
        raise AppError("This port is not allowed for sending mail", code="smtp_port", status_code=422)
    host = creds["host"].strip().lower()
    try:
        ips = await public_addresses(host)
    except UnsafeURLError as exc:
        raise SendFailed("host") from exc
    return mailer.SmtpConfig(
        host=host,
        port=port,
        security=creds.get("security") if creds.get("security") in SECURITY else "starttls",
        username=creds.get("username") or None,
        password=creds.get("password") or None,
        from_addr=formataddr((creds.get("from_name") or "", creds["from_email"])),
        pinned_ip=ips[0],
    )


def is_arabic(text: str) -> bool:
    return bool(_ARABIC.search(text))


def with_opt_out(body: str) -> str:
    """Always add the opt-out line. Only our own exact line counts as present: a body that merely uses the word
    "إلغاء" or "unsubscribe" for something else still gets it."""
    text = body.rstrip()
    if any(line in text for line in OPT_OUT.values()):
        return text
    lang = "ar" if is_arabic(text) else "en"
    return f"{text}\n\n{OPT_OUT[lang]}"


def _reason(exc: Exception) -> str:
    """A short, safe category for the log and the customer; never the server's raw reply (it can echo secrets)."""
    import smtplib
    import socket
    import ssl

    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return "auth"
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return "recipient"
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return "sender"
    if isinstance(exc, ssl.SSLError):
        return "tls"
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "timeout"
    if isinstance(exc, (ConnectionError, OSError, smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected)):
        return "connection"
    return "rejected"


_ADDRESS = re.compile(r"^[^@\s<>,;:\"()\[\]\\]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}$")


def safe_address(value: str) -> str | None:
    """One bare address or None: a scraped value with a line break, a second address or a display name is never
    put into a header."""
    v = (value or "").strip()
    return v if _ADDRESS.match(v) and len(v) <= 254 else None


async def send(cfg: mailer.SmtpConfig, to: str, subject: str, body: str, reply_to: str | None = None) -> str:
    """Send one plain-text message and keep a copy in the Sent folder; returns its Message-ID.
    Raises SendFailed with a short reason."""
    if safe_address(to) is None:
        raise SendFailed("recipient")
    msg = EmailMessage()
    msg["From"] = cfg.from_addr
    msg["To"] = to
    msg["Subject"] = mailer._one_line(subject)  # noqa: SLF001 - same header hygiene as platform mail
    msg["Date"] = format_datetime(datetime.now(UTC))
    message_id = make_msgid(domain=(cfg.from_addr.rsplit("@", 1)[-1].rstrip(">") or None))
    msg["Message-ID"] = message_id
    if reply_to:
        msg["Reply-To"] = reply_to
    sender = cfg.from_addr.rsplit("<", 1)[-1].rstrip(">")
    msg["List-Unsubscribe"] = f"<mailto:{sender}?subject=unsubscribe>"
    msg.set_content(body)
    try:
        await mailer.deliver(msg, cfg)
    except Exception as exc:  # noqa: BLE001 - every failure becomes a recorded email_failed with a reason
        reason = _reason(exc)
        log.warning("outreach email failed", extra={"reason": reason, "error_type": type(exc).__name__})
        raise SendFailed(reason) from exc
    await sent_folder.save_copy(cfg, msg)
    return message_id


async def _serialize(db: AsyncSession, workspace_id: uuid.UUID) -> None:
    """One send at a time per workspace: a transaction lock held until the send is recorded and committed, so
    concurrent requests cannot all pass the daily count before any of them is written."""
    if db.get_bind().dialect.name == "postgresql":
        await db.execute(sql("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"outreach:{workspace_id}"})


async def sent_today(db: AsyncSession, workspace_id: uuid.UUID, now: datetime | None = None) -> int:
    """Emails sent or attempted today (UTC) by this workspace: what the daily limit counts."""
    start = (now or datetime.now(UTC)).replace(hour=0, minute=0, second=0, microsecond=0)
    return (
        await db.scalar(
            select(func.count())
            .select_from(OutreachActivity)
            .join(Business, Business.id == OutreachActivity.business_id)
            .where(
                Business.workspace_id == workspace_id,
                OutreachActivity.type.in_((SENT_EMAIL, EMAIL_FAILED)),
                OutreachActivity.created_at >= start,
            )
        )
        or 0
    )


async def daily_limit(db: AsyncSession) -> int:
    return (await credit_svc.platform_settings(db)).outreach_daily_limit


async def first_sent(db: AsyncSession, workspace_id: uuid.UUID) -> datetime | None:
    """When this workspace sent its first outreach email: the start of its gradual daily limit."""
    return await db.scalar(
        select(func.min(OutreachActivity.created_at))
        .join(Business, Business.id == OutreachActivity.business_id)
        .where(Business.workspace_id == workspace_id, OutreachActivity.type == SENT_EMAIL)
    )


async def check_limits(db: AsyncSession, workspace_id: uuid.UUID) -> None:
    """Per-minute (Redis) and per-day (the activity log) caps on one workspace's outreach emails. The caller must
    record the send (or failure) and commit in the same transaction: the lock taken here lasts until then."""
    await _serialize(db, workspace_id)
    limit = await daily_limit(db)
    if await sent_today(db, workspace_id) >= limit:
        err = TooManyRequests("You reached today's email limit; try again tomorrow")
        err.code = "daily_limit"
        err.details = {"limit": limit}
        raise err
    await enforce(f"outreach:minute:{workspace_id}", PER_MINUTE, 60)
