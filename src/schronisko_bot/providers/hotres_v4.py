"""Adapter i parser HTML dla systemu rezerwacyjnego Hotres v4 (booking.hotres.pl)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
import logging
import re
from urllib.parse import parse_qs, urlencode, urlsplit

from schronisko_bot.http_client import HttpClient, HttpRequestError
from schronisko_bot.models import DayCell, RoomCalendar, SearchRoomResult, ShelterConfig
from schronisko_bot.providers.base import BookingProvider, ProviderError, ProviderParseError

logger = logging.getLogger(__name__)

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_PRICE_NUM_RE = re.compile(r"(\d[\d\s\xa0]*[.,]\d+|\d[\d\s\xa0]*)")
_INT_RE = re.compile(r"(\d+)")


class _CalendarHTMLParser(HTMLParser):
    """Ekstrahuje komórki kalendarza `.cSel` oraz sprawdza obecność kontenera kalendarza."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.days: dict[date, DayCell] = {}
        self.has_calendar_container = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        classes = set(attr_map.get("class", "").split())
        if classes & {"adjustCalendarWrap", "calendarWrap", "chooserDateCalendarWrap"}:
            self.has_calendar_container = True

        if "cSel" not in classes:
            return

        raw_date = attr_map.get("data-date", "").strip()
        if not _ISO_DATE_RE.match(raw_date):
            return
        try:
            day = date.fromisoformat(raw_date)
        except ValueError:
            return

        avb = _safe_int(attr_map.get("data-avb"), default=0)
        cta = attr_map.get("data-cta", "0").strip() == "1"
        ctd = attr_map.get("data-ctd", "0").strip() == "1"
        min_nights = max(1, _safe_int(attr_map.get("data-min"), default=1))
        max_nights = max(min_nights, _safe_int(attr_map.get("data-max"), default=365))

        self.days[day] = DayCell(
            day=day,
            avb=avb,
            cta=cta,
            ctd=ctd,
            min_nights=min_nights,
            max_nights=max_nights,
            is_available_class="cAvb" in classes,
            is_disabled="cDis" in classes,
            is_past="cPast" in classes,
        )


class _AdjustTitleParser(HTMLParser):
    """Odczytuje nazwę pokoju z `.adjustStayDetails`."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._stack: list[tuple[str, set[str]]] = []
        self._capture_depth: int | None = None
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        classes = set(attr_map.get("class", "").split())
        self._stack.append((tag.lower(), classes))
        if self._capture_depth is None and "adjustStayDetails" in classes:
            self._capture_depth = len(self._stack)

    def handle_endtag(self, tag: str) -> None:
        _pop_tag(self._stack, tag.lower())
        if self._capture_depth is not None and len(self._stack) < self._capture_depth:
            self._capture_depth = None

    def handle_data(self, data: str) -> None:
        if self._capture_depth is not None:
            self._chunks.append(data)

    @property
    def title(self) -> str:
        text = " ".join("".join(self._chunks).split())
        if " / " in text:
            return text.split(" / ", 1)[1].strip()
        return text


class _RateIdsParser(HTMLParser):
    """Wyszukuje identyfikatory cenników (`rid`) w atrybutach `data-url` / `href`."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rids: list[int] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for key, value in attrs:
            if key.lower() not in ("data-url", "href") or not value:
                continue
            if "v4_rate" not in value and "v4_adjust" not in value:
                continue
            qs = parse_qs(urlsplit(value).query)
            for raw_rid in qs.get("rid", []):
                try:
                    rid = int(raw_rid)
                except ValueError:
                    continue
                if rid > 0 and rid not in self.rids:
                    self.rids.append(rid)


