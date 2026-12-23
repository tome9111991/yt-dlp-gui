"""Tests für backend/download.py – Download: yt-dlp-Befehl bauen, Ausgabe auswerten, Status fürs Frontend.

Start:  python3 -m unittest discover -s tests   (im Projektordner)
"""
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend import config, download  # noqa: E402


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
        self.assertIn("%(playlist_title).150B/", cmd[cmd.index("-o") + 1])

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

    def test_audio_and_video_have_separate_archives(self):
        # sonst wird das Video übersprungen, wenn es schon als MP3 geladen wurde
        for key in config.FORMATS:
            cmd = download.build_cmd({"url": "u", "outdir": "/tmp/o", "archive": True, "format": key})
            name = "archiv-video.txt" if "video" in key else "archiv.txt"
            self.assertEqual(cmd[cmd.index("--download-archive") + 1], "/tmp/o/" + name, key)

    def test_album_only_for_audio_playlists(self):
        def has_album(**o):
            return config.ALBUM_ARGS[1] in download.build_cmd({"url": "u", "indices": [1], **o})
        for key in ("sonos", "audio_mp3", "audio_orig"):
            self.assertTrue(has_album(format=key, playlist=True, album=True), key)
        self.assertFalse(has_album(format="sonos", playlist=True, album=False))
        self.assertFalse(has_album(format="sonos", playlist=False, album=True))
        self.assertFalse(has_album(format="video_720", playlist=True, album=True))

    def test_no_side_effects(self):
        d = Path("/tmp/ytgui-test-darf-nicht-existieren")
        download.build_cmd({"url": "u", "outdir": str(d)})
        self.assertFalse(d.exists())


    def test_own_yt_dlp_config_is_ignored(self):
        cmd = download.build_cmd({"url": "u"})
        self.assertLess(cmd.index("--ignore-config"), cmd.index("--"))


