"""Programme: yt-dlp, deno und ffmpeg prüfen, installieren, aktualisieren.

Installieren: fertige Programmdatei aus den offiziellen GitHub-Releases laden, Prüfsumme
vergleichen, nach config.TOOLS_DIR legen (geht so auch unter Windows, ohne Shell-Skript).
ffmpeg kommt aus den Builds des yt-dlp-Projekts (Windows und Linux, nicht macOS).
Aktualisieren macht yt-dlp bzw. deno selbst (yt-dlp -U, deno upgrade); ffmpeg hat das nicht.
"""
import hashlib
import os
import platform
import re
import shutil
import subprocess
import tarfile
import threading
import urllib.request
import zipfile
from pathlib import Path

from . import config, tasks

GITHUB = "https://github.com"
UA = {"User-Agent": "yt-dlp-gui"}
# files: Programme, die aus dem Archiv geholt werden (sonst nur `name`);
# update: Befehl zum Aktualisieren (None → nur Installieren); version: Schalter für die Version
TOOLS = {
    "ytdlp": {"name": "yt-dlp", "repo": "yt-dlp/yt-dlp", "update": ["-U"], "sums": "SHA2-256SUMS"},
    "deno": {"name": "deno", "repo": "denoland/deno", "update": ["upgrade"], "sums": "{asset}.sha256sum"},
    "ffmpeg": {"name": "ffmpeg", "repo": "yt-dlp/FFmpeg-Builds", "update": None, "sums": "checksums.sha256",
               "files": ["ffmpeg", "ffprobe"], "version": "-version"},
}
tool_cache = {}                  # key → tool_info, damit nicht bei jeder Abfrage `--version` läuft
latest = {}                      # key → neueste Version laut GitHub (check_latest, einmal beim Start)
latest_check = {"running": False}
tool_task = {"state": "idle"}    # Installieren/Aktualisieren, immer nur eins gleichzeitig

VERSION_RE = re.compile(r"\d+(?:\.\d+)+")
FFMPEG_RE = re.compile(r"ffmpeg version n?(\S+)")


def parse_version(out: str) -> str:
    """Versionsnummer aus der Ausgabe von `--version` (yt-dlp: "2026.12.12", deno: "deno 2.9.9 (…)").

    ffmpeg: "ffmpeg version 7.1.2-0+deb13u1 …" → "7.1.2"; die täglichen Builds des yt-dlp-Projekts
    haben keine Nummer ("ffmpeg version N-122103-g1a2b3c4d-20261218") → Datum "2026-12-18".
    """
    if m := FFMPEG_RE.search(out):
        v = m.group(1)
        if num := VERSION_RE.match(v):
            return num.group(0)
        if day := re.search(r"-(\d{4})(\d\d)(\d\d)$", v):
            return "-".join(day.groups())
        return v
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
    return {"ytdlp": config.YTDLP, "deno": config.DENO, "ffmpeg": config.FFMPEG}[key]


def tool_info(key: str) -> dict:
    """Ist das Programm da, wo liegt es, welche Version? Für die Anzeige oben rechts."""
    path = shutil.which(tool_cmd(key))
    if not path:
        return {"found": False, "path": "", "version": ""}
    try:
        r = subprocess.run([path, TOOLS[key].get("version", "--version")], capture_output=True, text=True,
                           errors="replace", timeout=15)
        version = parse_version(r.stdout)
    except (OSError, subprocess.SubprocessError):
        version = ""
    return {"found": True, "path": path, "version": version}


def tools_status(fresh: bool = False) -> dict:
    out = {}
    for key in TOOLS:
        if fresh or key not in tool_cache:
            tool_cache[key] = tool_info(key)
        info = tool_cache[key]
        new = latest.get(key, "")
        out[key] = dict(info, latest=new, update=info["found"] and is_newer(new, info["version"]))
    out.update(checking=latest_check["running"], task=dict(tool_task), dir=str(config.TOOLS_DIR))
    return out


def latest_version(key: str) -> str:
    req = urllib.request.Request(f"{GITHUB}/{TOOLS[key]['repo']}/releases/latest", headers=UA, method="HEAD")
    with urllib.request.urlopen(req, timeout=10) as r:
        return version_from_url(r.geturl())


def check_latest():
    """Holt die neuesten Versionen (einmal beim Start). Offline → einfach keine Update-Anzeige."""
    latest_check["running"] = True
    try:
        for key in (k for k, t in TOOLS.items() if t["update"]):  # ohne Update keine Versionsprüfung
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
    if key == "ffmpeg":
        if system == "Darwin":
            raise ValueError("Für macOS gibt es keinen fertigen Download – bitte von Hand installieren "
                             "(z.B. brew install ffmpeg).")
        os_arch = {"Linux": "linuxarm64" if arm else "linux64", "Windows": "winarm64" if arm else "win64"}[system]
        return f"ffmpeg-master-latest-{os_arch}-gpl." + ("zip" if system == "Windows" else "tar.xz")
    triple = {"Linux": "unknown-linux-gnu", "Windows": "pc-windows-msvc", "Darwin": "apple-darwin"}[system]
    return f"deno-{'aarch64' if arm else 'x86_64'}-{triple}.zip"


