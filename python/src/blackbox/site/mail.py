"""Mail of the site: links and notices only, never a key or trade data (D65).

`SmtpMailer` sends through the mail service over SMTP with TLS or STARTTLS, or unencrypted to a
mail service on this server or in a private network (the settings check that).
`FolderMailer` writes each message as a `.eml` file: for development and tests, where nothing
leaves the computer.
"""

from __future__ import annotations

import smtplib
import ssl
import threading
import time
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
from typing import Protocol


class Mailer(Protocol):
    def send(self, to: str, subject: str, body: str) -> None: ...


def message(sender: str, to: str, subject: str, body: str) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = make_msgid(domain=sender.rsplit("@", 1)[-1].strip(">"))
    msg.set_content(
        body + "\n\n-- \nTrade Blackbox. An independent tool, not the software of any prop firm.\n"
    )
    return msg


class FolderMailer:
    def __init__(self, folder: Path, sender: str = "Trade Blackbox <no-reply@localhost>") -> None:
        self.folder = Path(folder)
        self.sender = sender
        self.sent: list[EmailMessage] = []
        self._lock = threading.Lock()

    def send(self, to: str, subject: str, body: str) -> None:
        msg = message(self.sender, to, subject, body)
        with self._lock:
            self.sent.append(msg)
            self.folder.mkdir(parents=True, exist_ok=True)
            name = f"{time.time_ns()}.eml"
            (self.folder / name).write_bytes(bytes(msg))


class SmtpMailer:
    def __init__(
        self,
        host: str,
        port: int,
        user: str,
        password: str,
        sender: str,
        *,
        security: str | None = None,
    ) -> None:
        self.host, self.port, self.user, self.sender = host, port, user, sender
        self.security = security or ("tls" if port == 465 else "starttls")
        self._password = password

    def __repr__(self) -> str:  # never the password
        return (
            f"SmtpMailer(host={self.host!r}, port={self.port}, security={self.security!r}, "
            f"user={bool(self.user)})"
        )

    def send(self, to: str, subject: str, body: str) -> None:
        msg = message(self.sender, to, subject, body)
        context = ssl.create_default_context()
        if self.security == "tls":
            server: smtplib.SMTP = smtplib.SMTP_SSL(
                self.host, self.port, context=context, timeout=20
            )
        else:
            server = smtplib.SMTP(self.host, self.port, timeout=20)
            if self.security == "starttls":
                server.starttls(context=context)
        with server:
            if self.user:
                server.login(self.user, self._password)
            server.send_message(msg)
