"""Screenshots für die README: Oberfläche mit einer erfundenen Demo-Playlist, hell und dunkel.

    python3 tests/make_screenshots.py     # schreibt docs/screenshot-hell.png und -dunkel.png

Braucht Firefox. Lädt nichts aus dem Internet: yt-dlp, deno und ffmpeg sind kleine Fake-Skripte,
die Vorschaubilder kommen von einem lokalen Mini-Server.
"""
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import ROOT, Server, config, tools  # noqa: E402
from marionette import Firefox  # noqa: E402

OUT = ROOT / "docs"

# (Titel, Länge in s) – alles erfunden
ENTRIES = [
    ("Regen am Fenster", 192), ("Kaffee um Mitternacht", 168), ("Morgentau (Live im Studio)", 245),
    ("Stadtlichter", 217), ("Langer Atem – 2 Stunden Mix", 7215), ("Bahnhof im Nebel", 179),
]
HUES = [210, 25, 160, 280, 340, 190]

# Fake-yt-dlp: Playlist-JSON bzw. Download, der bei Video 3 von 4 mit 64 % stehen bleibt
FAKE = """#!/usr/bin/env python3
import json, sys, time
args = sys.argv[1:]
if args == ["--version"]:
    print("2026.12.12"); sys.exit(0)
if "-J" in args:
    print(json.dumps(PLAYLIST)); sys.exit(0)
d = "/home/anna/Musik/Lo-Fi für den Feierabend/"
for i, name in ((1, "001 - Regen am Fenster"), (2, "002 - Kaffee um Mitternacht"), (3, "004 - Stadtlichter")):
    print(f"[download] Downloading item {i} of 4")
    print(f"[download] Destination: {d}{name}.webm")
    print("[prog] 64.0%" if i == 3 else "[prog] 100.0%")
    if i < 3:
        print(f"[ExtractAudio] Destination: {d}{name}.mp3")
    sys.stdout.flush()
time.sleep(300)
"""


def svg(hue: int) -> bytes:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="320" height="180">'
            f'<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
            f'<stop offset="0" stop-color="hsl({hue},55%,62%)"/>'
            f'<stop offset="1" stop-color="hsl({hue + 40},50%,32%)"/></linearGradient></defs>'
            f'<rect width="320" height="180" fill="url(#g)"/>'
            f'<circle cx="230" cy="70" r="34" fill="hsl({hue + 20},70%,85%)" opacity=".55"/></svg>').encode()


class Thumbs(BaseHTTPRequestHandler):
    def do_GET(self):
        n = int(self.path.strip("/").split(".")[0]) % len(HUES)
        self.send_response(200)
        self.send_header("Content-Type", "image/svg+xml")
        self.end_headers()
        self.wfile.write(svg(HUES[n]))

    def log_message(self, *a):
        pass


def script(path: Path, body: str):
    path.write_text(body)
    path.chmod(0o755)


def dark(ff: Firefox, on: bool):
    """Hell/dunkel über die Firefox-Einstellung (0 = dunkel, 1 = hell)."""
    ff.cmd("Marionette:SetContext", {"value": "chrome"})
    ff.cmd("WebDriver:ExecuteScript", {"script": "Services.prefs.setIntPref("
           f"'layout.css.prefers-color-scheme.content-override', {0 if on else 1})", "args": []})
    ff.cmd("Marionette:SetContext", {"value": "content"})


def main():
    thumbs = ThreadingHTTPServer(("127.0.0.1", 0), Thumbs)
    threading.Thread(target=thumbs.serve_forever, daemon=True).start()
    tport = thumbs.server_address[1]
    playlist = {"_type": "playlist", "title": "Lo-Fi für den Feierabend", "entries": [
        {"id": f"v{i}", "title": t, "duration": d, "channel": "Nachtfalter Beats",
         "thumbnails": [{"url": f"http://127.0.0.1:{tport}/{i}.svg", "width": 320}]}
        for i, (t, d) in enumerate(ENTRIES)]}

    s = Server()
    tmp = Path(s.tmp.name)
    script(tmp / "yt-dlp", FAKE.replace("PLAYLIST", repr(playlist)))
    config.YTDLP = str(tmp / "yt-dlp")
    config.TOOLS_DIR.mkdir()
    script(Path(config.DENO), "#!/bin/sh\necho 'deno 2.6.1 (stable, release, x86_64-unknown-linux-gnu)'\n")
    script(Path(config.FFMPEG), "#!/bin/sh\necho 'ffmpeg version 7.1.1 Copyright (c) 2000-2025'\n")
    tools.tool_cache.clear()

    OUT.mkdir(exist_ok=True)
    os.environ["MOZ_REMOTE_ALLOW_SYSTEM_ACCESS"] = "1"  # für dark(): Einstellung im Chrome-Kontext
    ff = Firefox()
    try:
        ff.cmd("WebDriver:SetWindowRect", {"width": 920, "height": 900})
        ff.go(s.base)
        ff.js("$('url').value = 'https://www.youtube.com/playlist?list=PLlofi-feierabend'; "
              "$('maxdur').value = '30'; $('words').value = 'live'; $('load').click()")
        ff.wait("info && $('tbody').children.length === 6")
        ff.js("$('format').value = 'sonos'; $('go').click()")
        ff.wait("$('pitem').textContent.includes('3 von 4') && $('pbar').style.width.startsWith('64')")
        ff.js("$('outdir').value = '/home/anna/Musik'; $('url').blur()")
        for name, on in (("hell", False), ("dunkel", True)):
            dark(ff, on)
            time.sleep(1)  # Fortschrittsbalken und Farbwechsel sind animiert
            ff.screenshot(OUT / f"screenshot-{name}.png")
            print("geschrieben:", OUT / f"screenshot-{name}.png")
    finally:
        ff.close()
        s.stop()
        thumbs.shutdown()


if __name__ == "__main__":
    main()
