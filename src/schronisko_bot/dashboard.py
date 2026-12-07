"""Eksport danych dostępności i statycznego dashboardu GitHub Pages."""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import shutil
from typing import Any

from schronisko_bot.models import (
    DayCell,
    RoomCalendar,
    ShelterConfig,
    WatchEvaluationResult,
)

FLAG_DISABLED = 1
FLAG_PAST = 2
FLAG_CTA = 4
FLAG_CTD = 8


def encode_day_cell(cell: DayCell) -> list[int]:
    """Koduje komórkę dnia do zwartej tablicy `[avb, flags, min_nights, max_nights]`."""
    flags = 0
    if cell.is_disabled:
        flags |= FLAG_DISABLED
    if cell.is_past:
        flags |= FLAG_PAST
    if cell.cta:
        flags |= FLAG_CTA
    if cell.ctd:
        flags |= FLAG_CTD
    return [cell.avb, flags, cell.min_nights, cell.max_nights]


def detect_open_horizon(calendars: dict[int, RoomCalendar]) -> str | None:
    """Wykrywa najpóźniejszą otwartą datę sprzedaży z kalendarzy `/v4_adjust`."""
    latest: str | None = None
    for cal in calendars.values():
        for day, cell in cal.days.items():
            if cell.is_disabled or cell.cta or cell.is_past:
                continue
            iso = day.isoformat()
            if latest is None or iso > latest:
                latest = iso
    return latest


def build_dashboard_payload(
    shelters: dict[str, ShelterConfig],
    calendars_by_shelter: dict[str, dict[int, RoomCalendar]],
    watch_results: list[WatchEvaluationResult],
    generated_at: datetime,
    refresh_interval_hours: int = 24,
) -> dict[str, Any]:
    """Buduje ustrukturyzowany JSON zasilający statyczny dashboard."""
    shelter_entries: list[dict[str, Any]] = []
    for shelter_id, shelter in shelters.items():
        if shelter_id not in calendars_by_shelter:
            continue
        calendars = calendars_by_shelter[shelter_id]
        rooms_payload: list[dict[str, Any]] = []
        for room in shelter.rooms:
            cal = calendars.get(room.tid)
            days_map: dict[str, list[int]] = {}
            if cal is not None:
                for day in sorted(cal.days.keys()):
                    days_map[day.isoformat()] = encode_day_cell(cal.days[day])
            rooms_payload.append(
                {
                    "tid": room.tid,
                    "name": room.name,
                    "unit_type": room.unit_type,
                    "capacity": room.capacity,
                    "category": room.category,
                    "reference_price_per_night": (
                        float(room.reference_price_per_night)
                        if room.reference_price_per_night is not None
                        else None
                    ),
                    "days": days_map,
                }
            )

        shelter_entries.append(
            {
                "id": shelter.id,
                "name": shelter.name,
                "provider": shelter.provider,
                "oid": shelter.oid,
                "ref": shelter.ref,
                "lang": shelter.lang,
                "guest_mode": shelter.guest_mode,
                "booking_base_url": shelter.booking_base_url,
                "info_url": shelter.info_url,
                "open_horizon": detect_open_horizon(calendars),
                "rooms": rooms_payload,
            }
        )

    watches_payload: list[dict[str, Any]] = []
    for res in watch_results:
        w = res.watch
        previews = [
            {
                "arrival": stay.arrival.isoformat(),
                "departure": stay.departure.isoformat(),
                "nights": stay.nights,
                "room_count": len(stay.rooms),
                "booking_url": stay.booking_url,
            }
            for stay in res.matches[:5]
        ]
        watches_payload.append(
            {
                "id": w.id,
                "name": w.name,
                "shelter": w.shelter,
                "people": w.people,
                "arrival": w.arrival.isoformat() if w.arrival else None,
                "departure": w.departure.isoformat() if w.departure else None,
                "window_start": w.window_start.isoformat() if w.window_start else None,
                "window_end": w.window_end.isoformat() if w.window_end else None,
                "nights": w.nights,
                "require_same_room": w.require_same_room,
                "match_count": len(res.matches),
                "matches_preview": previews,
                "error": res.error,
            }
        )

    return {
        "version": 1,
        "generated_at": generated_at.isoformat(),
        "today": generated_at.date().isoformat(),
        "refresh_interval_hours": refresh_interval_hours,
        "day_format": ["avb", "flags", "min_nights", "max_nights"],
        "flag_bits": {
            "disabled": FLAG_DISABLED,
            "past": FLAG_PAST,
            "cta": FLAG_CTA,
            "ctd": FLAG_CTD,
        },
        "shelters": shelter_entries,
        "watches": watches_payload,
    }


def export_dashboard_site(
    payload: dict[str, Any],
    assets_dir: Path,
    output_dir: Path,
) -> Path:
    """Generuje kompletny katalog statyczny `_site/` gotowy do publikacji na GitHub Pages."""
    index_src = assets_dir / "index.html"
    if not index_src.is_file():
        raise FileNotFoundError(f"Brak wymaganego pliku dashboardu: {index_src}")

    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    for filename in ("index.html", "styles.css", "app.js"):
        src = assets_dir / filename
        if src.is_file():
            shutil.copy2(src, output_dir / filename)

    (output_dir / ".nojekyll").write_text("", encoding="utf-8")

    data_dir = output_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    json_text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    (data_dir / "availability.json").write_text(json_text, encoding="utf-8")

    return output_dir
