# yt-dlp GUI

Kleine lokale Web-Oberfläche für [yt-dlp](https://github.com/yt-dlp/yt-dlp). Läuft im Browser,
nur auf dem eigenen Rechner.

- **Link zu einem Video oder einer Playlist einfügen**, „Laden“ zeigt Titel, Länge, Kanal und Vorschaubild.
- **Playlist auswählen:** nach Länge und Wörtern im Titel filtern (z.B. „live“), sortieren, Häkchen
  von Hand setzen.
- **Format:** Sonos-MP3 mit Cover, MP3, Originalton, Video in bester Qualität, max. 1080p/720p oder
  für WhatsApp/Handy (H.264, wird bei Bedarf umgewandelt).
- **Zielordner** wählen oder neu anlegen, auf Wunsch mit Unterordner je Playlist; schon geladene
  Videos werden übersprungen (für Audio und Video getrennt).
- **Playlist als ein Album:** gemeinsamer Albumname und Titelnummern, damit z.B. Sonos sie zusammen anzeigt.
- **Fortschritt** mit Abbrechen; Cookies aus dem Browser für private Playlists.
- **yt-dlp, deno und ffmpeg** werden geprüft und lassen sich in der Oberfläche installieren und aktualisieren.

<p align="center">
  <img src="docs/screenshot-hell.png" width="49%" alt="Oberfläche hell: Playlist mit Filtern und laufendem Download">
  <img src="docs/screenshot-dunkel.png" width="49%" alt="Oberfläche dunkel: Playlist mit Filtern und laufendem Download">
</p>

Hell- und Dunkelmodus richten sich nach der Einstellung des Systems.

## Start

```bash
python3 ~/yt-dlp-gui/ytgui.py              # öffnet http://127.0.0.1:8765 im Browser
python3 ~/yt-dlp-gui/ytgui.py --no-browser # nur Server starten
```

Unter Windows: `py ytgui.py` im Projektordner.

Beenden mit `Strg+C`. Läuft die Oberfläche schon, öffnet ein zweiter Start nur die Seite im Browser.

**Voraussetzungen:** Python 3.8+ für die Oberfläche (nur Standardbibliothek), yt-dlp
(neuere Version mit `-t`-Presets; die eigenständige Programmdatei bringt ihr Python mit, per pip braucht
yt-dlp selbst Python 3.11+),
deno (braucht yt-dlp für YouTube), ffmpeg mit ffprobe (für MP3, Cover, Zusammenfügen von Bild und Ton
und die Umwandlung für WhatsApp), aktueller Browser.
Fehlen yt-dlp, deno oder ffmpeg, lassen sie sich in der Leiste ganz oben in der Oberfläche installieren
(ffmpeg nur unter Windows und Linux; unter macOS z.B. `brew install ffmpeg`).

## Aufbau

```
ytgui.py            Start: Server hochfahren, Browser öffnen, bei Strg+C Downloads beenden
backend/config.py   Einstellungen: Port, Ordner, Programmpfade, Formate, Sonos-Optionen
backend/tasks.py    Ablage der Hintergrundaufgaben (Downloads, Laden), Prozesse abbrechen
backend/tools.py    yt-dlp, deno und ffmpeg: prüfen, installieren, aktualisieren
backend/info.py     Infos zu Link/Playlist laden (mit Fortschritt)
backend/download.py Download: yt-dlp-Befehl bauen, ausführen, Ausgabe auswerten
backend/folders.py  Zielordner, Ordnerauswahl: Unterordner auflisten, neuen Ordner anlegen
backend/server.py   HTTP-Server: JSON-API und statische Dateien aus static/
static/index.html   Frontend: Seitenstruktur
static/style.css    Frontend: Aussehen (hell/dunkel automatisch)
static/app.js       Frontend: Logik im Browser (Filter, Auswahl, Fortschritt)
static/favicon.svg  Logo als Tab-Symbol (dasselbe Logo steht eingebettet im Kopf von index.html)
tests/              Tests (Unit, Server, Browser), siehe Abschnitt „Tests“
docs/               Screenshots für diese README (erzeugt von tests/make_screenshots.py)
AGENTS.md           Regeln für KI-Assistenten (Kurzfassung der Richtlinien unten)
CLAUDE.md, GEMINI.md  binden nur AGENTS.md ein (für Claude Code bzw. Gemini CLI)
```

Kein Build-Schritt, keine Abhängigkeiten. Änderungen an `static/` sind nach Neuladen im Browser
sichtbar, Änderungen an `ytgui.py` und `backend/` erst nach Neustart des Servers.

Die Module lesen Einstellungen immer als `config.NAME` (nicht `from .config import NAME`),
damit Änderungen zur Laufzeit überall ankommen – die Tests setzen z.B. `config.YTDLP` auf das Fake-yt-dlp.

## Ablauf

1. **Laden:** `POST /api/info` startet `yt-dlp --flat-playlist -J -v` im Hintergrund (`run_info`)
   und gibt eine Aufgaben-ID zurück. Das JSON kommt über stdout, das Protokoll über stderr;
   daraus liest `parse_info_line` den Fortschritt (Playlist-Titel, Seite N der Liste, Eintrag x von y).
   Das Frontend fragt alle 400 ms `GET /api/info?id=…` ab und zeigt einen Balken (wandernd,
   solange die Gesamtzahl unbekannt ist), die verstrichene Zeit und „Abbrechen“. Am Ende enthält
   die Antwort `result` mit Titel, Länge, Kanal und Vorschaubild jedes Eintrags.
2. **Auswählen:** Filter (Max. Länge, Ausschlusswörter) und Häkchen laufen nur im Browser.
   Von Hand gesetzte Häkchen bleiben bei Filteränderungen erhalten; „Filter neu anwenden“
   verwirft sie. Ein Klick auf die Zeile setzt/entfernt das Häkchen. Ein Klick auf „#“, „Titel“
   oder „Länge“ sortiert die Liste (nochmal klicken: absteigend); nur die Anzeige ändert sich,
   heruntergeladen wird weiter in Playlist-Reihenfolge.
3. **Download:** `POST /api/download` baut den yt-dlp-Befehl (`build_cmd`) und startet ihn in
   einem Thread (`run_job`, eigene Prozessgruppe). Jede Ausgabezeile wertet `parse_line` aus
   (Fortschritt, Phase Download/Verarbeiten, aktuelle Datei, Fehler, übersprungen).
   **Dateinamen:** `Titel [ID].ext`, im Playlist-Unterordner `001 - Titel.ext`; lange Titel werden gekürzt.
   Die ID verhindert, dass bei zwei Videos mit gleichem Titel eines fehlt.
   **Beste Qualität** nimmt die höchste Auflösung; über 1080p ist das bei YouTube VP9 oder AV1, was
   ältere Geräte evtl. nicht abspielen – dann „max. 1080p“ nehmen (bevorzugt H.264).
   Eine eigene yt-dlp-Config (`~/.config/yt-dlp/config`) wird nicht benutzt (`--ignore-config`).
   **Schon geladene überspringen:** Das Archiv liegt im Zielordner, für Audio `archiv.txt`, für Video
   `archiv-video.txt`. So lässt sich ein Video erst als MP3 und später als Video laden.
   **Playlist als ein Album** (nur Playlists und Audio, `ALBUM_ARGS` in `config.py`): Album = Name der
   Playlist, Titelnummer = Platz in der Playlist, Albuminterpret = „Verschiedene Interpreten“ (bei
   verschiedenen Albuminterpreten würde das Album wieder zerfallen). Der Interpret jedes Titels bleibt.
   Gilt nur für neu geladene Dateien, übersprungene behalten ihre Tags.
   **WhatsApp/Handy** (`CONVERT_FORMATS` in `config.py`): `-t mp4` nimmt H.264 nur, wenn die Seite
   es anbietet; sonst steckt z.B. VP9 in der MP4, und WhatsApp lehnt sie ab. Daher schreibt yt-dlp
   die fertigen Dateien in eine Liste (`--print-to-file after_move:filepath`), danach prüft
   `convert_file` jede mit ffprobe und wandelt nur um, was nicht schon H.264 (8 Bit) + AAC in MP4 ist
   (ffmpeg, Fortschritt als Phase `convert`, abbrechbar).
4. **Fortschritt:** Das Frontend fragt alle 800 ms `GET /api/job?id=…&since=…` ab und bekommt
   nur neue Log-Zeilen. Ist der Server weg, erscheint ein Hinweis und es wird weiter versucht.
   Nach Neuladen der Seite holt sie sich einen laufenden Download über `/api/active` zurück.

5. **Programme (Leiste ganz oben):** Zeigt, ob yt-dlp, deno und ffmpeg da sind, und ihre Version. Beim Start
   fragt der Server einmal bei GitHub die neuesten Versionen von yt-dlp und deno ab (`check_latest`);
   ist eine neuere da, erscheint „Aktualisieren“ (`yt-dlp -U` bzw. `deno upgrade`). Fehlt ein Programm,
   lädt „Installieren“ die fertige Datei aus dem offiziellen GitHub-Release, prüft die SHA-256-Prüfsumme
   und legt sie nach `TOOLS_DIR` (Linux/macOS `~/.local/bin`, Windows `%LOCALAPPDATA%\yt-dlp-gui\bin`;
   `main()` hängt den Ordner an den `PATH`). ffmpeg kommt aus den täglichen Builds des yt-dlp-Projekts
   (`yt-dlp/FFmpeg-Builds`, Windows zip bzw. Linux tar.xz, jeweils mit `ffprobe`); es hat kein
   Aktualisieren, die Version ist das Build-Datum. Währenddessen sind Laden und Download gesperrt und umgekehrt.

### API

| Methode | Pfad              | Zweck                                         |
|---------|-------------------|-----------------------------------------------|
| GET     | `/`, `/<datei>`   | Dateien aus `static/`                         |
| GET     | `/api/config`     | Standard-Zielordner                           |
| GET     | `/api/tools`      | `ytdlp`, `deno`, `ffmpeg` je `{found, path, version, latest, update}`, dazu `checking`, `task`, `dir`; `?fresh=1` liest die Versionen neu |
| POST    | `/api/tools/run`  | `{tool: ytdlp/deno/ffmpeg, action: install/update}` → startet Installieren/Aktualisieren (ffmpeg nur install), Stand in `task` |
| POST    | `/api/info`       | `{url, cookies}` → `{task}`, lädt Playlist-/Video-Infos im Hintergrund |
| GET     | `/api/info?id=…`  | Stand `{state, title, page, item, total}`; fertig mit `result`, Fehler mit `error` |
| POST    | `/api/info/cancel`| `{task}` → Laden abbrechen                    |
| POST    | `/api/dirs`       | `{path}` → Unterordner für die Ordnerauswahl (`path`, `wanted`, `parent`, `home`, `dirs`) |
| POST    | `/api/mkdir`      | `{parent, name}` → legt Ordner an, Antwort wie `/api/dirs` für `parent` |
| POST    | `/api/download`   | `{url, playlist, indices, format, outdir, folder, album, archive, cookies}` → `{job}` |
| GET     | `/api/job?id=…&since=n` | Status, Prozent, Phase (`download`, `post`, `convert`); Log ab Zeile n (`log_full`: Log ersetzen statt anhängen) |
| GET     | `/api/active`     | `{job}`: ID des laufenden Downloads oder `null` |
| POST    | `/api/cancel`     | `{job}` → Download abbrechen                  |

Der Server lauscht nur auf `127.0.0.1` und akzeptiert nur den Host `127.0.0.1`/`localhost`
(Schutz gegen DNS-Rebinding). POST-Anfragen nur von der eigenen Seite (Origin-Prüfung).
Abbrechen und Strg+C beenden yt-dlp samt ffmpeg. Es werden höchstens 20 Jobs und 5 Lade-Aufgaben gemerkt.

## Anpassen

| Was                           | Wo                                                        |
|-------------------------------|-----------------------------------------------------------|
| Sonos-MP3-Einstellungen       | `SONOS_BUILTIN` in `backend/config.py` (Format wie yt-dlp-Config) |
| Weitere Formate               | `FORMATS` in `backend/config.py` **und** `<select id="format">` in `index.html`; Videoformate müssen mit `video_` anfangen |
| Album-Tags für „Playlist als ein Album“ | `ALBUM_ARGS` in `backend/config.py` |
| Weitere Browser für Cookies   | `COOKIE_BROWSERS` in `backend/config.py` **und** `<select id="cookies">` in `index.html` |
| Standard-Zielordner           | `DEFAULT_DIR` in `backend/config.py`                      |
| Installationsordner für Programme | `TOOLS_DIR` in `backend/config.py`                    |
| Port                          | `PORT` in `backend/config.py`                             |
| Farben                        | CSS-Variablen in `:root` in `style.css`                   |

Einstellungen der Oberfläche (Filter, Format, Ordner …) merkt sich der Browser im `localStorage`.

## Richtlinien fürs Weiterentwickeln

**Grundsätze**
- **Klein halten.** Nur Python-Standardbibliothek, kein Framework, kein npm, kein Build.
  Eine neue Abhängigkeit braucht einen sehr guten Grund.
- **Backend und Frontend getrennt.** HTML/CSS/JS gehören nach `static/`, nicht als String in
  `backend/`. Das Backend liefert nur JSON und statische Dateien.
- **yt-dlp macht die Arbeit.** Lieber eine yt-dlp-Option nutzen, als etwas selbst nachzubauen.

**Sicherheit**
- yt-dlp immer mit Argumentliste aufrufen (`subprocess.run([...])`), **nie** mit `shell=True`.
- Vor der URL immer `"--"` setzen, damit eine URL nie als Option gelesen wird.
- Werte vom Browser prüfen (z.B. `COOKIE_BROWSERS`, `FORMATS` als feste Liste).
- Im Frontend Text nur über `textContent` oder `esc()` einsetzen, nie roh in `innerHTML`.
- Server nur auf `127.0.0.1` lauschen lassen. POST-Routen prüft `check_origin()` in `do_POST`;
  neue POST-Routen also dort einhängen, nicht daran vorbei.

**Python (`ytgui.py`, `backend/`)**
- Ein Modul je Aufgabe (siehe „Aufbau“). Neue Funktion → ins passende Modul; nur für eine
  wirklich neue Aufgabe ein neues Modul. `server.py` prüft nur die Anfrage und ruft die Module auf.
- Logik in kleine, reine Funktionen (Eingabe → Ausgabe), z.B. `build_cmd`, `parse_line`,
  `job_status`. Nebeneffekte (Ordner anlegen, Prozesse starten) gehören in eigene Funktionen
  wie `start_job` oder `make_dir`. Neue Logik bekommt einen Test in `tests/`.
- Fehler für den Nutzer als `ValueError` mit verständlicher deutscher Meldung werfen;
  der Handler gibt sie als `{"error": …}` mit Status 400 zurück.
- Einstellungen (Pfade, Formate, Port) in `backend/config.py`, interne Konstanten oben im jeweiligen Modul.

**Frontend (`static/`)**
- Jedes Element, das JS anfasst, hat eine `id`. IDs nicht umbenennen, ohne `app.js` anzupassen.
- Farben und Abstände über CSS-Variablen, damit Hell- und Dunkelmodus zusammen passen.
- Sichtbarkeit über die Klasse `hidden` steuern (`show(id, an)`), nicht über Inline-Styles.
- Die Tabelle einmal bauen (`buildTable`), danach nur Zeilen aktualisieren (`paint`), damit
  auch große Playlists flüssig bleiben.

**Vor dem Fertigmelden prüfen**
```bash
python3 -m unittest discover -s tests               # alle Tests (Browser-Tests übersprungen)
YTGUI_UI=1 python3 -m unittest discover -s tests    # inkl. Browser-Tests (bei Frontend-Änderungen)
```
Bei Änderungen am Aussehen zusätzlich im Browser hell und dunkel ansehen.

## Tests

Alles nur mit der Python-Standardbibliothek; es wird nichts aus dem Internet geladen.

| Datei                    | Was                                                           | Dauer |
|--------------------------|---------------------------------------------------------------|-------|
| `tests/test_<modul>.py`  | Reine Funktionen, je Modul eine Datei: `test_download.py` (`build_cmd`, `parse_line`, `job_status`, `convert_args`; `convert_file` mit echtem ffmpeg sowie Formatauswahl, Dateinamen und Album-Tags mit echtem yt-dlp, falls vorhanden), `test_info.py` (`info_cmd`, `parse_info_line`), `test_tools.py` (`parse_version`, `version_from_url`, `is_newer`, `asset_name`, `sha_from_sums`), `test_folders.py` (`list_dirs`, `new_dir_path`), `test_tasks.py` (`last_error`, `stop_proc` beendet auch Kindprozesse) | ~15 s, ohne yt-dlp ~1 s |
| `tests/test_server.py`   | HTTP-API, Programme installieren/aktualisieren, statische Dateien, Start bei belegtem Port, Host/Origin-Schutz, Laden mit Fortschritt und Abbrechen, Download, Umwandeln für WhatsApp, Abbrechen (inkl. ffmpeg-Kindprozess), Aufräumen alter Jobs | ~6 s |
| `tests/test_ui.py`       | Oberfläche in headless Firefox: Programmanzeige mit Installieren/Aktualisieren, Ladefortschritt, Filter/Häkchen, Sortieren, Ordnerauswahl, Download (auch Startfehler, Umwandeln und Album-Häkchen), Wiederaufnahme nach Neuladen, Abbrechen, Server weg | ~15 s, nur mit `YTGUI_UI=1` |

Hilfsdateien:
- `tests/fake_yt_dlp.py`: ersetzt yt-dlp in den Tests. Gibt eine Test-Playlist bzw. typische
  Download-Ausgabe aus (mit `-v` auch das Lade-Protokoll); Verhalten per `FAKE_YTDLP=fast|slow|error`.
  Mit `--print-to-file` legt er eine leere `A.mp4` an und schreibt sie in die Dateiliste.
- `tests/helpers.py`: startet den Server im Testprozess auf freiem Port, mit Fake-yt-dlp und
  temporärem Zielordner (`~/Downloads` wird nie angefasst). Auch Installationsordner und „GitHub“
  liegen im temporären Ordner (`fake_release` legt ein deno- bzw. ffmpeg-Release als `file://` an), es wird
  also nichts aus dem Internet geladen und `~/.local/bin` nie angefasst.
- `tests/marionette.py`: steuert Firefox über dessen eingebaute Fernsteuerung (kein Selenium nötig).

Screenshots der Browser-Tests: `YTGUI_SHOTS=/ordner YTGUI_UI=1 python3 -m unittest discover -s tests`.
Screenshots für die README neu erzeugen (nach Änderungen am Aussehen): `python3 tests/make_screenshots.py`
(erfundene Demo-Playlist, Fake-Programme, schreibt `docs/screenshot-hell.png` und `-dunkel.png`).

**Neuer Test?** Reine Logik → `test_<modul>.py` des Moduls. Neue API-Route oder neues yt-dlp-Verhalten →
`test_server.py` (ggf. `fake_yt_dlp.py` um die passende Ausgabe erweitern). Neue Bedienung → `test_ui.py`.
Tipp: Einen behobenen Bug kurz wieder einbauen und prüfen, dass ein Test fehlschlägt.

## Bekannte Grenzen

- Es läuft immer nur ein Download gleichzeitig pro Browserfenster.
- Fortschritt wird pro Datei angezeigt, nicht für die ganze Playlist (dafür „Video x von y“).
- Jobs liegen nur im Speicher: Nach einem Neustart des Servers sind sie weg.
- Windows: Die Ordnerauswahl zeigt keine Laufwerke an. Für ein anderes Laufwerk den Pfad oben
  im Dialog eintippen (z.B. `D:\`) und Enter drücken.
- Windows: Cookies aus Chrome, Edge und anderen Chromium-Browsern kann yt-dlp meist nicht lesen
  (Verschlüsselung des Browsers) – Firefox nehmen.
- „Aktualisieren“ für yt-dlp klappt nur bei der eigenständigen Programmdatei; bei einer
  pip-Installation meldet yt-dlp, dass man pip benutzen soll (wird so angezeigt).
