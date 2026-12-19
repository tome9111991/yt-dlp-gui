"""Tests für backend/tasks.py – Hintergrundaufgaben: Fehlermeldung aus der Prozessausgabe.

Start:  python3 -m unittest discover -s tests   (im Projektordner)
"""
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend import tasks  # noqa: E402


class LastError(unittest.TestCase):
    def test_prefers_error_line(self):
        self.assertEqual(tasks.last_error("info\nERROR: kaputt\nnoch was"), "ERROR: kaputt")
        self.assertEqual(tasks.last_error(""), "Unbekannter Fehler von yt-dlp")


class StopProc(unittest.TestCase):
    def test_child_processes_are_stopped(self):
        # wie yt-dlp.exe (startet sich selbst als Kindprozess) bzw. yt-dlp mit ffmpeg:
        # Elternprozess startet ein Kind und gibt dessen PID aus
        child = "import time; time.sleep(60)"
        parent = (f"import subprocess, sys, time; c = subprocess.Popen([sys.executable, '-c', {child!r}]);"
                  "print(c.pid, flush=True); time.sleep(60)")
        proc = subprocess.Popen([sys.executable, "-c", parent], stdout=subprocess.PIPE, text=True,
                                start_new_session=hasattr(os, "killpg"))
        child_pid = int(proc.stdout.readline())
        tasks.stop_proc(proc)
        proc.wait(timeout=10)
        proc.stdout.close()
        deadline = time.time() + 10
        while alive(child_pid) and time.time() < deadline:
            time.sleep(0.1)
        self.assertFalse(alive(child_pid), "Kindprozess läuft nach dem Abbrechen weiter")


def alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # beendet, aber vom (schon beendeten) Elternprozess nicht abgeholt → zählt als beendet
    try:
        return Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()[0] != "Z"
    except OSError:
        return True


if __name__ == "__main__":
    unittest.main()
