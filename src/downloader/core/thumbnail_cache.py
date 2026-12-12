"""Asynchronous disk-backed thumbnail downloader and rounded pixmap renderer."""

from __future__ import annotations

from functools import lru_cache
import hashlib
from pathlib import Path
import threading

from downloader.config import get_thumbnails_cache_dir
from downloader.ui.glyphs import render_glyph_pixmap
from downloader.ui.qt import (
    QBrush,
    QColor,
    QObject,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRectF,
    QRunnable,
    Qt,
    QThreadPool,
    Signal,
)
from downloader.ui.theme import get_theme_tokens


class _FetchSignals(QObject):
    loaded = Signal(str, bytes)
    failed = Signal(str)


class _FetchRunnable(QRunnable):
    """Background worker fetching thumbnail image bytes over HTTP."""

    def __init__(self, url: str, cache_path: Path, signals: _FetchSignals) -> None:
        super().__init__()
        self.url = url
        self.cache_path = cache_path
        self.signals = signals

    def run(self) -> None:
        try:
            import requests

            resp = requests.get(self.url, timeout=8)
            if resp.status_code == 200 and resp.content:
                try:
                    self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                    self.cache_path.write_bytes(resp.content)
                except OSError:
                    pass
                self.signals.loaded.emit(self.url, resp.content)
                return
        except Exception:
            pass
        self.signals.failed.emit(self.url)


def round_pixmap(source: QPixmap, width: int = 72, height: int = 42, radius: int = 6) -> QPixmap:
    """Scale-to-cover and clip a QPixmap into rounded corners."""
    if source.isNull():
        return QPixmap()

    scaled = source.scaled(
        width,
        height,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    x_off = max(0, (scaled.width() - width) // 2)
    y_off = max(0, (scaled.height() - height) // 2)
    cropped = scaled.copy(x_off, y_off, width, height)

    out = QPixmap(width, height)
    out.fill(Qt.GlobalColor.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0.0, 0.0, float(width), float(height)), float(radius), float(radius))
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, cropped)
    painter.end()
    return out


@lru_cache(maxsize=32)
def render_placeholder(
    width: int = 72,
    height: int = 42,
    *,
    is_audio: bool = False,
    theme_mode: str = "dark",
    radius: int = 6,
) -> QPixmap:
    """Render a minimal rounded thumbnail placeholder with a vector media glyph."""
    tokens = get_theme_tokens(theme_mode)
    out = QPixmap(width, height)
    out.fill(Qt.GlobalColor.transparent)

    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setBrush(QBrush(QColor(tokens.bg_elevated)))
    painter.setPen(QPen(QColor(tokens.border_subtle), 1.0))
    painter.drawRoundedRect(
        QRectF(0.5, 0.5, float(width - 1), float(height - 1)),
        float(radius),
        float(radius),
    )

    glyph = render_glyph_pixmap("audio" if is_audio else "video", tokens.text_muted, 18)
    gx = (width - 18) // 2
    gy = (height - 18) // 2
    painter.drawPixmap(gx, gy, glyph)
    painter.end()
    return out


class ThumbnailCache(QObject):
    """Memory + disk cache for asynchronous task card thumbnails."""

    thumbnail_ready = Signal(str, QPixmap)

    def __init__(self, cache_dir: Path | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._cache_dir = cache_dir or get_thumbnails_cache_dir()
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        self._mem: dict[tuple[str, int, int, int], QPixmap] = {}
        self._raw_mem: dict[str, QPixmap] = {}
        self._pending: set[str] = set()
        self._lock = threading.Lock()
        self._signals = _FetchSignals(self)
        self._signals.loaded.connect(self._on_bytes_loaded)
        self._signals.failed.connect(self._on_fetch_failed)

    def _store_raw(self, url: str, pixmap: QPixmap) -> None:
        if url not in self._raw_mem and len(self._raw_mem) >= 256:
            oldest = next(iter(self._raw_mem))
            del self._raw_mem[oldest]
        self._raw_mem[url] = pixmap

    def _store_rounded(self, key: tuple[str, int, int, int], pixmap: QPixmap) -> None:
        if key not in self._mem and len(self._mem) >= 512:
            oldest = next(iter(self._mem))
            del self._mem[oldest]
        self._mem[key] = pixmap

    def _disk_path(self, url: str) -> Path:
        digest = hashlib.sha1(url.encode("utf-8")).hexdigest()
        return self._cache_dir / f"{digest}.img"

    def get_or_fetch(
        self,
        url: str,
        *,
        width: int = 72,
        height: int = 42,
        radius: int = 6,
    ) -> QPixmap | None:
        """Return cached rounded QPixmap if available, otherwise queue an async download."""
        clean_url = (url or "").strip()
        if not clean_url:
            return None

        mem_key = (clean_url, width, height, radius)
        if mem_key in self._mem:
            return self._mem[mem_key]

        raw_cached = self._raw_mem.get(clean_url)
        if raw_cached is not None and not raw_cached.isNull():
            rounded = round_pixmap(raw_cached, width, height, radius)
            if not rounded.isNull():
                self._store_rounded(mem_key, rounded)
                return rounded

        disk_file = self._disk_path(clean_url)
        if disk_file.is_file():
            raw = QPixmap()
            if raw.load(str(disk_file)):
                self._store_raw(clean_url, raw)
                rounded = round_pixmap(raw, width, height, radius)
                if not rounded.isNull():
                    self._store_rounded(mem_key, rounded)
                    return rounded

        if not clean_url.startswith(("http://", "https://")):
            return None

        with self._lock:
            if clean_url in self._pending:
                return None
            self._pending.add(clean_url)

        runnable = _FetchRunnable(clean_url, disk_file, self._signals)
        QThreadPool.globalInstance().start(runnable)
        return None

    def _on_bytes_loaded(self, url: str, data: bytes) -> None:
        with self._lock:
            self._pending.discard(url)
        raw = QPixmap()
        if raw.loadFromData(data):
            self._store_raw(url, raw)
            rounded = round_pixmap(raw)
            if not rounded.isNull():
                self._store_rounded((url, 72, 42, 6), rounded)
                self.thumbnail_ready.emit(url, rounded)

    def _on_fetch_failed(self, url: str) -> None:
        with self._lock:
            self._pending.discard(url)
