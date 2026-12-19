"""Tests für backend/folders.py – Ordner: Unterordner auflisten, Namen für neue Ordner prüfen.

Start:  python3 -m unittest discover -s tests   (im Projektordner)
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend import folders  # noqa: E402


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
        r = folders.list_dirs(str(self.d))
        self.assertEqual(r["dirs"], ["Alpha", "beta", "gamma"])
        self.assertEqual((r["path"], r["wanted"], r["parent"]), (str(self.d), str(self.d), str(self.d.parent)))

    def test_missing_folder_shows_nearest_existing_parent(self):
        wanted = self.d / "neu" / "tiefer"
        r = folders.list_dirs(str(wanted))
        self.assertEqual((r["path"], r["wanted"]), (str(self.d), str(wanted)))
        self.assertFalse((self.d / "neu").exists(), "legt nichts an")

    def test_file_and_dotdot(self):
        self.assertEqual(folders.list_dirs(str(self.d / "datei.txt"))["path"], str(self.d))
        self.assertEqual(folders.list_dirs(str(self.d / "beta" / ".."))["path"], str(self.d))

    def test_home_and_root(self):
        self.assertEqual(folders.list_dirs("~")["path"], str(Path.home()))
        self.assertIsNone(folders.list_dirs("/")["parent"])


class NewDirPath(unittest.TestCase):
    def test_valid_name(self):
        with tempfile.TemporaryDirectory() as d:
            p = folders.new_dir_path(d, "  Neue Musik ")
            self.assertEqual(p, Path(d) / "Neue Musik")
            self.assertFalse(p.exists(), "legt nichts an")

    def test_invalid_names(self):
        with tempfile.TemporaryDirectory() as d:
            for bad in ("", "  ", ".", "..", "a/b", "../raus", "/etc", "x\0y", None):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    folders.new_dir_path(d, bad)

    def test_parent_must_exist(self):
        for parent in ("", "relativ", "/gibt/es/nicht"):
            with self.subTest(parent=parent), self.assertRaises(ValueError):
                folders.new_dir_path(parent, "x")


if __name__ == "__main__":
    unittest.main()
