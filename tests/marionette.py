"""Minimaler Firefox-Fernsteuerung über Marionette (nur Standardbibliothek).

Startet ein eigenes headless Firefox mit temporärem Profil; ein normal geöffnetes Firefox
wird nicht angefasst.
"""
import base64
import json
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Firefox:
    def __init__(self, width=1100, height=1200):
        self.profile = tempfile.mkdtemp(prefix="ytgui-ff-")
        port = free_port()
        Path(self.profile, "user.js").write_text(
            f'user_pref("marionette.port", {port});\n'
            'user_pref("browser.shell.checkDefaultBrowser", false);\n')
        self.proc = subprocess.Popen(
            ["firefox", "--headless", "--marionette", "--no-remote", "--profile", self.profile,
             f"--window-size={width},{height}"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        end = time.time() + 30
        while True:
            try:
                self.sock = socket.create_connection(("127.0.0.1", port), timeout=30)
                break
            except OSError:
                if time.time() > end:
                    self.close()
                    raise RuntimeError("Firefox/Marionette startet nicht")
                time.sleep(0.3)
        self.file = self.sock.makefile("rb")
        self.id = 0
        self._read()  # Begrüßung
        self.cmd("WebDriver:NewSession", {"capabilities": {}})

    def _read(self):
        n = b""
        while not n.endswith(b":"):
            c = self.file.read(1)
            if not c:
                raise RuntimeError("Marionette-Verbindung getrennt")
            n += c
        return json.loads(self.file.read(int(n[:-1])))

    def cmd(self, name, params=None):
        self.id += 1
        data = json.dumps([0, self.id, name, params or {}]).encode()
        self.sock.sendall(str(len(data)).encode() + b":" + data)
        msg = self._read()
        if msg[2]:
            raise RuntimeError(f"{name}: {msg[2]}")
        return msg[3]

    def go(self, url):
        self.cmd("WebDriver:Navigate", {"url": url})

    def js(self, body):
        """Führt body (ein Funktionsrumpf, z.B. "return info.title") im Kontext der Seite aus.

        Marionette-Skripte laufen in einer Sandbox, in der const/let-Variablen der Seite
        ($, info, …) nicht sichtbar sind. Deshalb wird der Code als <script> eingefügt und
        das Ergebnis über ein DOM-Attribut zurückgegeben.
        """
        wrapper = """
          const s = document.createElement('script');
          s.textContent = "try { document.documentElement.dataset.r = JSON.stringify({v: (function(){"
            + arguments[0] + "})()}); } catch (e) { document.documentElement.dataset.r ="
            + " JSON.stringify({err: String(e)}); }";
          document.documentElement.appendChild(s); s.remove();
          return document.documentElement.dataset.r;"""
        r = json.loads(self.cmd("WebDriver:ExecuteScript",
                                {"script": wrapper, "args": [body]})["value"] or "{}")
        if "err" in r:
            raise RuntimeError(r["err"])
        return r.get("v")

    def wait(self, js_expr, timeout=10):
        """Wartet, bis der JS-Ausdruck wahr ist."""
        end = time.time() + timeout
        while time.time() < end:
            if self.js("return " + js_expr):
                return True
            time.sleep(0.15)
        return False

    def screenshot(self, path):
        data = self.cmd("WebDriver:TakeScreenshot", {"full": True})["value"]
        Path(path).write_bytes(base64.b64decode(data))

    def close(self):
        try:
            self.cmd("Marionette:Quit")
        except Exception:  # noqa: BLE001
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        shutil.rmtree(self.profile, ignore_errors=True)
