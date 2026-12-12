"""Spotify & SoundCloud URL detection, public metadata resolution, and mutagen tagging."""

from __future__ import annotations

from functools import lru_cache
import html
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlparse

from downloader.core.models import MediaInfo, PlaylistEntry

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_SPOTIFY_URL_RE = re.compile(
    r"open\.spotify\.com/(?:intl-[a-zA-Z-]+/)?(?:embed/)?"
    r"(track|album|playlist|artist|episode|show)/([A-Za-z0-9]+)",
    re.IGNORECASE,
)
_SPOTIFY_URI_RE = re.compile(
    r"^spotify:(track|album|playlist|artist|episode|show):([A-Za-z0-9]+)$",
    re.IGNORECASE,
)
_NEXT_DATA_RE = re.compile(
    r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>',
    re.DOTALL | re.IGNORECASE,
)
_META_TAG_RE = re.compile(
    r'<meta[^>]+(?:property|name)=["\']([^"\']+)["\'][^>]+content=["\']([^"\']*)["\']',
    re.IGNORECASE,
)
_META_TAG_ALT_RE = re.compile(
    r'<meta[^>]+content=["\']([^"\']*)["\'][^>]+(?:property|name)=["\']([^"\']+)["\']',
    re.IGNORECASE,
)


@lru_cache(maxsize=512)
def is_spotify_url(url: str) -> bool:
    """Return True when the URL or URI points to Spotify."""
    cleaned = (url or "").strip()
    if not cleaned:
        return False
    if cleaned.lower().startswith("spotify:"):
        return True
    try:
        netloc = urlparse(cleaned).netloc.lower().split(":")[0]
    except ValueError:
        return False
    return (
        netloc == "spotify.com"
        or netloc.endswith(".spotify.com")
        or netloc == "spotify.link"
        or netloc.endswith(".spotify.link")
        or netloc == "spoti.fi"
    )


@lru_cache(maxsize=512)
def is_soundcloud_url(url: str) -> bool:
    """Return True when the URL points to SoundCloud."""
    cleaned = (url or "").strip()
    if not cleaned:
        return False
    try:
        netloc = urlparse(cleaned).netloc.lower().split(":")[0]
    except ValueError:
        return False
    return (
        netloc in ("soundcloud.com", "www.soundcloud.com", "m.soundcloud.com", "on.soundcloud.com", "snd.sc")
        or netloc.endswith(".soundcloud.com")
    )


@lru_cache(maxsize=512)
def is_audio_platform_url(url: str) -> bool:
    """Return True for dedicated audio platforms (Spotify, SoundCloud)."""
    return is_spotify_url(url) or is_soundcloud_url(url)


@lru_cache(maxsize=512)
def is_youtube_url(url: str) -> bool:
    """Return True when the URL points to YouTube or YouTube Music."""
    cleaned = (url or "").strip()
    if not cleaned:
        return False
    try:
        netloc = urlparse(cleaned).netloc.lower().split(":")[0]
    except ValueError:
        return False
    return (
        netloc
        in (
            "youtube.com",
            "www.youtube.com",
            "m.youtube.com",
            "music.youtube.com",
            "youtu.be",
            "youtube-nocookie.com",
            "www.youtube-nocookie.com",
        )
        or netloc.endswith(".youtube.com")
        or netloc.endswith(".youtube-nocookie.com")
    )


@lru_cache(maxsize=512)
def detect_platform_label(url: str, *, is_playlist: bool = False) -> str:
    """Return a concise user-facing badge label for a URL."""
    if is_spotify_url(url):
        return "Spotify"
    if is_soundcloud_url(url):
        return "SoundCloud"
    if is_youtube_url(url):
        return "YouTube"
    if is_playlist:
        return "Playlist"
    return "Media"


@lru_cache(maxsize=512)
def platform_filter_key(url: str) -> str:
    """Return the normalized filter key ('youtube', 'spotify', 'soundcloud', or 'other')."""
    if is_youtube_url(url):
        return "youtube"
    if is_spotify_url(url):
        return "spotify"
    if is_soundcloud_url(url):
        return "soundcloud"
    return "other"


@lru_cache(maxsize=512)
def parse_spotify_url_parts(url: str) -> tuple[str, str]:
    """Extract (entity_type, entity_id) from a Spotify web URL or URI."""
    cleaned = (url or "").strip()
    m_uri = _SPOTIFY_URI_RE.match(cleaned)
    if m_uri:
        return m_uri.group(1).lower(), m_uri.group(2)
    m_url = _SPOTIFY_URL_RE.search(cleaned)
    if m_url:
        return m_url.group(1).lower(), m_url.group(2)
    return "", ""


