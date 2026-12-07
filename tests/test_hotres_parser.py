from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from schronisko_bot.http_client import HttpResponse
from schronisko_bot.models import RoomDefinition, ShelterConfig
from schronisko_bot.providers.base import ProviderParseError
from schronisko_bot.providers.hotres_v4 import (
    HotresV4Provider,
    has_calendar_container,
    parse_adjust_room_title,
    parse_calendar_cells,
    parse_rate_ids,
    parse_search_form,
    parse_search_results,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _fixture(name: str) -> str:
    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


def test_parse_adjust_calendar_and_title() -> None:
    html = _fixture("hotres_adjust_30909.html")
    assert has_calendar_container(html) is True
    assert parse_adjust_room_title(html) == "Pokój 2 osobowy z pojedynczymi łóżkami"

    cells = parse_calendar_cells(html)
    assert len(cells) == 12

    c_avail = cells[date(2027, 3, 16)]
    assert c_avail.avb == 1
    assert c_avail.is_available_class is True
    assert c_avail.is_disabled is False
    assert c_avail.cta is False
    assert c_avail.ctd is False
    assert c_avail.min_nights == 1
    assert c_avail.max_nights == 30

    c_sold_out = cells[date(2027, 1, 8)]
    assert c_sold_out.avb == 0
    assert c_sold_out.is_disabled is True

    c_min2 = cells[date(2027, 1, 15)]
    assert c_min2.min_nights == 2

    c_ctd = cells[date(2027, 1, 17)]
    assert c_ctd.ctd is True

    # Pułapka po horyzoncie sprzedaży: avb="1", ale cDis oraz data-cta="1"
    c_unreleased = cells[date(2027, 6, 2)]
    assert c_unreleased.avb == 1
    assert c_unreleased.is_disabled is True
    assert c_unreleased.cta is True


def test_parse_step1_form_and_rate_ids() -> None:
    html = _fixture("hotres_step1_form.html")
    assert parse_rate_ids(html) == [23965]

    fields = parse_search_form(html)
    assert fields["oid"] == "3956"
    assert fields["ref"] == "piecstawow.pl"
    assert fields["sid"] == "kcegjncjqpnp874i9aokoj1sl5"
    assert fields["token"].startswith("3ec76b95")
    assert fields["code"] == ""
    # Niezaznaczone checkboxy tags[] nie powinny być wysłane
    assert "tags[]" not in fields


def test_parse_search_form_missing_raises() -> None:
    with pytest.raises(ProviderParseError):
        parse_search_form("<html><body><p>Brak formularza</p></body></html>")


def test_parse_search_results_rooms_and_ignores_sidebar() -> None:
    html = _fixture("hotres_search_results.html")
    recognized, rooms = parse_search_results(html)
    assert recognized is True
    assert set(rooms.keys()) == {30909, 30908, 30911}

    r2 = rooms[30909]
    assert r2.name == "Pokój 2 osobowy z pojedynczymi łóżkami"
    assert r2.available_units == 1
    assert r2.price_total == Decimal("380.00")
    assert r2.currency == "PLN"
    assert r2.rid == 23965

    r4a = rooms[30908]
    assert r4a.name == "Miejsce w pokoju 4 osobowym A"
    assert r4a.available_units == 2
    assert r4a.price_total == Decimal("150.00")

    r4b = rooms[30911]
    assert r4b.name == "Miejsce w pokoju 4 osobowym B"
    assert r4b.available_units == 1
    assert r4b.price_total == Decimal("1050.00")


def test_parse_search_results_empty_vs_unrecognized() -> None:
    empty_html = _fixture("hotres_search_empty.html")
    recognized, rooms = parse_search_results(empty_html)
    assert recognized is True
    assert rooms == {}

    broken_recognized, broken_rooms = parse_search_results(
        "<html><body><h1>502 Bad Gateway</h1></body></html>"
    )
    assert broken_recognized is False
    assert broken_rooms == {}


class _FakeHttpClient:
    def __init__(self, responses: dict[str, HttpResponse]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, str]] = []

    def new_session(self) -> _FakeHttpClient:
        return self

    def get(self, url: str, headers: dict[str, str] | None = None) -> HttpResponse:
        self.calls.append(("GET", url))
        for pattern, resp in self.responses.items():
            if pattern in url:
                return resp
        return HttpResponse(status=404, body="not found", headers={}, url=url)

    def post_form(
        self,
        url: str,
        data: dict[str, str],
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        self.calls.append(("POST", url))
        for pattern, resp in self.responses.items():
            if pattern in url:
                return resp
        return HttpResponse(status=403, body="forbidden", headers={}, url=url)


def test_hotres_provider_fetches_calendars_discovers_rid_and_handles_403_prices() -> None:
    shelter = ShelterConfig(
        id="piec-stawow",
        name="Pięć Stawów",
        provider="hotres_v4",
        oid=3956,
        rid=None,
        ref="piecstawow.pl",
        lang="pl",
        guest_mode="fixed_adult_1",
        booking_base_url="https://booking.hotres.pl/v4_step1",
        info_url="https://piecstawow.pl/rezerwacje/",
        rooms=[
            RoomDefinition(
                tid=30909,
                name="Pokój 2-os",
                unit_type="whole_room",
                capacity=2,
                category="2-os",
            )
        ],
    )

    fake_client = _FakeHttpClient(
        {
            "/v4_rates": HttpResponse(
                status=200,
                body='<div data-url="/v4_rate?oid=3956&amp;rid=23965&amp;clear=1"></div>',
                headers={},
                url="https://booking.hotres.pl/v4_rates",
            ),
            "/v4_adjust": HttpResponse(
                status=200,
                body=_fixture("hotres_adjust_30909.html"),
                headers={},
                url="https://booking.hotres.pl/v4_adjust",
            ),
            "/v4_step1/search": HttpResponse(
                status=403,
                body="Access denied",
                headers={},
                url="https://booking.hotres.pl/v4_step1/search",
            ),
            "/v4_step1": HttpResponse(
                status=200,
                body=_fixture("hotres_step1_form.html"),
                headers={},
                url="https://booking.hotres.pl/v4_step1",
            ),
        }
    )

    provider = HotresV4Provider(fake_client)  # type: ignore[arg-type]
    calendars = provider.fetch_room_calendars(shelter)
    assert 30909 in calendars
    assert calendars[30909].days[date(2027, 3, 16)].avb == 1
    assert any("rid=23965" in url for _, url in fake_client.calls if "/v4_adjust" in url)

    # Gdy POST /v4_step1/search zwróci 403, provider łagodnie zwraca pusty słownik (fallback)
    prices = provider.fetch_stay_prices(shelter, date(2027, 3, 16), date(2027, 3, 17))
    assert prices == {}

    url = provider.build_booking_url(shelter, date(2027, 3, 16), date(2027, 3, 17))
    assert "oid=3956" in url
    assert "arrival=2027-03-16" in url
    assert "departure=2027-03-17" in url
