"""Tests für die reinen Funktionen des Backends.

Start:  python3 -m unittest discover -s tests   (im Projektordner)
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ytgui  # noqa: E402


class BuildCmd(unittest.TestCase):
    def test_video_uses_no_playlist_and_url_after_double_dash(self):
        cmd = ytgui.build_cmd({"url": " https://x/v ", "format": "video_720", "outdir": "/tmp/o"})
        self.assertIn("--no-playlist", cmd)
        self.assertEqual(cmd[-2:], ["--", "https://x/v"])
        self.assertEqual(cmd[cmd.index("-P") + 1], "/tmp/o")

    def test_playlist_indices_sorted_and_unique(self):
        cmd = ytgui.build_cmd({"url": "u", "format": "video_720", "playlist": True,
                               "indices": [3, 1, "2", 3]})
        self.assertEqual(cmd[cmd.index("-I") + 1], "1,2,3")
        self.assertIn("%(playlist_title)s/", cmd[cmd.index("-o") + 1])

    def test_invalid_indices_rejected(self):
        for bad in ([], [0], [-1], ["x"], None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ytgui.build_cmd({"url": "u", "playlist": True, "indices": bad})

    def test_missing_url_rejected(self):
        with self.assertRaises(ValueError):
            ytgui.build_cmd({"url": "  "})

    def test_unknown_format_falls_back_to_sonos(self):
        cmd = ytgui.build_cmd({"url": "u", "format": "quatsch"})
        self.assertIn("--audio-format", cmd)

    def test_archive_and_cookies(self):
        cmd = ytgui.build_cmd({"url": "u", "outdir": "/tmp/o", "archive": True, "cookies": "firefox"})
        self.assertEqual(cmd[cmd.index("--download-archive") + 1], "/tmp/o/archiv.txt")
        self.assertEqual(cmd[cmd.index("--cookies-from-browser") + 1], "firefox")

    def test_no_side_effects(self):
        d = Path("/tmp/ytgui-test-darf-nicht-existieren")
        ytgui.build_cmd({"url": "u", "outdir": str(d)})
        self.assertFalse(d.exists())


class ListDirs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        for name in ("beta", "Alpha", ".versteckt", "gamma"):
            (self.d / name).mkdir()
        (self.d / "datei.txt").write_text("x")

    def tearDown(self):
        self.tmp.cleanup()

    def test_lists_only_visible_subfolders_sorted(self):
        r = ytgui.list_dirs(str(self.d))
        self.assertEqual(r["dirs"], ["Alpha", "beta", "gamma"])
        self.assertEqual((r["path"], r["wanted"], r["parent"]), (str(self.d), str(self.d), str(self.d.parent)))

    def test_missing_folder_shows_nearest_existing_parent(self):
        wanted = self.d / "neu" / "tiefer"
        r = ytgui.list_dirs(str(wanted))
        self.assertEqual((r["path"], r["wanted"]), (str(self.d), str(wanted)))
        self.assertFalse((self.d / "neu").exists(), "legt nichts an")

    def test_file_and_dotdot(self):
        self.assertEqual(ytgui.list_dirs(str(self.d / "datei.txt"))["path"], str(self.d))
        self.assertEqual(ytgui.list_dirs(str(self.d / "beta" / ".."))["path"], str(self.d))

    def test_home_and_root(self):
        self.assertEqual(ytgui.list_dirs("~")["path"], str(Path.home()))
        self.assertIsNone(ytgui.list_dirs("/")["parent"])


class NewDirPath(unittest.TestCase):
    def test_valid_name(self):
        with tempfile.TemporaryDirectory() as d:
            p = ytgui.new_dir_path(d, "  Neue Musik ")
            self.assertEqual(p, Path(d) / "Neue Musik")
            self.assertFalse(p.exists(), "legt nichts an")

    def test_invalid_names(self):
        with tempfile.TemporaryDirectory() as d:
            for bad in ("", "  ", ".", "..", "a/b", "../raus", "/etc", "x\0y", None):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    ytgui.new_dir_path(d, bad)

    def test_parent_must_exist(self):
        for parent in ("", "relativ", "/gibt/es/nicht"):
            with self.subTest(parent=parent), self.assertRaises(ValueError):
                ytgui.new_dir_path(parent, "x")


class ParseLine(unittest.TestCase):
    def setUp(self):
        self.job = {"percent": 0.0, "item": 0, "total": 0, "current": "", "phase": "download"}

    def test_progress_not_logged(self):
        self.assertFalse(ytgui.parse_line(self.job, "[prog] 42.5%"))
        self.assertEqual(self.job["percent"], 42.5)

    def test_item_counter(self):
        ytgui.parse_line(self.job, "[download] Downloading item 2 of 7")
        self.assertEqual((self.job["item"], self.job["total"]), (2, 7))

    def test_destination_and_postprocessing(self):
        # Reihenfolge wie bei echtem yt-dlp: Cover wird vor dem Download konvertiert
        ytgui.parse_line(self.job, '[ThumbnailsConvertor] Converting thumbnail "/a/b/Song.webp" to jpg')
        ytgui.parse_line(self.job, "[download] Destination: /a/b/Song.webm")
        self.assertEqual((self.job["current"], self.job["phase"]), ("Song.webm", "download"))
        ytgui.parse_line(self.job, "[ExtractAudio] Destination: /a/b/Song.mp3")
        self.assertEqual((self.job["current"], self.job["phase"]), ("Song.mp3", "post"))
        ytgui.parse_line(self.job, "[prog] 1%")
        self.assertEqual(self.job["phase"], "download")

    def test_errors_and_skipped(self):
        ytgui.parse_line(self.job, "ERROR: [youtube] abc: Video unavailable")
        ytgui.parse_line(self.job, "[download] xyz has already been recorded in the archive")
        self.assertEqual((self.job["errors"], self.job["skipped"]), (1, 1))


class ParseInfoLine(unittest.TestCase):
    """Zeilen wie von echtem `yt-dlp --flat-playlist -J -v` (Stand 2026.12)."""

    def feed(self, *lines):
        task = {"title": "", "page": 0, "item": 0, "total": 0}
        for line in lines:
            ytgui.parse_info_line(task, line)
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


class JobStatus(unittest.TestCase):
    def test_incremental_log(self):
        job = {"state": "running", "log": ["a", "b", "c"], "nlog": 3, "proc": object()}
        st = ytgui.job_status(job, since=1)
        self.assertEqual((st["log"], st["log_full"]), (["b", "c"], False))
        self.assertNotIn("proc", st)
        self.assertEqual(ytgui.job_status(job, since=3)["log"], [])

    def test_trimmed_log_sends_everything(self):
        job = {"state": "running", "log": ["x", "y"], "nlog": 10}  # Zeilen 0–7 schon verworfen
        st = ytgui.job_status(job, since=2)
        self.assertEqual((st["log"], st["log_full"]), (["x", "y"], True))


class LastError(unittest.TestCase):
    def test_prefers_error_line(self):
        self.assertEqual(ytgui.last_error("info\nERROR: kaputt\nnoch was"), "ERROR: kaputt")
        self.assertEqual(ytgui.last_error(""), "Unbekannter Fehler von yt-dlp")



class Tools(unittest.TestCase):
    def test_parse_version(self):
        self.assertEqual(ytgui.parse_version("2026.12.12\n"), "2026.12.12")
        self.assertEqual(ytgui.parse_version("deno 2.9.9 (stable, release)\nv8 15.8.62.23\n"), "2.9.9")
        self.assertEqual(ytgui.parse_version("kaputt"), "")

    def test_version_from_url(self):
        self.assertEqual(ytgui.version_from_url("https://github.com/yt-dlp/yt-dlp/releases/tag/2026.12.12"),
                         "2026.12.12")
        self.assertEqual(ytgui.version_from_url("https://github.com/denoland/deno/releases/tag/v2.9.9"), "2.9.9")
        self.assertEqual(ytgui.version_from_url("https://github.com/denoland/deno/releases"), "")

    def test_is_newer(self):
        self.assertTrue(ytgui.is_newer("2.10.0", "2.9.9"))  # als Zahlen, nicht als Text
        self.assertTrue(ytgui.is_newer("2027.01.05", "2026.12.12"))
        self.assertFalse(ytgui.is_newer("2026.12.12", "2026.12.12"))
        self.assertFalse(ytgui.is_newer("2026.12.12", "2026.12.12.123456"))  # Nightly ist neuer
        self.assertFalse(ytgui.is_newer("", "2.9.9"))
        self.assertFalse(ytgui.is_newer("2.9.9", ""))

    def test_asset_name(self):
        cases = [("ytdlp", "Linux", "x86_64", "yt-dlp_linux"),
                 ("ytdlp", "Linux", "aarch64", "yt-dlp_linux_aarch64"),
                 ("ytdlp", "Windows", "AMD64", "yt-dlp.exe"),
                 ("ytdlp", "Windows", "ARM64", "yt-dlp_arm64.exe"),
                 ("ytdlp", "Darwin", "arm64", "yt-dlp_macos"),
                 ("deno", "Linux", "x86_64", "deno-x86_64-unknown-linux-gnu.zip"),
                 ("deno", "Windows", "AMD64", "deno-x86_64-pc-windows-msvc.zip"),
                 ("deno", "Darwin", "arm64", "deno-aarch64-apple-darwin.zip")]
        for key, system, machine, want in cases:
            with self.subTest(key=key, system=system, machine=machine):
                self.assertEqual(ytgui.asset_name(key, system, machine), want)
        for system, machine in (("Linux", "armv7l"), ("FreeBSD", "x86_64")):
            with self.subTest(system=system, machine=machine), self.assertRaises(ValueError):
                ytgui.asset_name("deno", system, machine)

    def test_sha_from_sums(self):
        sums = "aaa  yt-dlp\nBBB  yt-dlp_linux\nccc *yt-dlp.exe\n"
        self.assertEqual(ytgui.sha_from_sums(sums, "yt-dlp_linux"), "bbb")
        self.assertEqual(ytgui.sha_from_sums(sums, "yt-dlp.exe"), "ccc")
        with self.assertRaises(ValueError):
            ytgui.sha_from_sums(sums, "yt-dlp_macos")


if __name__ == "__main__":
    unittest.main()