def _extract_image_url(entity: dict[str, Any]) -> str:
    """Extract the highest-resolution artwork URL from a Spotify embed entity."""
    vis = entity.get("visualIdentity")
    if isinstance(vis, dict):
        images = vis.get("image")
        if isinstance(images, list) and images:
            last = images[-1]
            if isinstance(last, dict) and last.get("url"):
                return str(last["url"])

    cover = entity.get("coverArt")
    if isinstance(cover, dict):
        sources = cover.get("sources")
        if isinstance(sources, list) and sources:
            last = sources[-1]
            if isinstance(last, dict) and last.get("url"):
                return str(last["url"])

    images = entity.get("images")
    if isinstance(images, list) and images:
        first = images[0]
        if isinstance(first, dict) and first.get("url"):
            return str(first["url"])
    return ""


def _extract_artists(entity: dict[str, Any]) -> str:
    artists = entity.get("artists")
    if isinstance(artists, list) and artists:
        names = [
            str(a.get("name") or a.get("title") or "").strip()
            for a in artists
            if isinstance(a, dict)
        ]
        names = [n for n in names if n]
        if names:
            return ", ".join(names)
    subtitle = str(entity.get("subtitle") or "").replace("\xa0", " ").strip()
    return subtitle


def parse_spotify_embed_entity(url: str, entity: dict[str, Any]) -> MediaInfo:
    """Parse Spotify embed __NEXT_DATA__ entity JSON into a MediaInfo object."""
    entity_type = str(entity.get("type") or "").lower()
    entity_id = str(entity.get("id") or "")
    title = str(entity.get("title") or entity.get("name") or "").strip()
    uploader = _extract_artists(entity)

    raw_dur = entity.get("duration") if entity.get("duration") is not None else entity.get("duration_ms")
    duration: float | None = None
    if isinstance(raw_dur, (int, float)) and raw_dur > 0:
        duration = float(raw_dur) / 1000.0

    thumbnail = _extract_image_url(entity)
    track_list = entity.get("trackList") or []

    if isinstance(track_list, list) and track_list and entity_type != "track":
        entries: list[PlaylistEntry] = []
        for idx, item in enumerate(track_list, start=1):
            if not isinstance(item, dict):
                continue
            uri = str(item.get("uri") or "")
            tid = uri.split(":")[-1] if ":" in uri else str(item.get("uid") or item.get("id") or idx)
            t_url = f"https://open.spotify.com/track/{tid}" if tid else url
            t_title = str(item.get("title") or item.get("name") or f"Track #{idx}").strip()
            t_uploader = str(item.get("subtitle") or uploader or "").replace("\xa0", " ").strip()
            t_dur_raw = item.get("duration") if item.get("duration") is not None else item.get("duration_ms")
            t_dur = float(t_dur_raw) / 1000.0 if isinstance(t_dur_raw, (int, float)) and t_dur_raw > 0 else None
            t_thumb = _extract_image_url(item) or thumbnail
            entries.append(
                PlaylistEntry(
                    index=idx,
                    id=tid,
                    title=t_title,
                    url=t_url,
                    duration=t_dur,
                    uploader=t_uploader,
                    thumbnail=t_thumb,
                )
            )
        return MediaInfo(
            url=url,
            id=entity_id,
            title=title or url,
            uploader=uploader,
            duration=duration,
            thumbnail=thumbnail,
            webpage_url=url,
            is_playlist=True,
            entries=entries,
        )

    return MediaInfo(
        url=url,
        id=entity_id,
        title=title or url,
        uploader=uploader,
        duration=duration,
        thumbnail=thumbnail,
        webpage_url=url,
        is_playlist=False,
    )


def _extract_og_meta(page_html: str) -> dict[str, str]:
    meta: dict[str, str] = {}
    for key, val in _META_TAG_RE.findall(page_html):
        meta[key.lower()] = html.unescape(val).strip()
    for val, key in _META_TAG_ALT_RE.findall(page_html):
        meta.setdefault(key.lower(), html.unescape(val).strip())
    return meta


