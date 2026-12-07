"""Modele domenowe dla konfiguracji, dostępności, dopasowań i alertów."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Literal


@dataclass(frozen=True)
class RoomDefinition:
    """Definicja pokoju lub puli łóżek w konfiguracji schroniska."""

    tid: int
    name: str
    unit_type: Literal["whole_room", "bed"]
    capacity: int
    category: str
    reference_price_per_night: Decimal | None = None


@dataclass(frozen=True)
class ShelterConfig:
    """Konfiguracja schroniska i jego silnika rezerwacyjnego."""

    id: str
    name: str
    provider: str
    oid: int
    rid: int | None
    ref: str
    lang: str
    guest_mode: Literal["fixed_adult_1", "standard"]
    booking_base_url: str
    info_url: str
    rooms: list[RoomDefinition]

    def room_by_tid(self, tid: int) -> RoomDefinition | None:
        for room in self.rooms:
            if room.tid == tid:
                return room
        return None


@dataclass(frozen=True)
class DayCell:
    """Pojedynczy dzień w kalendarzu dostępności Hotres."""

    day: date
    avb: int
    cta: bool
    ctd: bool
    min_nights: int
    max_nights: int
    is_available_class: bool
    is_disabled: bool
    is_past: bool


@dataclass(frozen=True)
class RoomCalendar:
    """Kalendarz dostępności dla pojedynczego pokoju (tid)."""

    tid: int
    room_name: str
    days: dict[date, DayCell]


@dataclass(frozen=True)
class SearchRoomResult:
    """Wynik wyszukania konkretnego pokoju i ceny w POST /v4_step1/search."""

    tid: int
    rid: int | None
    name: str
    available_units: int
    price_total: Decimal
    currency: str = "PLN"
    availability_label: str = ""


@dataclass(frozen=True)
class RoomOffer:
    """Dopasowana oferta pokoju lub miejsc dla zadanego pobytu i liczby osób."""

    tid: int
    name: str
    unit_type: str
    capacity: int
    category: str
    available_units: int
    units_needed: int
    max_guests: int
    price_per_unit_total: Decimal | None = None
    total_price_for_group: Decimal | None = None
    price_is_estimated: bool = False
    currency: str = "PLN"


@dataclass(frozen=True)
class StayMatch:
    """Dopasowany termin pobytu spełniający kryteria reguły lub wyszukiwania."""

    arrival: date
    departure: date
    nights: int
    rooms: list[RoomOffer]
    fits_in_single_room: bool
    booking_url: str


@dataclass(frozen=True)
class WatchConfig:
    """Pojedyncza reguła monitoringu z pliku watches.toml."""

    id: str
    name: str
    shelter: str
    enabled: bool = True
    people: int = 1
    arrival: date | None = None
    departure: date | None = None
    window_start: date | None = None
    window_end: date | None = None
    nights: int | None = None
    checkin_weekdays: tuple[int, ...] | None = None
    room_categories: tuple[str, ...] = ()
    room_tids: tuple[int, ...] = ()
    max_room_capacity: int | None = None
    require_same_room: bool = True
    max_price_total: Decimal | None = None
    fetch_prices: bool = True
    max_stays_per_alert: int = 10


@dataclass(frozen=True)
class WatchAlertItem:
    """Pojedyncze wykryte zdarzenie zmiany dostępności do wysłania w powiadomieniu."""

    stay: StayMatch
    reason: Literal["new_stay", "new_room", "more_units", "forced"]
    details: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class WatchEvaluationResult:
    """Wynik ewaluacji jednej reguły monitoringu."""

    watch: WatchConfig
    shelter: ShelterConfig
    matches: list[StayMatch]
    alerts: list[WatchAlertItem]
    error: str | None = None
