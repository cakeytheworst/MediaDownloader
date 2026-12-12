"""Data models and enums for MediaDownloader."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
import json
from typing import Any

from downloader.config import (
    DEFAULT_FILENAME_TEMPLATE,
    DEFAULT_SPONSORBLOCK_CATEGORIES,
    get_default_download_dir,
)


class TaskStatus(str, Enum):
    """Lifecycle states of a download task."""

    QUEUED = "queued"
    FETCHING_INFO = "fetching_info"
    DOWNLOADING = "downloading"
    POST_PROCESSING = "post_processing"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELED = "canceled"

    @property
    def is_active(self) -> bool:
        return self in (
            TaskStatus.FETCHING_INFO,
            TaskStatus.DOWNLOADING,
            TaskStatus.POST_PROCESSING,
        )

    @property
    def is_terminal(self) -> bool:
        return self in (
            TaskStatus.COMPLETED,
            TaskStatus.FAILED,
            TaskStatus.CANCELED,
        )


QUALITY_PRESETS: list[tuple[str, str]] = [
    ("best", "Best Quality (Auto Video + Audio MP4)"),
    ("2160p", "4K Ultra HD (Up to 2160p MP4)"),
    ("1440p", "2K QHD (Up to 1440p MP4)"),
    ("1080p", "Full HD (Up to 1080p MP4)"),
    ("720p", "HD (Up to 720p MP4)"),
    ("480p", "Standard (Up to 480p MP4)"),
    ("360p", "Low (Up to 360p MP4)"),
    ("audio_mp3", "Audio Only — MP3 (Best Quality)"),
    ("audio_m4a", "Audio Only — M4A (AAC / Native)"),
]

VIDEO_QUALITY_TICKS: tuple[tuple[str, str, int], ...] = (
    ("360p", "360p", 360),
    ("480p", "480p", 480),
    ("720p", "720p", 720),
    ("1080p", "1080p", 1080),
    ("1440p", "1440p", 1440),
    ("2160p", "4K", 2160),
)

AUDIO_BITRATE_TICKS: tuple[tuple[str, str, int], ...] = (
    ("128k", "128k", 128),
    ("192k", "192k", 192),
    ("256k", "256k", 256),
    ("320k", "320k", 320),
)


def format_bytes(num_bytes: int | float | None) -> str:
    """Return human-readable file size string."""
    if not num_bytes or num_bytes <= 0:
        return "—"
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{value:.1f} TB"


def format_duration(seconds: int | float | None) -> str:
    """Return human-readable duration (MM:SS or HH:MM:SS)."""
    if seconds is None or seconds < 0:
        return "—"
    total = int(seconds)
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs:d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def format_speed(bps: float | None) -> str:
    """Return human-readable download speed."""
    if not bps or bps <= 0:
        return "—"
    return f"{format_bytes(bps)}/s"


@dataclass
class FormatOption:
    """Represents a selectable stream format returned by yt-dlp."""

    format_id: str
    ext: str
    resolution: str = ""
    height: int | None = None
    fps: float | None = None
    vcodec: str = "none"
    acodec: str = "none"
    filesize: int | None = None
    tbr: float | None = None
    note: str = ""

    @property
    def is_audio_only(self) -> bool:
        return (self.vcodec in ("none", "", None)) and (self.acodec not in ("none", "", None))

    @property
    def is_video_only(self) -> bool:
        return (self.vcodec not in ("none", "", None)) and (self.acodec in ("none", "", None))

    @property
    def has_both(self) -> bool:
        return not self.is_audio_only and not self.is_video_only and (self.vcodec not in ("none", "", None))

    def display_label(self) -> str:
        """Return a clear user-facing description of this format."""
        parts: list[str] = [f"[{self.format_id}]"]
        if self.is_audio_only:
            parts.append(f"Audio ({self.ext.upper()})")
            if self.acodec and self.acodec != "none":
                parts.append(self.acodec.split(".")[0])
            if self.tbr:
                parts.append(f"~{int(self.tbr)} kbps")
        else:
            res = f"{self.height}p" if self.height else (self.resolution or "Video")
            if self.fps and self.fps > 30:
                res += f"{int(self.fps)}"
            parts.append(f"{res} ({self.ext.upper()})")
            if self.vcodec and self.vcodec != "none":
                parts.append(self.vcodec.split(".")[0])
            if self.is_video_only:
                parts.append("+ best audio (auto-merged)")
        if self.note:
            parts.append(f"- {self.note}")
        if self.filesize:
            parts.append(f"({format_bytes(self.filesize)})")
        return " ".join(parts)


@dataclass
class PlaylistEntry:
    """Represents a single item inside a playlist or channel."""

    index: int
    id: str
    title: str
    url: str
    duration: float | None = None
    uploader: str = ""
    thumbnail: str = ""


@dataclass
class MediaInfo:
    """Extracted metadata for a single video/audio URL or playlist."""

    url: str
    id: str = ""
    title: str = ""
    uploader: str = ""
    duration: float | None = None
    thumbnail: str = ""
    webpage_url: str = ""
    is_playlist: bool = False
    formats: list[FormatOption] = field(default_factory=list)
    entries: list[PlaylistEntry] = field(default_factory=list)
    subtitles: list[str] = field(default_factory=list)


@dataclass
class DownloadOptions:
    """Per-task configuration options."""

    quality_preset: str = "best"
    custom_format_id: str = ""
    audio_only: bool = False
    audio_ext: str = "mp3"
    container_ext: str = "mp4"
    embed_metadata: bool = True
    embed_thumbnail: bool = True
    embed_subtitles: bool = False
    subtitle_langs: str = "en.*,en"
    output_dir: str = field(default_factory=lambda: str(get_default_download_dir()))
    filename_template: str = DEFAULT_FILENAME_TEMPLATE
    playlist_items: str = ""  # e.g., "1,2,5" or "" for single video / full playlist
    no_playlist: bool = True
    sponsorblock_mode: str = "off"  # "off" | "mark" | "remove"
    sponsorblock_categories: str = DEFAULT_SPONSORBLOCK_CATEGORIES

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, raw: str | dict[str, Any] | None) -> DownloadOptions:
        if not raw:
            return cls()
        data = json.loads(raw) if isinstance(raw, str) else dict(raw)
        valid_keys = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid_keys}
        return cls(**filtered)

    def is_audio_for_url(self, url: str = "", *, respect_custom_format: bool = False) -> bool:
        """Return True when options or URL resolve to audio-only extraction."""
        from downloader.core.audio_platforms import is_audio_platform_url, is_spotify_url

        if self.audio_only or self.quality_preset.startswith("audio_"):
            return True
        if not url:
            return False
        if respect_custom_format and self.custom_format_id and not is_spotify_url(url):
            return False
        return is_audio_platform_url(url)

    def resolved_audio_ext(self) -> str:
        """Return target audio container extension ('m4a' or 'mp3')."""
        if self.quality_preset.startswith("audio_m4a") or self.audio_ext == "m4a":
            return "m4a"
        return "mp3"

    def resolved_audio_bitrate(self) -> str:
        """Return explicit target audio bitrate (e.g. '192k') or '' for best quality."""
        preset = (self.quality_preset or "").strip().lower()
        for key, _label, _kbps in AUDIO_BITRATE_TICKS:
            if preset.endswith(f"_{key}"):
                return key
        return ""

    def summary_badge(self, url: str = "") -> str:
        """Short label describing the chosen format/preset for queue display."""
        from downloader.core.audio_platforms import is_audio_platform_url

        is_audio = self.is_audio_for_url(url)
        if is_audio:
            ext = self.resolved_audio_ext().upper()
            br = self.resolved_audio_bitrate()
            base = f"Audio ({ext} · {br})" if br else f"Audio ({ext})"
        elif self.custom_format_id:
            base = f"Fmt {self.custom_format_id} ({self.container_ext.upper()})"
        else:
            preset_map = {
                "best": "Best MP4",
                "2160p": "4K 2160p",
                "1440p": "2K 1440p",
                "1080p": "1080p MP4",
                "720p": "720p MP4",
                "480p": "480p MP4",
                "360p": "360p MP4",
            }
            base = preset_map.get(self.quality_preset, self.quality_preset.upper())
        if self.sponsorblock_mode in ("mark", "remove") and not is_audio_platform_url(url):
            return f"{base} · SB"
        return base


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class DownloadTask:
    """Persistent download task entity stored in SQLite."""

    id: int | None
    url: str
    title: str = ""
    uploader: str = ""
    duration: float | None = None
    thumbnail: str = ""
    status: TaskStatus = TaskStatus.QUEUED
    progress: float = 0.0
    speed_bps: float = 0.0
    eta_seconds: int | None = None
    total_bytes: int | None = None
    downloaded_bytes: int = 0
    output_path: str = ""
    error_message: str = ""
    options: DownloadOptions = field(default_factory=DownloadOptions)
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)
    completed_at: str | None = None

    @property
    def display_title(self) -> str:
        return self.title.strip() if self.title and self.title.strip() else self.url

    @property
    def is_audio_task(self) -> bool:
        return self.options.is_audio_for_url(self.url)


@dataclass
class AppSettings:
    """User-configurable global settings persisted in SQLite."""

    output_dir: str = field(default_factory=lambda: str(get_default_download_dir()))
    filename_template: str = DEFAULT_FILENAME_TEMPLATE
    default_quality_preset: str = "best"
    max_concurrent_downloads: int = 2
    embed_metadata: bool = True
    embed_thumbnail: bool = True
    embed_subtitles: bool = False
    subtitle_langs: str = "en.*,en"
    custom_ffmpeg_path: str = ""
    custom_ytdlp_path: str = ""
    theme_mode: str = "dark"  # "dark" | "light"
    sponsorblock_mode: str = "off"  # "off" | "mark" | "remove"
    sponsorblock_categories: str = DEFAULT_SPONSORBLOCK_CATEGORIES
    clipboard_monitor: bool = False
    notify_on_complete: bool = True
    minimize_to_tray: bool = False

    def default_download_options(self) -> DownloadOptions:
        """Create a DownloadOptions instance populated from current global settings."""
        opts = DownloadOptions(
            quality_preset=self.default_quality_preset,
            audio_only=self.default_quality_preset.startswith("audio_"),
            embed_metadata=self.embed_metadata,
            embed_thumbnail=self.embed_thumbnail,
            embed_subtitles=self.embed_subtitles,
            subtitle_langs=self.subtitle_langs,
            output_dir=self.output_dir,
            filename_template=self.filename_template,
            sponsorblock_mode=self.sponsorblock_mode,
            sponsorblock_categories=self.sponsorblock_categories,
        )
        opts.audio_ext = opts.resolved_audio_ext()
        return opts
