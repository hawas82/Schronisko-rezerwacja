# Bot i Dashboard dostępności pokoi w schroniskach (GitHub Actions + GitHub Pages)

Automatyczny monitor wolnych miejsc noclegowych oraz statyczny dashboard dostępności oparty wyłącznie o **standardową bibliotekę Pythona 3.12+** i czyste **HTML/CSS/JS** (zero zewnętrznych zależności w runtime, brak kroku budowania Node/npm).

Aktualnie obsługiwanym schroniskiem jest **Schronisko Górskie PTTK w Dolinie Pięciu Stawów Polskich** ([piecstawow.pl/rezerwacje](https://piecstawow.pl/rezerwacje/?hotresevent=hotres_step1)), korzystające z silnika **Hotres v4**.

🌐 **Dashboard GitHub Pages:** https://hawas82.github.io/Schronisko-rezerwacja/

---

## Dashboard dostępności (GitHub Pages)

Dashboard korzysta z jednego, wspólnego pobrania danych raz na 24 godziny (`06:00 UTC` = `07:00 CET` / `08:00 CEST`, bez duplikowania zapytań do `booking.hotres.pl`). Wszystkie filtry działają natychmiast w przeglądarce:

- **Widok 1 — Kalendarz:** mapa dostępności na ~15 miesięcy w przód (rozróżniająca *Wolne miejsca*, *Ostatnie miejsca*, *Brak miejsc* oraz *Nieotwarte* terminy po aktualnym horyzoncie sprzedaży), panel szczegółów wybranego terminu z rozbiciem na pokoje, szacowaną ceną i bezpośrednim linkiem **`Zarezerwuj w Hotres →`**.
- **Widok 2 — Macierz „Pokój × Dni”:** pełna tabela 13 pokoi/pul łóżek (podzielona na pokoje 2-osobowe na wyłączność i pokoje wieloosobowe na pojedyncze łóżka) w kolumnach dni `1–31`, z liczbą wolnych jednostek w każdej kratce i szybkim wyborem zakresu pobytu.
- **Wspólne filtry:** liczba osób (`1–10`), liczba nocy (`1–14`), typ pokoju (`Wszystkie`, `Tylko 2-os.`, `2-os. i 4-os.`, `Wieloosobowe`), przełącznik *„Wszyscy w 1 pokoju”* oraz *„Tylko weekendy (pt/sb)”*.
- **Pasek reguł z `watches.toml`:** szybki podgląd aktualnie monitorowanych terminów i skok do szczegółów jednym kliknięciem.

---

## Jak działa sprawdzanie Pięciu Stawów (`Hotres v4`)?

1. **Kalendarz per pokój (`/v4_adjust`) jako główne źródło prawdy:**
   - Pobiera jednym lekkim żądaniem `GET` około **15 miesięcy dostępności** dla każdego pokoju (`tid`).
   - Rozwiązuje **pułapkę horyzontu rezerwacji** w Hotres: główny kalendarz `/v4_step1` potrafi pokazywać niezerowe `data-avb` dla jeszcze nieotwartych miesięcy (np. po `2027-06-01`), natomiast `/v4_adjust` poprawnie oznacza je jako zablokowane (`cDis` / `cta`).
2. **Specyfika pokoi w Pięciu Stawach (`fixed_adult_1`):**
   - Pokoje **2-osobowe** (`tid=30909`, `30910`) wynajmowane są wyłącznie **w całości** (1 jednostka = cały pokój dla max. 2 osób).
   - Pokoje **wieloosobowe** (4-os. `A–F`, 7-os. `G–I`, 8-os., 10-os.) sprzedawane są **na pojedyncze łóżka**. Dzięki literom pokoi bot potrafi dopilnować warunku `require_same_room = true`.
3. **Deduplikacja powiadomień (`.state/state.json`):**
   - Stan pomiędzy uruchomieniami na GitHub Actions trzymany jest w `actions/cache` (bez zaśmiecania historii Gita automatycznymi commitami).
   - Powiadomienie przychodzi **tylko** wtedy, gdy pojawi się nowy wolny termin, nowy pokój dla obserwowanego terminu albo wzrośnie liczba wolnych łóżek.
   - Błędy połączenia/parsera zgłaszane są jako alert techniczny dopiero po **3 kolejnych nieudanych próbach z rzędu**.

---

## Konfiguracja powiadomień (GitHub Secrets)

Przejdź do **Settings → Secrets and variables → Actions → New repository secret** i dodaj sekrety dla wybranego kanału:

| Kanał | Wymagane sekrety | Opcjonalne sekrety |
|---|---|---|
| **Telegram** | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | — |
| **Discord** | `DISCORD_WEBHOOK_URL` | — |
| **ntfy (push na telefon)** | `NTFY_TOPIC` | `NTFY_SERVER` (domyślnie `https://ntfy.sh`), `NTFY_TOKEN` |
| **E-mail (SMTP)** | `SMTP_HOST`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_TO` | `SMTP_PORT` (domyślnie `587`), `SMTP_FROM` |

> W każdej chwili możesz też wymusić ręczne odświeżenie w zakładce **Actions → Monitor dostępności schronisk → Run workflow**.

---

## Użycie lokalne (CLI + podgląd dashboardu)

```bash
# 1. Walidacja plików konfiguracyjnych
PYTHONPATH=src python3 -m schronisko_bot validate

# 2. Wygenerowanie dashboardu lokalnie do _site/ i podgląd w przeglądarce
PYTHONPATH=src python3 -m schronisko_bot dashboard --output _site
python3 -m http.server 8000 --directory _site

# 3. Jednorazowe sprawdzenie konkretnego terminu
PYTHONPATH=src python3 -m schronisko_bot check \
  --shelter piec-stawow --arrival 2027-02-21 --departure 2027-02-23 --people 4

# 4. Przeskanowanie weekendów w maju 2027
PYTHONPATH=src python3 -m schronisko_bot calendar \
  --shelter piec-stawow --start 2027-05-01 --end 2027-05-31 \
  --nights 2 --weekdays fri,sat --people 2 --max-capacity 4

# 5. Próbny przebieg monitora (bez zapisu stanu, powiadomień i Pages)
PYTHONPATH=src python3 -m schronisko_bot monitor --dry-run
```

---

## Ważne uwagi dotyczące GitHub Actions

1. **Harmonogram co 24h:** Workflow uruchamia się raz dziennie (`0 6 * * *`), co ogranicza liczbę zapytań do serwera schroniska i w zupełności mieści się w darmowych limitach GitHub Actions (dla publicznego repozytorium minuty są nielimitowane).
2. **Limit 60 dni nieaktywności:** GitHub automatycznie wstrzymuje harmonogram `schedule` w repozytoriach bez żadnego commita przez **60 dni**. Wystarczy dowolny drobny commit lub kliknięcie *Enable workflow* w zakładce Actions, aby przywrócić harmonogram.

---

## Rozbudowa o kolejne schroniska

- **Inne schroniska na Hotres v4** (np. **Schronisko PTTK w Dolinie Roztoki**, `oid = 5059`, czy **Schronisko Pasterka**, `oid = 5328`): wystarczy dopisać blok `[shelters.<id>]` i listę pokoi w [config/shelters.toml](config/shelters.toml) bez pisania kodu.
- **Inne systemy rezerwacyjne** (np. **RoomAdmin** w Hali Kondratowej, **TraveLynx** na Markowych Szczawinach / Rysiance / Wielkiej Raczy): wystarczy zaimplementować klasę dziedziczącą po [`BookingProvider`](src/schronisko_bot/providers/base.py) i zarejestrować ją w [`get_provider`](src/schronisko_bot/providers/__init__.py).
