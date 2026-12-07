"""SMTP delivery for transactional, support, and localized marketing messages."""
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import parseaddr

from app.core.config import settings


class DeliveryNotConfigured(RuntimeError):
    pass


class DeliveryFailed(RuntimeError):
    pass


_ALLOWED_HEADERS = {"Reply-To", "List-Unsubscribe", "List-Unsubscribe-Post"}


def missing_configuration() -> list[str]:
    missing: list[str] = []
    if not (settings.SMTP_HOST or "").strip():
        missing.append("SMTP_HOST")
    sender = (settings.SMTP_FROM or "").strip()
    sender_address = parseaddr(sender)[1]
    if not sender_address or "@" not in sender_address or any(ch in sender for ch in "\r\n"):
        missing.append("SMTP_FROM")
    try:
        if not 1 <= int(settings.SMTP_PORT) <= 65535:
            raise ValueError
    except (TypeError, ValueError):
        missing.append("SMTP_PORT")
    username = (settings.SMTP_USERNAME or "").strip()
    password = settings.SMTP_PASSWORD.get_secret_value() if settings.SMTP_PASSWORD else ""
    if bool(username) != bool(password):
        missing.append("SMTP_USERNAME and SMTP_PASSWORD")
    return missing


def is_configured() -> bool:
    return not missing_configuration()


def send(*, to: str, subject: str, body: str, html_body: str | None = None,
         headers: dict[str, str] | None = None) -> None:
    if not is_configured():
        raise DeliveryNotConfigured("SMTP is not fully configured")
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = settings.SMTP_FROM or "", to, subject
    for name, value in (headers or {}).items():
        if name not in _ALLOWED_HEADERS or "\r" in value or "\n" in value:
            raise DeliveryFailed("Invalid email header")
        msg[name] = value
    msg.set_content(body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")
    try:
        context = ssl.create_default_context()
        smtp_type = smtplib.SMTP_SSL if settings.SMTP_USE_SSL else smtplib.SMTP
        options = {"timeout": 15}
        if settings.SMTP_USE_SSL:
            options["context"] = context
        with smtp_type(settings.SMTP_HOST, settings.SMTP_PORT, **options) as smtp:
            if not settings.SMTP_USE_SSL and settings.SMTP_STARTTLS:
                smtp.starttls(context=ssl.create_default_context())
            if settings.SMTP_USERNAME and settings.SMTP_PASSWORD:
                smtp.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD.get_secret_value())
            smtp.send_message(msg)
    except (OSError, smtplib.SMTPException) as exc:
        raise DeliveryFailed(type(exc).__name__) from None