class _SearchFormParser(HTMLParser):
    """Wyciąga pola formularza `<form id="searchForm">` do wysłania POST /v4_step1/search."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._stack: list[str] = []
        self._form_depth: int | None = None
        self.found_form = False
        self.fields: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): v for k, v in attrs}
        self._stack.append(t)

        if t == "form" and (attr_map.get("id") or "") == "searchForm":
            self._form_depth = len(self._stack)
            self.found_form = True
            return

        if self._form_depth is None or t != "input":
            return

        name = (attr_map.get("name") or "").strip()
        if not name:
            return
        input_type = (attr_map.get("type") or "text").strip().lower()
        if input_type in ("submit", "button", "reset", "image"):
            return
        if input_type in ("checkbox", "radio") and "checked" not in attr_map:
            return
        self.fields[name] = attr_map.get("value") or ""

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        while self._stack:
            popped = self._stack.pop()
            if popped == t:
                break
        if self._form_depth is not None and len(self._stack) < self._form_depth:
            self._form_depth = None


class _SearchResultParser(HTMLParser):
    """Parsuje fragment HTML z wynikami wyszukiwania `#searchResult` (Hotres v4)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._stack: list[tuple[str, set[str]]] = []
        self.recognized = False
        self.rooms: dict[int, SearchRoomResult] = {}

        self._room_depth: int | None = None
        self._tid: int | None = None
        self._rid: int | None = None
        self._title_depth: int | None = None
        self._avb_depth: int | None = None
        self._price_depth: int | None = None
        self._h3_depth: int | None = None

        self._title_chunks: list[str] = []
        self._avb_chunks: list[str] = []
        self._price_chunks: list[str] = []
        self._h3_chunks: list[str] = []

    def _in_class(self, class_name: str, *, min_depth: int = 0) -> bool:
        return any(class_name in classes for _, classes in self._stack[min_depth:])

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        classes = set(attr_map.get("class", "").split())
        self._stack.append((t, classes))

        if classes & {"mainbar", "roomsWrap", "chooseRoomsTitle", "sidebarRoomsSummary"}:
            self.recognized = True

        if t == "h3" and self._h3_depth is None:
            self._h3_depth = len(self._stack)
            self._h3_chunks = []

        # Ignorujemy `.sidebarRoomsSummary .room` — interesują nas wyłącznie karty wewnątrz `.roomsWrap`.
        if (
            t == "div"
            and "room" in classes
            and self._room_depth is None
            and self._in_class("roomsWrap")
        ):
            self._room_depth = len(self._stack)
            self._tid = None
            self._rid = None
            self._title_depth = None
            self._avb_depth = None
            self._price_depth = None
            self._title_chunks = []
            self._avb_chunks = []
            self._price_chunks = []
            return

        if self._room_depth is None:
            return

        data_url = attr_map.get("data-url", "")
        if data_url:
            qs = parse_qs(urlsplit(data_url).query)
            if self._tid is None and "tid" in qs:
                self._tid = _safe_int(qs["tid"][0], default=0) or None
            if self._rid is None and "rid" in qs:
                self._rid = _safe_int(qs["rid"][0], default=0) or None

        # Nazwa pokoju leży w `.canvas .title`, natomiast `.rate .title` to nazwa cennika ("Cennik").
        if (
            t == "div"
            and "title" in classes
            and self._title_depth is None
            and self._in_class("canvas", min_depth=self._room_depth)
            and not self._in_class("rate", min_depth=self._room_depth)
        ):
            self._title_depth = len(self._stack)

        if t == "div" and "avb" in classes and self._avb_depth is None:
            self._avb_depth = len(self._stack)

        if t == "div" and "price" in classes and self._price_depth is None:
            self._price_depth = len(self._stack)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        _pop_tag_with_classes(self._stack, t)

        if self._h3_depth is not None and len(self._stack) < self._h3_depth:
            h3_text = " ".join("".join(self._h3_chunks).split()).lower()
            if any(marker in h3_text for marker in ("szukamy", "searching", "hľadáme")):
                self.recognized = True
            self._h3_depth = None
            self._h3_chunks = []

        if self._title_depth is not None and len(self._stack) < self._title_depth:
            self._title_depth = None
        if self._avb_depth is not None and len(self._stack) < self._avb_depth:
            self._avb_depth = None
        if self._price_depth is not None and len(self._stack) < self._price_depth:
            self._price_depth = None

        if self._room_depth is not None and len(self._stack) < self._room_depth:
            self._finalize_room()
            self._room_depth = None

    def handle_data(self, data: str) -> None:
        if self._h3_depth is not None:
            self._h3_chunks.append(data)
        if self._room_depth is None:
            return
        if self._title_depth is not None:
            self._title_chunks.append(data)
        if self._avb_depth is not None:
            self._avb_chunks.append(data)
        if self._price_depth is not None:
            self._price_chunks.append(data)

    def _finalize_room(self) -> None:
        if self._tid is None:
            return
        name = " ".join("".join(self._title_chunks).split())
        avb_text = " ".join("".join(self._avb_chunks).split())
        price_text = " ".join("".join(self._price_chunks).split())
        available_units = _parse_availability_badge(avb_text)
        price_total, currency = _parse_price(price_text)
        if price_total is None:
            return
        self.rooms[self._tid] = SearchRoomResult(
            tid=self._tid,
            rid=self._rid,
            name=name,
            available_units=available_units,
            price_total=price_total,
            currency=currency,
            availability_label=avb_text,
        )


