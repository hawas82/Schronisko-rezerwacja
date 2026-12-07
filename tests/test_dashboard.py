from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
from typing import Any

from schronisko_bot.cli import main
from schronisko_bot.dashboard import (
    FLAG_CTA,
    FLAG_CTD,
    FLAG_DISABLED,
    FLAG_PAST,
    build_dashboard_payload,
    detect_open_horizon,
    encode_day_cell,
    export_dashboard_site,
)
from schronisko_bot.models import (
    DayCell,
    RoomCalendar,
    RoomDefinition,
    SearchRoomResult,
    ShelterConfig,
    StayMatch,
    WatchConfig,
    WatchEvaluationResult,
)
from schronisko_bot.providers.base import BookingProvider
from schronisko_bot.providers.hotres_v4 import parse_calendar_cells
from schronisko_bot.runner import MonitorRunner
from schronisko_bot.state import StateStore

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = Path(__file__).parent / "fixtures"


def test_encode_day_cell_and_detect_open_horizon() -> None:
    cell_full = DayCell(
        day=date(2027, 6, 2),
        avb=1,
        cta=True,
        ctd=True,
        min_nights=2,
        max_nights=14,
        is_available_class=False,
        is_disabled=True,
        is_past=True,
    )
    assert encode_day_cell(cell_full) == [
        1,
        FLAG_DISABLED | FLAG_PAST | FLAG_CTA | FLAG_CTD,
        2,
        14,
    ]

    html = (FIXTURES_DIR / "hotres_adjust_30909.html").read_text(encoding="utf-8")
    cal = RoomCalendar(tid=30909, room_name="Pokój 2-os", days=parse_calendar_cells(html))
    # 2027-06-01..03 mają avb=1, ale cDis oraz cta=1 -> prawdziwy horyzont kończy się 2027-05-31
    assert detect_open_horizon({30909: cal}) == "2027-05-31"


def test_build_payload_and_export_dashboard_site(tmp_path: Path) -> None:
    shelter = ShelterConfig(
        id="piec-stawow",
        name="Schronisko PTTK w Dolinie Pięciu Stawów Polskich",
        provider="hotres_v4",
        oid=3956,
        rid=23965,
        ref="piecstawow.pl",
        lang="pl",
        guest_mode="fixed_adult_1",
        booking_base_url="https://booking.hotres.pl/v4_step1",
        info_url="https://piecstawow.pl/rezerwacje/",
        rooms=[
            RoomDefinition(30909, "Pokój 2 osobowy z pojedynczymi łóżkami", "whole_room", 2, "2-os", Decimal("380")),
            RoomDefinition(30908, "Miejsce w pokoju 4 osobowym A", "bed", 4, "multi", Decimal("150")),
        ],
    )
    d1 = date(2027, 2, 21)
    d2 = date(2027, 2, 22)
    calendars = {
        30909: RoomCalendar(
            tid=30909,
            room_name="2-os",
            days={d1: DayCell(d1, 0, False, False, 1, 30, False, True, False)},
        ),
        30908: RoomCalendar(
            tid=30908,
            room_name="4-os A",
            days={
                d1: DayCell(d1, 4, False, False, 1, 30, True, False, False),
                d2: DayCell(d2, 4, False, False, 1, 30, True, False, False),
            },
        ),
    }
    watch = WatchConfig(
        id="w-feb",
        name="Luty 4 os",
        shelter="piec-stawow",
        people=4,
        arrival=d1,
        departure=date(2027, 2, 23),
    )
    eval_res = WatchEvaluationResult(
        watch=watch,
        shelter=shelter,
        matches=[
            StayMatch(
                arrival=d1,
                departure=date(2027, 2, 23),
                nights=2,
                rooms=[],
                fits_in_single_room=True,
                booking_url="https://booking.hotres.pl/v4_step1?oid=3956",
            )
        ],
        alerts=[],
    )

    now = datetime(2026, 12, 7, 13, 0, tzinfo=timezone.utc)
    payload = build_dashboard_payload(
        shelters={"piec-stawow": shelter},
        calendars_by_shelter={"piec-stawow": calendars},
        watch_results=[eval_res],
        generated_at=now,
    )
    assert payload["version"] == 1
    assert payload["refresh_interval_hours"] == 24
    assert payload["shelters"][0]["open_horizon"] == "2027-02-22"
    assert payload["shelters"][0]["rooms"][1]["days"]["2027-02-21"] == [4, 0, 1, 30]
    assert payload["watches"][0]["match_count"] == 1

    out_dir = tmp_path / "_site"
    export_dashboard_site(payload, REPO_ROOT / "dashboard", out_dir)
    assert (out_dir / ".nojekyll").is_file()
    assert (out_dir / "index.html").is_file()
    assert (out_dir / "styles.css").is_file()
    assert (out_dir / "app.js").is_file()
    json_file = out_dir / "data" / "availability.json"
    assert json_file.is_file()
    loaded = json.loads(json_file.read_text(encoding="utf-8"))
    assert loaded["shelters"][0]["name"] == "Schronisko PTTK w Dolinie Pięciu Stawów Polskich"


