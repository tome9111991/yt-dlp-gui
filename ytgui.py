#!/usr/bin/env python3
"""Kleine Web-Oberfläche für yt-dlp.

Start:  python3 ~/yt-dlp-gui/ytgui.py
Dann im Browser: http://127.0.0.1:8765  (öffnet sich automatisch)
Beenden: Strg+C im Terminal.

Läuft nur lokal (127.0.0.1), braucht nur Python 3 und yt-dlp (+ ffmpeg für MP3, deno für YouTube).
Fehlen yt-dlp oder deno, kann die Oberfläche sie installieren (und später aktualisieren).

Aufbau:
  ytgui.py           Backend: HTTP-Server, JSON-API, Aufruf von yt-dlp
  static/index.html  Frontend: Seitenstruktur
  static/style.css   Frontend: Aussehen
  static/app.js      Frontend: Logik im Browser
"""
import hashlib
import io
import json
import os
import platform
import re
import shlex
import signal
import shutil
import subprocess
import sys
import threading
import urllib.request
import uuid
import webbrowser
import zipfile
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HOST, PORT = "127.0.0.1", 8765
EXE = ".exe" if os.name == "nt" else ""
# Hierhin installiert die GUI fehlende Programme (Linux/macOS wie üblich ~/.local/bin).
# main() hängt den Ordner an den PATH an, damit yt-dlp ein dort installiertes deno findet.
TOOLS_DIR = (Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "yt-dlp-gui" / "bin"
             if os.name == "nt" else Path.home() / ".local" / "bin")
YTDLP = shutil.which("yt-dlp") or str(TOOLS_DIR / ("yt-dlp" + EXE))
# JS-Laufzeit, die yt-dlp für YouTube braucht; gesucht wie von yt-dlp selbst (über PATH)
DENO = "deno"
DEFAULT_DIR = str(Path.home() / "Downloads" / "yt-dlp")
# Frontend (HTML/CSS/JS) liegt in static/ neben diesem Skript
STATIC_DIR = (Path(__file__).parent / "static").resolve()
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}
# Sonos-Einstellungen (ursprünglich aus ~/.config/yt-dlp/sonos.conf übernommen, Stand 18.12.2026).
# Die GUI benutzt nur diese eingebauten Einstellungen, keine externe Config-Datei.
# Zum Anpassen: einfach hier ändern – gleiches Format wie eine yt-dlp-Config.
SONOS_BUILTIN = r'''
# MP3 mit Sonos-tauglichem Cover und Album-Tags
-x
--audio-format mp3
--audio-quality 0
--embed-metadata
--embed-thumbnail
--convert-thumbnails jpg
# Cover: quadratisch aus der Mitte zuschneiden, 600x600 JPEG
--ppa "ThumbnailsConvertor+FFmpeg_o:-c:v mjpeg -qmin 1 -qscale:v 3 -vf crop=\"'if(gt(ih,iw),iw,ih)':'if(gt(iw,ih),ih,iw)'\",scale=600:600"
# Album = Album falls vorhanden, sonst Videotitel
--parse-metadata "%(album,title)s:%(album)s"
# Albuminterpret = Albuminterpret/Interpret/Kanal
--parse-metadata "%(album_artist,artist,uploader)s:%(album_artist)s"
-o "%(title)s.%(ext)s"
'''


def sonos_args() -> list:
    return shlex.split(SONOS_BUILTIN, comments=True)


jobs = {}
jobs_lock = threading.Lock()
MAX_JOBS = 20      # so viele Jobs merken, ältere fertige werden verworfen
MAX_LOG = 400      # so viele Log-Zeilen pro Job behalten
infos = {}          # Lade-Aufgaben (Playlist-Infos), gleiche Sperre wie jobs
MAX_INFOS = 5
# Zeilen dieser yt-dlp-Nachbearbeitungsschritte → Phase "Verarbeite" statt Prozentanzeige
POSTPROC_TAGS = ("[ExtractAudio]", "[Merger]", "[EmbedThumbnail]", "[Metadata]",
                 "[ThumbnailsConvertor]", "[VideoConvertor]", "[VideoRemuxer]", "[Fixup")

