"""Interfejs bazowy adapterów systemów rezerwacyjnych schronisk."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date

from schronisko_bot.models import RoomCalendar, SearchRoomResult, ShelterConfig


class ProviderError(RuntimeError):
    """Ogólny błąd pobierania danych z systemu rezerwacyjnego."""


class ProviderParseError(ProviderError):
    """Błąd parsowania lub nieoczekiwana struktura odpowiedzi HTML/JSON."""


class BookingProvider(ABC):
    """Abstrakcyjny adapter silnika rezerwacyjnego."""

    @abstractmethod
    def fetch_room_calendars(
        self,
        shelter: ShelterConfig,
        tids: list[int] | None = None,
    ) -> dict[int, RoomCalendar]:
        """Pobiera kalendarze dostępności dla wskazanych pokoi (lub wszystkich ze schroniska)."""

    @abstractmethod
    def fetch_stay_prices(
        self,
        shelter: ShelterConfig,
        arrival: date,
        departure: date,
    ) -> dict[int, SearchRoomResult]:
        """Pobiera aktualne ceny i dostępność pokoi dla konkretnego zakresu dat."""

    @abstractmethod
    def build_booking_url(
        self,
        shelter: ShelterConfig,
        arrival: date,
        departure: date,
    ) -> str:
        """Buduje bezpośredni link rezerwacyjny z uzupełnionymi datami."""
