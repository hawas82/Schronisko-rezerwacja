"""Interfejs wiersza poleceń (CLI) dla bota monitorującego schroniska."""

from __future__ import annotations

import argparse
from datetime import date
import logging
import os
from pathlib import Path
import sys
from typing import Sequence

from schronisko_bot.config import (
    ConfigError,
    load_shelters,
    load_watches,
    parse_weekdays,
)
from schronisko_bot.dashboard import build_dashboard_payload, export_dashboard_site
from schronisko_bot.http_client import HttpClient
from schronisko_bot.matcher import (
    filter_shelter_rooms,
    generate_candidate_stays,
    match_stay,
)
from schronisko_bot.models import ShelterConfig, StayMatch, WatchConfig
from schronisko_bot.notifiers import build_notifiers_from_env
from schronisko_bot.notifiers.base import (
    format_adhoc_matches_text,
    format_step_summary_markdown,
    nights_label_pl,
    weekday_span_pl,
)
from schronisko_bot.providers import ProviderError, get_provider
from schronisko_bot.runner import MonitorRunner, current_warsaw_now, write_step_summary
from schronisko_bot.state import StateStore

DEFAULT_SHELTERS_PATH = Path("config/shelters.toml")
DEFAULT_WATCHES_PATH = Path("watches.toml")
DEFAULT_STATE_PATH = Path(".state/state.json")
DEFAULT_DASHBOARD_ASSETS_DIR = Path("dashboard")
DEFAULT_DASHBOARD_OUTPUT_DIR = Path("_site")


def _configure_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _resolve_summary_path(explicit: Path | None) -> Path | None:
    if explicit is not None:
        return explicit
    env_path = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    return Path(env_path) if env_path else None


def _parse_iso_date(raw: str, flag: str) -> date:
    try:
        return date.fromisoformat(raw.strip())
    except ValueError as exc:
        raise ConfigError(f"Niepoprawna data '{raw}' dla {flag} (oczekiwano YYYY-MM-DD).") from exc


def _write_adhoc_summary(
    shelter: ShelterConfig,
    matches: list[StayMatch],
    *,
    people: int,
    title: str,
    summary_path: Path | None,
) -> None:
    if summary_path is None:
        return
    lines: list[str] = [
        f"## 🏔️ {shelter.name}",
        f"**{title}** · Liczba osób: **{people}**",
        "",
    ]
    if not matches:
        lines.append("Brak wolnych miejsc spełniających podane kryteria.")
    else:
        for stay in matches[:30]:
            lines.append(
                f"- **{stay.arrival.isoformat()} → {stay.departure.isoformat()}** "
                f"({nights_label_pl(stay.nights)}, {weekday_span_pl(stay.arrival, stay.departure)}) — "
                f"[Zarezerwuj]({stay.booking_url})"
            )
            for room in stay.rooms:
                lines.append(f"  - {room.name} (wolne: {room.available_units})")
        if len(matches) > 30:
            lines.append(f"- *... i {len(matches) - 30} kolejnych terminów.*")
    lines.append("")
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    with summary_path.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines))


def _cmd_validate(args: argparse.Namespace) -> int:
    shelters = load_shelters(args.shelters)
    watches = load_watches(args.watches, shelters)

    print(f"Poprawna konfiguracja schronisk ({len(shelters)}):")
    for shelter_id, shelter in shelters.items():
        print(f"  - {shelter_id}: {shelter.name} (provider={shelter.provider}, pokoje={len(shelter.rooms)})")

    active_count = sum(1 for w in watches if w.enabled)
    print(f"\nPoprawna konfiguracja reguł ({len(watches)}, aktywnych: {active_count}):")
    for w in watches:
        status = "AKTYWNA" if w.enabled else "WYŁĄCZONA"
        if w.arrival and w.departure:
            term = f"{w.arrival}..{w.departure}"
        else:
            term = f"okno {w.window_start}..{w.window_end}, {w.nights} noc(y)"
        print(f"  - {w.id} [{status}] schronisko={w.shelter}, os={w.people}, {term}")

    return 0


