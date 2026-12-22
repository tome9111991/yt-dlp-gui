"""Tests für den HTTP-Server: API, statische Dateien, Sicherheitsprüfungen, Download-Ablauf.

Läuft mit Fake-yt-dlp (tests/fake_yt_dlp.py), lädt nichts aus dem Internet.
"""
import contextlib
import http.client
import io
import json
import os
import shutil
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from helpers import FakeEnv, Server, config, download, pid_alive, tasks, tools, wait_for

import ytgui  # erst nach helpers: das setzt den Suchpfad


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = Server()

    @classmethod
    def tearDownClass(cls):
        cls.s.stop()

    def raw_get(self, path, host=None):
        """GET ohne URL-Normalisierung (für Pfad-Tricks wie /../)."""
        c = http.client.HTTPConnection("127.0.0.1", config.PORT, timeout=5)
        c.putrequest("GET", path, skip_host=True)
        c.putheader("Host", host or f"127.0.0.1:{config.PORT}")
        c.endheaders()
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, r.getheader("Content-Type"), body


class StaticFiles(ServerTest):
    def test_frontend_files(self):
        for path, ctype in [("/", "text/html"), ("/index.html", "text/html"),
                            ("/style.css", "text/css"), ("/app.js", "text/javascript")]:
            with self.subTest(path=path):
                code, ct, _ = self.raw_get(path)
                self.assertEqual(code, 200)
                self.assertTrue(ct.startswith(ctype))

    def test_no_access_outside_static(self):
        for path in ["/ytgui.py", "/../ytgui.py", "/%2e%2e/ytgui.py", "/static/../ytgui.py",
                     "/../tests/helpers.py", "/../backend/server.py", "/backend/config.py", "/nichtda.css", "/README.md"]:
            with self.subTest(path=path):
                code, _, body = self.raw_get(path)
                self.assertEqual(code, 404)
                self.assertNotIn(b"import", body)


class PortInUse(ServerTest):
    """ytgui.main(), wenn der Port schon belegt ist."""

    def start_again(self, *args):
        """Ruft main() auf; gibt den Browser-Mock und die Ausgabe zurück."""
        out = io.StringIO()
        with mock.patch("ytgui.webbrowser.open") as browser, mock.patch("ytgui.signal.signal"), \
                mock.patch.dict(os.environ), mock.patch("sys.argv", ["ytgui.py", *args]), \
                contextlib.redirect_stdout(out):
            ytgui.main()
        return browser, out.getvalue()

    def test_second_start_opens_running_page(self):
        browser, out = self.start_again()
        browser.assert_called_once_with(self.s.base)
        self.assertIn("läuft schon", out)
        browser, _ = self.start_again("--no-browser")
        browser.assert_not_called()

    def test_other_program_on_port_gives_clear_message(self):
        srv = HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)  # antwortet auf alles mit einem Fehler
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        with mock.patch.object(config, "PORT", srv.server_address[1]), \
                mock.patch.object(BaseHTTPRequestHandler, "log_message"), self.assertRaises(SystemExit) as e:
            self.start_again()
        self.assertIn(f"Port {srv.server_address[1]} ist nicht verfügbar", str(e.exception))


class Security(ServerTest):
    def test_foreign_host_rejected(self):
        code, _, _ = self.raw_get("/api/config", host=f"evil.example:{config.PORT}")
        self.assertEqual(code, 403)

    def test_foreign_origin_rejected(self):
        code, r = self.s.request("/api/info", {"url": "x"}, {"Origin": "http://evil.example"})
        self.assertEqual((code, r["error"]), (403, "forbidden"))

    def test_own_origin_allowed(self):
        code, _ = self.s.request("/api/info", {"url": "x"}, {"Origin": self.s.base})
        self.assertEqual(code, 200)

    def test_dirs_foreign_origin_rejected(self):
        code, r = self.s.request("/api/dirs", {"path": "/"}, {"Origin": "http://evil.example"})
        self.assertEqual((code, r["error"]), (403, "forbidden"))

    def test_mkdir_foreign_origin_rejected(self):
        target = Path(self.s.tmp.name) / "fremd"
        code, _ = self.s.request("/api/mkdir", {"parent": self.s.tmp.name, "name": "fremd"},
                                 {"Origin": "http://evil.example"})
        self.assertEqual(code, 403)
        self.assertFalse(target.exists())

    def test_unknown_browser_rejected(self):
        for path in ("/api/info", "/api/download"):
            with self.subTest(path=path):
                code, r = self.s.request(path, {"url": "x", "cookies": "; rm -rf /"})
                self.assertEqual((code, r["error"]), (400, "Unbekannter Browser."))