FORMATS = {
    # Sonos: Einstellungen aus SONOS_BUILTIN (siehe sonos_args); -o/-P der GUI haben Vorrang
    "sonos": None,
    "video_best": ["-t", "mp4"],
    "video_1080": ["-t", "mp4", "-f", "bv*[height<=1080]+ba/b[height<=1080]/b"],
    "video_720": ["-t", "mp4", "-f", "bv*[height<=720]+ba/b[height<=720]/b"],
    "audio_mp3": ["-t", "mp3", "--embed-metadata", "--embed-thumbnail"],
    "audio_orig": ["-f", "ba/b", "-x", "--embed-metadata"],
}
COOKIE_BROWSERS = {"", "firefox", "chrome", "chromium", "brave", "edge", "opera", "vivaldi"}


def last_error(stderr: str) -> str:
    lines = [l for l in stderr.strip().splitlines() if l.strip()]
    errs = [l for l in lines if "ERROR" in l]
    return (errs or lines or ["Unbekannter Fehler von yt-dlp"])[-1]


# ---------- Programme: yt-dlp und deno prüfen, installieren, aktualisieren ----------
# Installieren: fertige Programmdatei aus den offiziellen GitHub-Releases laden, Prüfsumme
# vergleichen, nach TOOLS_DIR legen (geht so auch unter Windows, ohne Shell-Skript).
# Aktualisieren macht jedes Programm selbst (yt-dlp -U, deno upgrade).
GITHUB = "https://github.com"
UA = {"User-Agent": "yt-dlp-gui"}
TOOLS = {
    "ytdlp": {"name": "yt-dlp", "repo": "yt-dlp/yt-dlp", "update": ["-U"], "sums": "SHA2-256SUMS"},
    "deno": {"name": "deno", "repo": "denoland/deno", "update": ["upgrade"], "sums": "{asset}.sha256sum"},
}
tool_cache = {}                  # key → tool_info, damit nicht bei jeder Abfrage `--version` läuft
latest = {}                      # key → neueste Version laut GitHub (check_latest, einmal beim Start)
latest_check = {"running": False}
tool_task = {"state": "idle"}    # Installieren/Aktualisieren, immer nur eins gleichzeitig

VERSION_RE = re.compile(r"\d+(?:\.\d+)+")


def parse_version(out: str) -> str:
    """Versionsnummer aus der Ausgabe von `--version` (yt-dlp: "2026.12.12", deno: "deno 2.9.9 (…)")."""
    m = VERSION_RE.search(out)
    return m.group(0) if m else ""


def version_from_url(url: str) -> str:
    """GitHub leitet …/releases/latest auf …/releases/tag/<version> um (deno mit „v“ davor)."""
    return parse_version(url.rstrip("/").rsplit("/", 1)[-1])


def is_newer(new: str, old: str) -> bool:
    try:
        return bool(new and old) and tuple(map(int, new.split("."))) > tuple(map(int, old.split(".")))
    except ValueError:
        return False


def tool_cmd(key: str) -> str:
    return {"ytdlp": YTDLP, "deno": DENO}[key]


def tool_info(cmd: str) -> dict:
    """Ist das Programm da, wo liegt es, welche Version? Für die Anzeige oben rechts."""
    path = shutil.which(cmd)
    if not path:
        return {"found": False, "path": "", "version": ""}
    try:
        r = subprocess.run([path, "--version"], capture_output=True, text=True,
                           errors="replace", timeout=15)
        version = parse_version(r.stdout)
    except (OSError, subprocess.SubprocessError):
        version = ""
    return {"found": True, "path": path, "version": version}


def tools_status(fresh: bool = False) -> dict:
    out = {}
    for key in TOOLS:
        if fresh or key not in tool_cache:
            tool_cache[key] = tool_info(tool_cmd(key))
        info = tool_cache[key]
        new = latest.get(key, "")
        out[key] = dict(info, latest=new, update=info["found"] and is_newer(new, info["version"]))
    out.update(checking=latest_check["running"], task=dict(tool_task), dir=str(TOOLS_DIR))
    return out


def latest_version(key: str) -> str:
    req = urllib.request.Request(f"{GITHUB}/{TOOLS[key]['repo']}/releases/latest", headers=UA, method="HEAD")
    with urllib.request.urlopen(req, timeout=10) as r:
        return version_from_url(r.geturl())


