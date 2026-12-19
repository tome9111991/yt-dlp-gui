"""Tests für backend/tasks.py – Hintergrundaufgaben: Fehlermeldung aus der Prozessausgabe.

Start:  python3 -m unittest discover -s tests   (im Projektordner)
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend import tasks  # noqa: E402


class LastError(unittest.TestCase):
    def test_prefers_error_line(self):
        self.assertEqual(tasks.last_error("info\nERROR: kaputt\nnoch was"), "ERROR: kaputt")
        self.assertEqual(tasks.last_error(""), "Unbekannter Fehler von yt-dlp")


if __name__ == "__main__":
    unittest.main()
