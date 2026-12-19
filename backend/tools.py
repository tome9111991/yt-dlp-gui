"""Programme: yt-dlp und deno prüfen, installieren, aktualisieren.

Installieren: fertige Programmdatei aus den offiziellen GitHub-Releases laden, Prüfsumme
vergleichen, nach config.TOOLS_DIR legen (geht so auch unter Windows, ohne Shell-Skript).
Aktualisieren macht jedes Programm selbst (yt-dlp -U, deno upgrade).
"""
import hashlib
import io
import os
import platform
import re
import shutil
import subprocess
import threading
import urllib.request
import zipfile
from pathlib import Path

from . import config, tasks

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
    return {"ytdlp": config.YTDLP, "deno": config.DENO}[key]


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
    name = t["name"] + config.EXE
    if asset.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            try:
                data = z.read(name)
            except KeyError:
                raise ValueError(f"{name} fehlt im Download.") from None
    config.TOOLS_DIR.mkdir(parents=True, exist_ok=True)
    target = config.TOOLS_DIR / name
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
    info = tool_cache[key] = tool_info(tool_cmd(key))
    verb = "installiert" if action == "install" else "aktualisiert"
    tool_task.update(state="done", message=f"{name} {info['version']} {verb}." if info["found"]
                     else f"{name} {verb}, wird aber nicht gefunden – liegt {config.TOOLS_DIR} im PATH?")


def start_tool(key: str, action: str):
    if key not in TOOLS or action not in ("install", "update"):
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
        raise ValueError("yt-dlp bzw. deno wird gerade installiert oder aktualisiert – bitte kurz warten.")
    if not shutil.which(config.YTDLP):
        raise ValueError("yt-dlp fehlt – oben rechts auf „Installieren“ klicken.")
