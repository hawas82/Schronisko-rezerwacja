"""Rejestr i budowanie kanałów powiadomień na podstawie zmiennych środowiskowych."""

from __future__ import annotations

import logging
import os
from typing import Mapping

from schronisko_bot.http_client import HttpClient
from schronisko_bot.notifiers.base import Notifier, NotifierError
from schronisko_bot.notifiers.discord import DiscordNotifier
from schronisko_bot.notifiers.email_smtp import EmailSmtpNotifier
from schronisko_bot.notifiers.ntfy import NtfyNotifier
from schronisko_bot.notifiers.telegram import TelegramNotifier

logger = logging.getLogger(__name__)


def build_notifiers_from_env(
    env: Mapping[str, str] | None = None,
    client: HttpClient | None = None,
) -> list[Notifier]:
    """Automatycznie włącza skonfigurowane kanały powiadomień ze zmiennych środowiskowych / Secrets."""
    source = os.environ if env is None else env
    http = client or HttpClient(request_delay_s=0.0)
    notifiers: list[Notifier] = []

    tg_token = source.get("TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat = source.get("TELEGRAM_CHAT_ID", "").strip()
    if tg_token and tg_chat:
        notifiers.append(TelegramNotifier(tg_token, tg_chat, client=http))
    elif tg_token or tg_chat:
        logger.warning(
            "Konfiguracja Telegram jest niepełna (wymagane TELEGRAM_BOT_TOKEN i TELEGRAM_CHAT_ID)."
        )

    discord_url = source.get("DISCORD_WEBHOOK_URL", "").strip()
    if discord_url:
        notifiers.append(DiscordNotifier(discord_url, client=http))

    ntfy_topic = source.get("NTFY_TOPIC", "").strip()
    if ntfy_topic:
        ntfy_server = source.get("NTFY_SERVER", "https://ntfy.sh").strip() or "https://ntfy.sh"
        ntfy_token = source.get("NTFY_TOKEN", "").strip() or None
        notifiers.append(
            NtfyNotifier(ntfy_topic, server=ntfy_server, token=ntfy_token, client=http)
        )

    smtp_host = source.get("SMTP_HOST", "").strip()
    smtp_user = source.get("SMTP_USER", "").strip()
    smtp_password = source.get("SMTP_PASSWORD", "").strip()
    smtp_to = source.get("SMTP_TO", "").strip()
    if smtp_host and smtp_user and smtp_password and smtp_to:
        raw_port = source.get("SMTP_PORT", "587").strip() or "587"
        try:
            smtp_port = int(raw_port)
        except ValueError:
            logger.warning("Niepoprawny SMTP_PORT '%s', używam domyślnego 587.", raw_port)
            smtp_port = 587
        smtp_from = source.get("SMTP_FROM", "").strip() or smtp_user
        recipients = [addr.strip() for addr in smtp_to.split(",") if addr.strip()]
        if recipients:
            notifiers.append(
                EmailSmtpNotifier(
                    host=smtp_host,
                    port=smtp_port,
                    user=smtp_user,
                    password=smtp_password,
                    sender=smtp_from,
                    recipients=recipients,
                )
            )
    elif any(source.get(k, "").strip() for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_TO")):
        logger.warning(
            "Konfiguracja SMTP jest niepełna (wymagane SMTP_HOST, SMTP_USER, SMTP_PASSWORD, SMTP_TO)."
        )

    return notifiers


__all__ = [
    "DiscordNotifier",
    "EmailSmtpNotifier",
    "Notifier",
    "NotifierError",
    "NtfyNotifier",
    "TelegramNotifier",
    "build_notifiers_from_env",
]