class Info(ServerTest):
    def test_config(self):
        code, r = self.s.request("/api/config")
        self.assertEqual((code, r["default_dir"]), (200, config.DEFAULT_DIR))

    def test_playlist(self):
        code, st = self.s.load("https://example.com/pl")
        self.assertEqual((code, st["state"]), (200, "done"))
        self.assertEqual((st["title"], st["page"], st["item"], st["total"]),
                         ("Test-Playlist", 3, 5, 5), "Fortschritt aus dem Protokoll")
        r = st["result"]
        self.assertTrue(r["playlist"])
        self.assertEqual(r["title"], "Test-Playlist")
        e = r["entries"]
        self.assertEqual(len(e), 4, "null-Eintrag wird übersprungen")
        self.assertEqual([x["index"] for x in e], [1, 2, 4, 5], "Index = Position in der Playlist")
        self.assertEqual(e[0]["thumb"], "https://i.ytimg.com/vi/yt1/mqdefault.jpg")
        self.assertEqual(e[1]["thumb"], "https://img/mittel.jpg", "kleinstes Bild ab 160 px")
        self.assertEqual(e[1]["channel"], "K2", "uploader als Ersatz für channel")
        self.assertEqual(e[2]["thumb"], "", "nur http(s)-Bilder")

    def test_single_video(self):
        code, st = self.s.load("https://example.com/video")
        self.assertEqual((code, st["state"]), (200, "done"))
        r = st["result"]
        self.assertFalse(r["playlist"])
        self.assertEqual(r["entries"][0]["title"], "Einzelvideo")

    def test_yt_dlp_error_is_shown(self):
        with FakeEnv(FAKE_YTDLP="error"):
            _, st = self.s.load("https://example.com/pl")
        self.assertEqual((st["state"], st["error"]), ("error", "ERROR: [youtube] abc: Video unavailable"))
        self.assertNotIn("result", st)

    def test_cookies_passed_to_yt_dlp(self):
        with tempfile.TemporaryDirectory() as d:
            args_file = Path(d) / "args.json"
            with FakeEnv(FAKE_ARGS=str(args_file)):
                self.s.load("https://example.com/video", cookies="firefox")
            args = json.loads(args_file.read_text())
        self.assertIn("-J", args)
        self.assertEqual(args[args.index("--cookies-from-browser") + 1], "firefox")
        self.assertEqual(args[-2:], ["--", "https://example.com/video"])

    def test_cancel_stops_loading(self):
        with FakeEnv(FAKE_YTDLP="slow"):  # offen lassen, bis yt-dlp im Thread gestartet ist
            code, r = self.s.request("/api/info", {"url": "https://example.com/pl"})
            self.assertEqual(code, 200)
            tid = r["task"]
            self.assertTrue(wait_for(lambda: self.s.request(f"/api/info?id={tid}")[1]["page"] >= 1),
                            "Fortschritt schon während des Ladens")
        proc = tasks.infos[tid]["proc"]
        self.s.request("/api/info/cancel", {"task": tid})
        self.assertTrue(wait_for(lambda: self.s.request(f"/api/info?id={tid}")[1]["state"] == "cancelled"))
        self.assertTrue(wait_for(lambda: not pid_alive(proc.pid)), "yt-dlp beendet")

    def test_unknown_task(self):
        code, r = self.s.request("/api/info?id=nichtda")
        self.assertEqual(code, 404)
        code, _ = self.s.request("/api/info/cancel", {"task": "nichtda"})
        self.assertEqual(code, 200)

    def test_cancel_foreign_origin_rejected(self):
        code, _ = self.s.request("/api/info/cancel", {"task": "x"}, {"Origin": "http://evil.example"})
        self.assertEqual(code, 403)

    def test_empty_url(self):
        code, r = self.s.request("/api/info", {"url": "  "})
        self.assertEqual((code, r["error"]), (400, "Bitte einen Link eingeben."))