class _SpyProvider(BookingProvider):
    def __init__(self) -> None:
        self.calendar_calls: list[list[int] | None] = []

    def fetch_room_calendars(
        self,
        shelter: ShelterConfig,
        tids: list[int] | None = None,
    ) -> dict[int, RoomCalendar]:
        self.calendar_calls.append(tids)
        days = {
            date(2027, 2, d): DayCell(date(2027, 2, d), 4, False, False, 1, 30, True, False, False)
            for d in (21, 22, 23, 24, 25, 26)
        }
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
        return {}

    def build_booking_url(self, shelter: ShelterConfig, arrival: date, departure: date) -> str:
        return f"https://booking.hotres.pl/v4_step1?oid={shelter.oid}&arrival={arrival}&departure={departure}"


def test_runner_fetch_all_rooms_single_pass_and_cli_dashboard(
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
    watch_2os = WatchConfig(
        id="only-2os",
        name="Tylko 2-os",
        shelter="piec-stawow",
        people=2,
        arrival=date(2027, 2, 21),
        departure=date(2027, 2, 23),
        room_categories=("2-os",),
        fetch_prices=False,
    )

    spy = _SpyProvider()
    monkeypatch.setattr("schronisko_bot.runner.get_provider", lambda name, client: spy)

    state = StateStore(tmp_path / "state.json")
    state.load()
    runner = MonitorRunner({"piec-stawow": shelter}, client=None, notifiers=[])  # type: ignore[arg-type]
    runner.run_monitor([watch_2os], state, dry_run=True, fetch_all_rooms=True)

    # Nawet gdy reguła filtruje tylko 2-os (30909), fetch_all_rooms=True pobiera oba pokoje za jednym razem
    assert len(spy.calendar_calls) == 1
    assert spy.calendar_calls[0] == [30909, 30908]
    assert set(runner.last_calendars_by_shelter["piec-stawow"].keys()) == {30909, 30908}

    # Test CLI `dashboard` oraz `monitor --dashboard-out`
    site_out_1 = tmp_path / "site_cli"
    code1 = main(
        [
            "dashboard",
            "--shelters",
            str(REPO_ROOT / "config" / "shelters.toml"),
            "--watches",
            str(REPO_ROOT / "watches.toml"),
            "--assets",
            str(REPO_ROOT / "dashboard"),
            "--output",
            str(site_out_1),
        ]
    )
    assert code1 == 0
    assert (site_out_1 / "index.html").is_file()
    assert (site_out_1 / "data" / "availability.json").is_file()

    site_out_2 = tmp_path / "site_mon"
    code2 = main(
        [
            "monitor",
            "--shelters",
            str(REPO_ROOT / "config" / "shelters.toml"),
            "--watches",
            str(REPO_ROOT / "watches.toml"),
            "--state",
            str(tmp_path / "mon_state.json"),
            "--dashboard-out",
            str(site_out_2),
            "--dashboard-assets",
            str(REPO_ROOT / "dashboard"),
        ]
    )
    assert code2 == 0
    assert (site_out_2 / ".nojekyll").is_file()
    assert (site_out_2 / "data" / "availability.json").is_file()
