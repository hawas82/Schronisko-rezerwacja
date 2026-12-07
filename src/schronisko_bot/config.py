"""Ładowanie i walidacja konfiguracji schronisk (shelters.toml) oraz reguł (watches.toml)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
import tomllib
from typing import Any

from schronisko_bot.models import RoomDefinition, ShelterConfig, WatchConfig


class ConfigError(ValueError):
    """Błąd konfiguracji TOML (niepoprawny schemat lub wartości)."""


WEEKDAY_MAP: dict[str, int] = {
    "mon": 0,
    "monday": 0,
    "pon": 0,
    "pn": 0,
    "poniedzialek": 0,
    "poniedziałek": 0,
    "tue": 1,
    "tuesday": 1,
    "wto": 1,
    "wt": 1,
    "wtorek": 1,
    "wed": 2,
    "wednesday": 2,
    "sro": 2,
    "śro": 2,
    "sr": 2,
    "śr": 2,
    "sroda": 2,
    "środa": 2,
    "thu": 3,
    "thursday": 3,
    "czw": 3,
    "cz": 3,
    "czwartek": 3,
    "fri": 4,
    "friday": 4,
    "pia": 4,
    "pią": 4,
    "pt": 4,
    "piatek": 4,
    "piątek": 4,
    "sat": 5,
    "saturday": 5,
    "sob": 5,
    "sb": 5,
    "sobota": 5,
    "sun": 6,
    "sunday": 6,
    "nie": 6,
    "nd": 6,
    "ndz": 6,
    "niedziela": 6,
}

POLISH_WEEKDAY_SHORT: tuple[str, ...] = ("pn", "wt", "śr", "czw", "pt", "sb", "nd")


def parse_weekdays(raw: str | list[str] | tuple[str, ...]) -> tuple[int, ...]:
    """Parsuje listę lub ciąg kodów dni tygodnia (np. ['fri', 'sat'] lub 'pt,sb')."""
    if isinstance(raw, str):
        items = [part.strip() for part in raw.split(",") if part.strip()]
    elif isinstance(raw, (list, tuple)):
        items = [str(part).strip() for part in raw if str(part).strip()]
    else:
        raise ConfigError(f"Niepoprawny format dni tygodnia: {raw!r}")

    if not items:
        raise ConfigError("Lista checkin_weekdays nie może być pusta.")

    result: list[int] = []
    for item in items:
        key = item.lower()
        if key not in WEEKDAY_MAP:
            raise ConfigError(
                f"Nieznany kod dnia tygodnia '{item}'. "
                "Dozwolone: mon/pon, tue/wto, wed/sro, thu/czw, fri/pia, sat/sob, sun/nie."
            )
        day_num = WEEKDAY_MAP[key]
        if day_num not in result:
            result.append(day_num)
    return tuple(result)


def _parse_date(value: Any, field_name: str, context: str) -> date:
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise ConfigError(f"{context}: pole '{field_name}' musi być datą YYYY-MM-DD.")
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise ConfigError(
            f"{context}: niepoprawna data '{value}' w polu '{field_name}' (oczekiwano YYYY-MM-DD)."
        ) from exc


def _parse_decimal(value: Any, field_name: str, context: str) -> Decimal:
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ConfigError(f"{context}: niepoprawna liczba '{value}' w polu '{field_name}'.") from exc
    if not dec.is_finite():
        raise ConfigError(f"{context}: wartość '{field_name}' musi być skończoną liczbą.")
    return dec


def _load_toml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise ConfigError(f"Nie znaleziono pliku konfiguracyjnego: {path}")
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Błąd składni TOML w pliku {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"Plik {path} musi zawierać słownik TOML na najwyższym poziomie.")
    return data


def load_shelters(path: Path) -> dict[str, ShelterConfig]:
    """Ładuje i waliduje definicje schronisk z pliku config/shelters.toml."""
    data = _load_toml(path)
    raw_shelters = data.get("shelters")
    if not isinstance(raw_shelters, dict) or not raw_shelters:
        raise ConfigError(f"Plik {path} musi zawierać niepustą sekcję [shelters].")

    shelters: dict[str, ShelterConfig] = {}
    for shelter_id, raw in raw_shelters.items():
        ctx = f"[shelters.{shelter_id}]"
        if not isinstance(raw, dict):
            raise ConfigError(f"{ctx}: definicja schroniska musi być tabelą TOML.")

        name = str(raw.get("name", "")).strip()
        provider = str(raw.get("provider", "")).strip()
        ref = str(raw.get("ref", "")).strip()
        lang = str(raw.get("lang", "pl")).strip() or "pl"
        guest_mode = str(raw.get("guest_mode", "fixed_adult_1")).strip()
        booking_base_url = str(raw.get("booking_base_url", "https://booking.hotres.pl/v4_step1")).strip()
        info_url = str(raw.get("info_url", "")).strip()

        if not name:
            raise ConfigError(f"{ctx}: brak wymaganego pola 'name'.")
        if not provider:
            raise ConfigError(f"{ctx}: brak wymaganego pola 'provider'.")
        if "oid" not in raw or not isinstance(raw["oid"], int) or isinstance(raw["oid"], bool):
            raise ConfigError(f"{ctx}: pole 'oid' musi być liczbą całkowitą.")
        oid = raw["oid"]

        rid: int | None = None
        if "rid" in raw and raw["rid"] is not None:
            if not isinstance(raw["rid"], int) or isinstance(raw["rid"], bool):
                raise ConfigError(f"{ctx}: pole 'rid' musi być liczbą całkowitą.")
            rid = raw["rid"]

        if not ref:
            raise ConfigError(f"{ctx}: brak wymaganego pola 'ref'.")
        if guest_mode not in ("fixed_adult_1", "standard"):
            raise ConfigError(
                f"{ctx}: niepoprawne guest_mode '{guest_mode}' (dozwolone: fixed_adult_1, standard)."
            )

        raw_rooms = raw.get("rooms")
        if not isinstance(raw_rooms, list) or not raw_rooms:
            raise ConfigError(f"{ctx}: schronisko musi mieć zdefiniowaną co najmniej jedną pozycję [[shelters.{shelter_id}.rooms]].")

        rooms: list[RoomDefinition] = []
        seen_tids: set[int] = set()
        for idx, raw_room in enumerate(raw_rooms):
            rctx = f"{ctx}.rooms[{idx}]"
            if not isinstance(raw_room, dict):
                raise ConfigError(f"{rctx}: wpis pokoju musi być tabelą TOML.")
            tid = raw_room.get("tid")
            if not isinstance(tid, int) or isinstance(tid, bool) or tid <= 0:
                raise ConfigError(f"{rctx}: pole 'tid' musi być dodatnią liczbą całkowitą.")
            if tid in seen_tids:
                raise ConfigError(f"{rctx}: zduplikowane tid={tid}.")
            seen_tids.add(tid)

            room_name = str(raw_room.get("name", "")).strip()
            if not room_name:
                raise ConfigError(f"{rctx}: brak wymaganego pola 'name'.")

            unit_type = str(raw_room.get("unit_type", "")).strip()
            if unit_type not in ("whole_room", "bed"):
                raise ConfigError(
                    f"{rctx}: niepoprawne unit_type '{unit_type}' (dozwolone: whole_room, bed)."
                )

            capacity = raw_room.get("capacity")
            if not isinstance(capacity, int) or isinstance(capacity, bool) or capacity <= 0:
                raise ConfigError(f"{rctx}: pole 'capacity' musi być dodatnią liczbą całkowitą.")

            category = str(raw_room.get("category", "")).strip()
            if not category:
                raise ConfigError(f"{rctx}: brak wymaganego pola 'category'.")

            ref_price: Decimal | None = None
            if "reference_price_per_night" in raw_room and raw_room["reference_price_per_night"] is not None:
                ref_price = _parse_decimal(
                    raw_room["reference_price_per_night"], "reference_price_per_night", rctx
                )
                if ref_price <= 0:
                    raise ConfigError(f"{rctx}: reference_price_per_night musi być > 0.")

            rooms.append(
                RoomDefinition(
                    tid=tid,
                    name=room_name,
                    unit_type=unit_type,  # type: ignore[arg-type]
                    capacity=capacity,
                    category=category,
                    reference_price_per_night=ref_price,
                )
            )

        shelters[shelter_id] = ShelterConfig(
            id=shelter_id,
            name=name,
            provider=provider,
            oid=oid,
            rid=rid,
            ref=ref,
            lang=lang,
            guest_mode=guest_mode,  # type: ignore[arg-type]
            booking_base_url=booking_base_url,
            info_url=info_url,
            rooms=rooms,
        )

    return shelters


def load_watches(path: Path, shelters: dict[str, ShelterConfig]) -> list[WatchConfig]:
    """Ładuje i waliduje reguły monitoringu z pliku watches.toml."""
    data = _load_toml(path)
    raw_watches = data.get("watches", [])
    if not isinstance(raw_watches, list):
        raise ConfigError(f"Plik {path}: pole 'watches' musi być listą bloków [[watches]].")

    watches: list[WatchConfig] = []
    seen_ids: set[str] = set()

    for idx, raw in enumerate(raw_watches):
        ctx = f"watches[{idx}]"
        if not isinstance(raw, dict):
            raise ConfigError(f"{ctx}: wpis musi być tabelą TOML.")

        watch_id = str(raw.get("id", "")).strip()
        if not watch_id:
            raise ConfigError(f"{ctx}: brak wymaganego pola 'id'.")
        if watch_id in seen_ids:
            raise ConfigError(f"{ctx}: zduplikowane id reguły '{watch_id}'.")
        seen_ids.add(watch_id)
        ctx = f"[watches.{watch_id}]"

        name = str(raw.get("name", watch_id)).strip() or watch_id
        shelter_id = str(raw.get("shelter", "")).strip()
        if not shelter_id:
            raise ConfigError(f"{ctx}: brak wymaganego pola 'shelter'.")
        if shelter_id not in shelters:
            available = ", ".join(sorted(shelters.keys()))
            raise ConfigError(
                f"{ctx}: nieznane schronisko '{shelter_id}' (dostępne: {available})."
            )
        shelter = shelters[shelter_id]

        enabled = raw.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ConfigError(f"{ctx}: pole 'enabled' musi być typu boolean (true/false).")

        people = raw.get("people", 1)
        if not isinstance(people, int) or isinstance(people, bool) or people < 1:
            raise ConfigError(f"{ctx}: pole 'people' musi być liczbą całkowitą >= 1.")

        has_exact = "arrival" in raw or "departure" in raw
        has_window = "window_start" in raw or "window_end" in raw

        if has_exact and has_window:
            raise ConfigError(
                f"{ctx}: nie można łączyć trybu konkretnych dat (arrival/departure) "
                "z oknem dat (window_start/window_end)."
            )
        if not has_exact and not has_window:
            raise ConfigError(
                f"{ctx}: podaj pary (arrival, departure) lub (window_start, window_end, nights)."
            )

        arrival: date | None = None
        departure: date | None = None
        window_start: date | None = None
        window_end: date | None = None
        nights: int | None = None
        checkin_weekdays: tuple[int, ...] | None = None

        if has_exact:
            if "arrival" not in raw or "departure" not in raw:
                raise ConfigError(f"{ctx}: tryb konkretnych dat wymaga obu pól: arrival i departure.")
            arrival = _parse_date(raw["arrival"], "arrival", ctx)
            departure = _parse_date(raw["departure"], "departure", ctx)
            if departure <= arrival:
                raise ConfigError(
                    f"{ctx}: data departure ({departure}) musi być późniejsza niż arrival ({arrival})."
                )
        else:
            if "window_start" not in raw or "window_end" not in raw:
                raise ConfigError(
                    f"{ctx}: tryb okna wymaga obu pól: window_start i window_end."
                )
            window_start = _parse_date(raw["window_start"], "window_start", ctx)
            window_end = _parse_date(raw["window_end"], "window_end", ctx)
            if window_end <= window_start:
                raise ConfigError(
                    f"{ctx}: window_end ({window_end}) musi być późniejsze niż window_start ({window_start})."
                )
            nights = raw.get("nights", 1)
            if not isinstance(nights, int) or isinstance(nights, bool) or nights < 1:
                raise ConfigError(f"{ctx}: pole 'nights' musi być liczbą całkowitą >= 1.")
            if (window_end - window_start).days < nights:
                raise ConfigError(
                    f"{ctx}: okno {window_start}..{window_end} jest krótsze niż liczba nocy ({nights})."
                )
            if "checkin_weekdays" in raw and raw["checkin_weekdays"] is not None:
                checkin_weekdays = parse_weekdays(raw["checkin_weekdays"])

        raw_categories = raw.get("room_categories", [])
        if not isinstance(raw_categories, list):
            raise ConfigError(f"{ctx}: pole 'room_categories' musi być listą napisów.")
        room_categories = tuple(str(c).strip() for c in raw_categories if str(c).strip())
        known_categories = {r.category for r in shelter.rooms}
        for cat in room_categories:
            if cat not in known_categories:
                raise ConfigError(
                    f"{ctx}: nieznana kategoria pokoju '{cat}' dla schroniska '{shelter_id}' "
                    f"(dostępne: {', '.join(sorted(known_categories))})."
                )

        raw_tids = raw.get("room_tids", [])
        if not isinstance(raw_tids, list):
            raise ConfigError(f"{ctx}: pole 'room_tids' musi być listą liczb całkowitych.")
        room_tids_list: list[int] = []
        known_tids = {r.tid for r in shelter.rooms}
        for raw_tid in raw_tids:
            if not isinstance(raw_tid, int) or isinstance(raw_tid, bool):
                raise ConfigError(f"{ctx}: elementy 'room_tids' muszą być liczbami całkowitymi.")
            if raw_tid not in known_tids:
                raise ConfigError(
                    f"{ctx}: nieznany tid={raw_tid} dla schroniska '{shelter_id}'."
                )
            room_tids_list.append(raw_tid)
        room_tids = tuple(room_tids_list)

        max_room_capacity: int | None = None
        if "max_room_capacity" in raw and raw["max_room_capacity"] is not None:
            cap = raw["max_room_capacity"]
            if not isinstance(cap, int) or isinstance(cap, bool) or cap < 1:
                raise ConfigError(f"{ctx}: pole 'max_room_capacity' musi być liczbą całkowitą >= 1.")
            max_room_capacity = cap

        require_same_room = raw.get("require_same_room", True)
        if not isinstance(require_same_room, bool):
            raise ConfigError(f"{ctx}: pole 'require_same_room' musi być typu boolean.")

        max_price_total: Decimal | None = None
        if "max_price_total" in raw and raw["max_price_total"] is not None:
            max_price_total = _parse_decimal(raw["max_price_total"], "max_price_total", ctx)
            if max_price_total <= 0:
                raise ConfigError(f"{ctx}: pole 'max_price_total' musi być > 0.")

        fetch_prices = raw.get("fetch_prices", True)
        if not isinstance(fetch_prices, bool):
            raise ConfigError(f"{ctx}: pole 'fetch_prices' musi być typu boolean.")

        max_stays_per_alert = raw.get("max_stays_per_alert", 10)
        if (
            not isinstance(max_stays_per_alert, int)
            or isinstance(max_stays_per_alert, bool)
            or max_stays_per_alert < 1
        ):
            raise ConfigError(f"{ctx}: pole 'max_stays_per_alert' musi być liczbą całkowitą >= 1.")

        watches.append(
            WatchConfig(
                id=watch_id,
                name=name,
                shelter=shelter_id,
                enabled=enabled,
                people=people,
                arrival=arrival,
                departure=departure,
                window_start=window_start,
                window_end=window_end,
                nights=nights,
                checkin_weekdays=checkin_weekdays,
                room_categories=room_categories,
                room_tids=room_tids,
                max_room_capacity=max_room_capacity,
                require_same_room=require_same_room,
                max_price_total=max_price_total,
                fetch_prices=fetch_prices,
                max_stays_per_alert=max_stays_per_alert,
            )
        )

    return watches
