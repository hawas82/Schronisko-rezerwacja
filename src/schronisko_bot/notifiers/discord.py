"""Kanał powiadomień Discord Webhook."""

from __future__ import annotations

from schronisko_bot.http_client import HttpClient, HttpRequestError
from schronisko_bot.models import WatchEvaluationResult
from schronisko_bot.notifiers.base import (
    Notifier,
    NotifierError,
    chunk_lines,
    format_alert_text,
)

DISCORD_MAX_MESSAGE_LEN = 1950


class DiscordNotifier(Notifier):
    """Wysyła powiadomienia na kanał Discord przez Webhook."""

    name = "discord"

    def __init__(self, webhook_url: str, client: HttpClient | None = None) -> None:
        self.webhook_url = webhook_url.strip()
        self.client = client or HttpClient(request_delay_s=0.0)

    def send_alert(self, result: WatchEvaluationResult) -> None:
        body = format_alert_text(result)
        for chunk in chunk_lines(body, DISCORD_MAX_MESSAGE_LEN):
            self._post_content(chunk)

    def send_error(
        self,
        watch_name: str,
        shelter_name: str,
        error: str,
        consecutive: int,
    ) -> None:
        msg = (
            f"⚠️ **Błąd monitora schroniska ({consecutive}. raz z rzędu)**\n"
            f"Schronisko: {shelter_name}\n"
            f"Reguła: {watch_name}\n"
            f"```text\n{error[:800]}\n```"
        )
        self._post_content(msg)

    def _post_content(self, content: str) -> None:
        try:
            resp = self.client.post_json(self.webhook_url, {"content": content})
        except HttpRequestError as exc:
            raise NotifierError(f"Discord: błąd połączenia: {exc}") from exc
        if resp.status < 200 or resp.status >= 300:
            raise NotifierError(f"Discord: HTTP {resp.status}: {resp.body[:300]}")
