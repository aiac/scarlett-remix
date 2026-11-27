# Scarlett ReMix

Webowy panel sterowania dla **Scarlett 18i20 1st Gen** pod Windows, wzorowany na funkcjach Focusrite Control 2. Działa przez standardowy sterownik Focusrite, bez Zadiga i bez uprawnień administratora, a interfejs jest dostępny z telefonu w tej samej sieci.

## Uruchomienie

```
ScarlettReMix.cmd   # w tle: ikona w zasobniku, bez okna konsoli (log w server.log)
start.cmd            # z konsolą (log na ekranie)
start.cmd --sim      # symulator (bez sprzętu)
python server.py --port 8018 --no-tray
```

Ikona w zasobniku: podwójne kliknięcie otwiera panel, pojedyncze pauzuje watchera (ikona szarzeje i dostaje znaczek pauzy), kolejne wznawia; gdy watcher jest wyłączony w ustawieniach, pojedyncze kliknięcie otwiera panel. Menu pod prawym przyciskiem: *Open control panel*, *Copy phone address*, *Turn <para> ON/OFF* (gdy są adresy), *Pause watcher*, **Start with Windows** (autostart przez `HKCU\...\Run`, uruchamia bez konsoli) i *Quit*. Interfejs webowy i menu ikony są po angielsku.

Serwer wypisuje adresy, np. `http://192.168.1.100:8018/`. Otwórz taki adres na telefonie albo tablecie i dodaj stronę do ekranu głównego. Przy pierwszym uruchomieniu Windows zapyta o zaporę: zezwól Pythonowi na dostęp w **sieci prywatnej**.

Bez hasła każdy w sieci lokalnej może sterować mikserem. Hasło ustawisz w *Settings → Security* (ten komputer może zostać bez hasła).

### Zapora (gdy telefon nie może się połączyć)

Jeśli sieć jest w Windows oznaczona jako **publiczna**, zapora blokuje Pythona, a reguły blokujące mają pierwszeństwo przed zezwalającymi. W PowerShellu uruchomionym jako administrator:

```powershell
# sieć domowa -> prywatna
Get-NetConnectionProfile | Set-NetConnectionProfile -NetworkCategory Private
# zezwól tylko na port panelu i tylko z sieci lokalnej
New-NetFirewallRule -DisplayName "Scarlett ReMix (8018)" -Direction Inbound -Protocol TCP -LocalPort 8018 -RemoteAddress LocalSubnet -Action Allow -Profile Private
```

## Ważne o Scarlett Gen 1

Urządzenie traci ustawienia miksera po wyłączeniu zasilania, chyba że zapiszesz je przyciskiem **Ustawienia → Zapisz w urządzeniu**. Bez zapisu po włączeniu wszystkie kanały grają we wszystkich miksach na 0 dB. Ostatni układ z MixControl przywrócisz przyciskiem **Presety → Z MixControl**, a potem **Wczytaj**.

Wymagany Python 3.10+ (tylko biblioteka standardowa) i zainstalowany sterownik Focusrite. Scarlett MixControl może być zainstalowany, ale nie powinien działać w tym samym czasie, bo obie aplikacje nadpisywałyby sobie ustawienia.

## Funkcje

| Focusrite Control 2 | Tutaj | Jak to działa w 18i20 Gen 1 |
|---|---|---|
| Mixer: Mix A–F, fader, pan, M/S, meter | Mix A–D (stereo), fader, pan/balance, M/S, metry pre/post | 4 pary sprzętowych miksów (8 mono), pan liczony w aplikacji |
| Routed to → | ✓ | ustawia źródło na wyjściach |
| Channels: link / show/hide | ✓ | linkowane kanały: wspólny fader, balans |
| Rename / colour / copy & paste mix | ✓ | |
| Routing: źródła, mono split | ✓, plus routing wejść miksera i wejść DAW | Gen 1 ma pełny routing wejść |
| Speaker switching | ✓ **zestawy głośników** (do 8, dowolne pary wyjść analogowych, nazwy), przełączane w panelu, z klawisza/MIDI i z HA | sprzętowe wyciszanie par spoza aktywnego zestawu |
| Mute / Dim | ✓ sprzętowe (lampki na urządzeniu), plus **L Mute / R Mute** i **Mono** | rejestry jak w MixControl, stan synchronizowany z panelem; Mono przez matrycę (gdy Main gra z miksu) |
| Wyciszanie pojedynczych wyjść | ✓ (przycisk M w Routingu, wyjścia analogowe) | sprzętowe wyciszanie wyjść |
| Opadanie wskaźników | ✓ Wył. / Lekkie / Średnie / Wolne | szybki wzrost, płynne opadanie w dB/s |
| Talkback | ✓ tryb **Toggle** albo **Push to talk** (przycisk, klawisz, nuta MIDI) | dowolny kanał z mikrofonem jako talkback, ściszanie reszty miksu |
| Metering tab | ✓ | 18 wejść, **20 kanałów DAW** (sprzętowo, także ASIO), 8 miksów; wyjścia wyliczane z routingu (Gen 1 nie mierzy wyjść) |
| Presets: new / load / overwrite / rename / delete / import / export | ✓ | presety w `state.json` lub w plikach JSON |
| Preferences: sample rate / clock | podgląd | zmiana częstotliwości nie jest jeszcze obsługiwana |
| Metry pre/post, clip hold | ✓ | metry DAW na paskach kanałów odtwarzania |
| Zapis ustawień w urządzeniu (standalone) | ✓ | |
| Inputs: 48V / Inst / Air / Pad | ✗ | w Gen 1 tylko przełączniki sprzętowe |
| Głośność monitora (MixControl „HW control”) | ✓ Pokrętło / Software + poziom, wybór par wyjść | maska `0x3c/0x000a` + poziomy `0x0a/0x02nn`, sekwencja jak w MixControl |
| Aplikacja mobilna | ✓ | przeglądarka w sieci lokalnej |
| MIDI | ✓ wybór urządzenia i kanału, **MIDI learn** dla suwaków, panoramy, M/S/PFL i przycisków monitora | CC (absolutne lub enkoder względny), nuty, pitch bend; tryb przypisania do zmiany w Settings → MIDI |
| Klawiatura / pokrętła | ✓ uczenie klawiszy (np. pokrętło głośności na klawiaturze BT): poziom +/−, Mute, Dim, Mono, L/R Mute, Main/Alt, Talk | globalny hak klawiatury, klawisze można zablokować dla Windows |
| PFL (MixControl) | ✓ na każdym kanale | programowo: wyjście główne gra tylko kanały z PFL, przed suwakiem |
| Łączenie sąsiednich kanałów | ✓ ikona na pasku i okno Channels | |
| Źródło kanału miksera | ✓ lista na każdym pasku (np. DAW 3-8 na kanały 11-16) | routing wejść miksera |
| Rozmiar suwaków | ✓ szerokość, wysokość, „dopasuj do szerokości ekranu” | zapamiętywane osobno na każdym urządzeniu |

