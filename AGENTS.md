# Anweisungen für KI-Assistenten

Kleine lokale Web-Oberfläche für yt-dlp: Python-Backend (nur Standardbibliothek) + statisches Frontend.
Ausführliche Doku, API und Richtlinien: `README.md`. Diese Datei ist die Kurzfassung der Regeln.

## Aufbau – ein Modul je Aufgabe

```
ytgui.py             nur Start: PATH, Signale, Server hochfahren, Browser öffnen
backend/config.py    Einstellungen (Port, Ordner, Programmpfade, FORMATS, SONOS_BUILTIN)
backend/tasks.py     gemeinsame Ablage der Hintergrundaufgaben, Prozesse abbrechen
backend/tools.py     yt-dlp/deno/ffmpeg prüfen, installieren, aktualisieren
backend/info.py      Infos zu Link/Playlist laden (mit Fortschritt)
backend/download.py  yt-dlp-Befehl bauen, Download ausführen, Ausgabe auswerten
backend/folders.py   Zielordner, Ordnerauswahl, neuen Ordner anlegen
backend/server.py    HTTP-Handler: prüft die Anfrage, ruft die Module auf
static/              Frontend: index.html, style.css, app.js
tests/               test_<modul>.py je Modul, test_server.py (API), test_ui.py (Browser)
```

## Grundsätze

- **Klein und einfach halten.** Kein Over-Engineering: keine Klassenhierarchien, Abstraktionsschichten,
  Plugin-Systeme oder async-Umbauten. Lieber eine kurze Funktion mehr als ein neues Konzept.
- **Keine Abhängigkeiten:** nur Python-Standardbibliothek, kein Framework, kein npm, kein Build.
- **yt-dlp macht die Arbeit.** Lieber eine yt-dlp-Option nutzen, als etwas selbst nachzubauen.
- **Frontend und Backend getrennt:** HTML/CSS/JS nur in `static/`, Backend liefert nur JSON und Dateien.
- **Sprache:** Code-Namen englisch, Kommentare, Meldungen und Doku deutsch.

## Backend (Python)

- **Modular bleiben.** Neue Funktion → ins passende Modul. Nur für eine wirklich neue Aufgabe ein
  neues Modul in `backend/` anlegen und dann in `backend/__init__.py`, `README.md` („Aufbau“) und
  hier eintragen. Keine Logik in `ytgui.py` oder `server.py`; der Handler prüft nur und leitet weiter.
- **Einstellungen** nur in `backend/config.py` und immer als `config.NAME` lesen,
  nie `from .config import NAME` (sonst greifen Änderungen zur Laufzeit/in Tests nicht).
- **Kleine, reine Funktionen** (Eingabe → Ausgabe). Nebeneffekte (Prozesse starten, Ordner anlegen)
  in eigene Funktionen wie `start_job` oder `make_dir`.
- **Langlaufendes nie im Handler:** Aufgabe als dict mit `state`, über `tasks.add` ablegen, im Thread
  ausführen, Stand über eine GET-Route liefern; das Frontend fragt per `setTimeout` ab
  (Vorbild: `info.start_info` + `GET /api/info`). Abbrechen über `tasks.cancel`.
- **Fehler für den Nutzer** als `ValueError` mit verständlicher deutscher Meldung; der Handler
  macht daraus `{"error": …}` mit Status 400.
- **API geändert?** Tabelle „API“ in `README.md` mitpflegen.

## Frontend (`static/`)

- Jedes Element, das JS anfasst, hat eine `id` (Zugriff mit `$(id)`). IDs nicht umbenennen, ohne
  `app.js` und `tests/test_ui.py` anzupassen.
- Server-Aufrufe über `api(path, body)` (wirft bei Fehlern, mit `err.status`). Beim Abfragen eines
  Fortschritts: Server weg → Hinweis zeigen und nach `RETRY_MS` erneut versuchen (Vorbild: `pollLoad`).
- Farben und Abstände nur über die CSS-Variablen in `:root`, damit Hell- und Dunkelmodus passen.
- Sichtbarkeit über die Klasse `hidden` (`show(id, an)`), nicht über Inline-Styles.
- Tabelle einmal bauen (`buildTable`), danach nur Zeilen aktualisieren (`paint`) – große Playlists.
- Neue Einstellung, die sich der Browser merken soll → ihre `id` in `SAVE` in `app.js` eintragen.

## Was zusammengehört (sonst halb fertig)

- Neues Download-Format → `FORMATS` in `backend/config.py` **und** `<select id="format">` in `index.html`.
  Videoformate müssen mit `video_` anfangen (Archiv und Häkchen „Playlist als ein Album“ hängen davon ab).
- Neuer Cookie-Browser → `COOKIE_BROWSERS` in `config.py` **und** die Auswahl in `index.html`.
- Neue API-Route → `server.py`, Funktion im passenden Modul, Test in `test_server.py`, README-Tabelle.

## Sicherheit

- yt-dlp nur mit Argumentliste aufrufen, nie `shell=True`; vor der URL immer `"--"`.
- Werte vom Browser gegen feste Listen prüfen (`FORMATS`, `COOKIE_BROWSERS`), Pfade/Namen prüfen
  (Vorbild: `folders.new_dir_path`).
- Server nur auf `127.0.0.1`; neue POST-Routen hinter `check_origin()` (passiert in `do_POST`).
- Im Frontend Text nur über `textContent`/`esc()`, nie roh in `innerHTML`.

## Tests – vor dem Fertigmelden

- Neue Logik → Test in `tests/test_<modul>.py`; neue API-Route → `tests/test_server.py`;
  neue Bedienung → `tests/test_ui.py`.
- Tests laden nie etwas aus dem Internet und fassen nie `~/Downloads` oder `~/.local/bin` an:
  Server immer über `helpers.Server` starten. Neues yt-dlp-Verhalten in `tests/fake_yt_dlp.py` nachbilden.
- Bugfix: Bug kurz wieder einbauen und prüfen, dass ein Test fehlschlägt.

```bash
python3 -m unittest discover -s tests               # alle Tests (Browser-Tests übersprungen)
YTGUI_UI=1 python3 -m unittest discover -s tests    # inkl. Browser-Tests (bei Frontend-Änderungen)
```

Änderungen am Backend wirken erst nach Neustart des Servers, an `static/` nach Neuladen im Browser.
Bei Änderungen am Aussehen hell und dunkel ansehen.