class Tools(ServerTest):
    def setUp(self):
        tools.latest.clear()
        tools.tool_cache.clear()
        for name in ("deno", "ffmpeg", "ffprobe"):
            (config.TOOLS_DIR / (name + config.EXE)).unlink(missing_ok=True)
        shutil.rmtree(Path(self.s.tmp.name) / "github", ignore_errors=True)  # kein Release da

    def test_status(self):
        code, r = self.s.request("/api/tools")
        self.assertEqual(code, 200)
        self.assertEqual(r["ytdlp"], {"found": True, "path": config.YTDLP, "version": "2099.01.01",
                                      "latest": "", "update": False})
        self.assertFalse(r["deno"]["found"])
        self.assertFalse(r["ffmpeg"]["found"])
        self.assertEqual((r["task"]["state"], r["dir"]), ("idle", str(config.TOOLS_DIR)))

    def test_update_available(self):
        tools.latest.update(ytdlp="2100.01.01", deno="9.0.0")
        r = self.s.request("/api/tools")[1]
        self.assertEqual((r["ytdlp"]["latest"], r["ytdlp"]["update"]), ("2100.01.01", True))
        self.assertFalse(r["deno"]["update"], "fehlt → Installieren statt Aktualisieren")
        tools.latest["ytdlp"] = "2099.01.01"
        self.assertFalse(self.s.request("/api/tools")[1]["ytdlp"]["update"])

    def test_install_deno(self):
        self.s.fake_release("3.0.0")
        code, _ = self.s.request("/api/tools/run", {"tool": "deno", "action": "install"})
        self.assertEqual(code, 200)
        st = self.s.wait_tool()
        self.assertEqual((st["task"]["state"], st["task"]["message"]), ("done", "deno 3.0.0 installiert."))
        self.assertEqual((st["deno"]["found"], st["deno"]["version"]), (True, "3.0.0"))
        self.assertEqual(os.listdir(config.TOOLS_DIR), ["deno" + config.EXE], "keine .part/.download-Reste")

    def test_install_ffmpeg_with_ffprobe(self):
        self.s.fake_release("7.1.1", key="ffmpeg")
        code, _ = self.s.request("/api/tools/run", {"tool": "ffmpeg", "action": "install"})
        self.assertEqual(code, 200)
        st = self.s.wait_tool()
        self.assertEqual((st["task"]["state"], st["task"]["message"]), ("done", "ffmpeg 7.1.1 installiert."))
        self.assertEqual((st["ffmpeg"]["found"], st["ffmpeg"]["version"]), (True, "7.1.1"))
        # nur die beiden Programme, ohne Unterordner aus dem Archiv und ohne Reste
        self.assertEqual(sorted(os.listdir(config.TOOLS_DIR)), ["ffmpeg" + config.EXE, "ffprobe" + config.EXE])

    def test_install_bad_checksum_installs_nothing(self):
        for key in ("deno", "ffmpeg"):
            with self.subTest(key=key):
                self.s.fake_release(bad_sum=True, key=key)
                self.s.request("/api/tools/run", {"tool": key, "action": "install"})
                st = self.s.wait_tool()
                self.assertEqual(st["task"]["state"], "error")
                self.assertIn("Prüfsumme", st["task"]["message"])
                self.assertEqual(os.listdir(config.TOOLS_DIR), [])

    def test_install_offline(self):
        self.s.request("/api/tools/run", {"tool": "deno", "action": "install"})  # kein Release da
        st = self.s.wait_tool()
        self.assertEqual(st["task"]["state"], "error")
        self.assertTrue(st["task"]["message"].startswith("deno: "))

    def test_update_yt_dlp(self):
        args = Path(self.s.tmp.name) / "args.json"
        with FakeEnv(FAKE_ARGS=str(args)):
            self.s.request("/api/tools/run", {"tool": "ytdlp", "action": "update"})
            st = self.s.wait_tool()
        self.assertEqual(st["task"]["message"], "yt-dlp 2099.01.01 aktualisiert.")
        self.assertEqual(json.loads(args.read_text()), ["-U"])

    def test_update_error_is_shown(self):
        with FakeEnv(FAKE_YTDLP="error"):
            self.s.request("/api/tools/run", {"tool": "ytdlp", "action": "update"})
            st = self.s.wait_tool()
        self.assertEqual(st["task"]["state"], "error")
        self.assertIn("pip", st["task"]["message"])

    def test_invalid_requests_rejected(self):
        for body in ({"tool": "rm", "action": "install"}, {"tool": "deno", "action": "kaputt"},
                     {"tool": "ffmpeg", "action": "update"}, {}):
            with self.subTest(body=body):
                self.assertEqual(self.s.request("/api/tools/run", body)[0], 400)
        code, _ = self.s.request("/api/tools/run", {"tool": "deno", "action": "install"},
                                 {"Origin": "http://evil.example"})
        self.assertEqual(code, 403)

    def test_no_install_during_download_and_no_download_during_install(self):
        with FakeEnv(FAKE_YTDLP="slow", FAKE_CHILD=str(Path(self.s.tmp.name) / "child.pid")):
            jid = self.s.start()
            code, r = self.s.request("/api/tools/run", {"tool": "ytdlp", "action": "update"})
            self.assertEqual(code, 400)
            self.assertIn("warten", r["error"])
            self.s.request("/api/cancel", {"job": jid})
            self.s.wait(jid)
        tools.tool_task["state"] = "running"
        try:
            code, r = self.s.request("/api/info", {"url": "https://example.com/pl"})
            self.assertEqual(code, 400)
            self.assertIn("installiert oder aktualisiert", r["error"])
        finally:
            tools.tool_task["state"] = "idle"

    def test_missing_yt_dlp(self):
        old, config.YTDLP = config.YTDLP, str(config.TOOLS_DIR / "yt-dlp")
        try:
            r = self.s.request("/api/tools?fresh=1")[1]
            self.assertFalse(r["ytdlp"]["found"])
            code, r = self.s.request("/api/info", {"url": "https://example.com/pl"})
            self.assertEqual(code, 400)
            self.assertIn("Installieren", r["error"])
        finally:
            config.YTDLP = old


