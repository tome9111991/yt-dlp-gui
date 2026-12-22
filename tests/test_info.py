"""Tests für backend/info.py – Infos laden: Fortschritt aus dem Protokoll von yt-dlp lesen.

Start:  python3 -m unittest discover -s tests   (im Projektordner)
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend import info  # noqa: E402


class InfoCmd(unittest.TestCase):
    def test_output_is_utf8_and_url_after_double_dash(self):
        cmd = info.info_cmd("https://x/v", "")
        self.assertEqual(cmd[cmd.index("--encoding") + 1], "utf-8")
        self.assertEqual(cmd[-2:], ["--", "https://x/v"])
        self.assertIn("--ignore-config", cmd)


class ParseInfoLine(unittest.TestCase):
    """Zeilen wie von echtem `yt-dlp --flat-playlist -J -v` (Stand 2026.12)."""

    def feed(self, *lines):
        task = {"title": "", "page": 0, "item": 0, "total": 0}
        for line in lines:
            info.parse_info_line(task, line)
        return task

    def test_playlist(self):
        t = self.feed("[youtube:tab] PLx: Downloading webpage",
                      "[download] Downloading playlist: Popular Music Videos",
                      "[youtube:tab] PLx page 1: Downloading API JSON",
                      "[youtube:tab] PLx page 2: Downloading API JSON")
        self.assertEqual((t["title"], t["page"], t["total"]), ("Popular Music Videos", 2, 0))
        t = self.feed("[youtube:tab] Playlist Popular Music Videos: Downloading 182 items of 182")
        self.assertEqual(t["total"], 182)
        t = self.feed("[download] Downloading item 17 of 182")
        self.assertEqual((t["item"], t["total"]), (17, 182))

    def test_unknown_total(self):
        t = self.feed("[download] Downloading item 5 of ?")
        self.assertEqual((t["item"], t["total"]), (5, 0))

    def test_title_with_colon(self):
        t = self.feed("[download] Downloading playlist: Mix: Best of 2026")
        self.assertEqual(t["title"], "Mix: Best of 2026")

    def test_other_lines_ignored(self):
        t = self.feed("[youtube] abc: Downloading webpage", "WARNING: irgendwas", "ERROR: kaputt")
        self.assertEqual(t, {"title": "", "page": 0, "item": 0, "total": 0})


if __name__ == "__main__":
    unittest.main()
