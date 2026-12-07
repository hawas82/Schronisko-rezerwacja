"""Logika ewaluacji dostępności pobytów oraz dopasowywania reguł monitoringu."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
import math
from urllib.parse import urlencode

from schronisko_bot.models import (
    RoomCalendar,
    RoomDefinition,
    RoomOffer,
    SearchRoomResult,
    ShelterConfig,
    StayMatch,
    WatchConfig,
)


def evaluate_room_stay(calendar: RoomCalendar, arrival: date, departure: date) -> int:
    """Sprawdza dostępność pojedynczego pokoju dla zakresu [arrival, departure).

    Zwraca minimalną liczbę wolnych jednostek w nocach pobytu (0 = niedostępne).
    """
    nights = (departure - arrival).days
    if nights <= 0:
        return 0

    first_cell = calendar.days.get(arrival)
    if first_cell is None:
        return 0
    if first_cell.cta:
        return 0
    if nights < first_cell.min_nights or nights > first_cell.max_nights:
        return 0

    dep_cell = calendar.days.get(departure)
    if dep_cell is not None and dep_cell.ctd:
        return 0

    min_avb: int | None = None
    for offset in range(nights):
        night_date = arrival + timedelta(days=offset)
        cell = calendar.days.get(night_date)
        if cell is None or cell.is_disabled or cell.is_past or cell.avb <= 0:
            return 0
        if min_avb is None or cell.avb < min_avb:
            min_avb = cell.avb

    return min_avb or 0


def generate_candidate_stays(watch: WatchConfig, today: date) -> list[tuple[date, date]]:
    """Generuje listę par (arrival, departure) wynikającą z reguły watch."""
    if watch.arrival is not None and watch.departure is not None:
        if watch.arrival < today:
            return []
        return [(watch.arrival, watch.departure)]

    if watch.window_start is None or watch.window_end is None or watch.nights is None:
        return []

    candidates: list[tuple[date, date]] = []
    current = max(watch.window_start, today)
    nights_delta = timedelta(days=watch.nights)
    while current + nights_delta <= watch.window_end:
        if watch.checkin_weekdays is None or current.weekday() in watch.checkin_weekdays:
            candidates.append((current, current + nights_delta))
        current += timedelta(days=1)
    return candidates


def filter_shelter_rooms(shelter: ShelterConfig, watch: WatchConfig) -> list[RoomDefinition]:
    """Filtruje pokoje schroniska według kategorii, tidów oraz maksymalnej wielkości pokoju."""
    selected: list[RoomDefinition] = []
    for room in shelter.rooms:
        if watch.room_categories and room.category not in watch.room_categories:
            continue
        if watch.room_tids and room.tid not in watch.room_tids:
            continue
        if watch.max_room_capacity is not None and room.capacity > watch.max_room_capacity:
            continue
        selected.append(room)
    return selected


def default_booking_url(shelter: ShelterConfig, arrival: date, departure: date) -> str:
    params = urlencode(
        {
            "ref": shelter.ref,
            "clear": "1",
            "oid": str(shelter.oid),
            "lang": shelter.lang,
            "arrival": arrival.isoformat(),
            "departure": departure.isoformat(),
        }
    )
    return f"{shelter.booking_base_url}?{params}"


def _min_group_cost(offers: list[RoomOffer], people: int) -> Decimal | None:
    """Wyznacza minimalny możliwy koszt zakwaterowania `people` osób przy podziale między pokoje."""
    if any(o.price_per_unit_total is None for o in offers):
        return None

    unit_options: list[tuple[Decimal, int, Decimal]] = []
    for offer in offers:
        assert offer.price_per_unit_total is not None
        guests_per_unit = offer.capacity if offer.unit_type == "whole_room" else 1
        effective_rate = offer.price_per_unit_total / Decimal(min(guests_per_unit, people))
        for _ in range(offer.available_units):
            unit_options.append((effective_rate, guests_per_unit, offer.price_per_unit_total))

    # Dokładny DP dla małych grup / małej liczby jednostek (typowo 1..15 osób)
    max_cap = people + max((g for _, g, _ in unit_options), default=1)
    inf = Decimal("999999999")
    dp: list[Decimal] = [inf] * (max_cap + 1)
    dp[0] = Decimal(0)
    for _, guests_per_unit, price in unit_options:
        for cap in range(max_cap, -1, -1):
            if dp[cap] == inf:
                continue
            nxt = min(max_cap, cap + guests_per_unit)
            cand = dp[cap] + price
            if cand < dp[nxt]:
                dp[nxt] = cand

    best = min(dp[people:])
    return None if best == inf else best


def match_stay(
    shelter: ShelterConfig,
    watch: WatchConfig,
    calendars: dict[int, RoomCalendar],
    arrival: date,
    departure: date,
    live_prices: dict[int, SearchRoomResult] | None = None,
    booking_url: str | None = None,
) -> StayMatch | None:
    """Sprawdza czy dany termin spełnia wszystkie warunki reguły `watch`."""
    nights = (departure - arrival).days
    if nights <= 0:
        return None

    filtered_rooms = filter_shelter_rooms(shelter, watch)
    offers: list[RoomOffer] = []

    for room in filtered_rooms:
        cal = calendars.get(room.tid)
        if cal is None:
            continue
        available_units = evaluate_room_stay(cal, arrival, departure)
        if available_units <= 0:
            continue

        if room.unit_type == "whole_room":
            max_guests = available_units * room.capacity
            guests_covered = min(watch.people, max_guests)
            units_needed = max(1, math.ceil(guests_covered / room.capacity))
        else:
            max_guests = available_units
            units_needed = min(watch.people, available_units)

        live = live_prices.get(room.tid) if live_prices else None
        if live is not None:
            price_per_unit_total: Decimal | None = live.price_total
            price_is_estimated = False
            currency = live.currency
        elif room.reference_price_per_night is not None:
            price_per_unit_total = room.reference_price_per_night * nights
            price_is_estimated = True
            currency = "PLN"
        else:
            price_per_unit_total = None
            price_is_estimated = False
            currency = "PLN"

        total_price_for_group = (
            price_per_unit_total * units_needed if price_per_unit_total is not None else None
        )

        offers.append(
            RoomOffer(
                tid=room.tid,
                name=room.name,
                unit_type=room.unit_type,
                capacity=room.capacity,
                category=room.category,
                available_units=available_units,
                units_needed=units_needed,
                max_guests=max_guests,
                price_per_unit_total=price_per_unit_total,
                total_price_for_group=total_price_for_group,
                price_is_estimated=price_is_estimated,
                currency=currency,
            )
        )

    if not offers:
        return None

    url = booking_url or default_booking_url(shelter, arrival, departure)

    if watch.require_same_room:
        same_room_offers = [o for o in offers if o.max_guests >= watch.people]
        if watch.max_price_total is not None:
            same_room_offers = [
                o
                for o in same_room_offers
                if o.total_price_for_group is None or o.total_price_for_group <= watch.max_price_total
            ]
        if not same_room_offers:
            return None
        return StayMatch(
            arrival=arrival,
            departure=departure,
            nights=nights,
            rooms=same_room_offers,
            fits_in_single_room=True,
            booking_url=url,
        )

    total_guests = sum(o.max_guests for o in offers)
    if total_guests < watch.people:
        return None

    if watch.max_price_total is not None:
        min_cost = _min_group_cost(offers, watch.people)
        if min_cost is not None and min_cost > watch.max_price_total:
            return None

    fits_single = any(o.max_guests >= watch.people for o in offers)
    return StayMatch(
        arrival=arrival,
        departure=departure,
        nights=nights,
        rooms=offers,
        fits_in_single_room=fits_single,
        booking_url=url,
    )