class Dirs(ServerTest):
    def test_dirs(self):
        base = Path(self.s.tmp.name)
        (base / "ordner").mkdir(exist_ok=True)
        code, r = self.s.request("/api/dirs", {"path": str(base)})
        self.assertEqual(code, 200)
        self.assertIn("ordner", r["dirs"])
        self.assertEqual(r["path"], str(base))

    def test_default_is_default_dir(self):
        code, r = self.s.request("/api/dirs", {})
        self.assertEqual((code, r["wanted"]), (200, config.DEFAULT_DIR))
        self.assertFalse(Path(config.DEFAULT_DIR).exists(), "wird nicht angelegt")


    def test_mkdir(self):
        base = self.s.tmp.name
        code, r = self.s.request("/api/mkdir", {"parent": base, "name": "Hörbücher"})
        self.assertEqual(code, 200)
        self.assertTrue((Path(base) / "Hörbücher").is_dir())
        self.assertEqual(r["path"], base, "bleibt im aktuellen Ordner")
        self.assertIn("Hörbücher", r["dirs"])

        code, r = self.s.request("/api/mkdir", {"parent": base, "name": "Hörbücher"})
        self.assertEqual((code, r["error"]), (400, "„Hörbücher“ gibt es schon."))
        code, r = self.s.request("/api/mkdir", {"parent": base, "name": "../raus"})
        self.assertEqual((code, r["error"]), (400, "Ungültiger Ordnername."))
        self.assertFalse((Path(base).parent / "raus").exists())


