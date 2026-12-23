"""Download: yt-dlp-Befehl aus den Optionen bauen, im Hintergrund ausführen, Ausgabe auswerten."""
import json
import os
import re
import shlex
import subprocess
import tempfile
import threading
from contextlib import suppress
from pathlib import Path

from . import config, tasks
from .folders import output_dir

MAX_JOBS = 20      # so viele Jobs merken, ältere fertige werden verworfen
MAX_LOG = 400      # so viele Log-Zeilen pro Job behalten
# Zeilen dieser yt-dlp-Nachbearbeitungsschritte → Phase "Verarbeite" statt Prozentanzeige
POSTPROC_TAGS = ("[ExtractAudio]", "[Merger]", "[EmbedThumbnail]", "[Metadata]",
                 "[ThumbnailsConvertor]", "[VideoConvertor]", "[VideoRemuxer]", "[Fixup")
# Dateinamen: Titel auf 150 Bytes gekürzt (B), sonst „File name too long“ (erlaubt sind meist 255, yt-dlp und
# convert_file hängen noch Endungen an). Mit ID, sonst fehlt bei gleichem Titel das zweite Video.
NAME_SINGLE = "%(title).150B [%(id).40B].%(ext)s"
NAME_IN_FOLDER = "%(playlist_title).150B/%(playlist_index)03d - %(title).150B.%(ext)s"
CONVERT_TAG = "[Umwandeln]"          # Log-Zeilen beim Umwandeln für WhatsApp/Handy
FFMPEG_PROGRESS = re.compile(r"^\w+=\S*$")  # Zeilen von ffmpeg -progress (nicht ins Log)


def sonos_args() -> list:
    return shlex.split(config.SONOS_BUILTIN, comments=True)


def is_video(key: str) -> bool:
    return key.startswith("video_")


def archive_name(key: str) -> str:
    """Archiv getrennt für Audio und Video, sonst würde das Video nach dem MP3 übersprungen.

    Audio behält den Namen von früher (gemeinsames Archiv), damit nichts doppelt geladen wird.
    """
    return "archiv-video.txt" if is_video(key) else "archiv.txt"


def build_cmd(o: dict) -> list:
    """Baut den yt-dlp-Befehl aus den Optionen des Frontends (ohne Nebeneffekte)."""
    url = (o.get("url") or "").strip()
    if not url:
        raise ValueError("Kein Link.")
    key = o.get("format") if o.get("format") in config.FORMATS else "sonos"
    fmt = sonos_args() if key == "sonos" else config.FORMATS[key]
    outdir = output_dir(o)

    # --encoding utf-8: unter Windows schreibt yt-dlp in eine Pipe sonst in der Codepage (Umlaute kaputt)
    # --ignore-config: eine eigene yt-dlp-Config des Nutzers soll nicht hineinwirken
    cmd = [config.YTDLP, "--ignore-config", "--newline", "--color", "never", "--encoding", "utf-8", "-i",
           "--progress-template", "download:[prog]%(progress._percent_str)s",
           "-P", str(outdir)]
    cmd += fmt

    if o.get("playlist"):
        cmd += ["-o", NAME_IN_FOLDER if o.get("folder", True) else NAME_SINGLE]
        try:
            indices = sorted({int(i) for i in o.get("indices") or []})
        except (TypeError, ValueError):
            raise ValueError("Ungültige Auswahl.") from None
        if not indices:
            raise ValueError("Keine Videos ausgewählt.")
        if indices[0] < 1:
            raise ValueError("Ungültige Auswahl.")
        cmd += ["--yes-playlist", "-I", ",".join(map(str, indices))]
        if o.get("album") and not is_video(key):
            cmd += config.ALBUM_ARGS
    else:
        cmd += ["--no-playlist", "-o", NAME_SINGLE]

    if o.get("archive"):
        cmd += ["--download-archive", str(outdir / archive_name(key))]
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


def wants_convert(o: dict) -> bool:
    """Soll nach dem Download in H.264/AAC umgewandelt werden (Format für WhatsApp/Handy)?"""
    return o.get("format") in config.CONVERT_FORMATS


