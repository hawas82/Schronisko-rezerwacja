from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from schronisko_bot.cli import main
from schronisko_bot.models import DayCell, RoomCalendar, SearchRoomResult, ShelterConfig
from schronisko_bot.providers.base import BookingProvider

REPO_ROOT = Path(__file__).resolve().parents[1]


class _FakeCliProvider(BookingProvider):
    def fetch_room_calendars(
        self,
        shelter: ShelterConfig,
        tids: list[int] | None = None,
    ) -> dict[int, RoomCalendar]:
        days = {}
        for day_num in range(1, 20):
            d = date(2027, 5, day_num)
            avb = 2 if day_num in (7, 8, 14, 15) else 0
            days[d] = DayCell(
                day=d,
                avb=avb,
                cta=False,
                ctd=False,
                min_nights=1,
                max_nights=30,
                is_available_class=avb > 0,
                is_disabled=avb == 0,
                is_past=False,
            )
        return {
            tid: RoomCalendar(tid=tid, room_name=f"Pokój {tid}", days=days)
            for tid in (tids or [r.tid for r in shelter.rooms])
        }

    def fetch_stay_prices(
        self,
        shelter: ShelterConfig,
        arrival: date,
        departure: date,
    ) -> dict[int, SearchRoomResult]:
        return {
            30909: SearchRoomResult(
                tid=30909,
                rid=23965,
                name="Pokój 2 osobowy z pojedynczymi łóżkami",
                available_units=1,
                price_total=Decimal("760.00"),
            )
        }

    def build_booking_url(self, shelter: ShelterConfig, arrival: date, departure: date) -> str:
        return f"https://booking.hotres.pl/v4_step1?oid={shelter.oid}&arrival={arrival}&departure={departure}"


def test_cli_validate_repo_files(capsys: Any) -> None:
    code = main(
        [
            "validate",
            "--shelters",
            str(REPO_ROOT / "config" / "shelters.toml"),
            "--watches",
            str(REPO_ROOT / "watches.toml"),
        ]
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "piec-stawow" in out
    assert "pokoje=13" in out


def test_cli_validate_missing_file_returns_2(tmp_path: Path, capsys: Any) -> None:
    code = main(["validate", "--shelters", str(tmp_path / "missing.toml")])
    assert code == 2
    assert "Błąd konfiguracji" in capsys.readouterr().err


def test_cli_check_calendar_and_monitor(tmp_path: Path, monkeypatch: Any, capsys: Any) -> None:
    fake_provider = _FakeCliProvider()
    monkeypatch.setattr("schronisko_bot.cli.get_provider", lambda name, client: fake_provider)
    monkeypatch.setattr("schronisko_bot.runner.get_provider", lambda name, client: fake_provider)

    summary_check = tmp_path / "summary_check.md"
    code_chk = main(
        [
            "check",
            "--shelters",
            str(REPO_ROOT / "config" / "shelters.toml"),
            "--shelter",
            "piec-stawow",
            "--arrival",
            "2027-05-07",
            "--departure",
            "2027-05-09",
            "--people",
            "2",
            "--category",
            "2-os",
            "--summary-file",
            str(summary_check),
        ]
    )
    assert code_chk == 0
    out_chk = capsys.readouterr().out
    assert "2027-05-07 -> 2027-05-09" in out_chk
    assert "760,00 zł" in out_chk
    assert summary_check.exists()

    code_cal = main(
        [
            "calendar",
            "--shelters",
            str(REPO_ROOT / "config" / "shelters.toml"),
            "--shelter",
            "piec-stawow",
            "--start",
            "2027-05-01",
            "--end",
            "2027-05-19",
            "--nights",
            "2",
            "--weekdays",
            "fri",
            "--people",
            "2",
            "--category",
            "2-os",
        ]
    )
    assert code_cal == 0
    out_cal = capsys.readouterr().out
    assert "2027-05-07 -> 2027-05-09" in out_cal
    assert "2027-05-14 -> 2027-05-16" in out_cal

    summary_mon = tmp_path / "summary_mon.md"
    state_file = tmp_path / "state.json"
    code_mon = main(
        [
            "monitor",
            "--shelters",
            str(REPO_ROOT / "config" / "shelters.toml"),
            "--watches",
            str(REPO_ROOT / "watches.toml"),
            "--state",
            str(state_file),
            "--dry-run",
            "--summary-file",
            str(summary_mon),
        ]
    )
    assert code_mon == 0
    assert not state_file.exists()
    assert "Monitor dostępności schronisk" in summary_mon.read_text(encoding="utf-8")
