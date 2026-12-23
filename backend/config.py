"""Einstellungen. Zum Anpassen einfach hier ändern.

Die anderen Module lesen die Werte immer als `config.NAME` (nicht per `from config import …`),
damit Änderungen zur Laufzeit – z.B. durch die Tests – überall ankommen.
"""
import os
import shutil
from pathlib import Path

HOST, PORT = "127.0.0.1", 8765
EXE = ".exe" if os.name == "nt" else ""
# Hierhin installiert die GUI fehlende Programme (Linux/macOS wie üblich ~/.local/bin).
# main() hängt den Ordner an den PATH an, damit yt-dlp dort installiertes deno/ffmpeg findet.
TOOLS_DIR = (Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "yt-dlp-gui" / "bin"
             if os.name == "nt" else Path.home() / ".local" / "bin")
YTDLP = shutil.which("yt-dlp") or str(TOOLS_DIR / ("yt-dlp" + EXE))
# JS-Laufzeit, die yt-dlp für YouTube braucht; gesucht wie von yt-dlp selbst (über PATH)
DENO = "deno"
# Für MP3/Sonos, Cover, Zusammenfügen von Bild und Ton; yt-dlp braucht auch ffprobe (liegt daneben)
FFMPEG = "ffmpeg"
FFPROBE = "ffprobe"
DEFAULT_DIR = str(Path.home() / "Downloads" / "yt-dlp")
# Frontend (HTML/CSS/JS) liegt in static/ im Projektordner
STATIC_DIR = (Path(__file__).parent.parent / "static").resolve()

# Sonos-Einstellungen (ursprünglich aus ~/.config/yt-dlp/sonos.conf übernommen, Stand 18.12.2026).
# Die GUI benutzt nur diese eingebauten Einstellungen, keine externe Config-Datei.
# Zum Anpassen: einfach hier ändern – gleiches Format wie eine yt-dlp-Config.
SONOS_BUILTIN = r'''
# MP3 mit Sonos-tauglichem Cover und Album-Tags
-x
--audio-format mp3
--audio-quality 0
--embed-metadata
--embed-thumbnail
--convert-thumbnails jpg
# Cover: quadratisch aus der Mitte zuschneiden, 600x600 JPEG
--ppa "ThumbnailsConvertor+FFmpeg_o:-c:v mjpeg -qmin 1 -qscale:v 3 -vf crop=\"'if(gt(ih,iw),iw,ih)':'if(gt(iw,ih),ih,iw)'\",scale=600:600"
# Album = Album falls vorhanden, sonst Videotitel
--parse-metadata "%(album,title)s:%(album)s"
# Albuminterpret = Albuminterpret/Interpret/Kanal
--parse-metadata "%(album_artist,artist,uploader)s:%(album_artist)s"
-o "%(title)s.%(ext)s"
'''

# Namen von Videoformaten fangen mit „video_“ an: Danach richten sich das Archiv (download.archive_name)
# und das Häkchen „Playlist als ein Album“ (nur bei Audio; ebenso in static/app.js).
FORMATS = {
    # Sonos: Einstellungen aus SONOS_BUILTIN (siehe download.sonos_args); -o/-P der GUI haben Vorrang
    "sonos": None,
    # -t mp4 nimmt sonst H.264 vor höherer Auflösung (YouTube: dann höchstens 1080p statt 4K)
    "video_best": ["-t", "mp4", "-S", "res,fps"],
    "video_1080": ["-t", "mp4", "-f", "bv*[height<=1080]+ba/b[height<=1080]/b"],
    "video_720": ["-t", "mp4", "-f", "bv*[height<=720]+ba/b[height<=720]/b"],
    # WhatsApp/Handy: H.264 bevorzugt (-t mp4); gibt es keins, wandelt download.convert_file um
    "video_whatsapp": ["-t", "mp4", "-f", "bv*[height<=720]+ba/b[height<=720]/b"],
    "audio_mp3": ["-t", "mp3", "--embed-metadata", "--embed-thumbnail"],
    "audio_orig": ["-f", "ba/b", "-x", "--embed-metadata"],
}
# Playlist als ein Album: gleicher Albumname und Albuminterpret bei allen Titeln, sonst zerfällt das Album.
# Kommt nach den Optionen des Formats und überschreibt damit Album/Albuminterpret aus SONOS_BUILTIN.
ALBUM_ARGS = ["--parse-metadata", "%(playlist_title)s:%(album)s",
              "--parse-metadata", "Verschiedene Interpreten:%(album_artist)s",
              "--parse-metadata", "%(playlist_index)s:%(track_number)s"]
# Diese Formate werden nach dem Download in H.264/AAC umgewandelt, falls nötig
CONVERT_FORMATS = {"video_whatsapp"}
COOKIE_BROWSERS = {"", "firefox", "chrome", "chromium", "brave", "edge", "opera", "vivaldi"}
