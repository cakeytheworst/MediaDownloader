"""Wrapper around yt-dlp for metadata extraction, command building, and progress parsing."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
import sys
from typing import Any, Callable

from downloader.core.audio_platforms import (
    build_spotify_search_query,
    extract_spotify_info,
    is_soundcloud_url,
    is_spotify_url,
)
from downloader.core.ffmpeg_utils import (
    _creationflags,
    resolve_ffmpeg_location_arg,
    resolve_ytdlp_command,
)
from downloader.core.models import (
    DownloadOptions,
    DownloadTask,
    FormatOption,
    MediaInfo,
    PlaylistEntry,
)

PROGRESS_PREFIX = "MD_PROG|"
META_PREFIX = "MD_META|"
DEST_PREFIX = "MD_DEST|"

POSTPROCESS_MARKERS = (
    "[Merger]",
    "[ExtractAudio]",
    "[EmbedThumbnail]",
    "[Metadata]",
    "[EmbedSubtitle]",
    "[SponsorBlock]",
    "[ModifyChapters]",
    "[Fixup",
    "[VideoConvertor]",
    "[ThumbnailsConvertor]",
)


@dataclass
class ProgressEvent:
    """Parsed progress event from a yt-dlp stdout line."""

    phase: str = "downloading"  # "downloading" | "post_processing" | "meta" | "dest"
    progress: float | None = None
    downloaded_bytes: int | None = None
    total_bytes: int | None = None
    speed_bps: float | None = None
    eta_seconds: int | None = None
    title: str | None = None
    uploader: str | None = None
    duration: float | None = None
    thumbnail: str | None = None
    output_path: str | None = None


def _safe_float(val: str | None) -> float | None:
    if not val or val in ("NA", "None", "null", ""):
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def _safe_int(val: str | None) -> int | None:
    f = _safe_float(val)
    return int(f) if f is not None else None


def parse_ytdlp_line(line: str) -> ProgressEvent | None:
    """Parse a single line of yt-dlp output into a ProgressEvent if applicable."""
    stripped = line.strip()
    if not stripped:
        return None

    if stripped.startswith(PROGRESS_PREFIX):
        # Format: MD_PROG|status|downloaded_bytes|total_bytes|total_bytes_estimate|speed|eta
        parts = stripped[len(PROGRESS_PREFIX) :].split("|")
        if len(parts) < 6:
            return None
        status_str, dl_str, total_str, est_str, speed_str, eta_str = parts[:6]
        downloaded = _safe_int(dl_str)
        total = _safe_int(total_str) or _safe_int(est_str)
        speed = _safe_float(speed_str)
        eta = _safe_int(eta_str)

        pct: float | None = None
        if total and total > 0 and downloaded is not None:
            pct = min(100.0, max(0.0, (downloaded / total) * 100.0))
        elif status_str == "finished":
            pct = 100.0

        phase = "post_processing" if status_str == "finished" else "downloading"
        return ProgressEvent(
            phase=phase,
            progress=pct,
            downloaded_bytes=downloaded,
            total_bytes=total,
            speed_bps=speed if phase == "downloading" else 0.0,
            eta_seconds=eta if phase == "downloading" else None,
        )

    if stripped.startswith(META_PREFIX):
        # Format: MD_META|title|uploader|duration|thumbnail
        parts = stripped[len(META_PREFIX) :].split("|")
        title = parts[0].strip() if len(parts) > 0 else None
        uploader = parts[1].strip() if len(parts) > 1 else None
        duration = _safe_float(parts[2]) if len(parts) > 2 else None
        thumbnail = parts[3].strip() if len(parts) > 3 else None
        if title in ("NA", ""):
            title = None
        if uploader in ("NA", ""):
            uploader = None
        if thumbnail in ("NA", ""):
            thumbnail = None
        return ProgressEvent(
            phase="meta",
            title=title,
            uploader=uploader,
            duration=duration,
            thumbnail=thumbnail,
        )

    if stripped.startswith(DEST_PREFIX):
        dest = stripped[len(DEST_PREFIX) :].strip()
        if dest and dest != "NA":
            return ProgressEvent(phase="dest", output_path=dest)
        return None

    if any(marker in stripped for marker in POSTPROCESS_MARKERS):
        return ProgressEvent(phase="post_processing", progress=100.0, speed_bps=0.0, eta_seconds=None)

    return None


def build_download_args(
    task: DownloadTask,
    *,
    custom_ytdlp_path: str = "",
    custom_ffmpeg_path: str = "",
) -> list[str]:
    """Build the full argv list to execute yt-dlp for the given DownloadTask."""
    cmd = list(resolve_ytdlp_command(custom_ytdlp_path))
    opts: DownloadOptions = task.options

    cmd.extend(
        [
            "--newline",
            "--no-colors",
            "--no-warnings",
            "--continue",
            "--part",
            "--progress",
            "--progress-template",
            "download:MD_PROG|%(progress.status)s|%(progress.downloaded_bytes)s|%(progress.total_bytes)s|%(progress.total_bytes_estimate)s|%(progress.speed)s|%(progress.eta)s",
            "--print",
            "before_dl:MD_META|%(title)s|%(uploader)s|%(duration)s|%(thumbnail)s",
            "--print",
            "after_move:MD_DEST|%(filepath)s",
        ]
    )

    ffmpeg_loc = resolve_ffmpeg_location_arg(custom_ffmpeg_path)
    has_ffmpeg = ffmpeg_loc is not None
    if ffmpeg_loc:
        cmd.extend(["--ffmpeg-location", ffmpeg_loc])

    # Playlist control
    if opts.playlist_items:
        cmd.extend(["--yes-playlist", "--playlist-items", opts.playlist_items])
    elif opts.no_playlist:
        cmd.append("--no-playlist")
    else:
        cmd.append("--yes-playlist")

    # Quality / Format selection
    preset = opts.quality_preset
    spotify = is_spotify_url(task.url)
    soundcloud = is_soundcloud_url(task.url)
    is_audio = opts.is_audio_for_url(task.url, respect_custom_format=True)

    if is_audio:
        audio_ext = opts.resolved_audio_ext()
        audio_br = opts.resolved_audio_bitrate()
        audio_q = f"{audio_br[:-1]}K" if (audio_br and audio_br != "320k") else "0"
        cmd.extend(["-f", "bestaudio/best"])
        if has_ffmpeg:
            cmd.extend(["-x", "--audio-format", audio_ext, "--audio-quality", audio_q])
    elif opts.custom_format_id:
        fmt_id = opts.custom_format_id.strip()
        if has_ffmpeg:
            cmd.extend(["-f", f"{fmt_id}+bestaudio/{fmt_id}/best"])
            cmd.extend(["--merge-output-format", opts.container_ext or "mp4"])
        else:
            cmd.extend(["-f", f"{fmt_id}/best"])
    else:
        height_map = {
            "2160p": 2160,
            "1440p": 1440,
            "1080p": 1080,
            "720p": 720,
            "480p": 480,
            "360p": 360,
        }
        max_h = height_map.get(preset)
        if max_h:
            if has_ffmpeg:
                fmt_expr = f"bestvideo[height<={max_h}]+bestaudio/best[height<={max_h}]/best"
            else:
                fmt_expr = f"best[height<={max_h}]/best"
        else:
            fmt_expr = "bestvideo+bestaudio/best" if has_ffmpeg else "best"

        cmd.extend(["-f", fmt_expr])
        if has_ffmpeg:
            cmd.extend(["--merge-output-format", opts.container_ext or "mp4"])

    # Post-processing (requires FFmpeg)
    if has_ffmpeg:
        if opts.embed_metadata:
            cmd.append("--embed-metadata")
        if opts.embed_thumbnail:
            cmd.extend(["--embed-thumbnail", "--convert-thumbnails", "jpg"])
        if opts.embed_subtitles and not is_audio:
            sub_langs = (opts.subtitle_langs or "en.*,en").strip()
            cmd.extend(
                [
                    "--write-subs",
                    "--write-auto-subs",
                    "--embed-subs",
                    "--sub-langs",
                    sub_langs,
                ]
            )
        sb_mode = (opts.sponsorblock_mode or "off").strip().lower()
        if sb_mode in ("mark", "remove") and not spotify and not soundcloud:
            sb_cats = (
                opts.sponsorblock_categories or "sponsor,intro,outro,selfpromo,interaction"
            ).strip() or "all"
            flag = "--sponsorblock-mark" if sb_mode == "mark" else "--sponsorblock-remove"
            cmd.extend([flag, sb_cats])

    # Output path and template
    output_dir = Path(opts.output_dir).expanduser()
    output_dir.mkdir(parents=True, exist_ok=True)
    template = (opts.filename_template or "%(title)s [%(id)s].%(ext)s").strip()
    cmd.extend(["-P", str(output_dir), "-o", template])

    target = build_spotify_search_query(task.title, task.uploader, task.url) if spotify else task.url
    cmd.append(target)
    return cmd


class YtDlpClient:
    """High-level client for inspecting URLs with yt-dlp."""

    def __init__(self, custom_ytdlp_path: str = "", custom_ffmpeg_path: str = "") -> None:
        self.custom_ytdlp_path = custom_ytdlp_path
        self.custom_ffmpeg_path = custom_ffmpeg_path

    def extract_info(self, url: str, *, allow_playlist: bool = True, timeout: int = 45) -> MediaInfo:
        """Fetch metadata, available formats, or playlist entries for a URL."""
        if is_spotify_url(url):
            info = extract_spotify_info(url, timeout=min(timeout, 20))
            if not allow_playlist and info.is_playlist and info.entries:
                first = info.entries[0]
                return MediaInfo(
                    url=first.url or info.url,
                    id=first.id or info.id,
                    title=first.title or info.title,
                    uploader=first.uploader or info.uploader,
                    duration=first.duration if first.duration is not None else info.duration,
                    thumbnail=first.thumbnail or info.thumbnail,
                    webpage_url=first.url or info.webpage_url,
                    is_playlist=False,
                )
            return info

        cmd = list(resolve_ytdlp_command(self.custom_ytdlp_path))
        cmd.extend(["--dump-single-json", "--no-warnings", "--flat-playlist"])
        if not allow_playlist:
            cmd.append("--no-playlist")
        cmd.append(url)

        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=_creationflags(),
        )
        if proc.returncode != 0 and not proc.stdout.strip():
            err = (proc.stderr or "Failed to extract media information").strip()
            raise RuntimeError(err)

        # Find the JSON object in stdout (last non-empty line starting with '{')
        json_line = ""
        for line in reversed(proc.stdout.splitlines()):
            s = line.strip()
            if s.startswith("{") and s.endswith("}"):
                json_line = s
                break
        if not json_line:
            raise RuntimeError(proc.stderr.strip() or "No metadata returned by yt-dlp.")

        data: dict[str, Any] = json.loads(json_line)
        return self._parse_media_info(url, data)

    def _parse_media_info(self, url: str, data: dict[str, Any]) -> MediaInfo:
        is_playlist = data.get("_type") in ("playlist", "multi_video") or bool(data.get("entries"))

        entries: list[PlaylistEntry] = []
        if is_playlist:
            raw_entries = data.get("entries") or []
            for idx, item in enumerate(raw_entries, start=1):
                if not item:
                    continue
                entry_id = str(item.get("id") or idx)
                entry_url = item.get("url") or item.get("webpage_url") or ""
                if entry_url and not entry_url.startswith(("http://", "https://")):
                    # Reconstruct YouTube watch URL if flat entry only has ID
                    ie_key = (item.get("ie_key") or "").lower()
                    if "youtube" in ie_key or len(entry_id) == 11:
                        entry_url = f"https://www.youtube.com/watch?v={entry_id}"
                thumbs = item.get("thumbnails") or []
                thumb_url = item.get("thumbnail") or (thumbs[-1].get("url") if thumbs else "")
                entries.append(
                    PlaylistEntry(
                        index=idx,
                        id=entry_id,
                        title=item.get("title") or f"Item #{idx}",
                        url=entry_url or url,
                        duration=_safe_float(str(item.get("duration"))) if item.get("duration") is not None else None,
                        uploader=item.get("uploader") or item.get("channel") or "",
                        thumbnail=thumb_url or "",
                    )
                )

        formats: list[FormatOption] = []
        seen_keys: set[tuple[str, int | None, bool]] = set()
        raw_formats = data.get("formats") or []
        for f in reversed(raw_formats):
            fmt_id = str(f.get("format_id") or "")
            ext = str(f.get("ext") or "")
            vcodec = str(f.get("vcodec") or "none")
            acodec = str(f.get("acodec") or "none")
            if not fmt_id or ext in ("mhtml", "none"):
                continue
            if vcodec == "none" and acodec == "none":
                continue
            height = f.get("height")
            filesize = f.get("filesize") or f.get("filesize_approx")
            opt = FormatOption(
                format_id=fmt_id,
                ext=ext,
                resolution=str(f.get("resolution") or ""),
                height=int(height) if isinstance(height, (int, float)) else None,
                fps=float(f.get("fps")) if isinstance(f.get("fps"), (int, float)) else None,
                vcodec=vcodec,
                acodec=acodec,
                filesize=int(filesize) if isinstance(filesize, (int, float)) else None,
                tbr=float(f.get("tbr")) if isinstance(f.get("tbr"), (int, float)) else None,
                note=str(f.get("format_note") or ""),
            )
            dedup_key = (fmt_id, opt.height, opt.is_audio_only)
            if dedup_key not in seen_keys:
                seen_keys.add(dedup_key)
                formats.append(opt)

        subtitles_dict = data.get("subtitles") or {}
        auto_captions_dict = data.get("automatic_captions") or {}
        sub_langs = sorted(set(list(subtitles_dict.keys()) + list(auto_captions_dict.keys())))

        return MediaInfo(
            url=url,
            id=str(data.get("id") or ""),
            title=str(data.get("title") or url),
            uploader=str(data.get("uploader") or data.get("channel") or ""),
            duration=_safe_float(str(data.get("duration"))) if data.get("duration") is not None else None,
            thumbnail=str(data.get("thumbnail") or ""),
            webpage_url=str(data.get("webpage_url") or url),
            is_playlist=is_playlist,
            formats=formats,
            entries=entries,
            subtitles=sub_langs,
        )
