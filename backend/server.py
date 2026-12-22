"""HTTP-Server: JSON-API unter /api/…, alles andere sind statische Dateien aus static/.

Der Handler prüft nur die Anfrage und ruft die passende Funktion aus den anderen Modulen auf.
"""
import json
import urllib.request
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit

from . import config, download, folders, info, tasks, tools

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


def already_running(url: str) -> bool:
    """Läuft unter `url` schon diese Oberfläche (und nicht irgendein anderes Programm)?"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # lokal nie über einen Proxy
    try:
        with opener.open(url + "/api/config", timeout=2) as r:
            return b'"default_dir"' in r.read(10000)
    except (OSError, HTTPException):
        return False


def check_cookies(b: dict) -> str:
    cookies = b.get("cookies") or ""
    if cookies not in config.COOKIE_BROWSERS:
        raise ValueError("Unbekannter Browser.")
    return cookies


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send_json(self, obj, code=200):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def check_host(self) -> bool:
        # Nur Aufrufe über 127.0.0.1/localhost zulassen (Schutz gegen DNS-Rebinding).
        host, port = config.HOST, config.PORT
        ok = self.headers.get("Host") in (None, f"{host}:{port}", f"localhost:{port}")
        if not ok:
            self.send_json({"error": "forbidden"}, 403)
        return ok

    def check_origin(self) -> bool:
        # Nur Anfragen von dieser Seite selbst zulassen (Schutz gegen fremde Webseiten).
        host, port = config.HOST, config.PORT
        ok = self.headers.get("Origin") in (None, f"http://{host}:{port}", f"http://localhost:{port}")
        if not ok:
            self.send_json({"error": "forbidden"}, 403)
        return ok

    def send_static(self, name: str):
        # Nur Dateien direkt aus static/ ausliefern (kein Zugriff außerhalb).
        f = (config.STATIC_DIR / name).resolve()
        ctype = CONTENT_TYPES.get(f.suffix)
        if f.parent != config.STATIC_DIR or not ctype or not f.is_file():
            return self.send_json({"error": "not found"}, 404)
        data = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self.check_host():
            return
        u = urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/api/job":
            job = tasks.jobs.get(q.get("id", ""))
            if not job:
                return self.send_json({"error": "Job unbekannt (Server neu gestartet?)"}, 404)
            try:
                since = int(q.get("since", 0))
            except ValueError:
                since = 0
            self.send_json(download.job_status(job, since))
        elif u.path == "/api/info":
            task = tasks.infos.get(q.get("id", ""))
            if not task:
                return self.send_json({"error": "Laden unbekannt (Server neu gestartet?)"}, 404)
            self.send_json(info.info_status(task))
        elif u.path == "/api/active":
            running = [jid for jid, j in tasks.jobs.items() if j["state"] == "running"]
            self.send_json({"job": running[-1] if running else None})
        elif u.path == "/api/config":
            self.send_json({"default_dir": config.DEFAULT_DIR})
        elif u.path == "/api/tools":
            self.send_json(tools.tools_status(fresh=q.get("fresh") == "1"))
        else:
            self.send_static(u.path.lstrip("/") or "index.html")

    def do_POST(self):
        if not (self.check_host() and self.check_origin()):
            return
        try:
            b = self.body()
            if self.path == "/api/info":
                url = (b.get("url") or "").strip()
                if not url:
                    raise ValueError("Bitte einen Link eingeben.")
                cookies = check_cookies(b)
                tools.check_ready()
                self.send_json({"task": info.start_info(url, cookies)})
            elif self.path == "/api/info/cancel":
                tasks.cancel(tasks.infos.get(b.get("task")))
                self.send_json({"ok": True})
            elif self.path == "/api/dirs":
                self.send_json(folders.list_dirs(b.get("path") or ""))
            elif self.path == "/api/mkdir":
                self.send_json(folders.make_dir(b.get("parent"), b.get("name")))
            elif self.path == "/api/download":
                check_cookies(b)
                cmd = download.build_cmd(b)
                tools.check_ready()
                folders.output_dir(b).mkdir(parents=True, exist_ok=True)
                self.send_json({"job": download.start_job(cmd, download.wants_convert(b))})
            elif self.path == "/api/tools/run":
                tools.start_tool(b.get("tool"), b.get("action"))
                self.send_json({"ok": True})
            elif self.path == "/api/cancel":
                tasks.cancel(tasks.jobs.get(b.get("job")))
                self.send_json({"ok": True})
            else:
                self.send_json({"error": "not found"}, 404)
        except Exception as e:  # noqa: BLE001
            self.send_json({"error": str(e)}, 400)
