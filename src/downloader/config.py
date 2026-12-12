"""Application configuration, directory paths, and runtime constants."""

from __future__ import annotations

from functools import lru_cache
import os
import sys
from pathlib import Path

APP_NAME = "MediaDownloader"
APP_VERSION = "4.0.0"

SUPPORTED_URL_PREFIXES = ("http://", "https://", "spotify:")
DEFAULT_FILENAME_TEMPLATE = "%(title)s [%(id)s].%(ext)s"
FILENAME_TEMPLATE_PRESETS = [
    ("%(title)s [%(id)s].%(ext)s", "Title + ID (Recommended)"),
    ("%(title)s.%(ext)s", "Title Only"),
    ("%(uploader)s - %(title)s.%(ext)s", "Channel/Uploader - Title"),
    ("%(upload_date>%Y-%m-%d)s - %(title)s [%(id)s].%(ext)s", "Upload Date - Title + ID"),
    ("%(playlist_title&{}/|)s%(playlist_index&{:02d} - |)s%(title)s.%(ext)s", "Playlist Subfolder + Index + Title"),
]

SPONSORBLOCK_MODES: list[tuple[str, str]] = [
    ("off", "Disabled"),
    ("mark", "Mark segments as chapters"),
    ("remove", "Remove sponsor segments"),
]
DEFAULT_SPONSORBLOCK_CATEGORIES = "sponsor,intro,outro,selfpromo,interaction"

_ENSURED_DIRS: set[Path] = set()


def _ensure_dir(path: Path) -> Path:
    """Create directory once per unique path and return it."""
    if path not in _ENSURED_DIRS:
        path.mkdir(parents=True, exist_ok=True)
        _ENSURED_DIRS.add(path)
    return path


def is_frozen() -> bool:
    """Return True when running from a PyInstaller bundle."""
    return bool(getattr(sys, "frozen", False))


@lru_cache(maxsize=1)
def get_bundle_root() -> Path:
    """Return the root directory of bundled resources (PyInstaller _MEIPASS or project root)."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    # src/downloader/config.py -> project root is 2 levels up from src/
    return Path(__file__).resolve().parents[2]


def get_app_data_dir(*, create: bool = True) -> Path:
    """Return the writable application data directory (supports MEDIADOWNLOADER_DATA_DIR override)."""
    override = os.environ.get("MEDIADOWNLOADER_DATA_DIR")
    if override:
        path = Path(override)
    else:
        import platformdirs

        path = Path(platformdirs.user_data_dir(APP_NAME, appauthor=False))
    return _ensure_dir(path) if create else path


def get_user_bin_dir(*, create: bool = True) -> Path:
    """Return the writable user bin directory (%LOCALAPPDATA%/MediaDownloader/bin)."""
    bin_dir = get_app_data_dir(create=create) / "bin"
    return _ensure_dir(bin_dir) if create else bin_dir


def get_bundled_bin_dir() -> Path:
    """Return the bundled bin directory shipped with the application."""
    return get_bundle_root() / "bin"


def get_assets_dir() -> Path:
    """Return the bundled assets directory."""
    return get_bundle_root() / "assets"


def get_fonts_dir() -> Path:
    """Return the bundled fonts directory."""
    return get_assets_dir() / "fonts"


def get_thumbnails_cache_dir() -> Path:
    """Return the writable thumbnails cache directory (%LOCALAPPDATA%/MediaDownloader/thumbnails)."""
    return _ensure_dir(get_app_data_dir() / "thumbnails")


def get_db_path() -> Path:
    """Return the SQLite database file path."""
    return get_app_data_dir() / "mediadownloader.db"


def get_default_download_dir() -> Path:
    """Return the default directory for downloaded media files."""
    downloads = Path.home() / "Downloads" / APP_NAME
    try:
        return _ensure_dir(downloads)
    except OSError:
        return _ensure_dir(get_app_data_dir() / "Downloads")
