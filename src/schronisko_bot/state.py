"""Przechowywanie stanu monitoringu w JSON oraz wykrywanie zmian (diff)."""

from __future__ import annotations

from datetime import date, datetime
import json
import logging
import os
from pathlib import Path
from typing import Any

from schronisko_bot.models import StayMatch, WatchAlertItem

logger = logging.getLogger(__name__)

STATE_VERSION = 1


def _empty_state() -> dict[str, Any]:
    return {
        "version": STATE_VERSION,
        "updated_at": None,
        "watches": {},
    }


def _stay_key(arrival: date, departure: date) -> str:
    return f"{arrival.isoformat()}..{departure.isoformat()}"


class StateStore:
    """Zarządza plikiem stanu `.state/state.json` dla deduplikacji powiadomień."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.data: dict[str, Any] = _empty_state()

    def load(self) -> None:
        if not self.path.exists():
            self.data = _empty_state()
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Nie udało się odczytać pliku stanu %s (%s) — startuję od zera.", self.path, exc)
            self.data = _empty_state()
            return

        if not isinstance(raw, dict) or not isinstance(raw.get("watches"), dict):
            logger.warning("Niepoprawny format pliku stanu %s — startuję od zera.", self.path)
            self.data = _empty_state()
            return
        self.data = raw

    def save(self, now: datetime | None = None) -> None:
        if now is not None:
            self.data["updated_at"] = now.isoformat()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
        payload = json.dumps(self.data, ensure_ascii=False, indent=2) + "\n"
        tmp_path.write_text(payload, encoding="utf-8")
        os.replace(tmp_path, self.path)

    def prune_past_stays(self, today: date) -> int:
        """Usuwa ze stanu nieaktualne terminy (departure < today)."""
        removed = 0
        watches = self.data.get("watches", {})
        for watch_entry in watches.values():
            stays = watch_entry.get("stays")
            if not isinstance(stays, dict):
                continue
            expired_keys: list[str] = []
            for key in stays:
                if ".." not in key:
                    expired_keys.append(key)
                    continue
                _, dep_str = key.split("..", 1)
                try:
                    dep_date = date.fromisoformat(dep_str)
                except ValueError:
                    expired_keys.append(key)
                    continue
                if dep_date < today:
                    expired_keys.append(key)
            for key in expired_keys:
                del stays[key]
                removed += 1
        return removed

    def diff_and_update(
        self,
        watch_id: str,
        matches: list[StayMatch],
        now: datetime,
        *,
        force_notify: bool = False,
    ) -> list[WatchAlertItem]:
        """Porównuje dopasowania ze stanem poprzednim, zwraca alerty i aktualizuje stan."""
        watches = self.data.setdefault("watches", {})
        prev_entry = watches.get(watch_id, {})
        prev_stays = prev_entry.get("stays", {}) if isinstance(prev_entry, dict) else {}

        alerts: list[WatchAlertItem] = []
        new_stays: dict[str, Any] = {}

        for stay in matches:
            key = _stay_key(stay.arrival, stay.departure)
            current_rooms = {str(r.tid): r.available_units for r in stay.rooms}
            new_stays[key] = {"rooms": current_rooms}

            prev_stay = prev_stays.get(key)
            if not isinstance(prev_stay, dict):
                alerts.append(
                    WatchAlertItem(
                        stay=stay,
                        reason="new_stay",
                        details=["Nowy wolny termin spełniający kryteria"],
                    )
                )
                continue

            prev_rooms = prev_stay.get("rooms", {})
            if not isinstance(prev_rooms, dict):
                prev_rooms = {}

            new_room_details: list[str] = []
            more_units_details: list[str] = []

            for room in stay.rooms:
                tid_key = str(room.tid)
                if tid_key not in prev_rooms:
                    new_room_details.append(
                        f"Nowy dostępny pokój: {room.name} ({room.available_units} szt.)"
                    )
                else:
                    prev_units = int(prev_rooms[tid_key])
                    if room.available_units > prev_units:
                        more_units_details.append(
                            f"Więcej miejsc: {room.name} ({prev_units} -> {room.available_units})"
                        )

            if new_room_details:
                alerts.append(
                    WatchAlertItem(
                        stay=stay,
                        reason="new_room",
                        details=new_room_details + more_units_details,
                    )
                )
            elif more_units_details:
                alerts.append(
                    WatchAlertItem(
                        stay=stay,
                        reason="more_units",
                        details=more_units_details,
                    )
                )
            elif force_notify:
                alerts.append(
                    WatchAlertItem(
                        stay=stay,
                        reason="forced",
                        details=["Wymuszone powiadomienie (force_notify)"],
                    )
                )

        watches[watch_id] = {
            "last_checked_at": now.isoformat(),
            "consecutive_errors": 0,
            "last_error": None,
            "stays": new_stays,
        }
        return alerts

    def record_error(self, watch_id: str, error: str, now: datetime) -> int:
        """Zapisuje błąd wykonania reguły i zwraca liczbę kolejnych błędów z rzędu."""
        watches = self.data.setdefault("watches", {})
        entry = watches.setdefault(
            watch_id,
            {
                "last_checked_at": None,
                "consecutive_errors": 0,
                "last_error": None,
                "stays": {},
            },
        )
        consecutive = int(entry.get("consecutive_errors", 0)) + 1
        entry["last_checked_at"] = now.isoformat()
        entry["consecutive_errors"] = consecutive
        entry["last_error"] = error
        return consecutive