def check_latest():
    """Holt die neuesten Versionen (einmal beim Start). Offline → einfach keine Update-Anzeige."""
    latest_check["running"] = True
    try:
        for key in TOOLS:
            try:
                latest[key] = latest_version(key)
            except (OSError, ValueError):
                pass
    finally:
        latest_check["running"] = False


def asset_name(key: str, system: str = "", machine: str = "") -> str:
    """Name der fertigen Programmdatei im GitHub-Release für dieses System."""
    system = system or platform.system()
    m = (machine or platform.machine()).lower()
    if m not in ("x86_64", "amd64", "aarch64", "arm64") or system not in ("Linux", "Windows", "Darwin"):
        raise ValueError(f"Für {system}/{m} gibt es keinen fertigen Download – bitte von Hand installieren.")
    arm = m in ("aarch64", "arm64")
    if key == "ytdlp":
        return {"Linux": "yt-dlp_linux_aarch64" if arm else "yt-dlp_linux",
                "Windows": "yt-dlp_arm64.exe" if arm else "yt-dlp.exe",
                "Darwin": "yt-dlp_macos"}[system]
    triple = {"Linux": "unknown-linux-gnu", "Windows": "pc-windows-msvc", "Darwin": "apple-darwin"}[system]
    return f"deno-{'aarch64' if arm else 'x86_64'}-{triple}.zip"


def sha_from_sums(sums: str, asset: str) -> str:
    """Prüfsumme für `asset` aus einer Datei mit Zeilen „<sha256>  <dateiname>“."""
    for line in sums.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == asset:
            return parts[0].lower()
    raise ValueError(f"Keine Prüfsumme für {asset} gefunden.")


def fetch(url: str, task: dict = None) -> bytes:
    """Lädt eine Datei; mit `task` steht der Fortschritt in task["percent"]."""
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
        total = int(r.headers.get("Content-Length") or 0)
        buf = bytearray()
        while chunk := r.read(1 << 18):
            buf += chunk
            if task is not None and total:
                task["percent"] = round(100 * len(buf) / total, 1)
    return bytes(buf)


def install_tool(key: str, task: dict) -> Path:
    t = TOOLS[key]
    asset = asset_name(key)
    base = f"{GITHUB}/{t['repo']}/releases/latest/download/"
    expect = sha_from_sums(fetch(base + t["sums"].format(asset=asset)).decode(errors="replace"), asset)
    data = fetch(base + asset, task)
    if hashlib.sha256(data).hexdigest() != expect:
        raise ValueError("Download beschädigt (Prüfsumme stimmt nicht), nichts installiert.")
    name = t["name"] + EXE
    if asset.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            try:
                data = z.read(name)
            except KeyError:
                raise ValueError(f"{name} fehlt im Download.") from None
    TOOLS_DIR.mkdir(parents=True, exist_ok=True)
    target = TOOLS_DIR / name
    part = target.with_name(name + ".part")  # erst komplett schreiben, dann umbenennen
    part.write_bytes(data)
    part.chmod(0o755)
    os.replace(part, target)
    return target


def update_tool(key: str):
    path = shutil.which(tool_cmd(key))
    if not path:
        raise ValueError("nicht gefunden.")
    r = subprocess.run([path, *TOOLS[key]["update"]], capture_output=True, text=True,
                       errors="replace", timeout=600)
    if r.returncode != 0:
        raise ValueError(last_error(r.stderr + "\n" + r.stdout))


def run_tool(key: str, action: str):
    name = TOOLS[key]["name"]
    try:
        if action == "install":
            install_tool(key, tool_task)
        else:
            update_tool(key)
    except Exception as e:  # noqa: BLE001 – jeder Fehler soll als Meldung ankommen
        tool_task.update(state="error", message=f"{name}: {e}")
        return
    info = tool_cache[key] = tool_info(tool_cmd(key))
    verb = "installiert" if action == "install" else "aktualisiert"
    tool_task.update(state="done", message=f"{name} {info['version']} {verb}." if info["found"]
                     else f"{name} {verb}, wird aber nicht gefunden – liegt {TOOLS_DIR} im PATH?")