@unittest.skipUnless(shutil.which("yt-dlp"), "yt-dlp nicht installiert")
class RealYtDlp(unittest.TestCase):
    """Formatauswahl und Dateinamen mit echtem yt-dlp: nur simuliert (-s), aus einer Info-Datei, ohne Internet."""

    def simulate(self, show, opts, **info):
        def video(fid, ext, codec, height):
            return {"format_id": fid, "url": "http://127.0.0.1:9/x", "ext": ext, "vcodec": codec, "acodec": "none",
                    "height": height, "width": height * 16 // 9, "protocol": "https"}
        data = {"id": "abc", "title": "T", "extractor": "x", "extractor_key": "X",
                "webpage_url": "http://127.0.0.1:9/x", "formats": [
                    video("h264-1080", "mp4", "avc1.640028", 1080), video("vp9-1080", "webm", "vp9", 1080),
                    video("vp9-2160", "webm", "vp9", 2160),
                    {"format_id": "aac", "url": "http://127.0.0.1:9/x", "ext": "m4a", "vcodec": "none",
                     "acodec": "mp4a.40.2", "protocol": "https"}], **info}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, "YTDLP", shutil.which("yt-dlp")):
            f = Path(d) / "info.json"
            f.write_text(json.dumps(data))
            cmd = download.build_cmd({"url": "u", "outdir": d, **opts})
            r = subprocess.run(cmd[:cmd.index("--")] + ["-s", "--load-info-json", str(f), "-O", show],
                               capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_best_video_prefers_resolution_then_h264(self):
        self.assertEqual(self.simulate("%(format_id)s", {"format": "video_best"}), "vp9-2160+aac")
        self.assertEqual(self.simulate("%(format_id)s", {"format": "video_1080"}), "h264-1080+aac")

    def test_same_title_gives_different_files(self):
        names = {Path(self.simulate("filename", opts, id=i, title="Intro")).name
                 for opts in ({}, {"playlist": True, "folder": False, "indices": [1, 2]}) for i in ("a1", "b2")}
        self.assertEqual(names, {"Intro [a1].m4a", "Intro [b2].m4a"})

    def test_long_titles_fit_into_file_name(self):
        for opts in ({}, {"playlist": True, "indices": [1]}):
            with self.subTest(opts=opts):
                path = Path(self.simulate("filename", opts, title="Ж" * 300, id="i" * 200,
                                          playlist_title="Ж" * 300, playlist_index=1))
                for part in (path.name, path.parent.name):
                    self.assertLessEqual(len(part.encode()), 210)  # Platz für .f137.mp4.part usw.


@unittest.skipUnless(all(map(shutil.which, ("yt-dlp", "ffmpeg", "ffprobe"))), "yt-dlp oder ffmpeg fehlt")
class RealAlbum(unittest.TestCase):
    """„Playlist als ein Album“ mit echtem yt-dlp und ffmpeg: Playlist von einem lokalen Server, ohne Internet."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name) / "out"
        web = Path(tmp.name) / "web"
        web.mkdir()
        for name in ("eins", "zwei"):
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1", str(web / f"{name}.mp3")],
                           check=True)
        (web / "index.html").write_text("<title>Meine Liste: Teil 1</title>"
                                        "<audio src='eins.mp3'></audio><audio src='zwei.mp3'></audio>")

        class Quiet(SimpleHTTPRequestHandler):
            def log_message(self, *a):
                pass
        srv = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(web)))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.url = f"http://127.0.0.1:{srv.server_address[1]}/index.html"

    def tags(self, **opts):
        """Lädt die Playlist und liefert die Tags der MP3s, sortiert nach Dateiname."""
        with mock.patch.object(config, "YTDLP", shutil.which("yt-dlp")):
            cmd = download.build_cmd({"url": self.url, "outdir": str(self.out), "playlist": True,
                                      "indices": [1, 2], "format": "sonos", **opts})
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        res = []
        for f in sorted(self.out.rglob("*.mp3")):
            r = subprocess.run(["ffprobe", "-v", "error", "-of", "json", "-show_entries", "format_tags", str(f)],
                               capture_output=True, text=True, encoding="utf-8", check=True)
            res.append(json.loads(r.stdout)["format"]["tags"])
        self.assertEqual(len(res), 2)
        return res

    def test_playlist_becomes_one_album(self):
        tags = self.tags(album=True)
        self.assertEqual([(t["album"], t["album_artist"], t["track"]) for t in tags],
                         [("Meine Liste: Teil 1", "Verschiedene Interpreten", n) for n in ("1", "2")])

    def test_without_option_each_title_is_its_own_album(self):
        self.assertEqual(len({t["album"] for t in self.tags()}), 2)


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


def stream(index, kind, codec, pix_fmt=None, cover=False):
    return {"index": index, "codec_type": kind, "codec_name": codec, "pix_fmt": pix_fmt,
            "disposition": {"attached_pic": int(cover)}}


H264 = stream(0, "video", "h264", "yuv420p")
AAC = stream(1, "audio", "aac")


class Convert(unittest.TestCase):
    def test_only_whatsapp_format_converts(self):
        self.assertTrue(download.wants_convert({"format": "video_whatsapp"}))
        self.assertFalse(download.wants_convert({"format": "video_720"}))
        self.assertFalse(download.wants_convert({}))

    def test_file_list_before_url_and_percent_escaped(self):
        cmd = download.with_file_list(["yt-dlp", "-x", "--", "u"], "/tmp/a%b.txt")
        self.assertEqual(cmd, ["yt-dlp", "-x", "--print-to-file", "after_move:filepath",
                               "/tmp/a%%b.txt", "--", "u"])

    def test_h264_aac_mp4_left_alone(self):
        self.assertIsNone(download.convert_args([H264, AAC], ".mp4"))
        self.assertIsNone(download.convert_args([H264], ".MP4"), "ohne Ton auch ok")

    def test_vp9_opus_reencoded(self):
        args = download.convert_args([stream(0, "video", "vp9", "yuv420p"), stream(1, "audio", "opus")], ".mp4")
        self.assertEqual(args[args.index("-c:v") + 1], "libx264")
        self.assertEqual(args[args.index("-pix_fmt") + 1], "yuv420p")
        self.assertEqual(args[args.index("-c:a") + 1], "aac")

    def test_only_wrong_part_reencoded(self):
        args = download.convert_args([H264, stream(1, "audio", "opus")], ".mp4")
        self.assertEqual((args[args.index("-c:v") + 1], args[args.index("-c:a") + 1]), ("copy", "aac"))
        args = download.convert_args([stream(0, "video", "h264", "yuv420p10le"), AAC], ".mp4")
        self.assertEqual((args[args.index("-c:v") + 1], args[args.index("-c:a") + 1]), ("libx264", "copy"))

    def test_other_container_remuxed(self):
        args = download.convert_args([H264, AAC], ".mkv")
        self.assertEqual((args[args.index("-c:v") + 1], args[args.index("-c:a") + 1]), ("copy", "copy"))

    def test_cover_image_ignored(self):
        cover = stream(0, "video", "mjpeg", "yuvj420p", cover=True)
        args = download.convert_args([cover, stream(1, "video", "av1", "yuv420p"), stream(2, "audio", "aac")], ".mp4")
        self.assertEqual(args[:2], ["-map", "0:1"])
        self.assertIsNone(download.convert_args([cover, AAC], ".m4a"), "ohne Video nichts tun")

    def test_ffmpeg_progress(self):
        job = {"percent": 0.0}
        self.assertFalse(download.parse_ffmpeg_line(job, "out_time_us=N/A", 10))
        self.assertFalse(download.parse_ffmpeg_line(job, "out_time_us=2500000", 10))
        self.assertEqual(job["percent"], 25.0)
        self.assertFalse(download.parse_ffmpeg_line(job, "progress=continue", 10))
        self.assertTrue(download.parse_ffmpeg_line(job, "[libx264 @ 0x1] broken frame", 10))


class LockedFile(unittest.TestCase):
    """Datei gesperrt (Windows: Virenscanner, Player): Fehler melden, der Job darf nicht hängen bleiben."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        self.src = self.dir / "a.webm"
        self.src.write_text("Original")
        self.files = self.dir / "liste.txt"
        self.files.write_text(f"{self.src}\n", encoding="utf-8")
        self.job = {"state": "running", "log": [], "nlog": 0, "percent": 0.0}
        info = {"streams": [stream(0, "video", "vp9", "yuv420p")], "format": {"duration": "1"}}
        for p in (mock.patch.object(download, "probe", return_value=info),
                  mock.patch.object(download, "run_proc", side_effect=self.fake_proc)):
            p.start()
            self.addCleanup(p.stop)

    def fake_proc(self, job, cmd, handle):
        if cmd[0] == config.FFMPEG:
            Path(cmd[-1]).write_text("umgewandelt")
        return 0

    def test_target_locked(self):
        with mock.patch.object(download.os, "replace", side_effect=PermissionError(13, "gesperrt")):
            download.run_job(self.job, ["yt-dlp"], str(self.files))
        self.assertEqual((self.job["state"], self.job["errors"]), ("error", 1))
        self.assertIn("a.webm", self.job["log"][-1])
        self.assertIn("gesperrt", self.job["log"][-1])
        self.assertEqual([p.name for p in self.dir.iterdir()], ["a.webm"], "Original bleibt, keine Reste")

    def test_original_locked(self):
        unlink = Path.unlink

        def locked(path, *a, **kw):
            if path == self.src:
                raise PermissionError(13, "gesperrt")
            return unlink(path, *a, **kw)

        with mock.patch.object(Path, "unlink", locked):
            download.run_job(self.job, ["yt-dlp"], str(self.files))
        self.assertEqual((self.job["state"], self.job["errors"]), ("error", 1))
        self.assertEqual((self.dir / "a.mp4").read_text(), "umgewandelt")

    def test_file_list_locked(self):
        with mock.patch.object(download, "convert_files"), \
                mock.patch.object(Path, "unlink", side_effect=PermissionError(13, "gesperrt")):
            download.run_job(self.job, ["yt-dlp"], str(self.files))
        self.assertEqual(self.job["state"], "done")

    def test_unexpected_error_ends_job(self):
        with mock.patch.object(download, "convert_files", side_effect=RuntimeError("kaputt")):
            download.run_job(self.job, ["yt-dlp"], str(self.files))
        self.assertEqual((self.job["state"], self.job["message"]), ("error", "kaputt"))


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg fehlt")
class ConvertFile(unittest.TestCase):
    """Mit echtem ffmpeg: Testvideo erzeugen (kein Internet) und umwandeln."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.multiple(config, FFMPEG=shutil.which("ffmpeg"), FFPROBE=shutil.which("ffprobe"))
        p.start()
        self.addCleanup(p.stop)
        self.job = {"log": [], "nlog": 0, "percent": 0.0, "phase": "download", "current": ""}

    def make(self, name, vcodec):
        path = Path(self.tmp.name) / name
        subprocess.run([config.FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10",
                        "-f", "lavfi", "-i", "sine", "-t", "1", "-c:v", vcodec, "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)],
                       check=True)
        return path

    def test_converts_to_h264_mp4(self):
        src = self.make("Clip ä.mkv", "mpeg4")  # anderer Codec und Container
        download.convert_file(self.job, src)
        out = src.with_suffix(".mp4")
        self.assertFalse(src.exists())
        self.assertEqual([p.name for p in Path(self.tmp.name).iterdir()], [out.name], "keine Reste")
        streams = download.probe(out)["streams"]
        self.assertEqual([(s["codec_name"], s.get("pix_fmt")) for s in streams],
                         [("h264", "yuv420p"), ("aac", None)])
        self.assertEqual((self.job["current"], self.job["phase"]), ("Clip ä.mp4", "convert"))
        self.assertGreater(self.job["percent"], 90)
        self.assertNotIn("errors", self.job)

    def test_compatible_file_untouched(self):
        src = self.make("ok.mp4", "libx264")  # yuv420p wie in make()
        before = src.stat().st_mtime_ns
        download.convert_file(self.job, src)
        self.assertEqual(src.stat().st_mtime_ns, before)
        self.assertIn("Passt schon", self.job["log"][-1])

    def test_broken_file_is_error(self):
        src = Path(self.tmp.name) / "kaputt.mp4"
        src.write_text("kein Video")
        download.convert_file(self.job, src)
        self.assertEqual(self.job["errors"], 1)
        self.assertTrue(self.job["log"][-1].startswith("ERROR: [Umwandeln] kaputt.mp4"))


if __name__ == "__main__":
    unittest.main()
