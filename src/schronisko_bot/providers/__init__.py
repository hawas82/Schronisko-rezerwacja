"""Rejestr adapterów systemów rezerwacyjnych."""

from __future__ import annotations

from schronisko_bot.http_client import HttpClient
from schronisko_bot.providers.base import BookingProvider, ProviderError
from schronisko_bot.providers.hotres_v4 import HotresV4Provider


def get_provider(name: str, client: HttpClient) -> BookingProvider:
    """Zwraca instancję adaptera dla wskazanego silnika rezerwacyjnego."""
    if name == "hotres_v4":
        return HotresV4Provider(client)
    raise ProviderError(f"Nieznany provider systemu rezerwacyjnego: '{name}'.")


__all__ = [
    "BookingProvider",
    "HotresV4Provider",
    "ProviderError",
    "get_provider",
]
