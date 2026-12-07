from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from schronisko_bot.http_client import HttpResponse
from schronisko_bot.models import (
    DayCell,
    RoomCalendar,
    RoomDefinition,
    RoomOffer,
    SearchRoomResult,
    ShelterConfig,
    StayMatch,
    WatchAlertItem,
    WatchConfig,
    WatchEvaluationResult,
)
from schronisko_bot.notifiers import (
    DiscordNotifier,
    EmailSmtpNotifier,
    NtfyNotifier,
    TelegramNotifier,
    build_notifiers_from_env,
)
from schronisko_bot.notifiers.base import format_alert_telegram_html, format_alert_text
from schronisko_bot.providers.base import BookingProvider, ProviderError
from schronisko_bot.runner import MonitorRunner
from schronisko_bot.state import StateStore


class _FakeNotifierClient:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str, Any, dict[str, str] | None]] = []

    def post_json(
        self,
        url: str,
        payload: dict[str, Any],
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        self.requests.append(("POST_JSON", url, payload, headers))
        return HttpResponse(status=200, body='{"ok":true}', headers={}, url=url)

    def post_bytes(
        self,
        url: str,
        data: bytes,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        self.requests.append(("POST_BYTES", url, data, headers))
        return HttpResponse(status=200, body="ok", headers={}, url=url)


def _sample_result(num_stays: int = 1) -> WatchEvaluationResult:
    shelter = ShelterConfig(
        id="piec-stawow",
        name="Schronisko Górskie PTTK w Dolinie Pięciu Stawów Polskich",
        provider="hotres_v4",
        oid=3956,
        rid=23965,
        ref="piecstawow.pl",
        lang="pl",
        guest_mode="fixed_adult_1",
        booking_base_url="https://booking.hotres.pl/v4_step1",
        info_url="https://piecstawow.pl/rezerwacje/",
        rooms=[],
    )
    watch = WatchConfig(
        id="w1",
        name="Weekendy w 2-os <Test>",
        shelter="piec-stawow",
        people=2,
        arrival=date(2027, 5, 14),
        departure=date(2027, 5, 16),
        max_stays_per_alert=100,
    )
    alerts = []
    for idx in range(num_stays):
        arr = date(2027, 5, 1 + (idx % 25))
        dep = date(2027, 5, 3 + (idx % 25))
        stay = StayMatch(
            arrival=arr,
            departure=dep,
            nights=2,
            rooms=[
                RoomOffer(
                    tid=30909,
                    name="Pokój 2 osobowy z pojedynczymi łóżkami & łóżko",
                    unit_type="whole_room",
                    capacity=2,
                    category="2-os",
                    available_units=1,
                    units_needed=1,
                    max_guests=2,
                    price_per_unit_total=Decimal("760.00"),
                    total_price_for_group=Decimal("760.00"),
                )
            ],
            fits_in_single_room=True,
            booking_url=f"https://booking.hotres.pl/v4_step1?oid=3956&arrival={arr}&departure={dep}",
        )
        alerts.append(WatchAlertItem(stay=stay, reason="new_stay", details=[]))
    return WatchEvaluationResult(watch=watch, shelter=shelter, matches=[a.stay for a in alerts], alerts=alerts)


def test_notifiers_formatting_chunking_and_ascii_headers(monkeypatch: Any) -> None:
    res = _sample_result(num_stays=1)
    txt = format_alert_text(res)
    assert "Dolinie Pięciu Stawów Polskich" in txt
    assert "760,00 zł" in txt

    tg_html = format_alert_telegram_html(res)
    assert "&lt;Test&gt;" in tg_html
    assert "&amp;" in tg_html
    assert '<a href="https://booking.hotres.pl/v4_step1?' in tg_html

    fake = _FakeNotifierClient()
    tg = TelegramNotifier("tok123", "chat456", client=fake)  # type: ignore[arg-type]
    dc = DiscordNotifier("https://discord.com/api/webhooks/1/2", client=fake)  # type: ignore[arg-type]
    nt = NtfyNotifier("moje-schronisko", client=fake)  # type: ignore[arg-type]

    long_res = _sample_result(num_stays=45)
    tg.send_alert(long_res)
    dc.send_alert(long_res)
    nt.send_alert(res)

    tg_calls = [c for c in fake.requests if "api.telegram.org" in c[1]]
    dc_calls = [c for c in fake.requests if "discord.com" in c[1]]
    nt_calls = [c for c in fake.requests if "ntfy.sh" in c[1]]

    assert len(tg_calls) >= 2
    assert all(len(c[2]["text"]) <= 4000 for c in tg_calls)
    assert len(dc_calls) >= 3
    assert all(len(c[2]["content"]) <= 1950 for c in dc_calls)

    # Nagłówek Title dla ntfy musi być bezpieczny dla latin-1/ASCII
    nt_headers = nt_calls[0][3]
    assert nt_headers is not None
    nt_headers["Title"].encode("ascii")
    assert "Pieciu Stawow" in nt_headers["Title"]
    assert "Dolinie Pięciu Stawów" in nt_calls[0][2].decode("utf-8")

    # Test SMTP z mockiem
    sent_messages: list[EmailMessage] = []

    class _FakeSMTP:
        def __init__(self, host: str, port: int, timeout: int = 20) -> None:
            pass

        def __enter__(self) -> _FakeSMTP:
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def ehlo(self) -> None:
            pass

        def starttls(self) -> None:
            pass

        def login(self, user: str, password: str) -> None:
            pass

        def send_message(self, msg: EmailMessage) -> None:
            sent_messages.append(msg)

    monkeypatch.setattr("schronisko_bot.notifiers.email_smtp.smtplib.SMTP", _FakeSMTP)
    mailer = EmailSmtpNotifier(
        host="smtp.example.com",
        port=587,
        user="bot@example.com",
        password="secret",
        sender="bot@example.com",
        recipients=["user@example.com"],
    )
    mailer.send_alert(res)
    assert len(sent_messages) == 1
    assert "Weekendy" in str(sent_messages[0]["Subject"])


def test_build_notifiers_from_env() -> None:
    notifiers = build_notifiers_from_env(
        {
            "TELEGRAM_BOT_TOKEN": "t",
            "TELEGRAM_CHAT_ID": "c",
            "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/1/2",
            "NTFY_TOPIC": "tatry",
            "SMTP_HOST": "smtp.example.com",
            "SMTP_USER": "u",
            "SMTP_PASSWORD": "p",
            "SMTP_TO": "a@example.com,b@example.com",
        }
    )
    assert [n.name for n in notifiers] == ["telegram", "discord", "ntfy", "email"]


class _RecordingProvider(BookingProvider):
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calendar_calls: list[list[int] | None] = []
        self.price_calls: list[tuple[date, date]] = []

    def fetch_room_calendars(
        self,
        shelter: ShelterConfig,
        tids: list[int] | None = None,
    ) -> dict[int, RoomCalendar]:
        self.calendar_calls.append(tids)
        if self.fail:
            raise ProviderError("HTTP 503 Service Unavailable")
        d1, d2, d3 = date(2027, 5, 14), date(2027, 5, 15), date(2027, 5, 16)
        return {
            tid: RoomCalendar(
                tid=tid,
                room_name=f"Room {tid}",
                days={
                    d: DayCell(d, 2, False, False, 1, 30, True, False, False)
                    for d in (d1, d2, d3)
                },
            )
            for tid in (tids or [])
        }

    def fetch_stay_prices(
        self,
        shelter: ShelterConfig,
        arrival: date,
        departure: date,
    ) -> dict[int, SearchRoomResult]:
        self.price_calls.append((arrival, departure))
        return {
            30909: SearchRoomResult(
                tid=30909,
                rid=23965,
                name="Pokój 2-os",
                available_units=1,
                price_total=Decimal("777.00"),
            )
        }

    def build_booking_url(self, shelter: ShelterConfig, arrival: date, departure: date) -> str:
        return f"https://booking.hotres.pl/v4_step1?oid={shelter.oid}&arrival={arrival}&departure={departure}"


class _MemoryNotifier:
    name = "memory"

    def __init__(self) -> None:
        self.alerts: list[WatchAlertItem] = []
        self.errors: list[tuple[str, int]] = []

    def send_alert(self, result: WatchEvaluationResult) -> None:
        self.alerts.extend(result.alerts)

    def send_error(self, watch_name: str, shelter_name: str, error: str, consecutive: int) -> None:
        self.errors.append((watch_name, consecutive))


def test_runner_deduplicates_shelter_requests_and_triggers_error_after_3(
    tmp_path: Path, monkeypatch: Any
) -> None:
    shelter = ShelterConfig(
        id="piec-stawow",
        name="Pięć Stawów",
        provider="hotres_v4",
        oid=3956,
        rid=23965,
        ref="piecstawow.pl",
        lang="pl",
        guest_mode="fixed_adult_1",
        booking_base_url="https://booking.hotres.pl/v4_step1",
        info_url="https://piecstawow.pl/rezerwacje/",
        rooms=[
            RoomDefinition(30909, "2-os", "whole_room", 2, "2-os", Decimal("380")),
            RoomDefinition(30908, "4-os A", "bed", 4, "multi", Decimal("150")),
        ],
    )
    watches = [
        WatchConfig(
            id="w1",
            name="W1",
            shelter="piec-stawow",
            people=2,
            arrival=date(2027, 5, 14),
            departure=date(2027, 5, 16),
            room_categories=("2-os",),
            fetch_prices=True,
        ),
        WatchConfig(
            id="w2",
            name="W2",
            shelter="piec-stawow",
            people=2,
            arrival=date(2027, 5, 14),
            departure=date(2027, 5, 16),
            fetch_prices=True,
        ),
    ]

    provider = _RecordingProvider()
    monkeypatch.setattr("schronisko_bot.runner.get_provider", lambda name, client: provider)

    notifier = _MemoryNotifier()
    state = StateStore(tmp_path / "state.json")
    state.load()

    runner = MonitorRunner({"piec-stawow": shelter}, client=None, notifiers=[notifier])  # type: ignore[arg-type]
    now = datetime(2027, 5, 1, 10, 0, tzinfo=timezone.utc)

    # dry_run nie zapisuje pliku stanu ani nie wysyła alertów
    res_dry = runner.run_monitor(watches, state, today=date(2027, 5, 1), now=now, dry_run=True)
    assert len(res_dry) == 2
    assert len(notifier.alerts) == 0
    assert not (tmp_path / "state.json").exists()
    # Kalendarz pobrany raz dla obu reguł, ceny pobrane raz dzięki price_cache
    assert len(provider.calendar_calls) == 1
    assert provider.calendar_calls[0] == [30909, 30908]
    assert len(provider.price_calls) == 1

    # Normalny run zapisuje stan i wysyła alerty z ceną live (777.00)
    state_real = StateStore(tmp_path / "state.json")
    state_real.load()
    res_real = runner.run_monitor(watches, state_real, today=date(2027, 5, 1), now=now)
    assert (tmp_path / "state.json").exists()
    assert len(notifier.alerts) == 2
    assert res_real[0].matches[0].rooms[0].total_price_for_group == Decimal("777.00")
    assert res_real[0].matches[0].rooms[0].price_is_estimated is False

    # Test powiadomienia błędu dopiero przy 3. kolejnym błędzie
    failing_provider = _RecordingProvider(fail=True)
    monkeypatch.setattr("schronisko_bot.runner.get_provider", lambda name, client: failing_provider)
    runner_fail = MonitorRunner({"piec-stawow": shelter}, client=None, notifiers=[notifier])  # type: ignore[arg-type]
    for expected_errors in (0, 0, 2, 2):
        runner_fail.run_monitor(watches, state_real, today=date(2027, 5, 1), now=now)
        assert len(notifier.errors) == expected_errors
