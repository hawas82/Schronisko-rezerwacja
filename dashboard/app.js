"use strict";

const FLAG_DISABLED = 1;
const FLAG_PAST = 2;
const FLAG_CTA = 4;
const FLAG_CTD = 8;

const MONTHS_PL = [
  "Styczeń",
  "Luty",
  "Marzec",
  "Kwiecień",
  "Maj",
  "Czerwiec",
  "Lipiec",
  "Sierpień",
  "Wrzesień",
  "Październik",
  "Listopad",
  "Grudzień",
];

const MONTHS_SHORT_PL = [
  "Sty",
  "Lut",
  "Mar",
  "Kwi",
  "Maj",
  "Cze",
  "Lip",
  "Sie",
  "Wrz",
  "Paź",
  "Lis",
  "Gru",
];

const WEEKDAYS_MON0 = ["pn", "wt", "śr", "czw", "pt", "sb", "nd"];
const WEEKDAYS_HEADER = ["Pon", "Wto", "Śro", "Czw", "Pią", "Sob", "Nie"];

// --- Bezpieczne operacje na datach w UTC (bez dryfu strefy czasowej / DST) ---
function parseIsoDate(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return { y, m, d };
}

function toUtcMs(iso) {
  const { y, m, d } = parseIsoDate(iso);
  return Date.UTC(y, m - 1, d);
}

