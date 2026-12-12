"""Discovery and version utilities for FFmpeg, FFprobe, and yt-dlp."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading

from downloader.config import get_bundled_bin_dir, get_user_bin_dir, is_frozen

_CACHE_LOCK = threading.RLock()
_STAGED_FOR_DIR: Path | None = None
_FFMPEG_PATH_CACHE: dict[str, Path | None] = {}
_YTDLP_CMD_CACHE: dict[tuple[str, str], list[str]] = {}
_FFMPEG_VERSION_CACHE: dict[str, str] = {}
_YTDLP_VERSION_CACHE: dict[tuple[str, ...], str] = {}
_VERSION_RE = re.compile(r"__version__\s*=\s*['\"]([^'\"]+)['\"]")


def _creationflags() -> int:
    """Return CREATE_NO_WINDOW on Windows so child CLI processes do not flash a console."""
    if sys.platform == "win32":
        return subprocess.CREATE_NO_WINDOW
    return 0


def invalidate_binary_cache() -> None:
    """Clear cached binary paths, commands, and version strings."""
    global _STAGED_FOR_DIR
    with _CACHE_LOCK:
        _STAGED_FOR_DIR = None
        _FFMPEG_PATH_CACHE.clear()
        _YTDLP_CMD_CACHE.clear()
        _FFMPEG_VERSION_CACHE.clear()
        _YTDLP_VERSION_CACHE.clear()


def ensure_bundled_binaries_staged() -> None:
    """Copy bundled standalone yt-dlp.exe into user bin dir on first run if present."""
    global _STAGED_FOR_DIR
    user_dir = get_user_bin_dir(create=False)
    with _CACHE_LOCK:
        if _STAGED_FOR_DIR == user_dir:
            return
    exe_name = "yt-dlp.exe" if sys.platform == "win32" else "yt-dlp"
    bundled_ytdlp = get_bundled_bin_dir() / exe_name
    user_ytdlp = user_dir / exe_name
    if bundled_ytdlp.is_file() and not user_ytdlp.is_file():
        user_dir = get_user_bin_dir(create=True)
        try:
            shutil.copy2(bundled_ytdlp, user_dir / exe_name)
        except OSError:
            pass
    with _CACHE_LOCK:
        _STAGED_FOR_DIR = user_dir


def resolve_ffmpeg_path(custom_path: str = "") -> Path | None:
    """Locate ffmpeg executable across custom setting, bundled bin, user bin, and PATH."""
    key = (custom_path or "").strip()
    with _CACHE_LOCK:
        if key in _FFMPEG_PATH_CACHE:
            cached = _FFMPEG_PATH_CACHE[key]
            if cached is None or cached.is_file():
                return cached

    exe_name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    resolved: Path | None = None

    if key:
        p = Path(key)
        if p.is_dir():
            p = p / exe_name
        if p.is_file():
            resolved = p.resolve()

    if resolved is None:
        candidates = [
            get_bundled_bin_dir() / exe_name,
            get_user_bin_dir(create=False) / exe_name,
        ]
        if sys.platform == "win32":
            candidates.append(Path(r"C:\FFmpeg\bin\ffmpeg.exe"))

        for candidate in candidates:
            if candidate.is_file():
                resolved = candidate.resolve()
                break

    if resolved is None:
        which_match = shutil.which("ffmpeg")
        if which_match:
            resolved = Path(which_match).resolve()

    with _CACHE_LOCK:
        _FFMPEG_PATH_CACHE[key] = resolved
    return resolved


def resolve_ffmpeg_location_arg(custom_path: str = "") -> str | None:
    """Return the directory or binary path to pass to yt-dlp --ffmpeg-location."""
    ffmpeg_bin = resolve_ffmpeg_path(custom_path)
    if not ffmpeg_bin:
        return None
    return str(ffmpeg_bin.parent)


def resolve_ytdlp_command(custom_path: str = "") -> list[str]:
    """Return the base command argv list used to invoke yt-dlp in a child process."""
    key_custom = (custom_path or "").strip()
    user_bin_dir = get_user_bin_dir(create=False)
    cache_key = (key_custom, str(user_bin_dir))

    with _CACHE_LOCK:
        cached = _YTDLP_CMD_CACHE.get(cache_key)
        if cached is not None:
            if len(cached) != 1 or Path(cached[0]).is_file():
                return list(cached)

    exe_name = "yt-dlp.exe" if sys.platform == "win32" else "yt-dlp"
    cmd: list[str] | None = None

    if key_custom:
        p = Path(key_custom)
        if p.is_file():
            cmd = [str(p.resolve())]

    if cmd is None:
        ensure_bundled_binaries_staged()
        user_bin = user_bin_dir / exe_name
        if user_bin.is_file():
            cmd = [str(user_bin.resolve())]

    if cmd is None:
        bundled_bin = get_bundled_bin_dir() / exe_name
        if bundled_bin.is_file():
            cmd = [str(bundled_bin.resolve())]

    if cmd is None:
        if is_frozen():
            # Built-in embedded yt_dlp entrypoint inside MediaDownloader.exe
            cmd = [sys.executable, "--ytdlp-cli"]
        else:
            cmd = [sys.executable, "-m", "yt_dlp"]

    with _CACHE_LOCK:
        _YTDLP_CMD_CACHE[cache_key] = list(cmd)
    return list(cmd)


def _get_builtin_ytdlp_version_fast() -> str | None:
    """Read built-in yt-dlp version without triggering heavy extractor imports."""
    mod = sys.modules.get("yt_dlp.version")
    if mod is not None:
        ver = getattr(mod, "__version__", None)
        if ver:
            return f"{ver} (Built-in)"

    try:
        spec = importlib.util.find_spec("yt_dlp")
        if spec and spec.submodule_search_locations:
            for loc in spec.submodule_search_locations:
                version_file = Path(loc) / "version.py"
                if version_file.is_file():
                    match = _VERSION_RE.search(version_file.read_text(encoding="utf-8"))
                    if match:
                        return f"{match.group(1)} (Built-in)"
    except Exception:
        pass
    return None


def get_cached_ffmpeg_version(custom_path: str = "") -> str | None:
    """Return cached FFmpeg version string without spawning a subprocess, or None if uncached."""
    key = (custom_path or "").strip()
    with _CACHE_LOCK:
        return _FFMPEG_VERSION_CACHE.get(key)


def get_cached_ytdlp_version(custom_path: str = "") -> str | None:
    """Return cached or fast-path built-in yt-dlp version without blocking subprocesses."""
    cmd = tuple(resolve_ytdlp_command(custom_path))
    with _CACHE_LOCK:
        cached = _YTDLP_VERSION_CACHE.get(cmd)
        if cached is not None:
            return cached

    if list(cmd) in ([sys.executable, "-m", "yt_dlp"], [sys.executable, "--ytdlp-cli"]):
        fast = _get_builtin_ytdlp_version_fast()
        if fast is not None:
            with _CACHE_LOCK:
                _YTDLP_VERSION_CACHE[cmd] = fast
            return fast
    return None


def get_ffmpeg_version(custom_path: str = "") -> str:
    """Return a human-readable FFmpeg version string or 'Not found' (cached)."""
    key = (custom_path or "").strip()
    with _CACHE_LOCK:
        if key in _FFMPEG_VERSION_CACHE:
            return _FFMPEG_VERSION_CACHE[key]

    path = resolve_ffmpeg_path(key)
    if not path:
        result = "Not found"
    else:
        result = f"Found ({path})"
        try:
            proc = subprocess.run(
                [str(path), "-version"],
                capture_output=True,
                text=True,
                timeout=5,
                creationflags=_creationflags(),
            )
            first_line = (proc.stdout or "").splitlines()
            if first_line:
                result = first_line[0].strip()
        except Exception:
            pass

    with _CACHE_LOCK:
        _FFMPEG_VERSION_CACHE[key] = result
    return result


def get_ytdlp_version(custom_path: str = "") -> str:
    """Return the active yt-dlp version string (cached)."""
    cmd = resolve_ytdlp_command(custom_path)
    cmd_key = tuple(cmd)
    with _CACHE_LOCK:
        if cmd_key in _YTDLP_VERSION_CACHE:
            return _YTDLP_VERSION_CACHE[cmd_key]

    result = "Unknown"
    # Fast path if using embedded Python module and no external binary override
    if cmd == [sys.executable, "-m", "yt_dlp"] or cmd == [sys.executable, "--ytdlp-cli"]:
        fast = _get_builtin_ytdlp_version_fast()
        if fast is not None:
            result = fast
        else:
            try:
                import yt_dlp.version

                result = f"{yt_dlp.version.__version__} (Built-in)"
            except Exception:
                pass
    if result == "Unknown":
        try:
            proc = subprocess.run(
                [*cmd, "--version"],
                capture_output=True,
                text=True,
                timeout=8,
                creationflags=_creationflags(),
            )
            ver = (proc.stdout or "").strip()
            if ver:
                source = "Updated Binary" if len(cmd) == 1 else "Built-in"
                result = f"{ver} ({source})"
        except Exception:
            pass

    with _CACHE_LOCK:
        _YTDLP_VERSION_CACHE[cmd_key] = result
    return result


def warm_binary_version_cache_async(custom_ytdlp_path: str = "", custom_ffmpeg_path: str = "") -> None:
    """Pre-warm yt-dlp and FFmpeg version caches on a background daemon thread."""
    if (
        get_cached_ytdlp_version(custom_ytdlp_path) is not None
        and get_cached_ffmpeg_version(custom_ffmpeg_path) is not None
    ):
        return

    def _warm() -> None:
        try:
            get_ytdlp_version(custom_ytdlp_path)
        except Exception:
            pass
        try:
            get_ffmpeg_version(custom_ffmpeg_path)
        except Exception:
            pass

    threading.Thread(target=_warm, name="BinaryVersionWarmup", daemon=True).start()
