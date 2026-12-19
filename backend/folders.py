"""Ordner: Zielordner bestimmen, Unterordner für die Ordnerauswahl auflisten, neuen Ordner anlegen."""
import os
from pathlib import Path

from . import config


def output_dir(o: dict) -> Path:
    """Zielordner aus den Optionen des Frontends (leer → Standardordner)."""
    return Path(o.get("outdir") or config.DEFAULT_DIR).expanduser()


def list_dirs(path: str) -> dict:
    """Unterordner von `path` für die Ordnerauswahl (nur lesen, ohne Nebeneffekte).

    Gibt es `path` (noch) nicht, wird der nächste vorhandene übergeordnete Ordner gezeigt
    (`path` im Ergebnis); `wanted` ist dann der gewünschte, noch fehlende Ordner.
    Versteckte Ordner (mit Punkt) werden ausgelassen.
    """
    wanted = p = Path(os.path.abspath(Path(path or config.DEFAULT_DIR).expanduser()))
    while not p.is_dir() and p != p.parent:
        p = p.parent
    try:
        dirs = sorted((c.name for c in p.iterdir()
                       if not c.name.startswith(".") and c.is_dir()), key=str.casefold)
    except OSError:
        raise ValueError(f"Kein Zugriff auf {p}") from None
    return {"path": str(p), "wanted": str(wanted), "parent": str(p.parent) if p != p.parent else None,
            "home": str(Path.home()), "dirs": dirs}


def new_dir_path(parent: str, name: str) -> Path:
    """Prüft den Namen für „Neuer Ordner“ und gibt den vollen Pfad zurück (legt nichts an)."""
    name = (name or "").strip()
    if not name:
        raise ValueError("Bitte einen Namen eingeben.")
    if name in (".", "..") or "/" in name or os.sep in name or "\0" in name:
        raise ValueError("Ungültiger Ordnername.")
    p = Path(parent or "").expanduser()
    if not p.is_absolute() or not p.is_dir():
        raise ValueError("Übergeordneter Ordner nicht gefunden.")
    return p / name


def make_dir(parent: str, name: str) -> dict:
    """Legt „Neuer Ordner“ an und gibt den Inhalt von `parent` zurück (dort bleibt die Auswahl)."""
    p = new_dir_path(parent, name)
    try:
        p.mkdir()
    except FileExistsError:
        raise ValueError(f"„{p.name}“ gibt es schon.") from None
    except OSError as e:
        raise ValueError(f"Ordner konnte nicht angelegt werden: {e.strerror}") from None
    return list_dirs(str(p.parent))