def start_tool(key: str, action: str):
    if key not in TOOLS or action not in ("install", "update"):
        raise ValueError("Unbekannte Aktion.")
    with jobs_lock:
        if tool_task["state"] == "running":
            raise ValueError("Es wird schon etwas installiert oder aktualisiert.")
        if any(j["state"] == "running" for j in list(jobs.values()) + list(infos.values())):
            raise ValueError("Bitte warten, bis Laden bzw. Download fertig ist.")
        tool_task.clear()
        tool_task.update(state="running", tool=key, action=action, percent=None, message="")
    threading.Thread(target=run_tool, args=(key, action), daemon=True).start()


def check_ready():
    """Vor Laden/Download: yt-dlp muss da sein und darf nicht gerade ersetzt werden."""
    if tool_task["state"] == "running":
        raise ValueError("yt-dlp bzw. deno wird gerade installiert oder aktualisiert – bitte kurz warten.")
    if not shutil.which(YTDLP):
        raise ValueError("yt-dlp fehlt – oben rechts auf „Installieren“ klicken.")


def info_cmd(url: str, cookies: str) -> list:
    """yt-dlp-Befehl zum Laden der Infos. -J schreibt das JSON nach stdout; -v schickt
    trotzdem das Protokoll nach stderr, daraus liest parse_info_line den Fortschritt."""
    cmd = [YTDLP, "--flat-playlist", "-J", "-v", "--no-warnings"]
    if cookies:
        cmd += ["--cookies-from-browser", cookies]
    return cmd + ["--", url]


PAGE_RE = re.compile(r" page (\d+): Downloading")
ITEM_RE = re.compile(r"^\[download\] Downloading item (\d+) of (\d+|\?)")
ITEMS_RE = re.compile(r": Downloading (\d+) items")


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
                                text=True, bufsize=1, errors="replace",
                                start_new_session=hasattr(os, "killpg"))
    except Exception as e:  # noqa: BLE001
        task.update(state="error", error=str(e))
        return
    task["proc"] = proc
    if task.get("cancel"):
        stop_proc(proc)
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
        task.update(state="error", error=last_error("\n".join(tail)))
    else:
        try:
            task.update(state="done", result=parse_info(json.loads(stdout)))
        except (ValueError, AttributeError):
            task.update(state="error", error="Antwort von yt-dlp nicht lesbar.")


def start_info(url: str, cookies: str) -> str:
    tid = uuid.uuid4().hex[:10]
    task = {"state": "running", "title": "", "page": 0, "item": 0, "total": 0}
    with jobs_lock:
        done = [k for k, t in infos.items() if t["state"] != "running"]
        for k in done[:max(0, len(infos) + 1 - MAX_INFOS)]:
            del infos[k]
        infos[tid] = task
    threading.Thread(target=run_info, args=(task, info_cmd(url, cookies)), daemon=True).start()
    return tid


def info_status(task: dict) -> dict:
    return {k: v for k, v in task.items() if k not in ("proc", "cancel")}


def output_dir(o: dict) -> Path:
    return Path(o.get("outdir") or DEFAULT_DIR).expanduser()


def list_dirs(path: str) -> dict:
    """Unterordner von `path` für die Ordnerauswahl (nur lesen, ohne Nebeneffekte).

    Gibt es `path` (noch) nicht, wird der nächste vorhandene übergeordnete Ordner gezeigt
    (`path` im Ergebnis); `wanted` ist dann der gewünschte, noch fehlende Ordner.
    Versteckte Ordner (mit Punkt) werden ausgelassen.
    """
    wanted = p = Path(os.path.abspath(Path(path or DEFAULT_DIR).expanduser()))
    while not p.is_dir() and p != p.parent:
        p = p.parent
    try:
        dirs = sorted((c.name for c in p.iterdir()
                       if not c.name.startswith(".") and c.is_dir()), key=str.casefold)
    except OSError:
        raise ValueError(f"Kein Zugriff auf {p}") from None
    return {"path": str(p), "wanted": str(wanted), "parent": str(p.parent) if p != p.parent else None,
            "home": str(Path.home()), "dirs": dirs}


