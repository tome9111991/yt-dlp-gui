"""Gemeinsame Hilfen für die Tests: Server im selben Prozess mit Fake-yt-dlp starten."""
import json
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import ytgui  # noqa: E402

FAKE = Path(__file__).resolve().parent / "fake_yt_dlp.py"


class Server:
    """ytgui-Server auf freiem Port, mit Fake-yt-dlp und temporärem Standardordner."""

    def __init__(self):
        FAKE.chmod(0o755)
        self.tmp = tempfile.TemporaryDirectory()
        ytgui.YTDLP = str(FAKE)
        ytgui.DENO = "ytgui-test-kein-deno"  # gilt als fehlend; unabhängig vom echten deno
        ytgui.DEFAULT_DIR = str(Path(self.tmp.name) / "default")  # nie ~/Downloads anfassen
        ytgui.jobs.clear()
        ytgui.infos.clear()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), ytgui.Handler)
        ytgui.PORT = self.srv.server_address[1]  # Host-/Origin-Prüfung auf diesen Port
        self.base = f"http://127.0.0.1:{ytgui.PORT}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def stop(self):
        ytgui.stop_all()
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def request(self, path, body=None, headers=None):
        """Gibt (Statuscode, JSON) zurück; Fehlerstatus wirft keine Exception."""
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, headers=headers or {})
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def load(self, url, timeout=10, **opts):
        """Lädt Infos wie das Frontend (starten, abfragen) und gibt den Endstatus zurück."""
        code, r = self.request("/api/info", {"url": url, **opts})
        if code != 200:
            return code, r
        end = time.time() + timeout
        while time.time() < end:
            code, st = self.request(f"/api/info?id={r['task']}")
            if st.get("state") != "running":
                return code, st
            time.sleep(0.05)
        raise TimeoutError("Laden läuft noch")

    def start(self, **opts):
        """Startet einen Download und gibt die Job-ID zurück."""
        body = {"url": "https://example.com/pl", "playlist": True, "indices": [1, 2],
                "format": "audio_mp3", "outdir": str(Path(self.tmp.name) / "out")}
        body.update(opts)
        code, r = self.request("/api/download", body)
        assert code == 200, r
        return r["job"]

    def wait(self, jid, timeout=10):
        """Wartet, bis der Job nicht mehr läuft, und gibt seinen Status zurück."""
        end = time.time() + timeout
        while time.time() < end:
            _, st = self.request(f"/api/job?id={jid}")
            if st.get("state") != "running":
                return st
            time.sleep(0.1)
        raise TimeoutError(f"Job {jid} läuft noch")


def wait_for(cond, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.1)
    return False


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # Zombie zählt als beendet
    try:
        return Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z"
    except FileNotFoundError:
        return False


class FakeEnv:
    """Setzt Umgebungsvariablen für das Fake-yt-dlp und stellt sie danach wieder her."""

    def __init__(self, **env):
        self.env, self.old = env, {}

    def __enter__(self):
        for k, v in self.env.items():
            self.old[k] = os.environ.get(k)
            os.environ[k] = v
        return self

    def __exit__(self, *exc):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
