"""Orkiestrator monitoringu: deduplikacja zapytań, dopasowania, wzbogacanie cen i wysyłka alertów."""

from __future__ import annotations

from datetime import date, datetime, timezone
import logging
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from schronisko_bot.http_client import HttpClient
from schronisko_bot.matcher import (
    filter_shelter_rooms,
    generate_candidate_stays,
    match_stay,
)
from schronisko_bot.models import (
    RoomCalendar,
    SearchRoomResult,
    ShelterConfig,
    StayMatch,
    WatchAlertItem,
    WatchConfig,
    WatchEvaluationResult,
)
from schronisko_bot.notifiers.base import Notifier, NotifierError, format_step_summary_markdown
from schronisko_bot.providers import BookingProvider, ProviderError, get_provider
from schronisko_bot.state import StateStore

logger = logging.getLogger(__name__)


def current_warsaw_now() -> datetime:
    try:
        return datetime.now(ZoneInfo("Europe/Warsaw"))
    except ZoneInfoNotFoundError:
        return datetime.now(timezone.utc)


class MonitorRunner:
    """Wykonuje pełny przebieg sprawdzania reguł z deduplikacją zapytań HTTP."""

    def __init__(
        self,
        shelters: dict[str, ShelterConfig],
        client: HttpClient,
        notifiers: list[Notifier] | None = None,
    ) -> None:
        self.shelters = shelters
        self.client = client
        self.notifiers = list(notifiers or [])
        self._providers: dict[str, BookingProvider] = {}
        self.last_calendars_by_shelter: dict[str, dict[int, RoomCalendar]] = {}
        self.last_run_now: datetime | None = None

    def _get_provider(self, provider_name: str) -> BookingProvider:
        if provider_name not in self._providers:
            self._providers[provider_name] = get_provider(provider_name, self.client)
        return self._providers[provider_name]

    def run_monitor(
        self,
        watches: list[WatchConfig],
        state: StateStore,
        *,
        today: date | None = None,
        now: datetime | None = None,
        dry_run: bool = False,
        force_notify: bool = False,
        fetch_all_rooms: bool = False,
    ) -> list[WatchEvaluationResult]:
        run_now = now or current_warsaw_now()
        run_today = today or run_now.date()
        self.last_run_now = run_now
        self.last_calendars_by_shelter = {}

        state.prune_past_stays(run_today)
        active_watches = [w for w in watches if w.enabled]
        if not active_watches and not fetch_all_rooms:
            if not dry_run:
                state.save(run_now)
            return []

        # Zbieramy unikalne tid-y per schronisko, żeby pobrać kalendarz każdego pokoju najwyżej raz.
        needed_tids_by_shelter: dict[str, list[int]] = {}
        for watch in active_watches:
            shelter = self.shelters[watch.shelter]
            tids = needed_tids_by_shelter.setdefault(shelter.id, [])
            for room in filter_shelter_rooms(shelter, watch):
                if room.tid not in tids:
                    tids.append(room.tid)

        if fetch_all_rooms:
            for shelter_id, shelter in self.shelters.items():
                tids = needed_tids_by_shelter.setdefault(shelter_id, [])
                for room in shelter.rooms:
                    if room.tid not in tids:
                        tids.append(room.tid)

        calendars_by_shelter: dict[str, dict[int, RoomCalendar]] = {}
        shelter_errors: dict[str, str] = {}

        for shelter_id, tids in needed_tids_by_shelter.items():
            shelter = self.shelters[shelter_id]
            try:
                provider = self._get_provider(shelter.provider)
                calendars_by_shelter[shelter_id] = provider.fetch_room_calendars(
                    shelter, tids=tids
                )
            except ProviderError as exc:
                logger.error("Błąd pobierania danych dla %s: %s", shelter_id, exc)
                shelter_errors[shelter_id] = str(exc)

        self.last_calendars_by_shelter = calendars_by_shelter
        price_cache: dict[tuple[str, date, date], dict[int, SearchRoomResult]] = {}
        results: list[WatchEvaluationResult] = []

        for watch in active_watches:
            shelter = self.shelters[watch.shelter]
            if shelter.id in shelter_errors:
                err_msg = shelter_errors[shelter.id]
                consecutive = state.record_error(watch.id, err_msg, run_now)
                if not dry_run and (consecutive == 3 or (consecutive > 3 and consecutive % 24 == 0)):
                    self._notify_error(watch.name, shelter.name, err_msg, consecutive)
                results.append(
                    WatchEvaluationResult(
                        watch=watch,
                        shelter=shelter,
                        matches=[],
                        alerts=[],
                        error=err_msg,
                    )
                )
                continue

            provider = self._get_provider(shelter.provider)
            calendars = calendars_by_shelter.get(shelter.id, {})
            candidates = generate_candidate_stays(watch, run_today)

            matches: list[StayMatch] = []
            for arr, dep in candidates:
                matched = match_stay(
                    shelter,
                    watch,
                    calendars,
                    arr,
                    dep,
                    live_prices=None,
                    booking_url=provider.build_booking_url(shelter, arr, dep),
                )
                if matched is not None:
                    matches.append(matched)

            alerts = state.diff_and_update(
                watch.id,
                matches,
                run_now,
                force_notify=force_notify,
            )

            if watch.fetch_prices and alerts:
                matches, alerts = self._enrich_alert_prices(
                    shelter=shelter,
                    watch=watch,
                    provider=provider,
                    calendars=calendars,
                    matches=matches,
                    alerts=alerts,
                    price_cache=price_cache,
                )

            eval_result = WatchEvaluationResult(
                watch=watch,
                shelter=shelter,
                matches=matches,
                alerts=alerts,
                error=None,
            )
            results.append(eval_result)

            if alerts and not dry_run:
                self._notify_alert(eval_result)

        if not dry_run:
            state.save(run_now)

        return results

    def _enrich_alert_prices(
        self,
        *,
        shelter: ShelterConfig,
        watch: WatchConfig,
        provider: BookingProvider,
        calendars: dict[int, RoomCalendar],
        matches: list[StayMatch],
        alerts: list[WatchAlertItem],
        price_cache: dict[tuple[str, date, date], dict[int, SearchRoomResult]],
    ) -> tuple[list[StayMatch], list[WatchAlertItem]]:
        max_fetch = max(1, watch.max_stays_per_alert)
        updated_by_key: dict[tuple[date, date], StayMatch | None] = {}

        for item in alerts[:max_fetch]:
            stay = item.stay
            cache_key = (shelter.id, stay.arrival, stay.departure)
            if cache_key not in price_cache:
                price_cache[cache_key] = provider.fetch_stay_prices(
                    shelter, stay.arrival, stay.departure
                )
            live_prices = price_cache[cache_key]
            if not live_prices:
                continue
            re_matched = match_stay(
                shelter,
                watch,
                calendars,
                stay.arrival,
                stay.departure,
                live_prices=live_prices,
                booking_url=stay.booking_url,
            )
            updated_by_key[(stay.arrival, stay.departure)] = re_matched

        if not updated_by_key:
            return matches, alerts

        new_matches: list[StayMatch] = []
        for m in matches:
            key = (m.arrival, m.departure)
            if key in updated_by_key:
                upd = updated_by_key[key]
                if upd is not None:
                    new_matches.append(upd)
            else:
                new_matches.append(m)

        new_alerts: list[WatchAlertItem] = []
        for item in alerts:
            key = (item.stay.arrival, item.stay.departure)
            if key in updated_by_key:
                upd = updated_by_key[key]
                if upd is None:
                    continue
                new_alerts.append(
                    WatchAlertItem(stay=upd, reason=item.reason, details=item.details)
                )
            else:
                new_alerts.append(item)

        return new_matches, new_alerts

    def _notify_alert(self, result: WatchEvaluationResult) -> None:
        for notifier in self.notifiers:
            try:
                notifier.send_alert(result)
            except NotifierError as exc:
                logger.error("Błąd wysyłki alertu przez %s: %s", notifier.name, exc)

    def _notify_error(
        self,
        watch_name: str,
        shelter_name: str,
        error: str,
        consecutive: int,
    ) -> None:
        for notifier in self.notifiers:
            try:
                notifier.send_error(watch_name, shelter_name, error, consecutive)
            except NotifierError as exc:
                logger.error("Błąd wysyłki alertu błędu przez %s: %s", notifier.name, exc)


def write_step_summary(
    results: list[WatchEvaluationResult],
    summary_path: Path | None,
    *,
    dry_run: bool = False,
) -> None:
    if summary_path is None:
        return
    markdown = format_step_summary_markdown(results, dry_run=dry_run)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    with summary_path.open("a", encoding="utf-8") as fh:
        fh.write(markdown)
