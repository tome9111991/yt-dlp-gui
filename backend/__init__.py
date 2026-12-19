"""Backend der yt-dlp-GUI, gestartet von ytgui.py.

  config.py    Einstellungen: Port, Ordner, Programmpfade, Formate, Sonos-Optionen
  tasks.py     Ablage der Hintergrundaufgaben, Prozesse abbrechen
  tools.py     yt-dlp, deno und ffmpeg: prüfen, installieren, aktualisieren
  info.py      Infos zu Link/Playlist laden (mit Fortschritt)
  download.py  Download: yt-dlp-Befehl bauen, ausführen, Ausgabe auswerten
  folders.py   Ordnerauswahl: Unterordner auflisten, neuen Ordner anlegen
  server.py    HTTP-Server: JSON-API und statische Dateien aus static/
"""