def new_dir_path(parent: str, name: str) -> Path:
    """Prüft den Namen für „Neuer Ordner“ und gibt den vollen Pfad zurück (legt nichts an)."""
    name = (name or "").strip()
    if not name:
        raise ValueError("Bitte einen Namen eingeben.")
    if name in (".", "..") or "/" in name or os.sep in name or "\0" in name:
        raise ValueError("Ungültiger Ordnername.")
    p = Path(parent or "").expanduser()
    if not p.is_absolute() or not p.is_dir():
        raise ValueError("Übergeordneter Ordner nicht gefunden.")
    return p / name


def build_cmd(o: dict) -> list:
    """Baut den yt-dlp-Befehl aus den Optionen des Frontends (ohne Nebeneffekte)."""
    url = (o.get("url") or "").strip()
    if not url:
        raise ValueError("Kein Link.")
    key = o.get("format") if o.get("format") in FORMATS else "sonos"
    fmt = sonos_args() if key == "sonos" else FORMATS[key]
    outdir = output_dir(o)

    cmd = [YTDLP, "--newline", "--color", "never", "-i",
           "--progress-template", "download:[prog]%(progress._percent_str)s",
           "-P", str(outdir)]
    cmd += fmt

    if o.get("playlist"):
        if o.get("folder", True):
            cmd += ["-o", "%(playlist_title)s/%(playlist_index)03d - %(title)s.%(ext)s"]
        else:
            cmd += ["-o", "%(title)s.%(ext)s"]
        try:
            indices = sorted({int(i) for i in o.get("indices") or []})
        except (TypeError, ValueError):
            raise ValueError("Ungültige Auswahl.") from None
        if not indices:
            raise ValueError("Keine Videos ausgewählt.")
        if indices[0] < 1:
            raise ValueError("Ungültige Auswahl.")
        cmd += ["--yes-playlist", "-I", ",".join(map(str, indices))]
    else:
        cmd += ["--no-playlist", "-o", "%(title)s.%(ext)s"]

    if o.get("archive"):
        cmd += ["--download-archive", str(outdir / "archiv.txt")]
    cookies = o.get("cookies") or ""
    if cookies:
        cmd += ["--cookies-from-browser", cookies]
    cmd += ["--", url]
    return cmd


def parse_line(job: dict, line: str) -> bool:
    """Wertet eine Ausgabezeile von yt-dlp aus. Gibt False zurück, wenn sie nicht ins Log soll."""
    if line.startswith("[prog]"):
        try:
            job["percent"] = float(line[6:].strip().rstrip("%"))
            job["phase"] = "download"
        except ValueError:
            pass
        return False
    if line.startswith("[download] Downloading item "):
        parts = line.split()
        try:
            job["item"], job["total"] = int(parts[3]), int(parts[5])
            job["percent"] = 0.0
        except (IndexError, ValueError):
            pass
    elif "has already been recorded in the archive" in line:
        job["skipped"] = job.get("skipped", 0) + 1
    elif line.startswith("ERROR"):
        job["errors"] = job.get("errors", 0) + 1
    if line.startswith(POSTPROC_TAGS):
        job["phase"] = "post"
    elif line.startswith("[download]"):  # Cover-Konvertierung läuft schon vor dem Download
        job["phase"] = "download"
    if "] Destination: " in line:  # Download-Ziel oder Ergebnis der Konvertierung
        job["current"] = Path(line.split("] Destination: ", 1)[1]).name
    return True


def stop_proc(proc: subprocess.Popen):
    """Beendet yt-dlp samt Unterprozessen (z.B. ffmpeg)."""
    try:
        if hasattr(os, "killpg"):
            os.killpg(proc.pid, signal.SIGTERM)
        else:
            proc.terminate()
    except (ProcessLookupError, PermissionError):
        pass


def stop_all():
    """Beendet alle laufenden Downloads und Lade-Aufgaben (eigene Prozessgruppen)."""
    for job in list(jobs.values()) + list(infos.values()):
        if job["state"] == "running":
            job["cancel"] = True
            if job.get("proc"):
                stop_proc(job["proc"])