def with_file_list(cmd: list, path: str) -> list:
    """yt-dlp schreibt jede fertige Datei (nach allen Nachbearbeitungen) als Zeile in `path`.

    Der Dateiname ist für yt-dlp eine Ausgabevorlage, daher "%" verdoppeln.
    """
    i = cmd.index("--")  # vor dem "--" vor der URL einfügen
    return cmd[:i] + ["--print-to-file", "after_move:filepath", path.replace("%", "%%")] + cmd[i:]


def convert_args(streams: list, ext: str):
    """ffmpeg-Optionen, damit WhatsApp/Handys das Video abspielen: H.264 (8 Bit) + AAC in MP4.

    `streams` wie von ffprobe; was schon passt, wird nur kopiert. None: nichts zu tun.
    """
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")), None)  # kein Cover-Bild
    if not video:
        return None
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    video_ok = video.get("codec_name") == "h264" and video.get("pix_fmt") == "yuv420p"
    audio_ok = audio is None or audio.get("codec_name") == "aac"
    if video_ok and audio_ok and ext.lower() == ".mp4":
        return None
    args = ["-map", f"0:{video['index']}"]
    if video_ok:
        args += ["-c:v", "copy"]
    else:  # H.264 braucht gerade Breite/Höhe
        args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                 "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2"]
    if audio:
        args += ["-map", f"0:{audio['index']}"]
        args += ["-c:a", "copy"] if audio_ok else ["-c:a", "aac", "-b:a", "160k"]
    return args


def parse_ffmpeg_line(job: dict, line: str, duration: float) -> bool:
    """Wertet eine Zeile von ffmpeg -progress aus. Gibt False zurück, wenn sie nicht ins Log soll."""
    if line.startswith("out_time_us=") and duration > 0:
        try:
            job["percent"] = max(0.0, min(100.0, int(line[12:]) / 1e6 / duration * 100))
        except ValueError:  # "N/A" am Anfang
            pass
    return not FFMPEG_PROGRESS.match(line)


def add_log(job: dict, line: str):
    job["log"].append(line)
    job["nlog"] += 1
    if len(job["log"]) > MAX_LOG:
        del job["log"][:100]


def run_proc(job: dict, cmd: list, handle) -> int:
    """Startet `cmd` und gibt jede Ausgabezeile an `handle`; liefert das True, kommt sie ins Log.

    Gibt den Rückgabewert des Prozesses zurück. Fehlt das Programm, kommt OSError.
    """
    # Eigene Prozessgruppe, damit Abbrechen auch ffmpeg erwischt
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, bufsize=1, encoding="utf-8", errors="replace",
                            start_new_session=hasattr(os, "killpg"))
    job["proc"] = proc
    if job.get("cancel"):  # Abbrechen kam, bevor der Prozess lief
        tasks.stop_proc(proc)
    with proc.stdout:  # Pipe am Ende schließen
        for raw in proc.stdout:
            line = raw.rstrip()
            if line and handle(line):
                add_log(job, line)
    return proc.wait()


