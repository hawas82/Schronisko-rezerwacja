"""Bazowa klasa powiadomień oraz formatery komunikatów po polsku."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date
from decimal import Decimal
import html

from schronisko_bot.config import POLISH_WEEKDAY_SHORT
from schronisko_bot.models import (
    RoomOffer,
    ShelterConfig,
    StayMatch,
    WatchAlertItem,
    WatchEvaluationResult,
)


class NotifierError(RuntimeError):
    """Błąd wysyłki powiadomienia."""


class Notifier(ABC):
    """Abstrakcyjny kanał powiadomień."""

    name: str

    @abstractmethod
    def send_alert(self, result: WatchEvaluationResult) -> None:
        """Wysyła powiadomienie o nowych lub zmienionych dopasowaniach dla reguły."""

    @abstractmethod
    def send_error(
        self,
        watch_name: str,
        shelter_name: str,
        error: str,
        consecutive: int,
    ) -> None:
        """Wysyła alert techniczny o powtarzającym się błędzie pobierania danych."""


def format_currency_amount(
    amount: Decimal | None,
    currency: str = "PLN",
    *,
    is_estimated: bool = False,
) -> str:
    if amount is None:
        return "brak ceny"
    quantized = amount.quantize(Decimal("0.01"))
    formatted = f"{quantized:.2f}".replace(".", ",")
    suffix = "zł" if currency == "PLN" else currency
    prefix = "~" if is_estimated else ""
    return f"{prefix}{formatted} {suffix}"


def reason_label(reason: str) -> str:
    return {
        "new_stay": "NOWY TERMIN",
        "new_room": "NOWY POKÓJ",
        "more_units": "WIĘCEJ MIEJSC",
        "forced": "TEST",
    }.get(reason, reason.upper())


def weekday_span_pl(arrival: date, departure: date) -> str:
    return f"{POLISH_WEEKDAY_SHORT[arrival.weekday()]}–{POLISH_WEEKDAY_SHORT[departure.weekday()]}"


def nights_label_pl(nights: int) -> str:
    if nights == 1:
        return "1 noc"
    if 2 <= nights % 10 <= 4 and not (12 <= nights % 100 <= 14):
        return f"{nights} noce"
    return f"{nights} nocy"


def format_room_offer_line(offer: RoomOffer, people: int) -> str:
    if offer.unit_type == "whole_room":
        avail_txt = f"wolne: {offer.available_units} pok."
        price_txt = format_currency_amount(
            offer.total_price_for_group,
            offer.currency,
            is_estimated=offer.price_is_estimated,
        )
        return f"• {offer.name} ({avail_txt}) — {price_txt}"

    avail_txt = f"wolne: {offer.available_units} łóż."
    unit_price = format_currency_amount(
        offer.price_per_unit_total,
        offer.currency,
        is_estimated=offer.price_is_estimated,
    )
    if people > 1 and offer.total_price_for_group is not None:
        group_price = format_currency_amount(
            offer.total_price_for_group,
            offer.currency,
            is_estimated=offer.price_is_estimated,
        )
        price_part = f"{unit_price}/os. ({group_price} za {people} os.)"
    else:
        price_part = unit_price
    return f"• {offer.name} ({avail_txt}) — {price_part}"


def format_alert_text(result: WatchEvaluationResult) -> str:
    """Formatuje zwięzłe powiadomienie tekstowe (Discord / e-mail / ntfy / logi)."""
    limit = max(1, result.watch.max_stays_per_alert)
    shown = result.alerts[:limit]
    remaining = len(result.alerts) - len(shown)

    lines: list[str] = [
        f"🏔️ WOLNE MIEJSCA — {result.shelter.name}",
        f"Reguła: {result.watch.name} (osoby: {result.watch.people})",
        "",
    ]

    for item in shown:
        stay = item.stay
        badge = reason_label(item.reason)
        lines.append(
            f"📅 [{badge}] {stay.arrival.isoformat()} -> {stay.departure.isoformat()} "
            f"({nights_label_pl(stay.nights)}, {weekday_span_pl(stay.arrival, stay.departure)})"
        )
        if not stay.fits_in_single_room:
            lines.append("⚠️ Brak miejsc dla wszystkich w jednym pokoju — wymagany podział na pokoje")
        for room in stay.rooms:
            lines.append(format_room_offer_line(room, result.watch.people))
        lines.append(f"🔗 Rezerwuj: {stay.booking_url}")
        lines.append("")

    if remaining > 0:
        lines.append(
            f"... oraz {remaining} kolejnych pasujących terminów. "
            "Sprawdź szczegóły w GitHub Actions Job Summary."
        )

    return "\n".join(lines).strip()


def format_alert_telegram_html(result: WatchEvaluationResult) -> str:
    """Formatuje powiadomienie w HTML dla Telegram Bot API (bezpieczne tagi per linia)."""
    limit = max(1, result.watch.max_stays_per_alert)
    shown = result.alerts[:limit]
    remaining = len(result.alerts) - len(shown)

    lines: list[str] = [
        f"🏔️ <b>WOLNE MIEJSCA — {html.escape(result.shelter.name)}</b>",
        f"Reguła: <b>{html.escape(result.watch.name)}</b> (osoby: {result.watch.people})",
        "",
    ]

    for item in shown:
        stay = item.stay
        badge = html.escape(reason_label(item.reason))
        lines.append(
            f"📅 <b>[{badge}] {stay.arrival.isoformat()} → {stay.departure.isoformat()}</b> "
            f"({nights_label_pl(stay.nights)}, {weekday_span_pl(stay.arrival, stay.departure)})"
        )
        if not stay.fits_in_single_room:
            lines.append("⚠️ <i>Wymagany podział grupy między różne pokoje</i>")
        for room in stay.rooms:
            lines.append(html.escape(format_room_offer_line(room, result.watch.people)))
        safe_url = html.escape(stay.booking_url, quote=True)
        lines.append(f'🔗 <a href="{safe_url}">Zarezerwuj ten termin</a>')
        lines.append("")

    if remaining > 0:
        lines.append(f"<i>... oraz {remaining} kolejnych terminów (zobacz GitHub Job Summary).</i>")

    return "\n".join(lines).strip()


def chunk_lines(text: str, max_length: int) -> list[str]:
    """Dzieli wiadomość na fragmenty o długości <= max_length wzdłuż granic linii."""
    if len(text) <= max_length:
        return [text]

    chunks: list[str] = []
    current_lines: list[str] = []
    current_len = 0

    for line in text.splitlines():
        if len(line) > max_length:
            if current_lines:
                chunks.append("\n".join(current_lines))
                current_lines = []
                current_len = 0
            for start in range(0, len(line), max_length):
                chunks.append(line[start : start + max_length])
            continue

        added_len = len(line) + (1 if current_lines else 0)
        if current_len + added_len > max_length:
            chunks.append("\n".join(current_lines))
            current_lines = [line]
            current_len = len(line)
        else:
            current_lines.append(line)
            current_len += added_len

    if current_lines:
        chunks.append("\n".join(current_lines))
    return chunks


def format_adhoc_matches_text(
    shelter: ShelterConfig,
    matches: list[StayMatch],
    *,
    people: int,
    title: str,
) -> str:
    """Formatuje wynik komend ad-hoc (`check`, `calendar`) do czytelnego tekstu."""
    lines: list[str] = [
        f"🏔️ {shelter.name}",
        f"🔎 {title} (osoby: {people})",
        "",
    ]
    if not matches:
        lines.append("Brak wolnych miejsc spełniających podane kryteria.")
        return "\n".join(lines)

    for stay in matches:
        lines.append(
            f"📅 {stay.arrival.isoformat()} -> {stay.departure.isoformat()} "
            f"({nights_label_pl(stay.nights)}, {weekday_span_pl(stay.arrival, stay.departure)})"
        )
        if not stay.fits_in_single_room:
            lines.append("  ⚠️ Brak miejsc dla wszystkich w jednym pokoju (wymagany podział)")
        for room in stay.rooms:
            lines.append("  " + format_room_offer_line(room, people))
        lines.append(f"  🔗 {stay.booking_url}")
        lines.append("")
    return "\n".join(lines).strip()


def format_step_summary_markdown(
    results: list[WatchEvaluationResult],
    *,
    dry_run: bool = False,
) -> str:
    """Buduje podsumowanie Markdown dla $GITHUB_STEP_SUMMARY."""
    lines: list[str] = ["## 🏔️ Monitor dostępności schronisk"]
    if dry_run:
        lines.append("> **Tryb `dry-run`:** powiadomienia i zapis stanu zostały pominięte.")
    lines.append("")
    lines.append("| Reguła | Schronisko | Pasujące terminy | Nowe alerty | Status |")
    lines.append("|---|---|---:|---:|---|")

    for res in results:
        status = f"❌ Błąd: {res.error}" if res.error else "✅ OK"
        lines.append(
            f"| `{res.watch.id}` — {res.watch.name} | {res.shelter.name} | "
            f"{len(res.matches)} | {len(res.alerts)} | {status} |"
        )
    lines.append("")

    for res in results:
        if res.error:
            lines.append(f"### ❌ {res.watch.name}")
            lines.append(f"```\n{res.error}\n```")
            lines.append("")
            continue

        if res.alerts:
            lines.append(f"### 🔔 Nowe alerty: {res.watch.name}")
            for item in res.alerts[:25]:
                stay = item.stay
                badge = reason_label(item.reason)
                lines.append(
                    f"- **[{badge}] {stay.arrival.isoformat()} → {stay.departure.isoformat()}** "
                    f"({nights_label_pl(stay.nights)}, {weekday_span_pl(stay.arrival, stay.departure)}) — "
                    f"[Zarezerwuj]({stay.booking_url})"
                )
                for room in stay.rooms:
                    lines.append(f"  - {format_room_offer_line(room, res.watch.people)[2:]}")
            if len(res.alerts) > 25:
                lines.append(f"- *... i {len(res.alerts) - 25} kolejnych nowych terminów.*")
            lines.append("")
        elif res.matches:
            lines.append(f"### ✅ Aktualnie dostępne (już wcześniej zgłoszone): {res.watch.name}")
            for stay in res.matches[:10]:
                lines.append(
                    f"- **{stay.arrival.isoformat()} → {stay.departure.isoformat()}** "
                    f"({nights_label_pl(stay.nights)}, {weekday_span_pl(stay.arrival, stay.departure)}) — "
                    f"{len(stay.rooms)} opcji — [Zarezerwuj]({stay.booking_url})"
                )
            if len(res.matches) > 10:
                lines.append(f"- *... i {len(res.matches) - 10} kolejnych pasujących terminów.*")
            lines.append("")

    return "\n".join(lines).strip() + "\n"