def _pop_tag(stack: list[tuple[str, set[str]]], tag: str) -> None:
    while stack:
        popped_tag, _ = stack.pop()
        if popped_tag == tag:
            break


def _pop_tag_with_classes(stack: list[tuple[str, set[str]]], tag: str) -> None:
    _pop_tag(stack, tag)


def _safe_int(value: str | None, *, default: int) -> int:
    if value is None:
        return default
    try:
        return int(value.strip())
    except ValueError:
        return default


def _parse_availability_badge(text: str) -> int:
    match = _INT_RE.search(text)
    if match:
        return int(match.group(1))
    lowered = text.lower()
    if any(word in lowered for word in ("ostatni", "last", "posledn")):
        return 1
    return 1 if text else 0


def _parse_price(text: str) -> tuple[Decimal | None, str]:
    cleaned = text.replace("\xa0", " ").strip()
    match = _PRICE_NUM_RE.search(cleaned)
    if not match:
        return None, "PLN"
    numeric = match.group(1).replace(" ", "").replace("\xa0", "").replace(",", ".")
    try:
        amount = Decimal(numeric)
    except InvalidOperation:
        return None, "PLN"
    lowered = cleaned.lower()
    if "€" in lowered or "eur" in lowered:
        currency = "EUR"
    else:
        currency = "PLN"
    return amount, currency


def parse_calendar_cells(html: str) -> dict[date, DayCell]:
    """Parsuje wszystkie komórki `.cSel` z HTML kalendarza Hotres (`/v4_adjust` lub `/v4_step1`)."""
    parser = _CalendarHTMLParser()
    parser.feed(html)
    parser.close()
    return parser.days


def has_calendar_container(html: str) -> bool:
    """Sprawdza, czy dokument zawiera kontener kalendarza Hotres."""
    parser = _CalendarHTMLParser()
    parser.feed(html)
    parser.close()
    return parser.has_calendar_container


def parse_adjust_room_title(html: str) -> str:
    """Wyciąga nazwę pokoju z odpowiedzi `/v4_adjust`."""
    parser = _AdjustTitleParser()
    parser.feed(html)
    parser.close()
    return parser.title


def parse_rate_ids(html: str) -> list[int]:
    """Wyszukuje wszystkie identyfikatory cenników (`rid`) na stronie Hotres."""
    parser = _RateIdsParser()
    parser.feed(html)
    parser.close()
    return parser.rids


def parse_search_form(html: str) -> dict[str, str]:
    """Parsuje pola ukryte i tekstowe formularza `#searchForm` na `/v4_step1`."""
    parser = _SearchFormParser()
    parser.feed(html)
    parser.close()
    if not parser.found_form:
        raise ProviderParseError("Nie znaleziono formularza #searchForm w odpowiedzi /v4_step1.")
    return parser.fields


def parse_search_results(html: str) -> tuple[bool, dict[int, SearchRoomResult]]:
    """Parsuje odpowiedź `POST /v4_step1/search`; zwraca `(czy_rozpoznano_strukture, pokoje_wg_tid)`."""
    parser = _SearchResultParser()
    parser.feed(html)
    parser.close()
    return parser.recognized, parser.rooms