def probe(path: Path) -> dict:
    """Video- und Tonspuren sowie Dauer einer Datei (ffprobe)."""
    cmd = [config.FFPROBE, "-v", "error", "-of", "json", "-show_entries",
           "stream=index,codec_type,codec_name,pix_fmt:stream_disposition=attached_pic:format=duration",
           str(path)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    except OSError:
        raise ValueError("ffmpeg fehlt – oben rechts auf „Installieren“ klicken.") from None
    if r.returncode:
        raise ValueError(tasks.last_error(r.stderr))
    return json.loads(r.stdout)


def convert_error(job: dict, msg: str):
    job["errors"] = job.get("errors", 0) + 1
    add_log(job, f"ERROR: {CONVERT_TAG} {msg}")


def convert_file(job: dict, path: Path):
    """Wandelt eine fertige Datei in H.264/AAC-MP4 um, falls sie das noch nicht ist."""
    job["current"] = path.name
    try:
        info = probe(path)
        duration = float(info.get("format", {}).get("duration") or 0)
    except ValueError as e:
        return convert_error(job, f"{path.name}: {e}")
    args = convert_args(info.get("streams") or [], path.suffix)
    if args is None:
        return add_log(job, f"{CONVERT_TAG} Passt schon (H.264/AAC): {path.name}")
    add_log(job, f"{CONVERT_TAG} Wandle in H.264/AAC um: {path.name}")
    job.update(phase="convert", percent=0.0)
    target = path.with_suffix(".mp4")
    tmp = path.with_name(path.stem + ".umwandeln.mp4")
    cmd = [config.FFMPEG, "-hide_banner", "-nostdin", "-v", "error", "-y", "-i", str(path), *args,
           "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", str(tmp)]
    try:
        rc = run_proc(job, cmd, lambda line: parse_ffmpeg_line(job, line, duration))
    except OSError:
        rc = "ffmpeg fehlt – oben rechts auf „Installieren“ klicken."
    if rc == 0 and not job.get("cancel"):
        try:
            os.replace(tmp, target)
            if target != path:
                path.unlink(missing_ok=True)
        except OSError as e:  # Windows: Datei noch von Virenscanner oder Player geöffnet
            rc = f"Kein Zugriff – ist die Datei noch geöffnet? ({e.strerror})"
        else:
            job["current"] = target.name
            add_log(job, f"{CONVERT_TAG} Fertig: {target.name}")
            return
    with suppress(OSError):
        tmp.unlink(missing_ok=True)
    if not job.get("cancel"):
        convert_error(job, f"{path.name}: {rc if isinstance(rc, str) else 'ffmpeg ist fehlgeschlagen.'}")


def convert_files(job: dict, files: str):
    """Wandelt alle Dateien um, die yt-dlp in die Liste `files` geschrieben hat."""
    try:
        lines = Path(files).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    for line in dict.fromkeys(l.strip() for l in lines if l.strip()):  # doppelte nur einmal
        if job.get("cancel"):
            return
        convert_file(job, Path(line).resolve())


def run_job(job: dict, cmd: list, files=None):
    """Führt yt-dlp aus; mit `files` (Liste der fertigen Dateien) danach umwandeln."""
    try:
        try:
            rc = run_proc(job, cmd, lambda line: parse_line(job, line))
            if files and not job.get("cancel"):
                convert_files(job, files)
        except Exception as e:  # noqa: BLE001 – der Job muss immer enden, sonst steht er ewig auf „läuft“
            job.update(state="error", message=str(e))
            return
    finally:
        if files:
            with suppress(OSError):
                Path(files).unlink(missing_ok=True)
    if job.get("cancel"):
        job.update(state="cancelled", message="Abgebrochen.")
    elif rc == 0 and not job.get("errors"):
        job.update(state="done", message="Fertig!", percent=100.0)
    else:
        job.update(state="error",
                   message=f"Fertig, aber {job.get('errors', 0) or 'einige'} Fehler – siehe Log.")


def start_job(cmd: list, convert: bool = False) -> str:
    """Startet den Download im Hintergrund; mit `convert` danach in H.264/AAC umwandeln."""
    files = None
    if convert:
        fd, files = tempfile.mkstemp(prefix="ytgui-", suffix=".txt")
        os.close(fd)
        cmd = with_file_list(cmd, files)
    job = {"state": "running", "phase": "download", "percent": 0.0, "item": 0, "total": 0,
           "current": "", "log": ["$ " + shlex.join(cmd)], "nlog": 1, "message": ""}
    jid = tasks.add(tasks.jobs, job, MAX_JOBS)
    threading.Thread(target=run_job, args=(job, cmd, files), daemon=True).start()
    return jid


def job_status(job: dict, since: int = 0) -> dict:
    """Status für das Frontend; vom Log nur die Zeilen ab Nummer `since`."""
    st = {k: v for k, v in job.items() if k not in ("proc", "log")}
    first = job["nlog"] - len(job["log"])  # Nummer der ältesten noch gespeicherten Zeile
    st["log_full"] = since < first          # Frontend muss sein Log ersetzen statt anhängen
    st["log"] = job["log"][max(0, since - first):]
    return st
