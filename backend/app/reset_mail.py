import logging
import smtplib
import ssl
from email.message import EmailMessage

from app.config import Settings

logger = logging.getLogger(__name__)


def send_password_reset(settings: Settings, recipient: str, token: str) -> None:
    url = f"{settings.public_app_url.rstrip('/')}/reset-password#token={token}"
    message = EmailMessage()
    message["From"] = settings.smtp_from
    message["To"] = recipient
    message["Subject"] = "Reset your Meskel Square Parking password"
    message.set_content(
        f"Use this link to reset your password:\n{url}\n\n"
        f"The link expires in {settings.password_reset_minutes} minutes. "
        "If you did not request a reset, you can ignore this email."
    )
    context = ssl.create_default_context()
    try:
        if settings.smtp_tls_mode == "implicit":
            client = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=10, context=context)
        else:
            client = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10)
        with client:
            if settings.smtp_tls_mode == "starttls":
                client.starttls(context=context)
            if settings.smtp_username:
                client.login(settings.smtp_username, settings.smtp_password)
            client.send_message(message)
    except (OSError, smtplib.SMTPException):
        logger.warning("Password reset email could not be delivered.")
