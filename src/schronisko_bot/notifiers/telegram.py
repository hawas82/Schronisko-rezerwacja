"""Kanał powiadomień Telegram Bot API."""

from __future__ import annotations

import html

from schronisko_bot.http_client import HttpClient, HttpRequestError
from schronisko_bot.models import WatchEvaluationResult
from schronisko_bot.notifiers.base import (
    Notifier,
    NotifierError,
    chunk_lines,
    format_alert_telegram_html,
)

TELEGRAM_MAX_MESSAGE_LEN = 4000


class TelegramNotifier(Notifier):
    """Wysyła powiadomienia przez Telegram Bot API (`sendMessage`)."""

    name = "telegram"

    def __init__(
        self,
        bot_token: str,
        chat_id: str,
        client: HttpClient | None = None,
    ) -> None:
        self.bot_token = bot_token.strip()
        self.chat_id = chat_id.strip()
        self.client = client or HttpClient(request_delay_s=0.0)

    def send_alert(self, result: WatchEvaluationResult) -> None:
        body = format_alert_telegram_html(result)
        for chunk in chunk_lines(body, TELEGRAM_MAX_MESSAGE_LEN):
            self._send_html(chunk)

    def send_error(
        self,
        watch_name: str,
        shelter_name: str,
        error: str,
        consecutive: int,
    ) -> None:
        msg = (
            f"⚠️ <b>Błąd monitora schroniska ({consecutive}. raz z rzędu)</b>\n"
            f"Schronisko: {html.escape(shelter_name)}\n"
            f"Reguła: {html.escape(watch_name)}\n"
            f"Szczegóły: <code>{html.escape(error[:500])}</code>"
        )
        self._send_html(msg)

    def _send_html(self, text: str) -> None:
        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        payload = {
            "chat_id": self.chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        try:
            resp = self.client.post_json(url, payload)
        except HttpRequestError as exc:
            raise NotifierError(f"Telegram: błąd połączenia: {exc}") from exc
        if resp.status < 200 or resp.status >= 300:
            raise NotifierError(f"Telegram: HTTP {resp.status}: {resp.body[:300]}")
