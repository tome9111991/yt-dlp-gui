"""Download: yt-dlp-Befehl aus den Optionen bauen, im Hintergrund ausführen, Ausgabe auswerten."""
import os
import shlex
import subprocess
import threading
from pathlib import Path

from . import config, tasks
from .folders import output_dir

MAX_JOBS = 20      # so viele Jobs merken, ältere fertige werden verworfen
MAX_LOG = 400      # so viele Log-Zeilen pro Job behalten
# Zeilen dieser yt-dlp-Nachbearbeitungsschritte → Phase "Verarbeite" statt Prozentanzeige
POSTPROC_TAGS = ("[ExtractAudio]", "[Merger]", "[EmbedThumbnail]", "[Metadata]",
                 "[ThumbnailsConvertor]", "[VideoConvertor]", "[VideoRemuxer]", "[Fixup")


def sonos_args() -> list:
    return shlex.split(config.SONOS_BUILTIN, comments=True)


def build_cmd(o: dict) -> list:
    """Baut den yt-dlp-Befehl aus den Optionen des Frontends (ohne Nebeneffekte)."""
    url = (o.get("url") or "").strip()
    if not url:
        raise ValueError("Kein Link.")
    key = o.get("format") if o.get("format") in config.FORMATS else "sonos"
    fmt = sonos_args() if key == "sonos" else config.FORMATS[key]
    outdir = output_dir(o)

    # --encoding utf-8: unter Windows schreibt yt-dlp in eine Pipe sonst in der Codepage (Umlaute kaputt)
    cmd = [config.YTDLP, "--newline", "--color", "never", "--encoding", "utf-8", "-i",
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


def run_job(job: dict, cmd: list):
    try:
        # Eigene Prozessgruppe, damit Abbrechen auch ffmpeg erwischt
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, bufsize=1, encoding="utf-8", errors="replace",
                                start_new_session=hasattr(os, "killpg"))
    except Exception as e:  # noqa: BLE001
        job.update(state="error", message=str(e))
        return
    job["proc"] = proc
    if job.get("cancel"):  # Abbrechen kam, bevor der Prozess lief
        tasks.stop_proc(proc)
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
    job = {"state": "running", "phase": "download", "percent": 0.0, "item": 0, "total": 0,
           "current": "", "log": ["$ " + shlex.join(cmd)], "nlog": 1, "message": ""}
    jid = tasks.add(tasks.jobs, job, MAX_JOBS)
    threading.Thread(target=run_job, args=(job, cmd), daemon=True).start()
    return jid


def job_status(job: dict, since: int = 0) -> dict:
    """Status für das Frontend; vom Log nur die Zeilen ab Nummer `since`."""
    st = {k: v for k, v in job.items() if k not in ("proc", "log")}
    first = job["nlog"] - len(job["log"])  # Nummer der ältesten noch gespeicherten Zeile
    st["log_full"] = since < first          # Frontend muss sein Log ersetzen statt anhängen
    st["log"] = job["log"][max(0, since - first):]
    return st