Przy pierwszym uruchomieniu routing i miksy są importowane z ostatniego stanu Scarlett MixControl (`%LOCALAPPDATA%\Focusrite\Scarlett 18i20\Default800c.18i20`). Poziomy w mikserze są odczytywane z urządzenia. Jeśli urządzenie gra inny miks niż zapisany stan, aplikacja przejmuje stan urządzenia zamiast go nadpisywać.


## Watcher (port SoundWatcher)

Zakładka **Watcher** zawiera całą funkcjonalność SoundWatchera:
- **źródła**: urządzenia Windows (WASAPI; wyjścia w pętli zwrotnej, wejścia przez cichy strumień) oraz **metry Scarlett** (18 wejść, 20 kanałów DAW razem z ASIO, 8 miksów). Dowolne kombinacje.
- **wykrywanie**: próg w % pełnej skali, interwał sprawdzania, opóźnienie OFF; ręczne Turn ON / Turn OFF; pauza.
- **HTTP**: **dwie pary** adresów ON/OFF (np. monitory i subwoofer), każda z nazwą, opcją „follow audio detection” i ręcznym ON/OFF (panel, ikona w zasobniku, HA), adres poziomu z `{VOL}` (uśredniony 0–100), ON przy starcie, OFF przy wyjściu, przyciski testowe.
- **WLED** (UDP DRGB): 7 trybów (gradient, VU od lewej, od środka, jasność, widmo / odwrócone / lustro od środka), kolor, liczba LED, balistyka VU, zakres normalizacji, wygaszanie LED. Widmo z FFT próbek pierwszego urządzenia WASAPI.

## Home Assistant

Dwie niezależne integracje, obie dwukierunkowe:
1. **MQTT z autodiscovery** (Settings → Home Assistant): czujniki Audio (z opóźnieniem OFF), Audio signal, połączenie, zegar, sample rate, poziom; sterowanie: poziom monitora (przełącza na Software), Knob/Software, Mute, Dim, L/R Mute, Mono, Talkback, Alt speakers, przełączanie głośników, wykrywanie, Turn ON/OFF, Save to device, preset, mastery i mute miksów, mute wyjść. LWT `scarlettremix/status`.
2. **Natywna integracja** `homeassistant/custom_components/scarlett_remix` (bez brokera, local push przez HTTP + SSE): skopiuj folder do `config/custom_components` w HA, zrestartuj HA, dodaj integrację „Scarlett ReMix” (host tego komputera, port 8018). Te same encje.

## Pliki

- `scarlett1.py`: transport (IOCTL sterownika Focusrite), opis w docs/PROTOCOL.md
- `device_model.py`: źródła i wyjścia 18i20 Gen 1
- `mixer_engine.py`: model miksera, przeliczanie na matrycę i routing, presety
- `server.py`: serwer HTTP + SSE
- `sim_device.py`: symulator
- `watcher.py`, `audio_sources.py`: Watcher (SoundWatcher), WASAPI, FFT, WLED
- `ha.py`, `mqtt_client.py`: Home Assistant przez MQTT
- `controls.py`, `midi_in.py`, `tray.py`: klawiatura, MIDI, ikona w zasobniku
- `homeassistant/custom_components/scarlett_remix`: natywna integracja HA
- `web/`: interfejs

## Bezpieczeństwo sterownika

Aplikacja wysyła tylko komendy widziane w ruchu Scarlett MixControl. Odczyt niezweryfikowanych rejestrów może trwale zawiesić kanał sterowania sterownika. Pomaga wtedy dopiero wyłączenie i włączenie Scarlett albo restart Windows.
