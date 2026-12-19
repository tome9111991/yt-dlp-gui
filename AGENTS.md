# Anweisungen für KI-Assistenten

Kleine lokale Web-Oberfläche für yt-dlp: Python-Backend (nur Standardbibliothek) + statisches Frontend.
Ausführliche Doku, API und Richtlinien: `README.md`. Diese Datei ist die Kurzfassung der Regeln.

## Aufbau – ein Modul je Aufgabe

```
ytgui.py             nur Start: PATH, Signale, Server hochfahren, Browser öffnen
backend/config.py    Einstellungen (Port, Ordner, Programmpfade, FORMATS, SONOS_BUILTIN)
backend/tasks.py     gemeinsame Ablage der Hintergrundaufgaben, Prozesse abbrechen
backend/tools.py     yt-dlp/deno prüfen, installieren, aktualisieren
backend/info.py      Infos zu Link/Playlist laden (mit Fortschritt)
backend/download.py  yt-dlp-Befehl bauen, Download ausführen, Ausgabe auswerten
backend/folders.py   Zielordner, Ordnerauswahl, neuen Ordner anlegen
backend/server.py    HTTP-Handler: prüft die Anfrage, ruft die Module auf
static/              Frontend: index.html, style.css, app.js
tests/               test_<modul>.py je Modul, test_server.py (API), test_ui.py (Browser)
```

## Regeln

- **Modular bleiben.** Neue Funktion → ins passende Modul. Nur für eine wirklich neue Aufgabe ein
  neues Modul in `backend/` anlegen und dann in `backend/__init__.py`, `README.md` („Aufbau“) und
  hier eintragen. Keine Logik in `ytgui.py` oder `server.py`; der Handler prüft nur und leitet weiter.
- **Einstellungen** nur in `backend/config.py` und immer als `config.NAME` lesen,
  nie `from .config import NAME` (sonst greifen Änderungen zur Laufzeit/in Tests nicht).
- **Kleine, reine Funktionen** (Eingabe → Ausgabe). Nebeneffekte (Prozesse starten, Ordner anlegen)
  in eigene Funktionen wie `start_job` oder `make_dir`.
- **Keine Abhängigkeiten:** nur Python-Standardbibliothek, kein Framework, kein npm, kein Build.
- **Frontend und Backend getrennt:** HTML/CSS/JS nur in `static/`, Backend liefert nur JSON und Dateien.
- **Sicherheit:** yt-dlp nur mit Argumentliste aufrufen, nie `shell=True`; vor der URL immer `"--"`;
  Werte vom Browser gegen feste Listen prüfen; neue POST-Routen mit `check_origin()`;
  im Frontend Text nur über `textContent`/`esc()`, nie roh in `innerHTML`.
- **Fehler für den Nutzer** als `ValueError` mit verständlicher deutscher Meldung.
- **Sprache:** Code-Namen englisch, Kommentare, Meldungen und Doku deutsch.

## Tests – vor dem Fertigmelden

Neue Logik bekommt einen Test in `tests/test_<modul>.py`, neue API-Routen in `tests/test_server.py`.

```bash
python3 -m unittest discover -s tests               # alle Tests (Browser-Tests übersprungen)
YTGUI_UI=1 python3 -m unittest discover -s tests    # inkl. Browser-Tests (bei Frontend-Änderungen)
```