def _cmd_monitor(args: argparse.Namespace) -> int:
    shelters = load_shelters(args.shelters)
    watches = load_watches(args.watches, shelters)

    state = StateStore(args.state)
    state.load()

    client = HttpClient()
    notifiers = build_notifiers_from_env(client=client)
    if notifiers:
        names = ", ".join(n.name for n in notifiers)
        logging.getLogger(__name__).info("Aktywne kanały powiadomień: %s", names)
    else:
        logging.getLogger(__name__).info(
            "Brak skonfigurowanych zewnętrznych kanałów powiadomień (tylko logi / Job Summary)."
        )

    runner = MonitorRunner(shelters=shelters, client=client, notifiers=notifiers)
    results = runner.run_monitor(
        watches,
        state,
        dry_run=args.dry_run,
        force_notify=args.force_notify,
        fetch_all_rooms=args.dashboard_out is not None,
    )

    if args.dashboard_out is not None and runner.last_calendars_by_shelter:
        payload = build_dashboard_payload(
            shelters=shelters,
            calendars_by_shelter=runner.last_calendars_by_shelter,
            watch_results=results,
            generated_at=runner.last_run_now or current_warsaw_now(),
        )
        out_dir = export_dashboard_site(payload, args.dashboard_assets, args.dashboard_out)
        logging.getLogger(__name__).info("Wyeksportowano dashboard GitHub Pages do: %s", out_dir)

    summary_md = format_step_summary_markdown(results, dry_run=args.dry_run)
    print(summary_md)

    summary_path = _resolve_summary_path(args.summary_file)
    write_step_summary(results, summary_path, dry_run=args.dry_run)

    if results and all(r.error is not None for r in results):
        return 1
    if args.dashboard_out is not None and not runner.last_calendars_by_shelter:
        return 1
    return 0


def _cmd_dashboard(args: argparse.Namespace) -> int:
    shelters = load_shelters(args.shelters)
    watches = load_watches(args.watches, shelters) if args.watches.exists() else []

    client = HttpClient()
    runner = MonitorRunner(shelters=shelters, client=client, notifiers=[])
    results = runner.run_monitor(
        watches,
        StateStore(Path(".state/noop.json")),
        dry_run=True,
        fetch_all_rooms=True,
    )
    if not runner.last_calendars_by_shelter:
        raise ProviderError("Nie udało się pobrać kalendarzy do wygenerowania dashboardu.")

    payload = build_dashboard_payload(
        shelters=shelters,
        calendars_by_shelter=runner.last_calendars_by_shelter,
        watch_results=results,
        generated_at=runner.last_run_now or current_warsaw_now(),
    )
    out_dir = export_dashboard_site(payload, args.assets, args.output)
    print(f"Wygenerowano dashboard w: {out_dir}")
    print(f"Dane dostępności: {out_dir / 'data' / 'availability.json'}")
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    shelters = load_shelters(args.shelters)
    if args.shelter not in shelters:
        raise ConfigError(
            f"Nieznane schronisko '{args.shelter}' (dostępne: {', '.join(sorted(shelters))})."
        )
    shelter = shelters[args.shelter]
    arrival = _parse_iso_date(args.arrival, "--arrival")
    departure = _parse_iso_date(args.departure, "--departure")
    if departure <= arrival:
        raise ConfigError("Data --departure musi być późniejsza niż --arrival.")
    if args.people < 1:
        raise ConfigError("--people musi być >= 1.")

    categories = (args.category,) if args.category else ()
    watch = WatchConfig(
        id="adhoc-check",
        name=f"Sprawdzenie {arrival}..{departure}",
        shelter=shelter.id,
        enabled=True,
        people=args.people,
        arrival=arrival,
        departure=departure,
        room_categories=categories,
        max_room_capacity=args.max_capacity,
        require_same_room=not args.no_same_room,
        fetch_prices=not args.no_prices,
    )

    client = HttpClient()
    provider = get_provider(shelter.provider, client)
    tids = [r.tid for r in filter_shelter_rooms(shelter, watch)]
    calendars = provider.fetch_room_calendars(shelter, tids=tids)

    booking_url = provider.build_booking_url(shelter, arrival, departure)
    matched = match_stay(
        shelter,
        watch,
        calendars,
        arrival,
        departure,
        live_prices=None,
        booking_url=booking_url,
    )
    if matched is not None and watch.fetch_prices:
        live_prices = provider.fetch_stay_prices(shelter, arrival, departure)
        if live_prices:
            matched = match_stay(
                shelter,
                watch,
                calendars,
                arrival,
                departure,
                live_prices=live_prices,
                booking_url=booking_url,
            )

    matches = [matched] if matched is not None else []
    title = f"Termin {arrival.isoformat()} -> {departure.isoformat()}"
    print(format_adhoc_matches_text(shelter, matches, people=args.people, title=title))
    _write_adhoc_summary(
        shelter,
        matches,
        people=args.people,
        title=title,
        summary_path=_resolve_summary_path(args.summary_file),
    )
    return 0