def run_job(job: dict, cmd: list):
    try:
        # Eigene Prozessgruppe, damit Abbrechen auch ffmpeg erwischt
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, bufsize=1, errors="replace",
                                start_new_session=hasattr(os, "killpg"))
    except Exception as e:  # noqa: BLE001
        job.update(state="error", message=str(e))
        return
    job["proc"] = proc
    if job.get("cancel"):  # Abbrechen kam, bevor der Prozess lief
        stop_proc(proc)
    with proc.stdout:  # Pipe am Ende schließen
        for raw in proc.stdout:
            line = raw.rstrip()
            if line and parse_line(job, line):
                job["log"].append(line)
                job["nlog"] += 1
                if len(job["log"]) > MAX_LOG:
                    del job["log"][:100]
    rc = proc.wait()
    if job.get("cancel"):
        job.update(state="cancelled", message="Abgebrochen.")
    elif rc == 0:
        job.update(state="done", message="Fertig!", percent=100.0)
    else:
        job.update(state="error",
                   message=f"Fertig, aber {job.get('errors', 0) or 'einige'} Fehler – siehe Log.")


def start_job(cmd: list) -> str:
    jid = uuid.uuid4().hex[:10]
    job = {"state": "running", "phase": "download", "percent": 0.0, "item": 0, "total": 0,
           "current": "", "log": ["$ " + shlex.join(cmd)], "nlog": 1, "message": ""}
    with jobs_lock:
        # Alte, fertige Jobs verwerfen (dict behält die Reihenfolge → älteste zuerst)
        done = [k for k, j in jobs.items() if j["state"] != "running"]
        for k in done[:max(0, len(jobs) + 1 - MAX_JOBS)]:
            del jobs[k]
        jobs[jid] = job
    threading.Thread(target=run_job, args=(job, cmd), daemon=True).start()
    return jid


def job_status(job: dict, since: int = 0) -> dict:
    """Status für das Frontend; vom Log nur die Zeilen ab Nummer `since`."""
    st = {k: v for k, v in job.items() if k not in ("proc", "log")}
    first = job["nlog"] - len(job["log"])  # Nummer der ältesten noch gespeicherten Zeile
    st["log_full"] = since < first          # Frontend muss sein Log ersetzen statt anhängen
    st["log"] = job["log"][max(0, since - first):]
    return st


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send_json(self, obj, code=200):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def check_host(self) -> bool:
        # Nur Aufrufe über 127.0.0.1/localhost zulassen (Schutz gegen DNS-Rebinding).
        ok = self.headers.get("Host") in (None, f"{HOST}:{PORT}", f"localhost:{PORT}")
        if not ok:
            self.send_json({"error": "forbidden"}, 403)
        return ok

    def check_origin(self) -> bool:
        # Nur Anfragen von dieser Seite selbst zulassen (Schutz gegen fremde Webseiten).
        origin = self.headers.get("Origin")
        ok = origin in (None, f"http://{HOST}:{PORT}", f"http://localhost:{PORT}")
        if not ok:
            self.send_json({"error": "forbidden"}, 403)
        return ok

    def send_static(self, name: str):
        # Nur Dateien direkt aus static/ ausliefern (kein Zugriff außerhalb).
        f = (STATIC_DIR / name).resolve()
        ctype = CONTENT_TYPES.get(f.suffix)
        if f.parent != STATIC_DIR or not ctype or not f.is_file():
            return self.send_json({"error": "not found"}, 404)
        data = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self.check_host():
            return
        u = urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/api/job":
            job = jobs.get(q.get("id", ""))
            if not job:
                return self.send_json({"error": "Job unbekannt (Server neu gestartet?)"}, 404)
            try:
                since = int(q.get("since", 0))
            except ValueError:
                since = 0
            self.send_json(job_status(job, since))
        elif u.path == "/api/info":
            task = infos.get(q.get("id", ""))
            if not task:
                return self.send_json({"error": "Laden unbekannt (Server neu gestartet?)"}, 404)
            self.send_json(info_status(task))
        elif u.path == "/api/active":
            running = [jid for jid, j in jobs.items() if j["state"] == "running"]
            self.send_json({"job": running[-1] if running else None})
        elif u.path == "/api/config":
            self.send_json({"default_dir": DEFAULT_DIR})
        elif u.path == "/api/tools":
            self.send_json(tools_status(fresh=q.get("fresh") == "1"))
        else:
            self.send_static(u.path.lstrip("/") or "index.html")

    def do_POST(self):
        if not (self.check_host() and self.check_origin()):
            return
        try:
            b = self.body()
            if self.path == "/api/info":
                url = (b.get("url") or "").strip()
                if not url:
                    raise ValueError("Bitte einen Link eingeben.")
                cookies = b.get("cookies") or ""
                if cookies not in COOKIE_BROWSERS:
                    raise ValueError("Unbekannter Browser.")
                check_ready()
                self.send_json({"task": start_info(url, cookies)})
            elif self.path == "/api/info/cancel":
                task = infos.get(b.get("task"))
                if task and task["state"] == "running":
                    task["cancel"] = True
                    if task.get("proc"):
                        stop_proc(task["proc"])
                self.send_json({"ok": True})
            elif self.path == "/api/dirs":
                self.send_json(list_dirs(b.get("path") or ""))
            elif self.path == "/api/mkdir":
                p = new_dir_path(b.get("parent"), b.get("name"))
                try:
                    p.mkdir()
                except FileExistsError:
                    raise ValueError(f"„{p.name}“ gibt es schon.") from None
                except OSError as e:
                    raise ValueError(f"Ordner konnte nicht angelegt werden: {e.strerror}") from None
                self.send_json(list_dirs(str(p.parent)))  # im aktuellen Ordner bleiben
            elif self.path == "/api/download":
                if (b.get("cookies") or "") not in COOKIE_BROWSERS:
                    raise ValueError("Unbekannter Browser.")
                cmd = build_cmd(b)
                check_ready()
                output_dir(b).mkdir(parents=True, exist_ok=True)
                self.send_json({"job": start_job(cmd)})
            elif self.path == "/api/tools/run":
                start_tool(b.get("tool"), b.get("action"))
                self.send_json({"ok": True})
            elif self.path == "/api/cancel":
                job = jobs.get(b.get("job"))
                if job and job["state"] == "running":
                    job["cancel"] = True
                    if job.get("proc"):
                        stop_proc(job["proc"])
                self.send_json({"ok": True})
            else:
                self.send_json({"error": "not found"}, 404)
        except Exception as e:  # noqa: BLE001
            self.send_json({"error": str(e)}, 400)


