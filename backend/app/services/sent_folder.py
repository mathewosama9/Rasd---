"""Keep a copy of each outreach email in the customer's own Sent folder.

SMTP only hands a message over; most hosts (Hostinger, cPanel, Zoho...) do not file it under Sent, so the customer
opens their mailbox and it looks as if nothing was sent. After a successful send the copy is added over IMAP with
the same login. Best effort: the email has already left, so a problem here is logged and never raised.
"""

import asyncio
import imaplib
import logging
import re
import socket
import ssl
import time
from email import policy
from email.message import EmailMessage

from app.core.safe_http import UnsafeURLError, public_addresses
from app.services.mailer import SmtpConfig

log = logging.getLogger(__name__)

PORT = 993
TIMEOUT = 10  # seconds per network step
TOTAL_TIMEOUT = 25
# These file SMTP mail under Sent themselves: a second copy would show every email twice.
SAVES_ITSELF = ("gmail.com", "googlemail.com", "google.com", "office365.com", "outlook.com")
NAMES = ("sent", "inbox.sent", "sent items", "sent messages", "inbox.sent items", "inbox.sent messages")
_LIST = re.compile(rb'^\((?P<flags>[^)]*)\) (?:"[^"]*"|NIL) (?P<name>.+)$')


def imap_host(smtp_host: str) -> str | None:
    """smtp.example.com -> imap.example.com, mail.example.com as it is; None when no copy is needed or known."""
    host = smtp_host.strip().lower().rstrip(".")
    if any(host == d or host.endswith("." + d) for d in SAVES_ITSELF):
        return None
    first, _, rest = host.partition(".")
    if first == "smtp" and "." in rest:
        return f"imap.{rest}"
    return host if first == "mail" else None


class _Imap(imaplib.IMAP4_SSL):
    """Dials the address that was checked to be public; TLS still verifies the host name."""

    def __init__(self, host: str, pinned_ip: str) -> None:
        self._pinned_ip = pinned_ip
        super().__init__(host, PORT, ssl_context=ssl.create_default_context(), timeout=TIMEOUT)

    def _create_socket(self, timeout: float | None) -> socket.socket:
        sock = socket.create_connection((self._pinned_ip, self.port), timeout)
        return self.ssl_context.wrap_socket(sock, server_hostname=self.host)


def sent_mailbox(lines: list) -> str | None:
    """The Sent folder in a LIST reply, still quoted: the one the server marks \\Sent, else a usual name."""
    by_name = None
    for line in lines:
        m = _LIST.match(line) if isinstance(line, bytes) else None
        if m is None:
            continue
        name = m["name"].decode("ascii", "replace").strip()
        if b"\\sent" in m["flags"].lower().split():
            return name
        if by_name is None and name.strip('"').lower().replace("/", ".") in NAMES:
            by_name = name
    return by_name


def _append_sync(host: str, ip: str, username: str, password: str, raw: bytes) -> bool:
    box = _Imap(host, ip)
    try:
        box.login(username, password)
        folder = sent_mailbox(box.list()[1])
        if folder is None:
            return False
        return box.append(folder, r"(\Seen)", imaplib.Time2Internaldate(time.time()), raw)[0] == "OK"
    finally:
        try:
            box.logout()
        except (OSError, imaplib.IMAP4.error):
            pass


async def save_copy(cfg: SmtpConfig, msg: EmailMessage) -> bool:
    """Add `msg`, which `cfg` just sent, to the Sent folder. Never raises."""
    host = imap_host(cfg.host)
    if host is None or not cfg.username or not cfg.password:
        return False
    try:
        ip = (await public_addresses(host))[0]
        raw = msg.as_bytes(policy=policy.SMTP)
        saved = await asyncio.wait_for(
            asyncio.to_thread(_append_sync, host, ip, cfg.username, cfg.password, raw), TOTAL_TIMEOUT
        )
    except UnsafeURLError:
        saved, error = False, "host"
    except Exception as exc:  # noqa: BLE001 - the email is out already; only the type is logged (no secrets)
        saved, error = False, type(exc).__name__
    else:
        error = None if saved else "no_folder"
    if not saved:
        log.warning("outreach email sent, but not copied to the Sent folder: %s", error, extra={"imap_host": host})
    return saved