def sha_from_sums(sums: str, asset: str) -> str:
    """Prüfsumme für `asset` aus einer Datei mit Zeilen „<sha256>  <dateiname>“ – oder in der
    PowerShell-Form, die deno für Windows nutzt: „Hash : <sha256>“, danach „Path : …\\<dateiname>“."""
    found = ""
    for line in sums.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == asset:
            return parts[0].lower()
        key, _, value = line.partition(":")
        if key.strip() == "Hash":
            found = value.strip().lower()
        elif key.strip() == "Path" and found and value.strip().replace("\\", "/").rsplit("/", 1)[-1] == asset:
            return found
    raise ValueError(f"Keine Prüfsumme für {asset} gefunden.")


def fetch(url: str) -> bytes:
    """Lädt eine kleine Datei (Prüfsummen) in den Speicher."""
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
        return r.read()


def fetch_to(url: str, target: Path, task: dict) -> str:
    """Lädt eine (große) Datei nach `target`, Fortschritt in task["percent"]; gibt die SHA-256 zurück."""
    sha = hashlib.sha256()
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r, \
            open(target, "wb") as f:
        total, done = int(r.headers.get("Content-Length") or 0), 0
        while chunk := r.read(1 << 18):
            f.write(chunk)
            sha.update(chunk)
            done += len(chunk)
            if total:
                task["percent"] = round(100 * done / total, 1)
    return sha.hexdigest()


def put_program(src, name: str):
    """Schreibt ein Programm nach config.TOOLS_DIR: erst komplett als .part, dann umbenennen."""
    target = config.TOOLS_DIR / name
    part = target.with_name(name + ".part")
    with open(part, "wb") as f:
        shutil.copyfileobj(src, f, 1 << 20)
    part.chmod(0o755)
    os.replace(part, target)


def unpack(archive: Path, asset: str, names: list):
    """Holt die Programme `names` aus dem zip bzw. tar.xz, egal in welchem Unterordner sie liegen.
    Geschrieben wird nur unter den festen Namen (Pfade aus dem Archiv werden nie benutzt)."""
    todo = set(names)
    if asset.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for i in z.infolist():
                name = i.filename.rsplit("/", 1)[-1]
                if name in todo and not i.is_dir():
                    with z.open(i) as src:
                        put_program(src, name)
                    todo.discard(name)
    else:
        with tarfile.open(archive, "r:xz") as t:
            for m in t:  # der Reihe nach lesen: tar.xz kann nicht springen
                name = m.name.rsplit("/", 1)[-1]
                if name in todo and m.isfile():
                    with t.extractfile(m) as src:
                        put_program(src, name)
                    todo.discard(name)
    if todo:
        raise ValueError(f"{sorted(todo)[0]} fehlt im Download.")


def install_tool(key: str, task: dict):
    t = TOOLS[key]
    asset = asset_name(key)
    base = f"{GITHUB}/{t['repo']}/releases/latest/download/"
    expect = sha_from_sums(fetch(base + t["sums"].format(asset=asset)).decode(errors="replace"), asset)
    names = [n + config.EXE for n in t.get("files", [t["name"]])]
    config.TOOLS_DIR.mkdir(parents=True, exist_ok=True)
    download = config.TOOLS_DIR / (asset + ".download")
    try:
        if fetch_to(base + asset, download, task) != expect:
            raise ValueError("Download beschädigt (Prüfsumme stimmt nicht), nichts installiert.")
        task["percent"] = None  # Auspacken: ohne Prozentanzeige
        if asset.endswith((".zip", ".tar.xz")):
            unpack(download, asset, names)
        else:
            with open(download, "rb") as src:
                put_program(src, names[0])
    finally:
        download.unlink(missing_ok=True)


def update_tool(key: str):
    path = shutil.which(tool_cmd(key))
    if not path:
        raise ValueError("nicht gefunden.")
    r = subprocess.run([path, *TOOLS[key]["update"]], capture_output=True, text=True,
                       errors="replace", timeout=600)
    if r.returncode != 0:
        raise ValueError(tasks.last_error(r.stderr + "\n" + r.stdout))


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
    info = tool_cache[key] = tool_info(key)
    verb = "installiert" if action == "install" else "aktualisiert"
    tool_task.update(state="done", message=f"{name} {info['version']} {verb}." if info["found"]
                     else f"{name} {verb}, wird aber nicht gefunden – liegt {config.TOOLS_DIR} im PATH?")


def start_tool(key: str, action: str):
    if key not in TOOLS or action not in ("install", "update") or (action == "update" and not TOOLS[key]["update"]):
        raise ValueError("Unbekannte Aktion.")
    with tasks.lock:
        if tool_task["state"] == "running":
            raise ValueError("Es wird schon etwas installiert oder aktualisiert.")
        if tasks.busy():
            raise ValueError("Bitte warten, bis Laden bzw. Download fertig ist.")
        tool_task.clear()
        tool_task.update(state="running", tool=key, action=action, percent=None, message="")
    threading.Thread(target=run_tool, args=(key, action), daemon=True).start()


def check_ready():
    """Vor Laden/Download: yt-dlp muss da sein und darf nicht gerade ersetzt werden."""
    if tool_task["state"] == "running":
        raise ValueError("Ein Programm wird gerade installiert oder aktualisiert – bitte kurz warten.")
    if not shutil.which(config.YTDLP):
        raise ValueError("yt-dlp fehlt – oben rechts auf „Installieren“ klicken.")
