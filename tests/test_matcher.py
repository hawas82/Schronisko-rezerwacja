from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from schronisko_bot.config import ConfigError, load_shelters, load_watches, parse_weekdays
from schronisko_bot.matcher import evaluate_room_stay, generate_candidate_stays, match_stay
from schronisko_bot.models import (
    DayCell,
    RoomCalendar,
    RoomDefinition,
    SearchRoomResult,
    ShelterConfig,
    WatchConfig,
)
from schronisko_bot.providers.hotres_v4 import parse_calendar_cells

FIXTURES_DIR = Path(__file__).parent / "fixtures"
REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_shelter() -> ShelterConfig:
    return ShelterConfig(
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
            RoomDefinition(
                tid=30909,
                name="Pokój 2 osobowy z pojedynczymi łóżkami",
                unit_type="whole_room",
                capacity=2,
                category="2-os",
                reference_price_per_night=Decimal("380"),
            ),
            RoomDefinition(
                tid=30908,
                name="Miejsce w pokoju 4 osobowym A",
                unit_type="bed",
                capacity=4,
                category="multi",
                reference_price_per_night=Decimal("150"),
            ),
            RoomDefinition(
                tid=30911,
                name="Miejsce w pokoju 4 osobowym B",
                unit_type="bed",
                capacity=4,
                category="multi",
                reference_price_per_night=Decimal("150"),
            ),
        ],
    )


def _cell(day: date, avb: int, *, disabled: bool = False, cta: bool = False, ctd: bool = False, min_n: int = 1) -> DayCell:
    return DayCell(
        day=day,
        avb=avb,
        cta=cta,
        ctd=ctd,
        min_nights=min_n,
        max_nights=30,
        is_available_class=not disabled,
        is_disabled=disabled,
        is_past=False,
    )


def test_evaluate_room_stay_edge_cases() -> None:
    html = (FIXTURES_DIR / "hotres_adjust_30909.html").read_text(encoding="utf-8")
    cal = RoomCalendar(tid=30909, room_name="2-os", days=parse_calendar_cells(html))

    # Dzień wymeldowania (2027-03-17) ma cDis i avb=0, ale pobyt 16->17 jest dostępny
    assert evaluate_room_stay(cal, date(2027, 3, 16), date(2027, 3, 17)) == 1

    # Ostatnia noc przed zamkniętym horyzontem (31.05 -> 01.06): ctd=0, więc wymeldowanie 01.06 jest OK
    assert evaluate_room_stay(cal, date(2027, 5, 31), date(2027, 6, 1)) == 1

    # Termin po horyzoncie sprzedaży (02.06 -> 03.06): avb=1 ale cDis + cta=1 -> NIEDOSTĘPNE!
    assert evaluate_room_stay(cal, date(2027, 6, 2), date(2027, 6, 3)) == 0

    # min_nights=2 na 15.01: 1 noc odrzucona; 2 noce (15->17) odrzucone bo 17.01 ma ctd=1; 3 noce OK!
    assert evaluate_room_stay(cal, date(2027, 1, 15), date(2027, 1, 16)) == 0
    assert evaluate_room_stay(cal, date(2027, 1, 15), date(2027, 1, 17)) == 0
    assert evaluate_room_stay(cal, date(2027, 1, 15), date(2027, 1, 18)) == 1


def test_generate_candidate_stays_exact_and_window() -> None:
    exact = WatchConfig(
        id="w1",
        name="Exact",
        shelter="piec-stawow",
        arrival=date(2027, 5, 14),
        departure=date(2027, 5, 16),
    )
    assert generate_candidate_stays(exact, date(2027, 5, 10)) == [
        (date(2027, 5, 14), date(2027, 5, 16))
    ]
    assert generate_candidate_stays(exact, date(2027, 5, 15)) == []

    window = WatchConfig(
        id="w2",
        name="Weekendy",
        shelter="piec-stawow",
        window_start=date(2027, 5, 1),
        window_end=date(2027, 5, 10),
        nights=2,
        checkin_weekdays=parse_weekdays(["fri", "sob"]),
    )
    # Maj 2027: 1.05 = sobota, 7.05 = piątek, 8.05 = sobota
    assert generate_candidate_stays(window, date(2027, 4, 1)) == [
        (date(2027, 5, 1), date(2027, 5, 3)),
        (date(2027, 5, 7), date(2027, 5, 9)),
        (date(2027, 5, 8), date(2027, 5, 10)),
    ]


