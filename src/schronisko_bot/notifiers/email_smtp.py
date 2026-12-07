"""Kanał powiadomień e-mail przez SMTP (STARTTLS lub SSL)."""

from __future__ import annotations

from email.message import EmailMessage
import smtplib

from schronisko_bot.models import WatchEvaluationResult
from schronisko_bot.notifiers.base import Notifier, NotifierError, format_alert_text


class EmailSmtpNotifier(Notifier):
    """Wysyła powiadomienia e-mail przez serwer SMTP."""

    name = "email"

    def __init__(
        self,
        *,
        host: str,
        port: int,
        user: str,
        password: str,
        sender: str,
        recipients: list[str],
    ) -> None:
        self.host = host.strip()
        self.port = port
        self.user = user.strip()
        self.password = password
        self.sender = sender.strip()
        self.recipients = [r.strip() for r in recipients if r.strip()]

    def send_alert(self, result: WatchEvaluationResult) -> None:
        subject = f"[Schronisko] Wolne miejsca: {result.watch.name} ({len(result.alerts)})"
        body = format_alert_text(result)
        self._send_email(subject, body)

    def send_error(
        self,
        watch_name: str,
        shelter_name: str,
        error: str,
        consecutive: int,
    ) -> None:
        subject = f"[Schronisko] Błąd monitora ({consecutive}x): {shelter_name}"
        body = (
            f"Schronisko: {shelter_name}\n"
            f"Reguła: {watch_name}\n"
            f"Kolejne błędy: {consecutive}\n\n"
            f"Szczegóły:\n{error}"
        )
        self._send_email(subject, body)

    def _send_email(self, subject: str, body: str) -> None:
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = self.sender
        msg["To"] = ", ".join(self.recipients)
        msg.set_content(body, subtype="plain", charset="utf-8")

        try:
            if self.port == 465:
                with smtplib.SMTP_SSL(self.host, self.port, timeout=20) as smtp:
                    if self.user and self.password:
                        smtp.login(self.user, self.password)
                    smtp.send_message(msg)
            else:
                with smtplib.SMTP(self.host, self.port, timeout=20) as smtp:
                    smtp.ehlo()
                    smtp.starttls()
                    smtp.ehlo()
                    if self.user and self.password:
                        smtp.login(self.user, self.password)
                    smtp.send_message(msg)
        except (OSError, smtplib.SMTPException) as exc:
            raise NotifierError(f"SMTP: nie udało się wysłać wiadomości: {exc}") from exc
