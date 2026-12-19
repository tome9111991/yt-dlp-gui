"""Tests für backend/download.py – Download: yt-dlp-Befehl bauen, Ausgabe auswerten, Status fürs Frontend.

Start:  python3 -m unittest discover -s tests   (im Projektordner)
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend import download  # noqa: E402


class BuildCmd(unittest.TestCase):
    def test_video_uses_no_playlist_and_url_after_double_dash(self):
        cmd = download.build_cmd({"url": " https://x/v ", "format": "video_720", "outdir": "/tmp/o"})
        self.assertIn("--no-playlist", cmd)
        self.assertEqual(cmd[-2:], ["--", "https://x/v"])
        self.assertEqual(cmd[cmd.index("-P") + 1], "/tmp/o")

    def test_output_is_utf8(self):
        # yt-dlp.exe schreibt in eine Pipe sonst in der Windows-Codepage → Umlaute kaputt
        cmd = download.build_cmd({"url": "u"})
        self.assertEqual(cmd[cmd.index("--encoding") + 1], "utf-8")

    def test_playlist_indices_sorted_and_unique(self):
        cmd = download.build_cmd({"url": "u", "format": "video_720", "playlist": True,
                               "indices": [3, 1, "2", 3]})
        self.assertEqual(cmd[cmd.index("-I") + 1], "1,2,3")
        self.assertIn("%(playlist_title)s/", cmd[cmd.index("-o") + 1])

    def test_invalid_indices_rejected(self):
        for bad in ([], [0], [-1], ["x"], None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                download.build_cmd({"url": "u", "playlist": True, "indices": bad})

    def test_missing_url_rejected(self):
        with self.assertRaises(ValueError):
            download.build_cmd({"url": "  "})

    def test_unknown_format_falls_back_to_sonos(self):
        cmd = download.build_cmd({"url": "u", "format": "quatsch"})
        self.assertIn("--audio-format", cmd)

    def test_archive_and_cookies(self):
        cmd = download.build_cmd({"url": "u", "outdir": "/tmp/o", "archive": True, "cookies": "firefox"})
        self.assertEqual(cmd[cmd.index("--download-archive") + 1], "/tmp/o/archiv.txt")
        self.assertEqual(cmd[cmd.index("--cookies-from-browser") + 1], "firefox")

    def test_no_side_effects(self):
        d = Path("/tmp/ytgui-test-darf-nicht-existieren")
        download.build_cmd({"url": "u", "outdir": str(d)})
        self.assertFalse(d.exists())


class ParseLine(unittest.TestCase):
    def setUp(self):
        self.job = {"percent": 0.0, "item": 0, "total": 0, "current": "", "phase": "download"}

    def test_progress_not_logged(self):
        self.assertFalse(download.parse_line(self.job, "[prog] 42.5%"))
        self.assertEqual(self.job["percent"], 42.5)

    def test_item_counter(self):
        download.parse_line(self.job, "[download] Downloading item 2 of 7")
        self.assertEqual((self.job["item"], self.job["total"]), (2, 7))

    def test_destination_and_postprocessing(self):
        # Reihenfolge wie bei echtem yt-dlp: Cover wird vor dem Download konvertiert
        download.parse_line(self.job, '[ThumbnailsConvertor] Converting thumbnail "/a/b/Song.webp" to jpg')
        download.parse_line(self.job, "[download] Destination: /a/b/Song.webm")
        self.assertEqual((self.job["current"], self.job["phase"]), ("Song.webm", "download"))
        download.parse_line(self.job, "[ExtractAudio] Destination: /a/b/Song.mp3")
        self.assertEqual((self.job["current"], self.job["phase"]), ("Song.mp3", "post"))
        download.parse_line(self.job, "[prog] 1%")
        self.assertEqual(self.job["phase"], "download")

    def test_errors_and_skipped(self):
        download.parse_line(self.job, "ERROR: [youtube] abc: Video unavailable")
        download.parse_line(self.job, "[download] xyz has already been recorded in the archive")
        self.assertEqual((self.job["errors"], self.job["skipped"]), (1, 1))


class JobStatus(unittest.TestCase):
    def test_incremental_log(self):
        job = {"state": "running", "log": ["a", "b", "c"], "nlog": 3, "proc": object()}
        st = download.job_status(job, since=1)
        self.assertEqual((st["log"], st["log_full"]), (["b", "c"], False))
        self.assertNotIn("proc", st)
        self.assertEqual(download.job_status(job, since=3)["log"], [])

    def test_trimmed_log_sends_everything(self):
        job = {"state": "running", "log": ["x", "y"], "nlog": 10}  # Zeilen 0–7 schon verworfen
        st = download.job_status(job, since=2)
        self.assertEqual((st["log"], st["log_full"]), (["x", "y"], True))


if __name__ == "__main__":
    unittest.main()
