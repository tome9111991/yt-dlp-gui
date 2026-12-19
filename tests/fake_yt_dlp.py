#!/usr/bin/env python3
"""Fake yt-dlp für Tests: ahmt die Ausgabe nach, ohne etwas herunterzuladen.

Steuerung über Umgebungsvariablen:
  FAKE_YTDLP  fast (Standard) | slow | error
  FAKE_ARGS   Datei, in die die Aufruf-Argumente als JSON geschrieben werden
  FAKE_CHILD  Datei, in die im Modus "slow" die PID eines Kindprozesses (wie ffmpeg) kommt
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

PLAYLIST = {
    "_type": "playlist", "title": "Test-Playlist",
    "entries": [
        {"id": "yt1", "ie_key": "Youtube", "title": "Sunset Groove", "duration": 300, "channel": "K1"},
        {"id": "b", "title": "Night Drive (Live)", "duration": 400, "uploader": "K2",
         "thumbnails": [{"url": "https://img/klein.jpg", "width": 120},
                        {"url": "https://img/mittel.jpg", "width": 320},
                        {"url": "https://img/gross.jpg", "width": 1280}]},
        None,  # yt-dlp liefert bei gelöschten Videos manchmal null
        {"id": "c", "title": "Endloser Mix", "duration": 7200, "thumbnail": "javascript:alert(1)"},
        {"id": "d", "title": "Ocean <b>Waves</b>", "duration": 200},
    ],
}
VIDEO = {"id": "v", "title": "Einzelvideo", "duration": 19, "channel": "K9"}


def out(*lines):
    for line in lines:
        print(line, flush=True)


args = sys.argv[1:]
mode = os.environ.get("FAKE_YTDLP", "fast")
if os.environ.get("FAKE_ARGS"):
    Path(os.environ["FAKE_ARGS"]).write_text(json.dumps(args))

if "-J" in args:  # Info-Abruf
    if mode == "error":
        print("WARNING: irgendwas\nERROR: [youtube] abc: Video unavailable", file=sys.stderr)
        sys.exit(1)
    print(json.dumps(VIDEO if "video" in args[-1] else PLAYLIST))
    sys.exit(0)

if mode == "error":
    out("[youtube] Extracting URL: x", "ERROR: [youtube] abc: Video unavailable")
    sys.exit(1)

slow = mode == "slow"
if slow:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
    Path(os.environ["FAKE_CHILD"]).write_text(str(child.pid))

out("[download] Downloading item 1 of 2",
    '[ThumbnailsConvertor] Converting thumbnail "/x/A.webp" to jpg',
    "[download] Destination: /x/A.webm")
for p in (25, 50, 75, 100):
    out(f"[prog] {p:.1f}%")
    time.sleep(0.5 if slow else 0)
out("[ExtractAudio] Destination: /x/A.mp3")
if slow:
    time.sleep(300)
out("[download] Downloading item 2 of 2",
    "[download] B has already been recorded in the archive")