def _cmd_calendar(args: argparse.Namespace) -> int:
    shelters = load_shelters(args.shelters)
    if args.shelter not in shelters:
        raise ConfigError(
            f"Nieznane schronisko '{args.shelter}' (dostępne: {', '.join(sorted(shelters))})."
        )
    shelter = shelters[args.shelter]
    start = _parse_iso_date(args.start, "--start")
    end = _parse_iso_date(args.end, "--end")
    if end <= start:
        raise ConfigError("Data --end musi być późniejsza niż --start.")
    if args.nights < 1:
        raise ConfigError("--nights musi być >= 1.")
    if args.people < 1:
        raise ConfigError("--people musi być >= 1.")

    weekdays = parse_weekdays(args.weekdays) if args.weekdays else None
    categories = (args.category,) if args.category else ()

    watch = WatchConfig(
        id="adhoc-calendar",
        name=f"Skan okna {start}..{end}",
        shelter=shelter.id,
        enabled=True,
        people=args.people,
        window_start=start,
        window_end=end,
        nights=args.nights,
        checkin_weekdays=weekdays,
        room_categories=categories,
        max_room_capacity=args.max_capacity,
        require_same_room=not args.no_same_room,
        fetch_prices=args.with_prices,
    )

    client = HttpClient()
    provider = get_provider(shelter.provider, client)
    tids = [r.tid for r in filter_shelter_rooms(shelter, watch)]
    calendars = provider.fetch_room_calendars(shelter, tids=tids)

    today = current_warsaw_now().date()
    candidates = generate_candidate_stays(watch, today=today)
    matches: list[StayMatch] = []
    for arr, dep in candidates:
        booking_url = provider.build_booking_url(shelter, arr, dep)
        live_prices = (
            provider.fetch_stay_prices(shelter, arr, dep)
            if args.with_prices and len(matches) < 10
            else None
        )
        matched = match_stay(
            shelter,
            watch,
            calendars,
            arr,
            dep,
            live_prices=live_prices,
            booking_url=booking_url,
        )
        if matched is not None:
            matches.append(matched)

    title = f"Okno {start.isoformat()} -> {end.isoformat()} ({nights_label_pl(args.nights)})"
    print(format_adhoc_matches_text(shelter, matches, people=args.people, title=title))
    _write_adhoc_summary(
        shelter,
        matches,
        people=args.people,
        title=title,
        summary_path=_resolve_summary_path(args.summary_file),
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="schronisko-bot",
        description="Bot monitorujący dostępność pokoi w polskich schroniskach górskich.",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Szczegółowe logi debugowania")

    subparsers = parser.add_subparsers(dest="command", required=True)

    p_val = subparsers.add_parser("validate", help="Waliduje pliki config/shelters.toml i watches.toml")
    p_val.add_argument("--shelters", type=Path, default=DEFAULT_SHELTERS_PATH)
    p_val.add_argument("--watches", type=Path, default=DEFAULT_WATCHES_PATH)

    p_mon = subparsers.add_parser("monitor", help="Uruchamia cykliczne sprawdzanie reguł z watches.toml")
    p_mon.add_argument("--shelters", type=Path, default=DEFAULT_SHELTERS_PATH)
    p_mon.add_argument("--watches", type=Path, default=DEFAULT_WATCHES_PATH)
    p_mon.add_argument("--state", type=Path, default=DEFAULT_STATE_PATH)
    p_mon.add_argument("--dry-run", action="store_true", help="Nie zapisuj stanu i nie wysyłaj powiadomień")
    p_mon.add_argument(
        "--force-notify",
        action="store_true",
        help="Wyślij powiadomienie dla wszystkich aktualnie wolnych terminów (test powiadomień)",
    )
    p_mon.add_argument("--summary-file", type=Path, default=None)
    p_mon.add_argument(
        "--dashboard-out",
        type=Path,
        default=None,
        help="Katalog docelowy eksportu statycznego dashboardu (np. _site)",
    )
    p_mon.add_argument(
        "--dashboard-assets",
        type=Path,
        default=DEFAULT_DASHBOARD_ASSETS_DIR,
        help="Katalog z szablonem HTML/CSS/JS dashboardu",
    )

    p_dash = subparsers.add_parser("dashboard", help="Generuje statyczny dashboard dostępności do katalogu _site")
    p_dash.add_argument("--shelters", type=Path, default=DEFAULT_SHELTERS_PATH)
    p_dash.add_argument("--watches", type=Path, default=DEFAULT_WATCHES_PATH)
    p_dash.add_argument("--assets", type=Path, default=DEFAULT_DASHBOARD_ASSETS_DIR)
    p_dash.add_argument("--output", type=Path, default=DEFAULT_DASHBOARD_OUTPUT_DIR)

    p_chk = subparsers.add_parser("check", help="Jednorazowe sprawdzenie dostępności dla konkretnych dat")
    p_chk.add_argument("--shelters", type=Path, default=DEFAULT_SHELTERS_PATH)
    p_chk.add_argument("--shelter", required=True)
    p_chk.add_argument("--arrival", required=True)
    p_chk.add_argument("--departure", required=True)
    p_chk.add_argument("--people", type=int, default=2)
    p_chk.add_argument("--category", default="")
    p_chk.add_argument("--max-capacity", type=int, default=None)
    p_chk.add_argument("--no-same-room", action="store_true")
    p_chk.add_argument("--no-prices", action="store_true")
    p_chk.add_argument("--summary-file", type=Path, default=None)

    p_cal = subparsers.add_parser("calendar", help="Skanowanie dostępności w zadanym oknie dat")
    p_cal.add_argument("--shelters", type=Path, default=DEFAULT_SHELTERS_PATH)
    p_cal.add_argument("--shelter", required=True)
    p_cal.add_argument("--start", required=True)
    p_cal.add_argument("--end", required=True)
    p_cal.add_argument("--nights", type=int, default=2)
    p_cal.add_argument("--weekdays", default="")
    p_cal.add_argument("--people", type=int, default=2)
    p_cal.add_argument("--category", default="")
    p_cal.add_argument("--max-capacity", type=int, default=None)
    p_cal.add_argument("--no-same-room", action="store_true")
    p_cal.add_argument("--with-prices", action="store_true")
    p_cal.add_argument("--summary-file", type=Path, default=None)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _configure_logging(args.verbose)

    try:
        if args.command == "validate":
            return _cmd_validate(args)
        if args.command == "monitor":
            return _cmd_monitor(args)
        if args.command == "dashboard":
            return _cmd_dashboard(args)
        if args.command == "check":
            return _cmd_check(args)
        if args.command == "calendar":
            return _cmd_calendar(args)
    except ConfigError as exc:
        print(f"Błąd konfiguracji: {exc}", file=sys.stderr)
        return 2
    except ProviderError as exc:
        print(f"Błąd pobierania danych ze schroniska: {exc}", file=sys.stderr)
        return 1

    parser.print_help()
    return 2
