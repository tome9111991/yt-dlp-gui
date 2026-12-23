"""Browser-Tests: klickt die Oberfläche in einem headless Firefox durch.

Nur auf Wunsch, weil langsamer und Firefox nötig:
    YTGUI_UI=1 python3 -m unittest discover -s tests
Screenshots bei Bedarf: YTGUI_SHOTS=/ein/ordner
"""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from helpers import FakeEnv, Server, pid_alive, wait_for

ENABLED = os.environ.get("YTGUI_UI") == "1" and shutil.which("firefox")


@unittest.skipUnless(ENABLED, "Browser-Tests: mit YTGUI_UI=1 einschalten (braucht Firefox)")
class UI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from marionette import Firefox
        cls.s = Server()
        cls.ff = Firefox()

    @classmethod
    def tearDownClass(cls):
        cls.ff.close()
        cls.s.stop()

    # --- Hilfen ---
    def states(self):
        return self.ff.js("return info.entries.map(e => e.on)")

    def text(self, el_id):
        return self.ff.js(f"return document.getElementById('{el_id}').textContent")

    def set_input(self, el_id, value):
        self.ff.js(f"const el = $('{el_id}'); el.value = {value!r}; el.dispatchEvent(new Event('input'))")

    def load_playlist(self):
        self.ff.go(self.s.base)
        self.ff.js("$('maxdur').value = ''; $('words').value = ''; "
                   "$('url').value = 'https://example.com/pl'; $('load').click()")
        self.assertTrue(self.ff.wait("info && $('tbody').children.length === 4"), "Liste geladen")

    def shot(self, name):
        if os.environ.get("YTGUI_SHOTS"):
            self.ff.screenshot(Path(os.environ["YTGUI_SHOTS"]) / f"{name}.png")

    # --- Tests (laufen in Namensreihenfolge) ---
    def test_1_filter_and_selection(self):
        self.load_playlist()
        self.assertTrue(self.ff.js("return !document.querySelector('#tbody b')"), "HTML im Titel nicht ausgeführt")
        self.assertIn("<b>Waves</b>", self.text("tbody"))

        self.set_input("words", "live")
        self.assertTrue(self.ff.wait("!info.entries[1].on"))
        self.assertEqual(self.states(), [True, False, True, True])
        self.assertIn("„live“", self.text("tbody"))

        self.ff.js("$('tbody').children[1].querySelector('.title').click()")
        self.assertEqual(self.states(), [True, True, True, True], "Zeilenklick setzt Häkchen")

        self.set_input("maxdur", "60")
        self.assertTrue(self.ff.wait("!info.entries[2].on"))
        self.assertEqual(self.states(), [True, True, False, True], "manuelles Häkchen bleibt")
        self.assertIn("zu lang", self.text("tbody"))

        self.ff.js("$('refilter').click()")
        self.assertEqual(self.states(), [True, False, False, True], "Filter neu anwenden verwirft es")
        self.assertTrue(self.text("count").startswith("2 von 4"))
        self.shot("ui-liste")

        self.ff.js("$('none').click()")
        self.assertEqual(self.states(), [False] * 4)
        self.assertTrue(self.ff.js("return $('go').disabled"), "ohne Auswahl kein Download")
        self.ff.js("$('all').click()")
        self.assertEqual(self.states(), [True] * 4)

    def test_1a_tools(self):
        from helpers import tools
        tools.latest["ytdlp"] = "2100.01.01"  # Update verfügbar
        try:
            self.ff.go(self.s.base)
            self.assertTrue(self.ff.wait("!!$('tool-deno')"), "Programme angezeigt")
            self.assertEqual(self.text("tool-ytdlp"), "yt-dlp 2099.01.01→ 2100.01.01Aktualisieren")
            self.assertEqual(self.text("tool-deno"), "deno fehltInstallieren")
            self.assertTrue(self.ff.js("return $('tool-deno').classList.contains('miss')"))
            self.assertIn("403", self.ff.js("return $('tool-deno').firstChild.title"))
            self.assertEqual(self.text("tool-ffmpeg"), "ffmpeg fehltInstallieren")
            self.assertIn("MP3", self.ff.js("return $('tool-ffmpeg').firstChild.title"))
            self.shot("ui-programme")

            # Installieren: Meldung erscheint, danach steht die Version da
            self.s.fake_release("3.0.0")
            self.ff.js("$('tool-deno-btn').click()")
            self.assertTrue(self.ff.wait("$('toolmsg').textContent === 'deno 3.0.0 installiert.'"))
            self.assertEqual(self.text("tool-deno"), "deno 3.0.0")
            self.s.fake_release("7.1.1", key="ffmpeg")
            self.ff.js("$('tool-ffmpeg-btn').click()")
            self.assertTrue(self.ff.wait("$('toolmsg').textContent === 'ffmpeg 7.1.1 installiert.'"))
            self.assertEqual(self.text("tool-ffmpeg"), "ffmpeg 7.1.1")

            # Aktualisieren
            self.ff.js("$('tool-ytdlp-btn').click()")
            self.assertTrue(self.ff.wait("$('toolmsg').textContent === 'yt-dlp 2099.01.01 aktualisiert.'"))
            self.shot("ui-programme-fertig")
        finally:
            tools.latest.clear()

    def test_1b_sort(self):
        self.load_playlist()
        order = lambda: self.ff.js("return [...$('tbody').children].map(tr => +tr.querySelector('.n').textContent)")
        click = lambda key: self.ff.js(f"$('sort-{key}').click()")
        self.assertEqual(order(), [1, 2, 4, 5], "Standard: Playlist-Reihenfolge (Nr. 3 fehlt in der Test-Playlist)")

        click("title")  # Endloser Mix, Night Drive, Ocean Waves, Sunset Groove
        self.assertEqual(order(), [4, 2, 5, 1])
        self.assertEqual(self.ff.js("return $('sort-title').getAttribute('aria-sort')"), "ascending")
        click("title")
        self.assertEqual(order(), [1, 5, 2, 4], "zweiter Klick: absteigend")

        click("duration")  # 200, 300, 400, 7200
        self.assertEqual(order(), [5, 1, 2, 4])
        click("duration")
        self.assertEqual(order(), [4, 2, 1, 5])

        click("index")
        self.assertEqual(order(), [1, 2, 4, 5])
        click("index")
        self.assertEqual(order(), [5, 4, 2, 1])

        self.ff.js("$('tbody').children[0].querySelector('.title').click()")
        self.assertEqual(self.states(), [True, True, True, False], "Klick trifft den richtigen Eintrag")
        self.shot("ui-sortiert")

        click("title")
        self.ff.js("$('load').click()")  # ohne Neuladen der Seite
        self.assertTrue(self.ff.wait("$('sort-index').classList.contains('asc')"), "Liste neu geladen")
        self.assertEqual(order(), [1, 2, 4, 5], "neue Liste startet unsortiert")

    def test_1c_load_progress_and_cancel(self):
        self.ff.go(self.s.base)
        with FakeEnv(FAKE_YTDLP="slow"):  # langsamer Info-Abruf, hängt am Ende
            self.ff.js("$('url').value = 'https://example.com/pl'; $('load').click()")
            self.assertTrue(self.ff.wait("$('lstate').textContent.includes('Seite')"), "Seiten werden angezeigt")
            self.assertTrue(self.ff.js("return $('lbarbox').classList.contains('indet')"),
                            "wandernder Balken, solange die Gesamtzahl fehlt")
            self.assertTrue(self.ff.wait("$('lstate').textContent.includes('von 5')"), "Eintrag x von 5")
            self.assertTrue(self.ff.wait("parseFloat($('lbar').style.width) > 0"))
            self.assertFalse(self.ff.js("return $('lbarbox').classList.contains('indet')"))
            self.assertIn("Test-Playlist", self.text("ltitle"))
            self.assertTrue(self.ff.js("return $('load').disabled"), "kein zweites Laden gleichzeitig")
            self.shot("ui-laden")
            self.ff.js("$('lcancel').click()")
            self.assertTrue(self.ff.wait("$('loadmsg').textContent === 'Laden abgebrochen.'"))
        self.assertTrue(self.ff.js("return $('loadprog').classList.contains('hidden') && !$('load').disabled"))

    def test_2_download(self):
        self.load_playlist()
        out = tempfile.mkdtemp(prefix="ytgui-ui-")
        try:
            self.ff.js(f"$('outdir').value = {out!r}; $('go').click()")
            self.assertTrue(self.ff.wait("$('pstate').textContent.startsWith('Fertig')"))
            self.assertIn("1 übersprungen", self.text("pstate"))
            self.assertEqual(self.ff.js("return $('progcard').dataset.state"), "done")
            self.assertFalse(self.ff.js("return $('go').disabled"), "danach wieder freigegeben")
            self.ff.js("$('logbox').open = true")
            self.assertTrue(self.ff.wait("$('log').textContent.startsWith('$ ')"), "Log zeigt Befehl")
            self.shot("ui-fertig")
        finally:
            shutil.rmtree(out, ignore_errors=True)

    def test_2a_album_option(self):
        # „Playlist als ein Album“: nur bei Playlist + Audioformat sichtbar, wird gemerkt und mitgeschickt
        self.load_playlist()
        visible = "return !$('albumwrap').classList.contains('hidden')"
        pick = "$('format').value = '%s'; $('format').dispatchEvent(new Event('change'))"
        self.ff.js(pick % "video_720")
        self.assertFalse(self.ff.js(visible), "nicht bei Video")
        self.ff.js(pick % "sonos")
        self.assertTrue(self.ff.js(visible))
        self.ff.js("$('album').click()")
        self.shot("ui-album")
        out = tempfile.mkdtemp(prefix="ytgui-ui-")
        try:
            self.ff.js(f"$('outdir').value = {out!r}; $('go').click()")
            self.assertTrue(self.ff.wait("$('pstate').textContent.startsWith('Fertig')"))
            self.assertTrue(self.ff.js("return logLines[0].includes('Verschiedene Interpreten')"))
        finally:
            shutil.rmtree(out, ignore_errors=True)
        self.load_playlist()
        self.assertTrue(self.ff.js("return $('album').checked"), "nach Neuladen gemerkt")
        self.ff.js("$('album').click(); $('url').value = 'https://example.com/video'; $('load').click()")
        self.assertTrue(self.ff.wait("info && !info.playlist"))
        self.assertFalse(self.ff.js(visible), "nicht bei Einzelvideo")

    def test_2a_download_error(self):
        # Fehler beim Starten steht unter der Taste (kein alert), Taste ist danach wieder frei
        self.load_playlist()
        self.ff.js("info.url = ''; $('go').click()")
        self.assertTrue(self.ff.wait("$('gomsg').textContent === 'Kein Link.'"))
        self.assertTrue(self.ff.js("return $('gomsg').classList.contains('err') && !$('go').disabled"))
        self.shot("ui-startfehler")

    def test_2a_convert_progress(self):
        # Umwandeln für WhatsApp/Handy zeigt eigenen Text mit Prozent
        self.assertTrue(self.ff.js("return [...$('format').options].some(o => o.value === 'video_whatsapp')"))
        self.ff.js("showStatus({state: 'running', phase: 'convert', percent: 42, log: [], nlog: 0})")
        self.assertEqual(self.text("pstate"), "Wandle für WhatsApp/Handy um … 42 %")

    def test_2b_folder_picker(self):
        self.load_playlist()
        base = tempfile.mkdtemp(prefix="ytgui-dirs-")
        try:
            for name in ("Musik", "Videos"):
                (Path(base) / name).mkdir()
            self.ff.js(f"$('outdir').value = {base + '/fehlt'!r}; $('browse').click()")
            self.assertTrue(self.ff.wait("$('dirdlg').open && $('dirlist').textContent.includes('Musik')"))
            self.assertIn("noch nicht", self.text("dirmsg"), "fehlender Ordner wird angekündigt")
            self.shot("ui-ordnerwahl")

            self.ff.js("[...$('dirlist').querySelectorAll('button')].find(b => b.textContent === 'Musik').click()")
            self.assertTrue(self.ff.wait(f"$('dirpath').value === {base + '/Musik'!r}"))
            self.assertIn("Keine Unterordner", self.text("dirlist"))
            self.ff.js("$('dirup').click()")
            self.assertTrue(self.ff.wait(f"$('dirpath').value === {base!r}"))

            # Neuer Ordner im gerade gezeigten Ordner
            self.ff.js("$('dirnewbtn').click()")
            self.assertTrue(self.ff.js("return document.activeElement === $('dirname')"), "Namensfeld hat Fokus")
            self.ff.js("$('dirname').value = 'Musik'; $('dirmake').click()")
            self.assertTrue(self.ff.wait("$('dirmsg').textContent.includes('gibt es schon')"))
            self.ff.js("$('dirname').value = 'Neu'; $('dirname').dispatchEvent("
                       "new KeyboardEvent('keydown', {key: 'Enter'}))")
            self.assertTrue(self.ff.wait("$('dirmsg').textContent === '„Neu“ angelegt.'"))
            self.assertTrue((Path(base) / "Neu").is_dir())
            self.assertEqual(self.ff.js("return $('dirpath').value"), base, "bleibt im aktuellen Ordner")
            self.assertEqual(self.ff.js("return document.activeElement.textContent"), "Neu", "neuer Ordner markiert")
            self.assertTrue(self.ff.js("return $('dirnew').classList.contains('hidden')"), "Namensfeld zu")
            self.shot("ui-neuer-ordner")

            self.ff.js("$('dircancel').click()")
            self.assertEqual(self.ff.js("return $('outdir').value"), base + "/fehlt", "Abbrechen ändert nichts")
            self.ff.js("$('browse').click()")
            self.assertTrue(self.ff.wait("$('dirdlg').open && $('dirlist').textContent.includes('Videos')"))
            self.ff.js("[...$('dirlist').querySelectorAll('button')].find(b => b.textContent === 'Videos').click()")
            self.assertTrue(self.ff.wait(f"$('dirpath').value === {base + '/Videos'!r}"))
            self.ff.js("$('dirok').click()")
            self.assertFalse(self.ff.js("return $('dirdlg').open"))
            self.assertEqual(self.ff.js("return $('outdir').value"), base + "/Videos")
            self.assertEqual(self.ff.js("return JSON.parse(localStorage.ytgui).outdir"), base + "/Videos", "gemerkt")
        finally:
            shutil.rmtree(base, ignore_errors=True)

    def test_3_resume_after_reload_and_cancel(self):
        with tempfile.TemporaryDirectory() as d:
            child_file = Path(d) / "child.pid"
            with FakeEnv(FAKE_YTDLP="slow", FAKE_CHILD=str(child_file)):
                self.s.start()
                self.assertTrue(wait_for(child_file.exists))
            self.ff.go(self.s.base)  # frisch geöffnete Seite
            self.assertTrue(self.ff.wait("!$('progcard').classList.contains('hidden')"), "Fortschritt sichtbar")
            self.assertTrue(self.ff.wait("/%|Verarbeite/.test($('pstate').textContent)"))
            self.assertTrue(self.ff.js("return !$('cancel').classList.contains('hidden')"))
            self.shot("ui-wiederaufnahme")

            self.ff.js("$('cancel').click()")
            self.assertTrue(self.ff.wait("$('pstate').textContent === 'Abgebrochen.'"))
            self.assertTrue(wait_for(lambda: not pid_alive(int(child_file.read_text()))),
                            "Kindprozess beendet")

    def test_4_server_gone(self):
        with tempfile.TemporaryDirectory() as d:
            with FakeEnv(FAKE_YTDLP="slow", FAKE_CHILD=str(Path(d) / "child.pid")):
                self.s.start()
            self.ff.go(self.s.base)
            self.assertTrue(self.ff.wait("/%|Verarbeite/.test($('pstate').textContent)"))
            self.s.stop()
            try:
                self.assertTrue(self.ff.wait("$('pstate').textContent.includes('Keine Verbindung')"),
                                "Hinweis statt Einfrieren")
                # Programme oben rechts: ebenfalls Hinweis statt still aufzugeben
                self.ff.js("loadTools()")
                self.assertTrue(self.ff.wait("$('toolmsg').textContent.includes('Keine Verbindung')"),
                                "Programme: Hinweis statt Aufgeben")
                self.shot("ui-offline")
            finally:
                type(self).s = Server()  # für tearDownClass


if __name__ == "__main__":
    unittest.main()