def test_match_stay_whole_room_and_beds_same_room_vs_split() -> None:
    shelter = _make_shelter()
    d1, d2, d3 = date(2027, 5, 7), date(2027, 5, 8), date(2027, 5, 9)

    calendars = {
        30909: RoomCalendar(
            tid=30909,
            room_name="2-os",
            days={d1: _cell(d1, 0, disabled=True), d2: _cell(d2, 0, disabled=True), d3: _cell(d3, 0, disabled=True)},
        ),
        30908: RoomCalendar(
            tid=30908,
            room_name="4-os A",
            days={d1: _cell(d1, 2), d2: _cell(d2, 2), d3: _cell(d3, 0, disabled=True)},
        ),
        30911: RoomCalendar(
            tid=30911,
            room_name="4-os B",
            days={d1: _cell(d1, 1), d2: _cell(d2, 1), d3: _cell(d3, 0, disabled=True)},
        ),
    }

    # 3 osoby wymagają jednego pokoju -> 2+1 w różnych pokojach NIE pasuje
    watch_same = WatchConfig(
        id="same3",
        name="3 os razem",
        shelter="piec-stawow",
        people=3,
        arrival=d1,
        departure=d3,
        require_same_room=True,
    )
    assert match_stay(shelter, watch_same, calendars, d1, d3) is None

    # 3 osoby bez wymogu jednego pokoju -> 2+1 = 3 łóżka pasuje, fits_in_single_room=False
    watch_split = WatchConfig(
        id="split3",
        name="3 os dowolnie",
        shelter="piec-stawow",
        people=3,
        arrival=d1,
        departure=d3,
        require_same_room=False,
    )
    m_split = match_stay(shelter, watch_split, calendars, d1, d3)
    assert m_split is not None
    assert m_split.fits_in_single_room is False
    assert [r.tid for r in m_split.rooms] == [30908, 30911]

    # 2 osoby razem -> 4-os A (2 łóżka) pasuje z szacowaną ceną 300/os -> 600 za 2 os.
    watch_2 = WatchConfig(
        id="two",
        name="2 os",
        shelter="piec-stawow",
        people=2,
        arrival=d1,
        departure=d3,
        require_same_room=True,
        max_price_total=Decimal("600"),
    )
    m2 = match_stay(shelter, watch_2, calendars, d1, d3)
    assert m2 is not None
    assert len(m2.rooms) == 1
    assert m2.rooms[0].total_price_for_group == Decimal("600")
    assert m2.rooms[0].price_is_estimated is True

    # Wzbogacenie ceną live: jeśli cena wynosi 320 za łóżko (640 za 2 os.) > max_price_total 600 -> odrzucone
    live = {
        30908: SearchRoomResult(
            tid=30908,
            rid=23965,
            name="Miejsce w pokoju 4 osobowym A",
            available_units=2,
            price_total=Decimal("320.00"),
        )
    }
    assert match_stay(shelter, watch_2, calendars, d1, d3, live_prices=live) is None


def test_load_repo_configs_and_validation_errors(tmp_path: Path) -> None:
    shelters = load_shelters(REPO_ROOT / "config" / "shelters.toml")
    assert "piec-stawow" in shelters
    assert len(shelters["piec-stawow"].rooms) == 13

    watches = load_watches(REPO_ROOT / "watches.toml", shelters)
    assert len(watches) >= 2
    assert any(w.enabled for w in watches)

    bad_watches = tmp_path / "bad_watches.toml"
    bad_watches.write_text(
        """
[[watches]]
id = "bad"
shelter = "piec-stawow"
arrival = "2027-05-10"
departure = "2027-05-08"
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError):
        load_watches(bad_watches, shelters)
