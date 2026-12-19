#!/usr/bin/env python3
"""Fake yt-dlp für Tests: ahmt die Ausgabe nach, ohne etwas herunterzuladen.

Steuerung über Umgebungsvariablen:
  FAKE_YTDLP  fast (Standard) | slow | error  (slow: beim Info-Abruf langsamer Fortschritt,
              danach hängt er; beim Download hängt er nach der ersten Datei)
  FAKE_ARGS   Datei, in die die Aufruf-Argumente als JSON geschrieben werden
  FAKE_CHILD  Datei, in die im Modus "slow" die PID eines Kindprozesses (wie ffmpeg) kommt

Mit --print-to-file after_move:filepath LISTE legt er im Zielordner (-P) eine leere A.mp4 an
und schreibt ihren Pfad in die Liste (wie yt-dlp nach dem Download).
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
if args == ["--version"]:
    out("2099.01.01")
    sys.exit(0)
mode = os.environ.get("FAKE_YTDLP", "fast")
if os.environ.get("FAKE_ARGS"):
    Path(os.environ["FAKE_ARGS"]).write_text(json.dumps(args))

if args == ["-U"]:  # Selbst-Update
    if mode == "error":
        print("ERROR: You installed yt-dlp with pip or using the wheel from PyPi; Use that to update",
              file=sys.stderr)
        sys.exit(1)
    out("Updated yt-dlp to stable@2099.01.01")
    sys.exit(0)

if "-J" in args:  # Info-Abruf; mit -v Protokoll wie yt-dlp nach stderr
    def log(line, pause=0.0):
        if "-v" in args:
            print(line, file=sys.stderr, flush=True)
        time.sleep(pause)
    slow = mode == "slow"  # langsam: zum Beobachten und Abbrechen
    log("[debug] Command-line config: " + json.dumps(args))
    log("[youtube:tab] Extracting URL: " + args[-1])
    if mode == "error":
        print("WARNING: irgendwas\nERROR: [youtube] abc: Video unavailable", file=sys.stderr)
        sys.exit(1)
    if "video" in args[-1]:
        print(json.dumps(VIDEO))
        sys.exit(0)
    log("[download] Downloading playlist: " + PLAYLIST["title"])
    for page in (1, 2, 3):
        log(f"[youtube:tab] PLtest page {page}: Downloading API JSON", 0.4 if slow else 0)
    n = len(PLAYLIST["entries"])
    log(f"[youtube:tab] Playlist {PLAYLIST['title']}: Downloading {n} items of {n}")
    for i in range(1, n + 1):
        log(f"[download] Downloading item {i} of {n}", 0.4 if slow else 0)
    if slow:
        time.sleep(300)
    print(json.dumps(PLAYLIST))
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
if "--print-to-file" in args:
    target = Path(args[args.index("-P") + 1]) / "A.mp4"
    target.write_text("")
    listfile = args[args.index("--print-to-file") + 2].replace("%%", "%")
    with open(listfile, "a", encoding="utf-8") as f:
        f.write(f"{target}\n")