class Download(ServerTest):
    def test_complete_download(self):
        with tempfile.TemporaryDirectory() as d:
            args_file, outdir = Path(d) / "args.json", Path(d) / "neu" / "ordner"
            with FakeEnv(FAKE_ARGS=str(args_file)):
                st = self.s.wait(self.s.start(indices=[3, 1], outdir=str(outdir), archive=True))
            self.assertEqual(st["state"], "done")
            self.assertTrue(st["message"].startswith("Fertig"))
            self.assertEqual((st["item"], st["total"], st["skipped"]), (2, 2, 1))
            self.assertEqual(st["current"], "A.mp3", "Dateiname nach Konvertierung")
            self.assertEqual(st["percent"], 100.0)
            self.assertTrue(outdir.is_dir(), "Zielordner wird angelegt")
            args = json.loads(args_file.read_text())
            self.assertEqual(args[args.index("-I") + 1], "1,3")
            self.assertEqual(args[args.index("--download-archive") + 1], str(outdir / "archiv.txt"))
            self.assertEqual(args[-2:], ["--", "https://example.com/pl"])

    def test_error_download(self):
        with FakeEnv(FAKE_YTDLP="error"):
            st = self.s.wait(self.s.start())
        self.assertEqual((st["state"], st["errors"]), ("error", 1))
        self.assertIn("1 Fehler", st["message"])

    def test_whatsapp_converts_after_download(self):
        # Fake-yt-dlp schreibt A.mp4 in die Dateiliste; ffmpeg fehlt im Test → verständlicher Fehler
        with tempfile.TemporaryDirectory() as d:
            args_file = Path(d) / "args.json"
            with FakeEnv(FAKE_ARGS=str(args_file)):
                st = self.s.wait(self.s.start(format="video_whatsapp", outdir=d))
            args = json.loads(args_file.read_text())
            i = args.index("--print-to-file")
            self.assertEqual(args[i + 1], "after_move:filepath")
            self.assertLess(i, args.index("--"))
            self.assertFalse(Path(args[i + 2].replace("%%", "%")).exists(), "Dateiliste wird gelöscht")
        self.assertEqual((st["state"], st["errors"]), ("error", 1))
        self.assertTrue(any("[Umwandeln]" in l and "ffmpeg fehlt" in l for l in st["log"]))

    def test_other_formats_not_converted(self):
        with tempfile.TemporaryDirectory() as d:
            args_file = Path(d) / "args.json"
            with FakeEnv(FAKE_ARGS=str(args_file)):
                st = self.s.wait(self.s.start(format="video_720", outdir=d))
            self.assertNotIn("--print-to-file", json.loads(args_file.read_text()))
        self.assertEqual(st["state"], "done")

    def test_invalid_request_creates_nothing(self):
        outdir = Path(self.s.tmp.name) / "darf-nicht-entstehen"
        code, r = self.s.request("/api/download", {"url": "u", "playlist": True, "indices": [],
                                                   "outdir": str(outdir)})
        self.assertEqual((code, r["error"]), (400, "Keine Videos ausgewählt."))
        self.assertFalse(outdir.exists())

    def test_log_is_incremental(self):
        jid = self.s.start()
        st = self.s.wait(jid)
        _, full = self.s.request(f"/api/job?id={jid}&since=0")
        self.assertTrue(full["log"][0].startswith("$ "), "erste Zeile ist der Befehl")
        self.assertFalse(any(l.startswith("[prog]") for l in full["log"]), "Fortschritt nicht im Log")
        self.assertEqual(len(full["log"]), full["nlog"])
        _, none = self.s.request(f"/api/job?id={jid}&since={st['nlog']}")
        self.assertEqual(none["log"], [])

    def test_unknown_job(self):
        code, r = self.s.request("/api/job?id=gibtsnicht")
        self.assertEqual(code, 404)
        self.assertIn("unbekannt", r["error"])

    def test_old_jobs_are_pruned(self):
        old = download.MAX_JOBS
        download.MAX_JOBS = 3
        try:
            ids = []
            for _ in range(5):
                ids.append(self.s.start())
                self.s.wait(ids[-1])
            self.assertLessEqual(len(tasks.jobs), 3)
            self.assertIn(ids[-1], tasks.jobs, "neuester Job bleibt")
        finally:
            download.MAX_JOBS = old
            for jid in list(tasks.jobs):
                self.s.wait(jid)


class Cancel(ServerTest):
    def test_cancel_stops_yt_dlp_and_child_processes(self):
        with tempfile.TemporaryDirectory() as d:
            child_file = Path(d) / "child.pid"
            with FakeEnv(FAKE_YTDLP="slow", FAKE_CHILD=str(child_file)):
                jid = self.s.start()
                self.assertTrue(wait_for(child_file.exists), "Kindprozess gestartet")
            child = int(child_file.read_text())
            self.assertEqual(self.s.request("/api/active")[1]["job"], jid)

            self.s.request("/api/cancel", {"job": jid})
            st = self.s.wait(jid)
            self.assertEqual((st["state"], st["message"]), ("cancelled", "Abgebrochen."))
            self.assertTrue(wait_for(lambda: not pid_alive(child)), "Kindprozess (ffmpeg) beendet")
            self.assertIsNone(self.s.request("/api/active")[1]["job"])

    def test_cancel_unknown_job_is_harmless(self):
        self.assertEqual(self.s.request("/api/cancel", {"job": "nix"}), (200, {"ok": True}))


if __name__ == "__main__":
    unittest.main()
