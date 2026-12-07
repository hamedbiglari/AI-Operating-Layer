"""SMTP delivery for transactional, support, and localized marketing messages."""
import smtplib
from email.message import EmailMessage

from app.core.config import settings


class DeliveryNotConfigured(RuntimeError):
    pass


class DeliveryFailed(RuntimeError):
    pass


_ALLOWED_HEADERS = {"Reply-To", "List-Unsubscribe", "List-Unsubscribe-Post"}


def is_configured() -> bool:
    return bool(settings.SMTP_HOST)


def send(*, to: str, subject: str, body: str, html_body: str | None = None,
         headers: dict[str, str] | None = None) -> None:
    if not is_configured():
        raise DeliveryNotConfigured("SMTP is not configured")
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = settings.SMTP_FROM, to, subject
    for name, value in (headers or {}).items():
        if name not in _ALLOWED_HEADERS or "\r" in value or "\n" in value:
            raise DeliveryFailed("Invalid email header")
        msg[name] = value
    msg.set_content(body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")
    try:
        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as smtp:
            if settings.SMTP_STARTTLS:
                smtp.starttls()
            if settings.SMTP_USERNAME and settings.SMTP_PASSWORD:
                smtp.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD.get_secret_value())
            smtp.send_message(msg)
    except (OSError, smtplib.SMTPException) as exc:
        raise DeliveryFailed(type(exc).__name__) from None