function formatUtcMs(ms) {
  const dt = new Date(ms);
  const y = dt.getUTCFullYear();
  const m = String(dt.getUTCMonth() + 1).padStart(2, "0");
  const d = String(dt.getUTCDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function addDaysIso(iso, deltaDays) {
  return formatUtcMs(toUtcMs(iso) + deltaDays * 86400000);
}

function diffDaysIso(startIso, endIso) {
  return Math.round((toUtcMs(endIso) - toUtcMs(startIso)) / 86400000);
}

function weekdayMon0(iso) {
  const jsDay = new Date(toUtcMs(iso)).getUTCDay();
  return (jsDay + 6) % 7; // 0 = Poniedziałek .. 6 = Niedziela
}

function daysInMonth(year, month1to12) {
  return new Date(Date.UTC(year, month1to12, 0)).getUTCDate();
}

function monthKeyFromIso(iso) {
  return iso.slice(0, 7);
}

function formatMonthLabel(monthKey, short = false) {
  const [y, m] = monthKey.split("-").map(Number);
  const list = short ? MONTHS_SHORT_PL : MONTHS_PL;
  return `${list[m - 1]} ${y}`;
}

function formatPlDateShort(iso) {
  const { y, m, d } = parseIsoDate(iso);
  return `${String(d).padStart(2, "0")}.${String(m).padStart(2, "0")}.${y}`;
}

function nightsLabelPl(n) {
  if (n === 1) return "1 noc";
  if (n % 10 >= 2 && n % 10 <= 4 && !(n % 100 >= 12 && n % 100 <= 14)) {
    return `${n} noce`;
  }
  return `${n} nocy`;
}

function formatPln(amount) {
  if (amount == null) return "brak ceny";
  return `~${amount.toFixed(2).replace(".", ",")} zł`;
}

function buildBookingUrl(shelter, arrivalIso, departureIso) {
  const params = new URLSearchParams({
    ref: shelter.ref,
    clear: "1",
    oid: String(shelter.oid),
    lang: shelter.lang || "pl",
    arrival: arrivalIso,
    departure: departureIso,
  });
  return `${shelter.booking_base_url}?${params.toString()}`;
}

// --- Logika dostępności (odpowiednik matcher.py) ---
function evaluateRoomStay(room, arrivalIso, nights) {
  if (nights <= 0) return 0;
  const first = room.days[arrivalIso];
  if (!first) return 0;
  const [firstAvb, firstFlags, minNights, maxNights] = first;
  if ((firstFlags & FLAG_CTA) !== 0) return 0;
  if (nights < minNights || nights > maxNights) return 0;

  const departureIso = addDaysIso(arrivalIso, nights);
  const depCell = room.days[departureIso];
  if (depCell && (depCell[1] & FLAG_CTD) !== 0) return 0;

  let minAvb = firstAvb;
  for (let i = 0; i < nights; i += 1) {
    const nightIso = i === 0 ? arrivalIso : addDaysIso(arrivalIso, i);
    const cell = room.days[nightIso];
    if (!cell) return 0;
    const [avb, flags] = cell;
    if ((flags & (FLAG_DISABLED | FLAG_PAST)) !== 0 || avb <= 0) {
      return 0;
    }
    if (avb < minAvb) {
      minAvb = avb;
    }
  }
  return minAvb;
}

function filterRooms(shelter, roomType) {
  return shelter.rooms.filter((room) => {
    if (roomType === "2-os") return room.category === "2-os";
    if (roomType === "max4") return room.capacity <= 4;
    if (roomType === "multi") return room.category === "multi";
    return true;
  });
}

function classifyDayHorizon(shelter, iso, todayIso) {
  if (iso < todayIso) return "past";

  let anyOpen = false;
  let anyUnreleasedMarker = false;
  let allPast = true;

  for (const room of shelter.rooms) {
    const cell = room.days[iso];
    if (!cell) continue;
    const [avb, flags] = cell;
    if ((flags & FLAG_PAST) === 0) allPast = false;
    if ((flags & (FLAG_DISABLED | FLAG_PAST | FLAG_CTA)) === 0) {
      anyOpen = true;
    }
    if ((flags & FLAG_DISABLED) !== 0 && (flags & FLAG_CTA) !== 0 && avb > 0) {
      anyUnreleasedMarker = true;
    }
  }

  if (allPast) return "past";
  if (!anyOpen && (anyUnreleasedMarker || (shelter.open_horizon && iso > shelter.open_horizon))) {
    return "unreleased";
  }
  return "open";
}

function evaluateStay(shelter, arrivalIso, filters, todayIso) {
  const dayHorizon = classifyDayHorizon(shelter, arrivalIso, todayIso);
  if (dayHorizon === "past") {
    return { status: "past", offers: [], fitsInSingleRoom: false, dayHorizon };
  }
  if (dayHorizon === "unreleased") {
    return { status: "unreleased", offers: [], fitsInSingleRoom: false, dayHorizon };
  }

  const rooms = filterRooms(shelter, filters.roomType);
  const offers = [];

  for (const room of rooms) {
    const availableUnits = evaluateRoomStay(room, arrivalIso, filters.nights);
    if (availableUnits <= 0) continue;

    let maxGuests;
    let unitsNeeded;
    if (room.unit_type === "whole_room") {
      maxGuests = availableUnits * room.capacity;
      const covered = Math.min(filters.people, maxGuests);
      unitsNeeded = Math.max(1, Math.ceil(covered / room.capacity));
    } else {
      maxGuests = availableUnits;
      unitsNeeded = Math.min(filters.people, availableUnits);
    }

    const unitPrice =
      room.reference_price_per_night != null
        ? room.reference_price_per_night * filters.nights
        : null;
    const groupPrice = unitPrice != null ? unitPrice * unitsNeeded : null;

    offers.push({
      room,
      availableUnits,
      unitsNeeded,
      maxGuests,
      unitPrice,
      groupPrice,
    });
  }

  let matchedOffers = offers;
  let fitsInSingleRoom = false;

  if (filters.requireSameRoom) {
    matchedOffers = offers.filter((o) => o.maxGuests >= filters.people);
    fitsInSingleRoom = matchedOffers.length > 0;
  } else {
    const totalGuests = offers.reduce((acc, o) => acc + o.maxGuests, 0);
    if (totalGuests < filters.people) {
      matchedOffers = [];
    } else {
      fitsInSingleRoom = offers.some((o) => o.maxGuests >= filters.people);
    }
  }

  if (matchedOffers.length === 0) {
    return { status: "sold", offers: [], fitsInSingleRoom: false, dayHorizon };
  }

  // Oznaczenie "Ostatnie miejsca", jeśli nie ma komfortowego zapasu w pojedynczym pokoju
  const hasComfortableRoom = matchedOffers.some((o) => {
    if (o.room.unit_type === "whole_room") {
      return o.availableUnits > 1 || o.maxGuests - filters.people >= 1;
    }
    return o.maxGuests - filters.people >= 2;
  });

  const status = !fitsInSingleRoom || !hasComfortableRoom ? "limited" : "available";
  return { status, offers: matchedOffers, fitsInSingleRoom, dayHorizon };
}

// --- Stan aplikacji ---
const appState = {
  payload: null,
  shelter: null,
  months: [],
  filters: {
    people: 2,
    nights: 2,
    roomType: "all",
    requireSameRoom: true,
    weekendsOnly: false,
  },
  activeView: "calendar",
  calendarMonthFilter: "all",
  showAllFutureMonths: false,
  selectedArrival: null,
  matrixMonth: null,
};

function collectAllMonths(shelter) {
  const set = new Set();
  for (const room of shelter.rooms) {
    for (const iso of Object.keys(room.days)) {
      set.add(monthKeyFromIso(iso));
    }
  }
  return Array.from(set).sort();
}

function visibleCalendarMonths() {
  if (appState.showAllFutureMonths || !appState.shelter.open_horizon) {
    return appState.months;
  }
  const horizonMonth = monthKeyFromIso(appState.shelter.open_horizon);
  const idx = appState.months.indexOf(horizonMonth);
  if (idx === -1) return appState.months;
  // Pokazuj do miesiąca horyzontu + 1 kolejny miesiąc (żeby wyraźnie było widać odcięcie nowej puli)
  return appState.months.slice(0, Math.min(appState.months.length, idx + 2));
}

function pickInitialDefaults(payload, shelter) {
  const months = collectAllMonths(shelter);
  const firstWatch = (payload.watches || [])[0];
  let people = 2;
  let nights = 2;
  let requireSameRoom = true;
  let initialArrival = payload.today;

  if (firstWatch) {
    people = firstWatch.people || 2;
    requireSameRoom = firstWatch.require_same_room !== false;
    if (firstWatch.arrival && firstWatch.departure) {
      nights = Math.max(1, diffDaysIso(firstWatch.arrival, firstWatch.departure));
      initialArrival = firstWatch.arrival;
    } else if (firstWatch.nights) {
      nights = firstWatch.nights;
      if (firstWatch.window_start) {
        initialArrival = firstWatch.window_start;
      }
    }
  }

  const initialMonth = monthKeyFromIso(initialArrival);
  const matrixMonth = months.includes(initialMonth)
    ? initialMonth
    : months[0] || monthKeyFromIso(payload.today);

  return { people, nights, requireSameRoom, initialArrival, matrixMonth, months };
}

// --- Bezpieczne budowanie DOM ---
function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function formatGeneratedAt(iso) {
  try {
    const dt = new Date(iso);
    const formatted = new Intl.DateTimeFormat("pl-PL", {
      timeZone: "Europe/Warsaw",
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    }).format(dt);
    return formatted;
  } catch {
    return iso;
  }
}

function renderHeaderAndFooter() {
  const { payload, shelter } = appState;
  document.getElementById("shelter-title").textContent = `${shelter.name} — dostępność noclegów`;
  document.getElementById("meta-updated").textContent = formatGeneratedAt(payload.generated_at);
  document.getElementById("meta-horizon").textContent = shelter.open_horizon
    ? `do ${formatPlDateShort(shelter.open_horizon)}`
    : "brak danych";
  document.getElementById("meta-cadence").textContent = `Co ${payload.refresh_interval_hours || 24}h (GitHub Actions)`;
  document.getElementById("kpi-rooms").textContent = String(shelter.rooms.length);

  const footerLink = document.getElementById("footer-info-link");
  if (shelter.info_url) {
    footerLink.href = shelter.info_url;
  }
}

function renderWatchesStrip() {
  const container = document.getElementById("watches-strip");
  container.textContent = "";
  const watches = appState.payload.watches || [];

  if (watches.length === 0) {
    const empty = el("div", "watch-card", null);
    empty.style.cursor = "default";
    const info = el("div", "watch-info");
    info.appendChild(el("div", "watch-name", "Brak aktywnych reguł w watches.toml"));
    info.appendChild(el("div", "watch-sub", "Możesz przeglądać cały kalendarz poniżej."));
    empty.appendChild(info);
    container.appendChild(empty);
    return;
  }

  for (const w of watches) {
    const card = el("button", "watch-card");
    card.type = "button";

    const info = el("div", "watch-info");
    info.appendChild(el("div", "watch-name", w.name));

    let termLabel = "";
    let jumpDate = null;
    let watchNights = w.nights || 2;
    if (w.arrival && w.departure) {
      watchNights = diffDaysIso(w.arrival, w.departure);
      termLabel = `${formatPlDateShort(w.arrival)} – ${formatPlDateShort(w.departure)} (${nightsLabelPl(watchNights)})`;
      jumpDate = w.arrival;
    } else if (w.window_start && w.window_end) {
      termLabel = `Okno ${formatPlDateShort(w.window_start)} – ${formatPlDateShort(w.window_end)} (${nightsLabelPl(watchNights)})`;
      jumpDate = (w.matches_preview && w.matches_preview[0] && w.matches_preview[0].arrival) || w.window_start;
    }
    info.appendChild(
      el("div", "watch-sub", `${termLabel} · ${w.people} os. · ${w.require_same_room ? "w 1 pokoju" : "dowolnie"}`)
    );

    const badge = el(
      "span",
      `watch-badge ${w.match_count > 0 ? "has-match" : "no-match"}`,
      w.error ? "Błąd" : w.match_count > 0 ? `Dostępne (${w.match_count})` : "Brak miejsc"
    );

    card.appendChild(info);
    card.appendChild(badge);
    card.addEventListener("click", () => {
      appState.filters.people = w.people || 2;
      appState.filters.nights = watchNights;
      appState.filters.requireSameRoom = w.require_same_room !== false;
      syncInputsFromState();
      if (jumpDate) {
        selectArrivalDate(jumpDate);
      }
      renderAll();
    });

    container.appendChild(card);
  }
}

function computeAllOpenEvaluations() {
  const { shelter, payload, filters } = appState;
  const dateSet = new Set();
  for (const room of shelter.rooms) {
    for (const iso of Object.keys(room.days)) {
      dateSet.add(iso);
    }
  }
  const allDates = Array.from(dateSet).sort();
  const map = new Map();
  let matchingCount = 0;
  let weekendCount = 0;
  let nearestArrival = null;

  for (const iso of allDates) {
    const res = evaluateStay(shelter, iso, filters, payload.today);
    map.set(iso, res);
    const isWeekend = weekdayMon0(iso) === 4 || weekdayMon0(iso) === 5;
    const passesWeekend = !filters.weekendsOnly || isWeekend;

    if ((res.status === "available" || res.status === "limited") && passesWeekend) {
      matchingCount += 1;
      if (nearestArrival === null) nearestArrival = iso;
      if (isWeekend) weekendCount += 1;
    } else if ((res.status === "available" || res.status === "limited") && isWeekend) {
      weekendCount += 1;
    }
  }

  return { map, matchingCount, weekendCount, nearestArrival };
}

function renderKpis(evalSummary) {
  document.getElementById("kpi-matching").textContent = String(evalSummary.matchingCount);
  document.getElementById("kpi-weekends").textContent = String(evalSummary.weekendCount);

  const nearestBtn = document.getElementById("kpi-nearest-btn");
  const nearestVal = document.getElementById("kpi-nearest");
  const nearestSub = document.getElementById("kpi-nearest-sub");

  if (evalSummary.nearestArrival) {
    nearestBtn.disabled = false;
    nearestVal.textContent = formatPlDateShort(evalSummary.nearestArrival);
    const dow = WEEKDAYS_MON0[weekdayMon0(evalSummary.nearestArrival)];
    nearestSub.textContent = `przyjazd (${dow}) · kliknij, aby otworzyć`;
    nearestBtn.onclick = () => {
      selectArrivalDate(evalSummary.nearestArrival);
      renderAll();
    };
  } else {
    nearestBtn.disabled = true;
    nearestVal.textContent = "Brak";
    nearestSub.textContent = "zmień liczbę osób lub noce";
    nearestBtn.onclick = null;
  }

  const warningEl = document.getElementById("filter-warning");
  if (appState.filters.roomType === "2-os" && appState.filters.people > 2 && appState.filters.requireSameRoom) {
    warningEl.textContent =
      "Pokoje 2-osobowe mieszczą maksymalnie 2 osoby. Zmień typ pokoju na „Wszystkie” lub odznacz „Wszyscy w 1 pokoju”.";
    warningEl.classList.remove("hidden");
  } else {
    warningEl.classList.add("hidden");
  }
}

function selectArrivalDate(iso) {
  appState.selectedArrival = iso;
  const mKey = monthKeyFromIso(iso);
  if (appState.months.includes(mKey)) {
    appState.matrixMonth = mKey;
    const vis = visibleCalendarMonths();
    if (!vis.includes(mKey)) {
      appState.showAllFutureMonths = true;
      document.getElementById("toggle-unreleased-months").checked = true;
    }
  }
}

function renderCalendarMonthPills(monthsToShow) {
  const container = document.getElementById("calendar-month-pills");
  container.textContent = "";

  const allPill = el(
    "button",
    `month-pill ${appState.calendarMonthFilter === "all" ? "active" : ""}`,
    "Wszystkie miesiące"
  );
  allPill.type = "button";
  allPill.addEventListener("click", () => {
    appState.calendarMonthFilter = "all";
    renderAll();
  });
  container.appendChild(allPill);

  for (const mKey of monthsToShow) {
    const pill = el(
      "button",
      `month-pill ${appState.calendarMonthFilter === mKey ? "active" : ""}`,
      formatMonthLabel(mKey, true)
    );
    pill.type = "button";
    pill.addEventListener("click", () => {
      appState.calendarMonthFilter = mKey;
      renderAll();
    });
    container.appendChild(pill);
  }
}

function renderCalendarGrid(evalSummary) {
  const monthsToShow = visibleCalendarMonths();
  if (
    appState.calendarMonthFilter !== "all" &&
    !monthsToShow.includes(appState.calendarMonthFilter)
  ) {
    appState.calendarMonthFilter = "all";
  }

  renderCalendarMonthPills(monthsToShow);

  const grid = document.getElementById("calendar-months-grid");
  grid.textContent = "";

  const targetMonths =
    appState.calendarMonthFilter === "all"
      ? monthsToShow
      : [appState.calendarMonthFilter];

  const selectedSpanSet = new Set();
  if (appState.selectedArrival) {
    for (let i = 0; i < appState.filters.nights; i += 1) {
      selectedSpanSet.add(addDaysIso(appState.selectedArrival, i));
    }
  }

  for (const mKey of targetMonths) {
    const [year, month] = mKey.split("-").map(Number);
    const totalDays = daysInMonth(year, month);
    const firstIso = `${mKey}-01`;
    const offset = weekdayMon0(firstIso);

    const card = el("article", "month-card");
    const header = el("div", "month-card-header");
    header.appendChild(el("h3", "month-card-title", formatMonthLabel(mKey)));

    let openInMonth = 0;
    for (let d = 1; d <= totalDays; d += 1) {
      const iso = `${mKey}-${String(d).padStart(2, "0")}`;
      const ev = evalSummary.map.get(iso);
      const isWeekend = weekdayMon0(iso) === 4 || weekdayMon0(iso) === 5;
      if (
        ev &&
        (ev.status === "available" || ev.status === "limited") &&
        (!appState.filters.weekendsOnly || isWeekend)
      ) {
        openInMonth += 1;
      }
    }
    header.appendChild(
      el("span", "month-card-count", openInMonth > 0 ? `${openInMonth} woln.` : "0 woln.")
    );
    card.appendChild(header);

    const weekdaysRow = el("div", "cal-weekdays");
    for (const wd of WEEKDAYS_HEADER) {
      weekdaysRow.appendChild(el("div", "cal-weekday", wd));
    }
    card.appendChild(weekdaysRow);

    const daysGrid = el("div", "cal-days");
    for (let i = 0; i < offset; i += 1) {
      daysGrid.appendChild(el("div", "cal-spacer"));
    }

    for (let d = 1; d <= totalDays; d += 1) {
      const iso = `${mKey}-${String(d).padStart(2, "0")}`;
      const ev = evalSummary.map.get(iso);
      const isWeekend = weekdayMon0(iso) === 4 || weekdayMon0(iso) === 5;

      let stateClass = "state-sold";
      if (!ev || ev.status === "past") {
        stateClass = "state-past";
      } else if (ev.status === "unreleased") {
        stateClass = "state-unreleased";
      } else if (appState.filters.weekendsOnly && !isWeekend) {
        stateClass = "state-filtered-out";
      } else if (ev.status === "available") {
        stateClass = "state-available";
      } else if (ev.status === "limited") {
        stateClass = "state-limited";
      }

      const btn = el("button", `cal-day ${stateClass}`);
      btn.type = "button";
      btn.setAttribute("data-date", iso);

      if (appState.selectedArrival === iso) {
        btn.classList.add("is-selected");
      } else if (selectedSpanSet.has(iso)) {
        btn.classList.add("is-in-span");
      }

      btn.appendChild(el("span", null, String(d)));

      if (ev && (ev.status === "available" || ev.status === "limited") && (!appState.filters.weekendsOnly || isWeekend)) {
        const bestCap = ev.offers.reduce((sum, o) => sum + o.maxGuests, 0);
        btn.appendChild(el("span", "cal-day-sub", `${bestCap}m`));
      }

      if (stateClass === "state-past") {
        btn.disabled = true;
      } else {
        btn.addEventListener("click", () => {
          selectArrivalDate(iso);
          renderAll();
        });
      }

      daysGrid.appendChild(btn);
    }

    card.appendChild(daysGrid);
    grid.appendChild(card);
  }
}

function renderDetailPanel(evalSummary) {
  const panel = document.getElementById("detail-panel");
  panel.textContent = "";

  const arrivalIso = appState.selectedArrival;
  if (!arrivalIso) {
    const empty = el("div", "detail-empty");
    empty.appendChild(el("h3", null, "Wybierz dzień przyjazdu"));
    empty.appendChild(
      el(
        "p",
        null,
        "Kliknij dowolny dzień w kalendarzu, aby zobaczyć dostępne pokoje, szacowany koszt pobytu i bezpośredni link do rezerwacji w systemie Hotres."
      )
    );
    panel.appendChild(empty);
    return;
  }

  const { shelter, filters } = appState;
  const departureIso = addDaysIso(arrivalIso, filters.nights);
  const ev = evalSummary.map.get(arrivalIso) || evaluateStay(shelter, arrivalIso, filters, appState.payload.today);

  const header = el("div", "detail-header");
  header.appendChild(
    el("h3", "detail-dates", `${formatPlDateShort(arrivalIso)} → ${formatPlDateShort(departureIso)}`)
  );

  const spanDow = `${WEEKDAYS_MON0[weekdayMon0(arrivalIso)]}–${WEEKDAYS_MON0[weekdayMon0(departureIso)]}`;
  const metaLine = el("div", "detail-meta-line");
  metaLine.appendChild(el("span", null, `${nightsLabelPl(filters.nights)} (${spanDow}) · ${filters.people} os.`));

  const pillMap = {
    available: ["Wolne miejsca", "available"],
    limited: ["Ostatnie miejsca", "limited"],
    sold: ["Brak miejsc", "sold"],
    unreleased: ["Nieotwarte", "unreleased"],
    past: ["Termin minął", "sold"],
  };
  const [pillTxt, pillCls] = pillMap[ev.status] || ["Brak", "sold"];
  metaLine.appendChild(el("span", `status-pill ${pillCls}`, pillTxt));
  header.appendChild(metaLine);
  panel.appendChild(header);

  if (ev.status === "unreleased") {
    panel.appendChild(
      el(
        "p",
        "detail-note",
        shelter.open_horizon
          ? `Rezerwacje w schronisku są obecnie otwarte do ${formatPlDateShort(shelter.open_horizon)}. Terminy późniejsze czekają na ogłoszoną pulę sprzedaży.`
          : "Ten termin nie został jeszcze otwarty przez schronisko."
      )
    );
  } else if (ev.offers.length === 0) {
    panel.appendChild(
      el(
        "p",
        "detail-note",
        "Brak wolnych pokoi spełniających aktualne filtry dla tego terminu. Spróbuj zmniejszyć liczbę nocy, zmienić filtr typu pokoju lub odznaczyć „Wszyscy w 1 pokoju”."
      )
    );
  } else {
    if (!ev.fitsInSingleRoom) {
      panel.appendChild(
        el(
          "p",
          "detail-note",
          "Brak jednego pokoju na całą grupę — wymagana rezerwacja miejsc w kilku pokojach."
        )
      );
    }

    const list = el("ul", "detail-rooms-list");
    for (const offer of ev.offers) {
      const li = el("li", "detail-room-item");

      const left = el("div");
      left.appendChild(el("div", "detail-room-name", offer.room.name));
      left.appendChild(
        el(
          "div",
          "detail-room-sub",
          offer.room.unit_type === "whole_room"
            ? "Pokój na wyłączność (max 2 os.)"
            : `Pokój ${offer.room.capacity}-os. · pojedyncze łóżka`
        )
      );

      const right = el("div", "detail-room-right");
      right.appendChild(
        el(
          "div",
          "detail-room-units",
          offer.room.unit_type === "whole_room"
            ? `wolne: ${offer.availableUnits} pok.`
            : `wolne: ${offer.availableUnits} łóż.`
        )
      );
      const priceStr =
        offer.room.unit_type === "whole_room"
          ? formatPln(offer.groupPrice)
          : `${formatPln(offer.unitPrice)}/os. (${formatPln(offer.groupPrice)})`;
      right.appendChild(el("div", "detail-room-price", priceStr));

      li.appendChild(left);
      li.appendChild(right);
      list.appendChild(li);
    }
    panel.appendChild(list);
  }

  const cta = el("a", "primary-cta", "Zarezerwuj w Hotres →");
  cta.href = buildBookingUrl(shelter, arrivalIso, departureIso);
  cta.target = "_blank";
  cta.rel = "noopener noreferrer";
  panel.appendChild(cta);
}

// --- Widok 2: Macierz Pokój x Dni ---
function renderMatrixMonthControls() {
  const idx = appState.months.indexOf(appState.matrixMonth);
  document.getElementById("matrix-month-title").textContent = formatMonthLabel(appState.matrixMonth);

  const prevBtn = document.getElementById("matrix-prev");
  const nextBtn = document.getElementById("matrix-next");
  prevBtn.disabled = idx <= 0;
  nextBtn.disabled = idx === -1 || idx >= appState.months.length - 1;

  prevBtn.onclick = () => {
    if (idx > 0) {
      appState.matrixMonth = appState.months[idx - 1];
      renderMatrixView();
    }
  };
  nextBtn.onclick = () => {
    if (idx < appState.months.length - 1) {
      appState.matrixMonth = appState.months[idx + 1];
      renderMatrixView();
    }
  };

  const pills = document.getElementById("matrix-month-pills");
  pills.textContent = "";
  for (const mKey of appState.months) {
    const pill = el(
      "button",
      `month-pill ${appState.matrixMonth === mKey ? "active" : ""}`,
      formatMonthLabel(mKey, true)
    );
    pill.type = "button";
    pill.addEventListener("click", () => {
      appState.matrixMonth = mKey;
      renderMatrixView();
    });
    pills.appendChild(pill);
  }
}

function renderMatrixSelectionBar(evalSummary) {
  const bar = document.getElementById("matrix-selection-bar");
  bar.textContent = "";

  if (!appState.selectedArrival) {
    bar.appendChild(
      el(
        "span",
        "matrix-selection-hint",
        "Kliknij dzień w nagłówku tabeli lub dowolną kratkę pokoju, aby podświetlić pobyt i przejść do rezerwacji."
      )
    );
    return;
  }

  const { shelter, filters } = appState;
  const arr = appState.selectedArrival;
  const dep = addDaysIso(arr, filters.nights);
  const ev = evalSummary.map.get(arr) || evaluateStay(shelter, arr, filters, appState.payload.today);

  const summary = el("div");
  const title = el(
    "strong",
    "mono",
    `${formatPlDateShort(arr)} → ${formatPlDateShort(dep)} (${nightsLabelPl(filters.nights)})`
  );
  summary.appendChild(title);

  const infoText =
    ev.offers.length > 0
      ? ` · Pasujące pokoje (${ev.offers.length}): ${ev.offers.map((o) => `${o.room.name.replace("Miejsce w pokoju ", "")} (${o.availableUnits})`).join(", ")}`
      : ev.status === "unreleased"
      ? " · Termin jeszcze nieotwarty"
      : " · Brak dopasowań dla aktualnych filtrów";
  summary.appendChild(el("span", "matrix-selection-hint", infoText));
  bar.appendChild(summary);

  const cta = el("a", "primary-cta compact", "Zarezerwuj w Hotres →");
  cta.href = buildBookingUrl(shelter, arr, dep);
  cta.target = "_blank";
  cta.rel = "noopener noreferrer";
  bar.appendChild(cta);
}

function renderMatrixView(evalSummaryCached) {
  const evalSummary = evalSummaryCached || computeAllOpenEvaluations();
  renderMatrixMonthControls();
  renderMatrixSelectionBar(evalSummary);

  const { shelter, filters, payload } = appState;
  const mKey = appState.matrixMonth;
  const [year, month] = mKey.split("-").map(Number);
  const totalDays = daysInMonth(year, month);

  const thead = document.getElementById("matrix-thead");
  const tbody = document.getElementById("matrix-tbody");
  const tfoot = document.getElementById("matrix-tfoot");
  thead.textContent = "";
  tbody.textContent = "";
  tfoot.textContent = "";

  const selectedSpanSet = new Set();
  if (appState.selectedArrival) {
    for (let i = 0; i < filters.nights; i += 1) {
      selectedSpanSet.add(addDaysIso(appState.selectedArrival, i));
    }
  }

  // Nagłówek tabeli
  const headRow = el("tr");
  headRow.appendChild(el("th", "sticky-col", "Pokój / pula miejsc"));

  const dayList = [];
  for (let d = 1; d <= totalDays; d += 1) {
    const iso = `${mKey}-${String(d).padStart(2, "0")}`;
    const dow = weekdayMon0(iso);
    const isWeekendCol = dow === 4 || dow === 5;
    dayList.push({ d, iso, dow, isWeekendCol });

    const th = el("th");
    if (isWeekendCol) th.classList.add("matrix-weekend-col");
    if (appState.selectedArrival === iso) th.classList.add("matrix-col-selected");
    else if (selectedSpanSet.has(iso)) th.classList.add("matrix-col-span");

    const btn = el("button", "matrix-day-btn");
    btn.type = "button";
    btn.appendChild(el("span", null, String(d)));
    btn.appendChild(el("span", "matrix-day-dow", WEEKDAYS_MON0[dow]));
    btn.addEventListener("click", () => {
      appState.selectedArrival = iso;
      renderAll();
    });
    th.appendChild(btn);
    headRow.appendChild(th);
  }
  thead.appendChild(headRow);

  const rooms = filterRooms(shelter, filters.roomType);
  const wholeRooms = rooms.filter((r) => r.unit_type === "whole_room");
  const bedRooms = rooms.filter((r) => r.unit_type === "bed");
  const groups = [];
  if (wholeRooms.length > 0) {
    groups.push({ label: "Pokoje 2-osobowe (wynajem w całości)", rooms: wholeRooms });
  }
  if (bedRooms.length > 0) {
    groups.push({ label: "Pokoje wieloosobowe (pojedyncze łóżka)", rooms: bedRooms });
  }

  const dailySums = new Array(totalDays).fill(0);

  for (const group of groups) {
    const grpRow = el("tr", "matrix-group-row");
    const grpTd = el("td", null, group.label);
    grpTd.colSpan = totalDays + 1;
    grpRow.appendChild(grpTd);
    tbody.appendChild(grpRow);

    for (const room of group.rooms) {
      const tr = el("tr");
      tr.appendChild(el("td", "sticky-col", room.name));

      dayList.forEach(({ iso, isWeekendCol }, idx) => {
        const cell = room.days[iso];
        const td = el("td", "matrix-cell");
        if (isWeekendCol) td.classList.add("matrix-weekend-col");
        if (appState.selectedArrival === iso) td.classList.add("matrix-col-selected");
        else if (selectedSpanSet.has(iso)) td.classList.add("matrix-col-span");

        if (!cell || iso < payload.today || (cell[1] & FLAG_PAST) !== 0) {
          td.classList.add("cell-past");
          td.textContent = "·";
        } else {
          const [avb, flags] = cell;
          const horizon = classifyDayHorizon(shelter, iso, payload.today);
          if (horizon === "unreleased") {
            td.classList.add("cell-unreleased");
            td.textContent = "·";
          } else if ((flags & FLAG_DISABLED) !== 0 || avb <= 0) {
            td.classList.add("cell-zero");
            td.textContent = "0";
          } else {
            dailySums[idx] += avb;
            const maxGuests = room.unit_type === "whole_room" ? avb * room.capacity : avb;
            if (maxGuests >= filters.people) {
              td.classList.add("cell-enough");
            } else {
              td.classList.add("cell-partial");
            }
            td.textContent = String(avb);
          }
        }

        td.addEventListener("click", () => {
          appState.selectedArrival = iso;
          renderAll();
        });
        tr.appendChild(td);
      });

      tbody.appendChild(tr);
    }
  }

  // Stopka z sumą wolnych jednostek
  const footRow = el("tr");
  footRow.appendChild(el("td", "sticky-col", "Suma wolnych jednostek"));
  dayList.forEach(({ isWeekendCol }, idx) => {
    const td = el("td", "mono", String(dailySums[idx]));
    if (isWeekendCol) td.classList.add("matrix-weekend-col");
    footRow.appendChild(td);
  });
  tfoot.appendChild(footRow);
}

function syncInputsFromState() {
  document.getElementById("filter-people").value = String(appState.filters.people);
  document.getElementById("filter-nights").value = String(appState.filters.nights);
  document.getElementById("filter-room-type").value = appState.filters.roomType;
  document.getElementById("filter-same-room").checked = appState.filters.requireSameRoom;
  document.getElementById("filter-weekends").checked = appState.filters.weekendsOnly;
}

function renderActiveTab() {
  const calTab = document.getElementById("tab-calendar");
  const matTab = document.getElementById("tab-matrix");
  const calView = document.getElementById("calendar-view");
  const matView = document.getElementById("matrix-view");

  const isCalendar = appState.activeView === "calendar";
  calTab.classList.toggle("active", isCalendar);
  calTab.setAttribute("aria-selected", String(isCalendar));
  matTab.classList.toggle("active", !isCalendar);
  matTab.setAttribute("aria-selected", String(!isCalendar));

  calView.classList.toggle("hidden", !isCalendar);
  matView.classList.toggle("hidden", isCalendar);
}

function renderAll() {
  const evalSummary = computeAllOpenEvaluations();
  renderKpis(evalSummary);
  renderActiveTab();
  if (appState.activeView === "calendar") {
    renderCalendarGrid(evalSummary);
    renderDetailPanel(evalSummary);
  } else {
    renderMatrixView(evalSummary);
  }
}

function wireEvents() {
  const peopleInput = document.getElementById("filter-people");
  const nightsInput = document.getElementById("filter-nights");

  const setPeople = (val) => {
    appState.filters.people = Math.max(1, Math.min(10, Number(val) || 1));
    peopleInput.value = String(appState.filters.people);
    renderAll();
  };
  const setNights = (val) => {
    appState.filters.nights = Math.max(1, Math.min(14, Number(val) || 1));
    nightsInput.value = String(appState.filters.nights);
    renderAll();
  };

  document.getElementById("people-dec").addEventListener("click", () => setPeople(appState.filters.people - 1));
  document.getElementById("people-inc").addEventListener("click", () => setPeople(appState.filters.people + 1));
  peopleInput.addEventListener("change", () => setPeople(peopleInput.value));

  document.getElementById("nights-dec").addEventListener("click", () => setNights(appState.filters.nights - 1));
  document.getElementById("nights-inc").addEventListener("click", () => setNights(appState.filters.nights + 1));
  nightsInput.addEventListener("change", () => setNights(nightsInput.value));

  document.getElementById("filter-room-type").addEventListener("change", (e) => {
    appState.filters.roomType = e.target.value;
    renderAll();
  });

  document.getElementById("filter-same-room").addEventListener("change", (e) => {
    appState.filters.requireSameRoom = e.target.checked;
    renderAll();
  });

  document.getElementById("filter-weekends").addEventListener("change", (e) => {
    appState.filters.weekendsOnly = e.target.checked;
    renderAll();
  });

  document.getElementById("toggle-unreleased-months").addEventListener("change", (e) => {
    appState.showAllFutureMonths = e.target.checked;
    renderAll();
  });

  document.getElementById("tab-calendar").addEventListener("click", () => {
    appState.activeView = "calendar";
    renderAll();
  });
  document.getElementById("tab-matrix").addEventListener("click", () => {
    appState.activeView = "matrix";
    renderAll();
  });
}

async function init() {
  const loadingBanner = document.getElementById("loading-banner");
  const errorBanner = document.getElementById("error-banner");
  const appShell = document.getElementById("app-shell");

  try {
    const resp = await fetch("./data/availability.json", { cache: "no-cache" });
    if (!resp.ok) {
      throw new Error(`HTTP ${resp.status} podczas pobierania danych dostępności.`);
    }
    const payload = await resp.json();
    if (!payload || !Array.isArray(payload.shelters) || payload.shelters.length === 0) {
      throw new Error("Plik availability.json nie zawiera danych schroniska.");
    }

    const shelter = payload.shelters[0];
    const defaults = pickInitialDefaults(payload, shelter);

    appState.payload = payload;
    appState.shelter = shelter;
    appState.months = defaults.months;
    appState.filters.people = defaults.people;
    appState.filters.nights = defaults.nights;
    appState.filters.requireSameRoom = defaults.requireSameRoom;
    appState.selectedArrival = defaults.initialArrival;
    appState.matrixMonth = defaults.matrixMonth;

    syncInputsFromState();
    wireEvents();
    renderHeaderAndFooter();
    renderWatchesStrip();

    loadingBanner.classList.add("hidden");
    appShell.classList.remove("hidden");
    renderAll();
  } catch (err) {
    loadingBanner.classList.add("hidden");
    errorBanner.textContent = `Nie udało się załadować dashboardu: ${err.message}`;
    errorBanner.classList.remove("hidden");
  }
}

document.addEventListener("DOMContentLoaded", init);
