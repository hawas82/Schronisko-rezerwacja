"""Kanał powiadomień push ntfy.sh."""

from __future__ import annotations

import unicodedata

from schronisko_bot.http_client import HttpClient, HttpRequestError
from schronisko_bot.models import WatchEvaluationResult
from schronisko_bot.notifiers.base import Notifier, NotifierError, format_alert_text


def _ascii_header(text: str) -> str:
    """Konwertuje nagłówek HTTP do bezpiecznego ASCII (wymagane przez http.client)."""
    normalized = unicodedata.normalize("NFKD", text.replace("ł", "l").replace("Ł", "L"))
    return normalized.encode("ascii", "ignore").decode("ascii").strip()


class NtfyNotifier(Notifier):
    """Wysyła powiadomienia push na serwer ntfy (domyślnie https://ntfy.sh)."""

    name = "ntfy"

    def __init__(
        self,
        topic: str,
        server: str = "https://ntfy.sh",
        token: str | None = None,
        client: HttpClient | None = None,
    ) -> None:
        self.topic = topic.strip().lstrip("/")
        self.server = (server or "https://ntfy.sh").strip().rstrip("/")
        self.token = token.strip() if token else None
        self.client = client or HttpClient(request_delay_s=0.0)

    def send_alert(self, result: WatchEvaluationResult) -> None:
        body = format_alert_text(result)
        headers: dict[str, str] = {
            "Title": _ascii_header(f"{result.shelter.name}: Wolne miejsca"),
            "Priority": "high",
            "Content-Type": "text/plain; charset=utf-8",
        }
        if result.alerts:
            headers["Click"] = result.alerts[0].stay.booking_url
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        self._post(body, headers)

    def send_error(
        self,
        watch_name: str,
        shelter_name: str,
        error: str,
        consecutive: int,
    ) -> None:
        body = (
            f"Błąd monitora ({consecutive}. raz z rzędu)\n"
            f"Schronisko: {shelter_name}\n"
            f"Reguła: {watch_name}\n"
            f"Szczegóły: {error}"
        )
        headers: dict[str, str] = {
            "Title": _ascii_header(f"Blad monitora: {shelter_name}"),
            "Priority": "default",
            "Content-Type": "text/plain; charset=utf-8",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        self._post(body, headers)

    def _post(self, body: str, headers: dict[str, str]) -> None:
        url = f"{self.server}/{self.topic}"
        try:
            resp = self.client.post_bytes(url, body.encode("utf-8"), headers=headers)
        except HttpRequestError as exc:
            raise NotifierError(f"ntfy: błąd połączenia: {exc}") from exc
        if resp.status < 200 or resp.status >= 300:
            raise NotifierError(f"ntfy: HTTP {resp.status}: {resp.body[:300]}")
