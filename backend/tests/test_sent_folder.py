"""A copy of every outreach email lands in the customer's own Sent folder, and can never break the sending."""

import imaplib
from email import message_from_bytes, policy

import pytest

from app.services import mailer, sent_folder
from app.services import outreach_mail as mail

CFG = mailer.SmtpConfig("smtp.hostinger.com", 465, "ssl", "me@co.example", "pw", "Me <me@co.example>", "93.184.216.34")


@pytest.fixture
def boxes(monkeypatch):
    """SMTP accepts everything; the IMAP step is recorded."""
    out = {"sent": [], "copies": []}

    async def public(host):
        return ["93.184.216.34"]

    def append(host, ip, username, password, raw):
        out["copies"].append((host, username, raw))
        return True

    monkeypatch.setattr(mailer, "_send_sync", lambda msg, cfg=None: out["sent"].append(msg))
    monkeypatch.setattr(sent_folder, "public_addresses", public)
    monkeypatch.setattr(sent_folder, "_append_sync", append)
    return out


async def test_the_sent_email_is_copied_as_it_was_sent(boxes):
    message_id = await mail.send(CFG, "lead@shop.example", "عرض تعاون", "نص الرسالة")
    [(host, username, raw)] = boxes["copies"]
    assert (host, username) == ("imap.hostinger.com", "me@co.example")
    copy = message_from_bytes(raw, policy=policy.default)
    assert copy["Message-ID"] == message_id == boxes["sent"][0]["Message-ID"]
    assert copy["To"] == "lead@shop.example" and copy["Subject"] == "عرض تعاون"
    assert copy.get_content().strip() == "نص الرسالة"
    assert copy["Date"]


async def test_a_failing_copy_never_fails_the_sending(boxes, monkeypatch):
    def broken(*a):
        raise imaplib.IMAP4.error("login failed")

    monkeypatch.setattr(sent_folder, "_append_sync", broken)
    assert await mail.send(CFG, "lead@shop.example", "s", "b")
    assert len(boxes["sent"]) == 1


async def test_nothing_is_copied_when_the_mailbox_refused_the_email(boxes, monkeypatch):
    def refuse(msg, cfg=None):
        raise ConnectionError

    monkeypatch.setattr(mailer, "_send_sync", refuse)
    with pytest.raises(mail.SendFailed):
        await mail.send(CFG, "lead@shop.example", "s", "b")
    assert boxes["copies"] == []


@pytest.mark.parametrize(("smtp", "imap"), [
    ("smtp.hostinger.com", "imap.hostinger.com"), ("smtp.zoho.com", "imap.zoho.com"),
    ("mail.shop.example", "mail.shop.example"),
    ("smtp.gmail.com", None), ("smtp.office365.com", None), ("smtp-mail.outlook.com", None),  # file it themselves
    ("smtp.com", None), ("send.example.com", None),
])
def test_imap_host(smtp, imap):
    assert sent_folder.imap_host(smtp) == imap


def test_the_sent_folder_is_found_by_flag_then_by_name():
    flagged = [rb'() "." "INBOX"', rb'() "." Sent', rb'(\HasNoChildren \Sent) "." "INBOX.Out"']
    assert sent_folder.sent_mailbox(flagged) == '"INBOX.Out"'
    assert sent_folder.sent_mailbox([rb'(\HasNoChildren) "/" "Sent Items"', None]) == '"Sent Items"'
    assert sent_folder.sent_mailbox([rb'() "." INBOX.Sent']) == "INBOX.Sent"
    assert sent_folder.sent_mailbox([rb'(\Drafts) "." Drafts', None]) is None
