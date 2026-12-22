"""Infos zu einem Link laden: Titel, bei Playlists alle Einträge – mit Fortschrittsanzeige."""
import json
import os
import re
import subprocess
import threading
from collections import deque

from . import config, tasks

MAX_INFOS = 5      # so viele Lade-Aufgaben merken, ältere fertige werden verworfen

PAGE_RE = re.compile(r" page (\d+): Downloading")
ITEM_RE = re.compile(r"^\[download\] Downloading item (\d+) of (\d+|\?)")
ITEMS_RE = re.compile(r": Downloading (\d+) items")


def info_cmd(url: str, cookies: str) -> list:
    """yt-dlp-Befehl zum Laden der Infos. -J schreibt das JSON nach stdout; -v schickt
    trotzdem das Protokoll nach stderr, daraus liest parse_info_line den Fortschritt.
    --encoding utf-8: unter Windows schreibt yt-dlp in eine Pipe sonst in der Codepage.
    --ignore-config: wie beim Download, siehe download.build_cmd."""
    cmd = [config.YTDLP, "--ignore-config", "--flat-playlist", "-J", "-v", "--no-warnings",
           "--encoding", "utf-8"]
    if cookies:
        cmd += ["--cookies-from-browser", cookies]
    return cmd + ["--", url]


def parse_info_line(task: dict, line: str):
    """Liest aus einer stderr-Zeile von `yt-dlp -J -v` den Lade-Fortschritt.

    Ablauf bei einer Playlist: Titel → Seiten der Liste (je ca. 30–100 Einträge) →
    Einträge einzeln durchgehen („item x of y“). Erst ab da ist die Gesamtzahl bekannt.
    """
    if line.startswith("[download] Downloading playlist: "):
        task["title"] = line.split(": ", 1)[1].strip()
    elif m := PAGE_RE.search(line):
        task["page"] = int(m.group(1))
    elif m := ITEM_RE.match(line):
        task["item"] = int(m.group(1))
        if m.group(2) != "?":
            task["total"] = int(m.group(2))
    elif m := ITEMS_RE.search(line):
        task["total"] = int(m.group(1))


def parse_info(data: dict) -> dict:
    """Macht aus dem JSON von `yt-dlp --flat-playlist -J` die Liste fürs Frontend."""
    def thumb(e) -> str:
        # YouTube: kleines Vorschaubild (320x180) direkt über die Video-ID
        vid = e.get("id")
        if vid and "Youtube" in (e.get("ie_key") or e.get("extractor_key") or ""):
            return f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg"
        # Andere Seiten: kleinstes Bild ab 160 px Breite, sonst irgendeins
        thumbs = [t for t in e.get("thumbnails") or [] if t.get("url")]
        good = [t for t in thumbs if (t.get("width") or 0) >= 160]
        if good:
            url = min(good, key=lambda t: t["width"])["url"]
        elif thumbs:
            url = thumbs[-1]["url"]
        else:
            url = e.get("thumbnail") or ""
        return url if url.startswith(("https://", "http://")) else ""

    def entry(i, e):
        return {
            "index": i,
            "title": e.get("title") or "(ohne Titel)",
            "duration": e.get("duration"),
            "channel": e.get("channel") or e.get("uploader") or "",
            "thumb": thumb(e),
        }

    if data.get("_type") == "playlist":
        entries = [entry(i, e) for i, e in enumerate(data.get("entries") or [], 1) if e]
        return {"playlist": True, "title": data.get("title") or "Playlist", "entries": entries}
    return {"playlist": False, "title": data.get("title") or "", "entries": [entry(1, data)]}


def run_info(task: dict, cmd: list):
    """Lädt die Infos im Hintergrund; Fortschritt und Ergebnis landen in `task`."""
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, bufsize=1, encoding="utf-8", errors="replace",
                                start_new_session=hasattr(os, "killpg"))
    except Exception as e:  # noqa: BLE001
        task.update(state="error", error=str(e))
        return
    task["proc"] = proc
    if task.get("cancel"):
        tasks.stop_proc(proc)
    out = []  # stdout (das JSON) parallel lesen, sonst kann die Pipe volllaufen
    reader = threading.Thread(target=lambda: out.append(proc.stdout.read()), daemon=True)
    reader.start()
    tail = deque(maxlen=50)  # letzte Zeilen für die Fehlermeldung
    with proc.stderr:
        for raw in proc.stderr:
            line = raw.rstrip()
            if line and not line.startswith("[debug]"):
                tail.append(line)
                parse_info_line(task, line)
    reader.join()
    proc.stdout.close()
    rc = proc.wait()
    stdout = out[0] if out else ""
    if task.get("cancel"):
        task.update(state="cancelled")
    elif rc != 0 or not stdout.strip():
        task.update(state="error", error=tasks.last_error("\n".join(tail)))
    else:
        try:
            task.update(state="done", result=parse_info(json.loads(stdout)))
        except (ValueError, AttributeError):
            task.update(state="error", error="Antwort von yt-dlp nicht lesbar.")


def start_info(url: str, cookies: str) -> str:
    task = {"state": "running", "title": "", "page": 0, "item": 0, "total": 0}
    tid = tasks.add(tasks.infos, task, MAX_INFOS)
    threading.Thread(target=run_info, args=(task, info_cmd(url, cookies)), daemon=True).start()
    return tid


def info_status(task: dict) -> dict:
    return {k: v for k, v in task.items() if k not in ("proc", "cancel")}
