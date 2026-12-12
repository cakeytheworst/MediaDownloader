"""In-app yt-dlp version check and self-update manager."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import shutil
import subprocess
import sys

from downloader.config import get_user_bin_dir, is_frozen
from downloader.core.ffmpeg_utils import _creationflags, get_ytdlp_version, invalidate_binary_cache

GITHUB_LATEST_RELEASE_API = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"
GITHUB_LATEST_WIN_EXE_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
GITHUB_LATEST_UNIX_BIN_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp"


@dataclass
class UpdateResult:
    """Result of a yt-dlp update check or update operation."""

    success: bool
    current_version: str
    latest_version: str = ""
    message: str = ""
    updated: bool = False


def get_clean_version_tag(version_str: str) -> str:
    """Extract the raw version number (e.g., '2026.10.21') from display strings."""
    return version_str.split("(")[0].strip().lstrip("v")


def check_ytdlp_update(custom_path: str = "", timeout: int = 10) -> UpdateResult:
    """Query GitHub releases for the latest yt-dlp version and compare with current."""
    current_raw = get_ytdlp_version(custom_path)
    current_tag = get_clean_version_tag(current_raw)
    try:
        import requests

        resp = requests.get(
            GITHUB_LATEST_RELEASE_API,
            headers={"Accept": "application/vnd.github+json", "User-Agent": "MediaDownloader/1.0"},
            timeout=timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        latest_tag = str(data.get("tag_name") or "").strip().lstrip("v")
        if not latest_tag:
            return UpdateResult(
                success=False,
                current_version=current_raw,
                message="Could not determine latest version from GitHub.",
            )
        is_up_to_date = current_tag == latest_tag
        msg = (
            f"yt-dlp is up to date ({latest_tag})."
            if is_up_to_date
            else f"Update available: {current_tag} → {latest_tag}"
        )
        return UpdateResult(
            success=True,
            current_version=current_raw,
            latest_version=latest_tag,
            message=msg,
            updated=False,
        )
    except Exception as exc:
        return UpdateResult(
            success=False,
            current_version=current_raw,
            message=f"Could not check for updates: {exc}",
        )


def update_ytdlp(custom_path: str = "", timeout: int = 90) -> UpdateResult:
    """Update yt-dlp in-place (via standalone binary in AppData/bin or pip in dev mode)."""
    before_ver = get_ytdlp_version(custom_path)
    exe_name = "yt-dlp.exe" if sys.platform == "win32" else "yt-dlp"
    target_bin: Path = Path(custom_path) if custom_path else (get_user_bin_dir() / exe_name)
    target_bin.parent.mkdir(parents=True, exist_ok=True)

    # 1. If standalone yt-dlp binary already exists in user bin dir, try `yt-dlp -U` first
    if target_bin.is_file():
        try:
            proc = subprocess.run(
                [str(target_bin), "-U"],
                capture_output=True,
                text=True,
                timeout=timeout,
                creationflags=_creationflags(),
            )
            output = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
            if proc.returncode == 0:
                invalidate_binary_cache()
                after_ver = get_ytdlp_version(custom_path)
                return UpdateResult(
                    success=True,
                    current_version=after_ver,
                    latest_version=get_clean_version_tag(after_ver),
                    message=output.splitlines()[-1] if output else f"Updated to {after_ver}",
                    updated=before_ver != after_ver,
                )
        except Exception:
            pass

    # 2. Download the latest standalone yt-dlp binary from GitHub Releases into user_bin_dir
    download_url = GITHUB_LATEST_WIN_EXE_URL if sys.platform == "win32" else GITHUB_LATEST_UNIX_BIN_URL
    tmp_path = target_bin.with_suffix(".tmp")
    try:
        import requests

        with requests.get(
            download_url,
            headers={"User-Agent": "MediaDownloader/1.0"},
            stream=True,
            timeout=timeout,
        ) as resp:
            resp.raise_for_status()
            with open(tmp_path, "wb") as f:
                shutil.copyfileobj(resp.raw, f)

        if sys.platform != "win32":
            tmp_path.chmod(0o755)
        tmp_path.replace(target_bin)
        invalidate_binary_cache()
        after_ver = get_ytdlp_version(custom_path)
        return UpdateResult(
            success=True,
            current_version=after_ver,
            latest_version=get_clean_version_tag(after_ver),
            message=f"Successfully installed latest yt-dlp ({after_ver}).",
            updated=True,
        )
    except Exception as dl_exc:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass

        # 3. Fallback when running from Python source: try `python -m pip install -U yt-dlp`
        if not is_frozen():
            try:
                proc = subprocess.run(
                    [sys.executable, "-m", "pip", "install", "-U", "yt-dlp"],
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    creationflags=_creationflags(),
                )
                if proc.returncode == 0:
                    invalidate_binary_cache()
                    after_ver = get_ytdlp_version(custom_path)
                    return UpdateResult(
                        success=True,
                        current_version=after_ver,
                        latest_version=get_clean_version_tag(after_ver),
                        message=f"Updated Python yt-dlp package ({after_ver}).",
                        updated=True,
                    )
            except Exception:
                pass

        return UpdateResult(
            success=False,
            current_version=before_ver,
            message=f"Update failed: {dl_exc}",
        )