class HotresV4Provider(BookingProvider):
    """Adapter dla systemu rezerwacyjnego Hotres v4."""

    def __init__(self, client: HttpClient) -> None:
        self.client = client

    def _origin(self, shelter: ShelterConfig) -> str:
        parts = urlsplit(shelter.booking_base_url)
        return f"{parts.scheme}://{parts.netloc}"

    def _discover_rid(self, shelter: ShelterConfig) -> int:
        origin = self._origin(shelter)
        rates_url = f"{origin}/v4_rates?{urlencode({'ref': shelter.ref, 'clear': '1', 'oid': str(shelter.oid), 'lang': shelter.lang})}"
        try:
            resp = self.client.get(rates_url)
        except HttpRequestError as exc:
            raise ProviderError(f"Nie udało się pobrać listy cenników z {rates_url}: {exc}") from exc
        if resp.status != 200:
            raise ProviderError(f"HTTP {resp.status} podczas pobierania cenników z {rates_url}.")
        rids = parse_rate_ids(resp.body)
        if not rids:
            raise ProviderParseError(
                f"Nie udało się automatycznie wykryć żadnego rid dla {shelter.id} ({rates_url})."
            )
        return rids[0]

    def fetch_room_calendars(
        self,
        shelter: ShelterConfig,
        tids: list[int] | None = None,
    ) -> dict[int, RoomCalendar]:
        target_tids = (
            [r.tid for r in shelter.rooms]
            if tids is None
            else list(dict.fromkeys(tids))
        )
        if not target_tids:
            return {}

        rid = shelter.rid if shelter.rid is not None else self._discover_rid(shelter)
        origin = self._origin(shelter)

        calendars: dict[int, RoomCalendar] = {}
        errors: list[str] = []

        for tid in target_tids:
            room_def = shelter.room_by_tid(tid)
            fallback_name = room_def.name if room_def else f"Pokój {tid}"
            query = urlencode(
                {
                    "code": "",
                    "ref": shelter.ref,
                    "oid": str(shelter.oid),
                    "lang": shelter.lang,
                    "adults": "1",
                    "child1": "0",
                    "child2": "0",
                    "child3": "0",
                    "tid": str(tid),
                    "rid": str(rid),
                }
            )
            url = f"{origin}/v4_adjust?{query}"
            try:
                resp = self.client.get(url)
            except HttpRequestError as exc:
                msg = f"tid={tid}: {exc}"
                logger.warning("Błąd pobierania kalendarza (%s)", msg)
                errors.append(msg)
                continue

            if resp.status != 200:
                msg = f"tid={tid}: HTTP {resp.status}"
                logger.warning("Niepoprawny status kalendarza (%s)", msg)
                errors.append(msg)
                continue

            if not has_calendar_container(resp.body):
                msg = f"tid={tid}: brak kontenera kalendarza (.adjustCalendarWrap)"
                logger.warning("Nieoczekiwany HTML kalendarza (%s)", msg)
                errors.append(msg)
                continue

            cells = parse_calendar_cells(resp.body)
            if not cells:
                msg = f"tid={tid}: pusta lista dni (.cSel) w kalendarzu"
                logger.warning("Brak komórek dni w kalendarzu (%s)", msg)
                errors.append(msg)
                continue

            parsed_title = parse_adjust_room_title(resp.body)
            calendars[tid] = RoomCalendar(
                tid=tid,
                room_name=parsed_title or fallback_name,
                days=cells,
            )

        if not calendars:
            details = "; ".join(errors[:5]) or "brak danych"
            raise ProviderParseError(
                f"Nie udało się pobrać kalendarza dla żadnego pokoju schroniska '{shelter.id}' ({details})."
            )

        return calendars

    def fetch_stay_prices(
        self,
        shelter: ShelterConfig,
        arrival: date,
        departure: date,
    ) -> dict[int, SearchRoomResult]:
        origin = self._origin(shelter)
        step1_url = (
            f"{shelter.booking_base_url}?"
            f"{urlencode({'ref': shelter.ref, 'clear': '1', 'oid': str(shelter.oid), 'lang': shelter.lang})}"
        )
        session = self.client.new_session()
        try:
            resp1 = session.get(step1_url)
        except HttpRequestError as exc:
            logger.warning("Nie udało się pobrać formularza cen (%s): %s", step1_url, exc)
            return {}

        if resp1.status != 200:
            logger.warning("HTTP %s z %s podczas pobierania tokena cen.", resp1.status, step1_url)
            return {}

        try:
            fields = parse_search_form(resp1.body)
        except ProviderParseError as exc:
            logger.warning("Nie udało się sparsować #searchForm (%s): %s", step1_url, exc)
            return {}

        fields["arrival"] = arrival.isoformat()
        fields["departure"] = departure.isoformat()
        fields["oid"] = str(shelter.oid)
        fields["ref"] = shelter.ref
        fields["lang"] = shelter.lang
        fields["clear"] = "1"
        fields["code"] = ""

        search_url = f"{origin}/v4_step1/search"
        headers = {
            "Referer": step1_url,
            "Origin": origin,
            "X-Requested-With": "XMLHttpRequest",
        }
        try:
            resp2 = session.post_form(search_url, fields, headers=headers)
        except HttpRequestError as exc:
            logger.warning("Nie udało się pobrać cen z %s: %s", search_url, exc)
            return {}

        if resp2.status != 200:
            logger.warning("HTTP %s z %s (fallback do cen referencyjnych).", resp2.status, search_url)
            return {}

        recognized, rooms = parse_search_results(resp2.body)
        if not recognized:
            logger.warning("Nierozpoznana struktura odpowiedzi z %s (fallback do cen referencyjnych).", search_url)
            return {}
        return rooms

    def build_booking_url(
        self,
        shelter: ShelterConfig,
        arrival: date,
        departure: date,
    ) -> str:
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