def extract_spotify_info(url: str, *, timeout: int = 15) -> MediaInfo:
    """Resolve Spotify track, album, playlist, or episode metadata without API keys."""
    import requests

    headers = {"User-Agent": _USER_AGENT}
    resolved_url = (url or "").strip()

    parsed = urlparse(resolved_url)
    if parsed.netloc.lower().endswith(("spotify.link", "spoti.fi")):
        resp = requests.get(resolved_url, headers=headers, timeout=timeout, allow_redirects=True)
        resp.raise_for_status()
        resolved_url = resp.url

    entity_type, entity_id = parse_spotify_url_parts(resolved_url)
    if entity_type and entity_id:
        embed_url = f"https://open.spotify.com/embed/{entity_type}/{entity_id}"
        try:
            embed_resp = requests.get(embed_url, headers=headers, timeout=timeout)
            if embed_resp.status_code == 200 and embed_resp.text:
                m = _NEXT_DATA_RE.search(embed_resp.text)
                if m:
                    payload = json.loads(m.group(1))
                    entity = (
                        payload.get("props", {})
                        .get("pageProps", {})
                        .get("state", {})
                        .get("data", {})
                        .get("entity", {})
                    )
                    if isinstance(entity, dict) and entity:
                        return parse_spotify_embed_entity(resolved_url, entity)
        except Exception:
            pass

    # Fallback: oEmbed + OpenGraph page metadata
    title = ""
    uploader = ""
    thumbnail = ""
    try:
        oembed_resp = requests.get(
            "https://open.spotify.com/oembed",
            params={"url": resolved_url},
            headers=headers,
            timeout=timeout,
        )
        if oembed_resp.status_code == 200:
            odata = oembed_resp.json()
            title = str(odata.get("title") or "").strip()
            thumbnail = str(odata.get("thumbnail_url") or "").strip()
            uploader = str(odata.get("author_name") or "").strip()
    except Exception:
        pass

    if not title or not uploader or not thumbnail:
        try:
            page_resp = requests.get(resolved_url, headers=headers, timeout=timeout)
            if page_resp.status_code == 200 and page_resp.text:
                og = _extract_og_meta(page_resp.text)
                if not title:
                    title = og.get("og:title", "")
                if not thumbnail:
                    thumbnail = og.get("og:image", "")
                if not uploader:
                    desc = og.get("og:description", "")
                    if "·" in desc:
                        uploader = desc.split("·", 1)[0].strip()
                    elif desc:
                        uploader = desc
        except Exception:
            pass

    if not title and not thumbnail:
        raise RuntimeError("Could not extract metadata from the Spotify link.")

    return MediaInfo(
        url=resolved_url,
        id=entity_id,
        title=title or resolved_url,
        uploader=uploader,
        duration=None,
        thumbnail=thumbnail,
        webpage_url=resolved_url,
        is_playlist=entity_type in ("album", "playlist", "artist", "show"),
    )


def build_spotify_search_query(title: str, uploader: str = "", fallback_url: str = "") -> str:
    """Build a yt-dlp search target for a Spotify track."""
    clean_title = (title or "").strip()
    clean_uploader = (uploader or "").strip()
    if clean_title and clean_uploader and clean_uploader.lower() not in clean_title.lower():
        return f"ytsearch1:{clean_uploader} - {clean_title}"
    if clean_title:
        return f"ytsearch1:{clean_title}"
    if fallback_url:
        _, eid = parse_spotify_url_parts(fallback_url)
        return f"ytsearch1:spotify {eid}" if eid else f"ytsearch1:{fallback_url}"
    return "ytsearch1:audio"


def apply_audio_tags(
    filepath: str | Path,
    *,
    title: str = "",
    uploader: str = "",
    thumbnail_url: str = "",
) -> bool:
    """Embed canonical title, artist, and artwork into an MP3 or M4A file via mutagen."""
    try:
        target = Path(filepath)
        if not target.is_file():
            return False

        cover_bytes = b""
        cover_mime = "image/jpeg"
        if thumbnail_url and thumbnail_url.startswith(("http://", "https://")):
            try:
                import requests

                resp = requests.get(thumbnail_url, headers={"User-Agent": _USER_AGENT}, timeout=10)
                if resp.status_code == 200 and resp.content:
                    cover_bytes = resp.content
                    ct = resp.headers.get("Content-Type", "").lower()
                    if "png" in ct:
                        cover_mime = "image/png"
            except Exception:
                cover_bytes = b""

        ext = target.suffix.lower()
        if ext == ".mp3":
            from mutagen.id3 import APIC, ID3, ID3NoHeaderError, TIT2, TPE1

            try:
                tags = ID3(str(target))
            except ID3NoHeaderError:
                tags = ID3()
            if title:
                tags.delall("TIT2")
                tags.add(TIT2(encoding=3, text=title))
            if uploader:
                tags.delall("TPE1")
                tags.add(TPE1(encoding=3, text=uploader))
            if cover_bytes:
                tags.delall("APIC")
                tags.add(
                    APIC(
                        encoding=3,
                        mime=cover_mime,
                        type=3,
                        desc="Cover",
                        data=cover_bytes,
                    )
                )
            tags.save(str(target))
            return True

        if ext in (".m4a", ".mp4", ".aac"):
            from mutagen.mp4 import MP4, MP4Cover

            audio = MP4(str(target))
            if audio.tags is None:
                audio.add_tags()
            assert audio.tags is not None
            if title:
                audio.tags["\xa9nam"] = [title]
            if uploader:
                audio.tags["\xa9ART"] = [uploader]
            if cover_bytes:
                img_fmt = (
                    MP4Cover.FORMAT_PNG
                    if cover_mime == "image/png"
                    else MP4Cover.FORMAT_JPEG
                )
                audio.tags["covr"] = [MP4Cover(cover_bytes, imageformat=img_fmt)]
            audio.save()
            return True
    except Exception:
        return False
    return False
