from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from schronisko_bot.models import RoomOffer, StayMatch
from schronisko_bot.state import StateStore


def _stay(arr: date, dep: date, rooms: list[tuple[int, str, int]]) -> StayMatch:
    offers = [
        RoomOffer(
            tid=tid,
            name=name,
            unit_type="bed",
            capacity=4,
            category="multi",
            available_units=units,
            units_needed=1,
            max_guests=units,
            price_per_unit_total=Decimal("150.00"),
            total_price_for_group=Decimal("150.00"),
        )
        for tid, name, units in rooms
    ]
    return StayMatch(
        arrival=arr,
        departure=dep,
        nights=(dep - arr).days,
        rooms=offers,
        fits_in_single_room=True,
        booking_url="https://booking.hotres.pl/v4_step1?oid=3956",
    )


def test_state_diff_lifecycle_and_force_notify(tmp_path: Path) -> None:
    state_path = tmp_path / ".state" / "state.json"
    now = datetime(2027, 1, 10, 9, 0, tzinfo=timezone.utc)
    arr, dep = date(2027, 5, 14), date(2027, 5, 16)

    store = StateStore(state_path)
    store.load()

    # 1. Nowy termin -> new_stay
    m1 = [_stay(arr, dep, [(30908, "4-os A", 2)])]
    alerts1 = store.diff_and_update("w1", m1, now)
    assert len(alerts1) == 1
    assert alerts1[0].reason == "new_stay"
    store.save(now)

    # 2. Ponowne uruchomienie z tym samym stanem -> brak alertu (deduplikacja)
    store2 = StateStore(state_path)
    store2.load()
    alerts2 = store2.diff_and_update("w1", m1, now)
    assert alerts2 == []

    # 3. Wymuszenie alertu (force_notify) -> forced
    alerts_forced = store2.diff_and_update("w1", m1, now, force_notify=True)
    assert len(alerts_forced) == 1
    assert alerts_forced[0].reason == "forced"

    # 4. Pojawia się nowy pokój 4-os B -> new_room
    m3 = [_stay(arr, dep, [(30908, "4-os A", 2), (30911, "4-os B", 1)])]
    alerts3 = store2.diff_and_update("w1", m3, now)
    assert len(alerts3) == 1
    assert alerts3[0].reason == "new_room"

    # 5. Rośnie liczba wolnych łóżek w 4-os A (2 -> 4) -> more_units
    m4 = [_stay(arr, dep, [(30908, "4-os A", 4), (30911, "4-os B", 1)])]
    alerts4 = store2.diff_and_update("w1", m4, now)
    assert len(alerts4) == 1
    assert alerts4[0].reason == "more_units"

    # 6. Spadek liczby łóżek (4 -> 3) -> bez alertu
    m5 = [_stay(arr, dep, [(30908, "4-os A", 3), (30911, "4-os B", 1)])]
    alerts5 = store2.diff_and_update("w1", m5, now)
    assert alerts5 == []


def test_prune_past_stays_corrupt_json_and_error_counter(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    state_path.write_text("{corrupt json", encoding="utf-8")

    store = StateStore(state_path)
    store.load()
    assert store.data["watches"] == {}

    now = datetime(2027, 5, 10, 9, 0, tzinfo=timezone.utc)
    assert store.record_error("w1", "timeout", now) == 1
    assert store.record_error("w1", "timeout", now) == 2
    assert store.record_error("w1", "timeout", now) == 3

    # Udane sprawdzenie resetuje consecutive_errors
    store.diff_and_update(
        "w1",
        [
            _stay(date(2027, 5, 1), date(2027, 5, 3), [(30908, "4-os A", 1)]),
            _stay(date(2027, 5, 15), date(2027, 5, 17), [(30908, "4-os A", 1)]),
        ],
        now,
    )
    assert store.data["watches"]["w1"]["consecutive_errors"] == 0

    removed = store.prune_past_stays(date(2027, 5, 10))
    assert removed == 1
    assert list(store.data["watches"]["w1"]["stays"].keys()) == ["2027-05-15..2027-05-17"]
