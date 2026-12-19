"""Tests für backend/tools.py – Programme: Versionen vergleichen, passende Release-Datei und Prüfsumme finden.

Start:  python3 -m unittest discover -s tests   (im Projektordner)
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend import tools  # noqa: E402


class Tools(unittest.TestCase):
    def test_parse_version(self):
        self.assertEqual(tools.parse_version("2026.12.12\n"), "2026.12.12")
        self.assertEqual(tools.parse_version("deno 2.9.9 (stable, release)\nv8 15.8.62.23\n"), "2.9.9")
        self.assertEqual(tools.parse_version("kaputt"), "")

    def test_parse_version_ffmpeg(self):
        # nicht „15.2.0“ aus „built with gcc 15.2.0“ nehmen
        cases = [("ffmpeg version 7.1.2-0+deb13u1 Copyright (c) 2000-2025\nbuilt with gcc 14.2.0", "7.1.2"),
                 ("ffmpeg version n7.1 Copyright (c) 2000-2024\nbuilt with gcc 14.2.1", "7.1"),
                 ("ffmpeg version N-122103-g1a2b3c4d5e-20261218 Copyright (c) 2000-2026\n"
                  "built with gcc 15.2.0 (crosstool-NG 1.28.0)", "2026-12-18"),
                 ("ffmpeg version git-abc Copyright\nbuilt with gcc 15.2.0", "git-abc")]
        for out, want in cases:
            with self.subTest(out=out):
                self.assertEqual(tools.parse_version(out), want)

    def test_version_from_url(self):
        self.assertEqual(tools.version_from_url("https://github.com/yt-dlp/yt-dlp/releases/tag/2026.12.12"),
                         "2026.12.12")
        self.assertEqual(tools.version_from_url("https://github.com/denoland/deno/releases/tag/v2.9.9"), "2.9.9")
        self.assertEqual(tools.version_from_url("https://github.com/denoland/deno/releases"), "")

    def test_is_newer(self):
        self.assertTrue(tools.is_newer("2.10.0", "2.9.9"))  # als Zahlen, nicht als Text
        self.assertTrue(tools.is_newer("2027.01.05", "2026.12.12"))
        self.assertFalse(tools.is_newer("2026.12.12", "2026.12.12"))
        self.assertFalse(tools.is_newer("2026.12.12", "2026.12.12.123456"))  # Nightly ist neuer
        self.assertFalse(tools.is_newer("", "2.9.9"))
        self.assertFalse(tools.is_newer("2.9.9", ""))

    def test_asset_name(self):
        cases = [("ytdlp", "Linux", "x86_64", "yt-dlp_linux"),
                 ("ytdlp", "Linux", "aarch64", "yt-dlp_linux_aarch64"),
                 ("ytdlp", "Windows", "AMD64", "yt-dlp.exe"),
                 ("ytdlp", "Windows", "ARM64", "yt-dlp_arm64.exe"),
                 ("ytdlp", "Darwin", "arm64", "yt-dlp_macos"),
                 ("deno", "Linux", "x86_64", "deno-x86_64-unknown-linux-gnu.zip"),
                 ("deno", "Windows", "AMD64", "deno-x86_64-pc-windows-msvc.zip"),
                 ("deno", "Darwin", "arm64", "deno-aarch64-apple-darwin.zip"),
                 ("ffmpeg", "Linux", "x86_64", "ffmpeg-master-latest-linux64-gpl.tar.xz"),
                 ("ffmpeg", "Linux", "aarch64", "ffmpeg-master-latest-linuxarm64-gpl.tar.xz"),
                 ("ffmpeg", "Windows", "AMD64", "ffmpeg-master-latest-win64-gpl.zip"),
                 ("ffmpeg", "Windows", "ARM64", "ffmpeg-master-latest-winarm64-gpl.zip")]
        for key, system, machine, want in cases:
            with self.subTest(key=key, system=system, machine=machine):
                self.assertEqual(tools.asset_name(key, system, machine), want)
        for system, machine in (("Linux", "armv7l"), ("FreeBSD", "x86_64")):
            with self.subTest(system=system, machine=machine), self.assertRaises(ValueError):
                tools.asset_name("deno", system, machine)
        with self.assertRaisesRegex(ValueError, "brew"):  # kein ffmpeg-Build für macOS
            tools.asset_name("ffmpeg", "Darwin", "arm64")

    def test_sha_from_sums(self):
        sums = "aaa  yt-dlp\nBBB  yt-dlp_linux\nccc *yt-dlp.exe\n"
        self.assertEqual(tools.sha_from_sums(sums, "yt-dlp_linux"), "bbb")
        self.assertEqual(tools.sha_from_sums(sums, "yt-dlp.exe"), "ccc")
        with self.assertRaises(ValueError):
            tools.sha_from_sums(sums, "yt-dlp_macos")

    def test_sha_from_sums_powershell(self):
        # deno erzeugt die Datei für Windows mit PowerShell (Get-FileHash | Format-List)
        asset = "deno-x86_64-pc-windows-msvc.zip"
        sums = ("\r\nAlgorithm : SHA256\r\nHash      : EFDEB5D7\r\n"
                f"Path      : C:\\a\\deno\\deno\\target\\release\\{asset}\r\n\r\n")
        self.assertEqual(tools.sha_from_sums(sums, asset), "efdeb5d7")
        with self.assertRaises(ValueError):
            tools.sha_from_sums(sums, "deno-aarch64-pc-windows-msvc.zip")


if __name__ == "__main__":
    unittest.main()
