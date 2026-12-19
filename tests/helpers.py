"""Gemeinsame Hilfen für die Tests: Server im selben Prozess mit Fake-yt-dlp starten."""
import hashlib
import io
import json
import os
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from backend import config, download, tasks, tools  # noqa: E402,F401
from backend.server import Handler  # noqa: E402

FAKE = Path(__file__).resolve().parent / "fake_yt_dlp.py"


class Server:
    """Server auf freiem Port, mit Fake-yt-dlp und temporärem Standardordner."""

    def __init__(self):
        FAKE.chmod(0o755)
        self.tmp = tempfile.TemporaryDirectory()
        config.YTDLP = str(FAKE)
        config.DEFAULT_DIR = str(Path(self.tmp.name) / "default")  # nie ~/Downloads anfassen
        # Programme: Installationsordner und „GitHub“ im temporären Ordner (siehe fake_release);
        # deno und ffmpeg fehlen, bis ein Test sie installiert – unabhängig von den echten
        config.TOOLS_DIR = Path(self.tmp.name) / "bin"
        config.DENO = str(config.TOOLS_DIR / "deno")
        config.FFMPEG = str(config.TOOLS_DIR / "ffmpeg")
        config.FFPROBE = str(config.TOOLS_DIR / "ffprobe")
        tools.GITHUB = (Path(self.tmp.name) / "github").as_uri()
        tools.tool_cache.clear()
        tools.latest.clear()
        tools.tool_task.clear()
        tools.tool_task["state"] = "idle"
        tasks.jobs.clear()
        tasks.infos.clear()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        config.PORT = self.srv.server_address[1]  # Host-/Origin-Prüfung auf diesen Port
        self.base = f"http://127.0.0.1:{config.PORT}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def stop(self):
        tasks.stop_all()
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def fake_release(self, version="3.0.0", bad_sum=False, key="deno"):
        """Legt ein Release wie auf GitHub an: deno als zip mit Skript, das die Version ausgibt;
        ffmpeg wie bei yt-dlp/FFmpeg-Builds (zip bzw. tar.xz, Programme in <ordner>/bin/)."""
        t = tools.TOOLS[key]
        asset = tools.asset_name(key)
        d = Path(self.tmp.name) / "github" / t["repo"] / "releases/latest/download"
        d.mkdir(parents=True, exist_ok=True)
        if key == "ffmpeg":
            folder = asset.split(".")[0] + "/bin/"
            files = {folder + n + config.EXE: f"#!/bin/sh\necho 'ffmpeg version {version} Copyright (c) 2000-2026'\n"
                     for n in t["files"]}
            files[folder.replace("bin/", "") + "LICENSE.txt"] = "GPL"
        else:
            files = {"deno" + config.EXE: f"#!/bin/sh\necho 'deno {version} (stable, release)'\n"}
        buf = io.BytesIO()
        if asset.endswith(".zip"):
            with zipfile.ZipFile(buf, "w") as z:
                for name, text in files.items():
                    z.writestr(name, text)
        else:
            with tarfile.open(fileobj=buf, mode="w:xz") as tf:
                for name, text in files.items():
                    info = tarfile.TarInfo(name)
                    info.size = len(text.encode())
                    tf.addfile(info, io.BytesIO(text.encode()))
        data = buf.getvalue()
        (d / asset).write_bytes(data)
        sha = hashlib.sha256(b"anders" if bad_sum else data).hexdigest()
        (d / t["sums"].format(asset=asset)).write_text(f"0000  andere-datei.zip\n{sha}  {asset}\n")

    def wait_tool(self, timeout=10):
        """Wartet, bis Installieren/Aktualisieren fertig ist, und gibt /api/tools zurück."""
        end = time.time() + timeout
        while time.time() < end:
            _, st = self.request("/api/tools")
            if st["task"]["state"] != "running":
                return st
            time.sleep(0.05)
        raise TimeoutError("Installieren läuft noch")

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
