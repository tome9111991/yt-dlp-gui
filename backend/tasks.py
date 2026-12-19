"""Hintergrundaufgaben: gemeinsame Ablage für Downloads und Lade-Aufgaben, Prozesse abbrechen.

Jede Aufgabe ist ein dict mit mindestens `state` ("running", "done", "error", "cancelled");
solange yt-dlp läuft, steht der Prozess unter `proc`.
"""
import os
import signal
import subprocess
import threading
import uuid

jobs = {}                 # Downloads (download.py): id → Job
infos = {}                # Infos laden (info.py): id → Aufgabe
lock = threading.Lock()   # beim Anlegen/Starten von Aufgaben und Installieren (tools.py)


def add(store: dict, task: dict, limit: int) -> str:
    """Legt `task` unter einer neuen ID in `store` ab und gibt die ID zurück.

    Alte, fertige Einträge werden verworfen, sodass höchstens `limit` bleiben
    (dict behält die Reihenfolge → älteste zuerst).
    """
    tid = uuid.uuid4().hex[:10]
    with lock:
        done = [k for k, t in store.items() if t["state"] != "running"]
        for k in done[:max(0, len(store) + 1 - limit)]:
            del store[k]
        store[tid] = task
    return tid


def busy() -> bool:
    """Läuft gerade ein Download oder eine Lade-Aufgabe?"""
    return any(t["state"] == "running" for t in list(jobs.values()) + list(infos.values()))


def stop_proc(proc: subprocess.Popen):
    """Beendet yt-dlp samt Unterprozessen (z.B. ffmpeg)."""
    if os.name == "nt":
        # yt-dlp.exe startet sich selbst noch einmal als Kindprozess (dazu ggf. ffmpeg);
        # terminate() träfe nur den äußeren Prozess → ganzen Prozessbaum beenden
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass


def cancel(task: dict):
    """Bricht eine laufende Aufgabe ab (unbekannt oder schon fertig → nichts tun)."""
    if task and task["state"] == "running":
        task["cancel"] = True  # falls der Prozess noch nicht läuft: der Thread prüft das
        if task.get("proc"):
            stop_proc(task["proc"])


def stop_all():
    """Beendet alle laufenden Downloads und Lade-Aufgaben (eigene Prozessgruppen)."""
    for task in list(jobs.values()) + list(infos.values()):
        cancel(task)


def last_error(stderr: str) -> str:
    """Die aussagekräftigste Zeile aus der Fehlerausgabe (letzte mit ERROR, sonst letzte)."""
    lines = [l for l in stderr.strip().splitlines() if l.strip()]
    errs = [l for l in lines if "ERROR" in l]
    return (errs or lines or ["Unbekannter Fehler von yt-dlp"])[-1]