def main():
    # Von der GUI installierte Programme sollen gefunden werden (auch von yt-dlp selbst: deno)
    path = os.environ.get("PATH", "")
    if str(TOOLS_DIR) not in path.split(os.pathsep):
        os.environ["PATH"] = path + os.pathsep + str(TOOLS_DIR) if path else str(TOOLS_DIR)
    if not shutil.which(YTDLP):
        print("Hinweis: yt-dlp nicht gefunden – in der Oberfläche oben rechts auf „Installieren“ klicken.")
    if not (STATIC_DIR / "index.html").is_file():
        sys.exit(f"Frontend fehlt: {STATIC_DIR}/index.html nicht gefunden.")
    # Strg+C ausdrücklich aktivieren: Beim Start per Doppelklick ("Im Terminal ausführen")
    # erbt Python u.U. ein ignoriertes SIGINT und reagiert sonst gar nicht auf Strg+C.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    # Terminalfenster schließen (SIGHUP) oder kill (SIGTERM) wie Strg+C behandeln,
    # damit laufende Downloads ebenfalls beendet werden.
    for sig in ("SIGHUP", "SIGTERM"):
        if hasattr(signal, sig):
            signal.signal(getattr(signal, sig), signal.default_int_handler)
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    latest_check["running"] = True  # schon vor dem Thread, damit die Seite auf das Ergebnis wartet
    threading.Thread(target=check_latest, daemon=True).start()
    url = f"http://{HOST}:{PORT}"
    print(f"yt-dlp GUI läuft auf {url}  (Beenden mit Strg+C)")
    if "--no-browser" not in sys.argv:
        t = threading.Timer(0.6, lambda: webbrowser.open(url))
        t.daemon = True  # Browserstart soll das Beenden nicht aufhalten
        t.start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        stop_all()
        print("\nBeendet.")


if __name__ == "__main__":
    main()
