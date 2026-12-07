# Bot monitorujący dostępność pokoi w schroniskach (GitHub Actions)

Automatyczny monitor wolnych miejsc noclegowych oparty wyłącznie o **standardową bibliotekę Pythona 3.12+** (zero zewnętrznych zależności w runtime — brak `pip install` w CI, pojedyncze uruchomienie trwa kilka sekund).

Pierwszym obsługiwanym schroniskiem jest **Schronisko Górskie PTTK w Dolinie Pięciu Stawów Polskich** ([piecstawow.pl/rezerwacje](https://piecstawow.pl/rezerwacje/?hotresevent=hotres_step1)), korzystające z silnika **Hotres v4**.

---

## Jak działa sprawdzanie Pięciu Stawów (`Hotres v4`)?

1. **Kalendarz per pokój (`/v4_adjust`) jako główne źródło prawdy:**
   - Pobiera jednym lekkim żądaniem `GET` około **15 miesięcy dostępności** dla każdego pokoju (`tid`), co pozwala przeszukiwać całe miesiące i weekendy bez odpalania ciężkiej przeglądarki.
   - Rozwiązuje **pułapkę horyzontu rezerwacji** w Hotres: główny kalendarz `/v4_step1` potrafi pokazywać niezerowe `data-avb` dla jeszcze nieotwartych miesięcy (np. po `2027-06-01`), natomiast `/v4_adjust` poprawnie oznacza je jako zablokowane (`cDis` / `cta`).
2. **Specyfika pokoi w Pięciu Stawach (`fixed_adult_1`):**
   - Pokoje **2-osobowe** (`tid=30909`, `30910`) wynajmowane są wyłącznie **w całości** (1 jednostka = cały pokój dla max. 2 osób).
   - Pokoje **wieloosobowe** (4-os. `A–F`, 7-os. `G–I`, 8-os., 10-os.) sprzedawane są **na pojedyncze łóżka**. Dzięki literom pokoi bot potrafi dopilnować warunku `require_same_room = true` (np. 2 lub 3 wolne łóżka w *tym samym* pokoju).
3. **Wzbogacanie o aktualne ceny (`POST /v4_step1/search`):**
   - Gdy bot znajdzie nowy pasujący termin, dopytuje sesyjnie `POST /v4_step1/search` o dokładną cenę pobytu (a w razie błędu sieciowego płynnie korzysta z cen referencyjnych z `config/shelters.toml`).
4. **Deduplikacja powiadomień (`.state/state.json`):**
   - Stan pomiędzy uruchomieniami na GitHub Actions trzymany jest w `actions/cache` (bez zaśmiecania historii Gita automatycznymi commitami).
   - Powiadomienie przychodzi **tylko** wtedy, gdy pojawi się nowy wolny termin, nowy pokój dla obserwowanego terminu albo wzrośnie liczba wolnych łóżek.
   - Błędy połączenia/parsera zgłaszane są jako alert techniczny dopiero po **3 kolejnych nieudanych próbach z rzędu**.

---

## Szybki start na GitHub Actions

### 1. Wypchnij kod do repozytorium i włącz Actions
Po wypchnięciu plików na gałąź `main` przejdź w GitHubie do zakładki **Actions** i włącz workflow `Monitor dostępności schronisk`.

### 2. Dostosuj obserwowane terminy w `watches.toml`
Edytuj plik `watches.toml` (nawet bezpośrednio w przeglądarce na GitHubie), ustawiając daty, liczbę osób i filtry pokoi.

### 3. Skonfiguruj kanał powiadomień (GitHub Secrets)
Przejdź do **Settings → Secrets and variables → Actions → New repository secret** i dodaj sekrety dla wybranego kanału (możesz włączyć kilka naraz):

| Kanał | Wymagane sekrety | Opcjonalne sekrety |
|---|---|---|
| **Telegram** | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | — |
| **Discord** | `DISCORD_WEBHOOK_URL` | — |
| **ntfy (push na telefon)** | `NTFY_TOPIC` | `NTFY_SERVER` (domyślnie `https://ntfy.sh`), `NTFY_TOKEN` |
| **E-mail (SMTP)** | `SMTP_HOST`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_TO` | `SMTP_PORT` (domyślnie `587`), `SMTP_FROM` |

> Jeśli nie dodasz żadnego sekretu, bot nadal działa i zapisuje pełny raport z linkami w **GitHub Actions → Job Summary**.

### 4. Przetestuj ręcznie (**Run workflow**)
W zakładce **Actions → Monitor dostępności schronisk → Run workflow** możesz wybrać:
- `mode = monitor` + `dry_run = true` — próbny przebieg bez zapisywania stanu,
- `mode = monitor` + `force_notify = true` — testowe wysłanie powiadomienia dla aktualnie wolnych terminów,
- `mode = check` — jednorazowe sprawdzenie konkretnych dat (`arrival`, `departure`, `people`),
- `mode = calendar` — jednorazowy skan okna dat (`window_start`, `window_end`, `nights`, `weekdays`).

---

## Przykłady konfiguracji `watches.toml`

### Konkretny termin (lub polowanie na otwarcie nowego miesiąca)
```toml
[[watches]]
id = "piec-stawow-czerwiec-2027"
name = "Pięć Stawów — weekend czerwcowy"
shelter = "piec-stawow"
enabled = true
people = 2
arrival = "2027-06-04"
departure = "2027-06-06"
max_room_capacity = 4
require_same_room = true
fetch_prices = true
```

### Elastyczne szukanie weekendów w oknie dat
```toml
[[watches]]
id = "piec-stawow-wiosna-2os"
name = "Pięć Stawów — dowolny weekend wiosną (pokój 2-os.)"
shelter = "piec-stawow"
enabled = true
people = 2
window_start = "2027-03-01"
window_end = "2027-05-31"
nights = 2
checkin_weekdays = ["fri", "sat"] # dopuszczalne też polskie kody: ["pia", "sob"]
room_categories = ["2-os"]
require_same_room = true
```

### Grupa 3-osobowa w jednym pokoju wieloosobowym
```toml
[[watches]]
id = "piec-stawow-3os-razem"
name = "Pięć Stawów — 3 osoby w jednym pokoju 4-os."
shelter = "piec-stawow"
enabled = true
people = 3
window_start = "2027-05-01"
window_end = "2027-05-31"
nights = 2
checkin_weekdays = ["fri", "sat"]
max_room_capacity = 4
require_same_room = true
max_price_total = 950
```

---

## Użycie lokalne (CLI)

Uruchom komendy z katalogu głównego repozytorium (z `PYTHONPATH=src` lub po `pip install -e .`):

```bash
# 1. Walidacja plików konfiguracyjnych
PYTHONPATH=src python3 -m schronisko_bot validate

# 2. Jednorazowe sprawdzenie konkretnego terminu
PYTHONPATH=src python3 -m schronisko_bot check \
  --shelter piec-stawow --arrival 2027-03-16 --departure 2027-03-17 --people 2

# 3. Przeskanowanie weekendów w maju 2027
PYTHONPATH=src python3 -m schronisko_bot calendar \
  --shelter piec-stawow --start 2027-05-01 --end 2027-05-31 \
  --nights 2 --weekdays fri,sat --people 2 --max-capacity 4

# 4. Próbny przebieg monitora (bez zapisu stanu i bez powiadomień)
PYTHONPATH=src python3 -m schronisko_bot monitor --dry-run
```

---

## Ważne uwagi dotyczące GitHub Actions

1. **Limit darmowych minut (prywatne repozytoria):** Domyślny harmonogram `*/30 * * * *` zużywa ok. **290 minut/miesiąc** (w darmowym planie GitHub Free masz **2 000 minut/miesiąc** dla prywatnych repozytoriów; dla publicznych repozytoriów Actions są nielimitowane). Przed zaplanowanym otwarciem nowych miesięcy (np. 11.01.2027 o 9:00) możesz tymczasowo skrócić cron w `.github/workflows/monitor.yml` np. do `*/5 * * * *`.
2. **Limit 60 dni nieaktywności:** GitHub automatycznie wyłącza harmonogram `schedule` w repozytoriach, w których przez **60 dni** nie było żadnego commita. Wystarczy drobny commit (lub ręczne kliknięcie *Enable workflow* w zakładce Actions), aby utrzymać harmonogram aktywny.

---

## Rozbudowa o kolejne schroniska

- **Inne schroniska na Hotres v4** (np. **Schronisko PTTK w Dolinie Roztoki**, `oid = 5059`, czy **Schronisko Pasterka**, `oid = 5328`): wystarczy dopisać blok `[shelters.<id>]` i listę pokoi w `config/shelters.toml` bez pisania kodu.
- **Inne systemy rezerwacyjne** (np. **RoomAdmin** w Hali Kondratowej, **TraveLynx** na Markowych Szczawinach / Rysiance / Wielkiej Raczy): wystarczy zaimplementować klasę dziedziczącą po [`BookingProvider`](src/schronisko_bot/providers/base.py) i zarejestrować ją w [`get_provider`](src/schronisko_bot/providers/__init__.py).
