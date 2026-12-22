#!/usr/bin/env python3
"""Kleine Web-Oberfläche für yt-dlp.

Start:  python3 ~/yt-dlp-gui/ytgui.py
Dann im Browser: http://127.0.0.1:8765  (öffnet sich automatisch)
Beenden: Strg+C im Terminal.

Läuft nur lokal (127.0.0.1), braucht nur Python 3 und yt-dlp (+ ffmpeg für MP3, deno für YouTube).
Fehlen yt-dlp, deno oder ffmpeg, kann die Oberfläche sie installieren (yt-dlp/deno auch aktualisieren).

Aufbau:
  ytgui.py           Start: Server hochfahren, Browser öffnen, sauber beenden
  backend/           Backend: ein Modul je Aufgabe (Übersicht in backend/__init__.py)
  static/index.html  Frontend: Seitenstruktur
  static/style.css   Frontend: Aussehen
  static/app.js      Frontend: Logik im Browser
"""
import os
import shutil
import signal
import sys
import threading
import webbrowser
from http.server import ThreadingHTTPServer

from backend import config, tasks, tools
from backend.server import Handler, already_running


def main():
    # Von der GUI installierte Programme sollen gefunden werden (auch von yt-dlp selbst: deno, ffmpeg)
    path = os.environ.get("PATH", "")
    if str(config.TOOLS_DIR) not in path.split(os.pathsep):
        os.environ["PATH"] = path + os.pathsep + str(config.TOOLS_DIR) if path else str(config.TOOLS_DIR)
    if not shutil.which(config.YTDLP):
        print("Hinweis: yt-dlp nicht gefunden – in der Oberfläche oben rechts auf „Installieren“ klicken.")
    if not (config.STATIC_DIR / "index.html").is_file():
        sys.exit(f"Frontend fehlt: {config.STATIC_DIR}/index.html nicht gefunden.")
    url = f"http://{config.HOST}:{config.PORT}"
    if already_running(url):  # z.B. zweimal gestartet: nur die Seite öffnen
        print(f"yt-dlp GUI läuft schon auf {url}")
        if "--no-browser" not in sys.argv:
            webbrowser.open(url)
        return
    # Strg+C ausdrücklich aktivieren: Beim Start per Doppelklick ("Im Terminal ausführen")
    # erbt Python u.U. ein ignoriertes SIGINT und reagiert sonst gar nicht auf Strg+C.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    # Terminalfenster schließen (SIGHUP) oder kill (SIGTERM) wie Strg+C behandeln,
    # damit laufende Downloads ebenfalls beendet werden.
    for sig in ("SIGHUP", "SIGTERM"):
        if hasattr(signal, sig):
            signal.signal(getattr(signal, sig), signal.default_int_handler)
    try:
        srv = ThreadingHTTPServer((config.HOST, config.PORT), Handler)
    except OSError as e:
        sys.exit(f"Port {config.PORT} ist nicht verfügbar ({e.strerror}). "
                 "Anderes Programm beenden oder PORT in backend/config.py ändern.")
    tools.latest_check["running"] = True  # schon vor dem Thread, damit die Seite auf das Ergebnis wartet
    threading.Thread(target=tools.check_latest, daemon=True).start()
    print(f"yt-dlp GUI läuft auf {url}  (Beenden mit Strg+C)")
    if "--no-browser" not in sys.argv:
        t = threading.Timer(0.6, lambda: webbrowser.open(url))
        t.daemon = True  # Browserstart soll das Beenden nicht aufhalten
        t.start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        tasks.stop_all()
        print("\nBeendet.")


if __name__ == "__main__":
    main()
