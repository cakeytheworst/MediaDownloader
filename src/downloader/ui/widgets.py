"""Reusable custom widgets, animated status indicators, and programmatic app icon helpers."""

from __future__ import annotations

from functools import lru_cache
import math
from pathlib import Path
import subprocess
import sys
from typing import Callable

from downloader.config import get_assets_dir
from downloader.core.audio_platforms import detect_platform_label, is_audio_platform_url
from downloader.core.models import MediaInfo, TaskStatus, format_duration
from downloader.core.thumbnail_cache import ThumbnailCache, render_placeholder, round_pixmap
from downloader.ui.animations import (
    animate_fade_in,
    animate_fade_out,
    blend_colors,
    install_button_hover_animation,
)
from downloader.ui.glyphs import glyph_icon, render_brand_logo_pixmap
from downloader.ui.qt import (
    QColor,
    QComboBox,
    QDesktopServices,
    QDialog,
    QEasingCurve,
    QEvent,
    QFileDialog,
    QFont,
    QFontMetrics,
    QFrame,
    QHBoxLayout,
    QIcon,
    QLabel,
    QLineEdit,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
    QPoint,
    QPolygon,
    QPropertyAnimation,
    QPushButton,
    QRect,
    QRectF,
    QScrollArea,
    QSize,
    QSizePolicy,
    Qt,
    QTimer,
    QUrl,
    QVariantAnimation,
    QVBoxLayout,
    QWidget,
    Signal,
)
from downloader.ui.theme import get_theme_tokens, normalize_theme_mode


def create_themed_button(
    text: str,
    kind: str = "GhostButton",
    *,
    tip: str = "",
    theme_mode_getter: Callable[[], str] | str | None = None,
    corner_radius: int | None = None,
    icon_size: int = 15,
) -> QPushButton:
    """Create a cursor-reactive QPushButton with optional theme hover animation."""
    btn = QPushButton(text)
    if kind:
        btn.setObjectName(kind)
    btn.setIconSize(QSize(icon_size, icon_size))
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    if tip:
        btn.setToolTip(tip)
    if corner_radius is not None:
        btn.setProperty("cornerRadius", corner_radius)
    if theme_mode_getter is not None:
        install_button_hover_animation(btn, theme_mode_getter)
    return btn


def status_style_for(status: TaskStatus, theme_mode: str = "dark") -> tuple[str, str]:
    """Return (label, hex_color) for a TaskStatus tuned to the active theme."""
    t = get_theme_tokens(theme_mode)
    mapping: dict[TaskStatus, tuple[str, str]] = {
        TaskStatus.QUEUED: ("Queued", t.status_queued),
        TaskStatus.FETCHING_INFO: ("Preparing", t.status_preparing),
        TaskStatus.DOWNLOADING: ("Downloading", t.status_downloading),
        TaskStatus.POST_PROCESSING: ("Processing", t.status_processing),
        TaskStatus.PAUSED: ("Paused", t.status_paused),
        TaskStatus.COMPLETED: ("Done", t.status_completed),
        TaskStatus.FAILED: ("Failed", t.status_failed),
        TaskStatus.CANCELED: ("Canceled", t.status_canceled),
    }
    return mapping.get(status, (status.value.title(), t.text_muted))


@lru_cache(maxsize=128)
def _render_status_dot_pixmap(hex_color: str, alpha_step: int) -> QPixmap:
    """Render and cache a quantized-alpha status dot pixmap."""
    alpha = max(0.0, min(1.0, alpha_step / 25.0))
    c = QColor(hex_color)
    c.setAlphaF(alpha)

    pix = QPixmap(20, 20)
    pix.fill(Qt.GlobalColor.transparent)
    pix.setDevicePixelRatio(2.0)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(c)
    painter.drawEllipse(QRectF(1.5, 1.5, 7.0, 7.0))
    painter.end()
    return pix


class StatusBadge(QWidget):
    """Minimal status indicator: vector pulsing dot + theme-aware label."""

    def __init__(self, status: TaskStatus = TaskStatus.QUEUED, theme_mode: str = "dark") -> None:
        super().__init__()
        self._status = status
        self._theme_mode = theme_mode
        self._rendered_key: tuple[TaskStatus, str] | None = None
        self._current_hex_color = ""
        self._phase = 0.0
        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(75)
        self._pulse_timer.timeout.connect(self._on_pulse_tick)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self._dot_label = QLabel()
        self._dot_label.setFixedSize(10, 10)
        self._dot_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._text_label = QLabel()
        self._text_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        layout.addWidget(self._dot_label)
        layout.addWidget(self._text_label)
        self.set_status(status, theme_mode)

    def text(self) -> str:
        return self._text_label.text()

    def set_status(self, status: TaskStatus, theme_mode: str | None = None) -> None:
        effective_theme = theme_mode if theme_mode is not None else self._theme_mode
        self._status = status
        self._theme_mode = effective_theme

        if status.is_active and self.isVisible():
            if not self._pulse_timer.isActive():
                self._phase = 0.0
                self._pulse_timer.start()
        else:
            self._pulse_timer.stop()
            self._phase = 0.0

        key = (status, effective_theme)
        if self._rendered_key != key:
            self._rendered_key = key
            label, hex_color = status_style_for(status, effective_theme)
            self._current_hex_color = hex_color
            self._text_label.setText(label)
            self._text_label.setStyleSheet(
                f"color: {hex_color}; font-size: 12px; font-weight: 500; background: transparent;"
            )
            self._render_dot(1.0)
        elif not status.is_active:
            self._render_dot(1.0)

    def set_theme_mode(self, theme_mode: str) -> None:
        self.set_status(self._status, theme_mode)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        if self._status.is_active and not self._pulse_timer.isActive():
            self._phase = 0.0
            self._pulse_timer.start()

    def _on_pulse_tick(self) -> None:
        if not self._status.is_active or not self.isVisible():
            self._pulse_timer.stop()
            self._render_dot(1.0)
            return
        self._phase = (self._phase + 0.22) % (2.0 * math.pi)
        alpha = 0.45 + 0.55 * (0.5 + 0.5 * math.cos(self._phase))
        self._render_dot(alpha)

    def _render_dot(self, dot_alpha: float) -> None:
        if not self._current_hex_color:
            _, self._current_hex_color = status_style_for(self._status, self._theme_mode)
        step = max(0, min(25, int(round(max(0.0, min(1.0, dot_alpha)) * 25.0))))
        self._dot_label.setPixmap(_render_status_dot_pixmap(self._current_hex_color, step))


_APP_ICON_CACHE: QIcon | None = None


def create_app_icon() -> QIcon:
    """Load the bundled application icon (ICO/PNG) with a programmatic fallback."""
    global _APP_ICON_CACHE
    if _APP_ICON_CACHE is not None and not _APP_ICON_CACHE.isNull():
        return _APP_ICON_CACHE

    assets_dir = get_assets_dir()
    for filename in ("app_icon.ico", "app_icon.png"):
        icon_path = assets_dir / filename
        if icon_path.is_file():
            icon = QIcon(str(icon_path))
            if not icon.isNull() and icon.availableSizes():
                _APP_ICON_CACHE = icon
                return _APP_ICON_CACHE

    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    painter.setBrush(QColor("#b497d6"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(4, 4, 56, 56, 16, 16)

    painter.setBrush(QColor("#231e29"))
    painter.drawRoundedRect(28, 14, 8, 20, 3, 3)

    triangle = QPolygon(
        [
            QPoint(20, 30),
            QPoint(44, 30),
            QPoint(32, 43),
        ]
    )
    painter.drawPolygon(triangle)
    painter.drawRoundedRect(20, 47, 24, 4, 2, 2)
    painter.end()
    _APP_ICON_CACHE = QIcon(pix)
    return _APP_ICON_CACHE


@lru_cache(maxsize=8)
def load_titlebar_logo_pixmap(theme_mode: str, target_height: int = 20) -> QPixmap:
    """Load the theme-appropriate titlebar logo (light/dark) scaled crisply at 2x DPR."""
    normalized = normalize_theme_mode(theme_mode)
    filename = "logo_dark.png" if normalized == "dark" else "logo_light.png"
    logo_path = get_assets_dir() / filename
    if not logo_path.is_file():
        return QPixmap()

    raw = QPixmap(str(logo_path))
    if raw.isNull() or raw.height() <= 0:
        return QPixmap()

    dpr = 2.0
    phys_h = max(1, int(round(target_height * dpr)))
    scaled = raw.scaledToHeight(phys_h, Qt.TransformationMode.SmoothTransformation)
    scaled.setDevicePixelRatio(dpr)
    return scaled


def open_in_file_manager(path_str: str, fallback_dir: str = "") -> None:
    """Open and highlight a file in Windows Explorer / system file manager."""
    target = Path(path_str) if path_str else None
    if target and target.exists():
        if sys.platform == "win32":
            subprocess.Popen(["explorer.exe", f"/select,{target.resolve()}"])
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target.parent.resolve())))
        return

    folder = Path(fallback_dir) if fallback_dir else (target.parent if target else None)
    if folder and folder.exists():
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder.resolve())))


class BottomGradientOverlay(QWidget):
    """Transparent overlay rendering a slow bottom-up ambient gradient when URL bar is focused."""

    def __init__(self, parent: QWidget | None = None, *, theme_mode: str = "dark") -> None:
        super().__init__(parent)
        self._theme_mode = theme_mode
        self._rise_progress = 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)

        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_value)

    def rise_progress(self) -> float:
        return self._rise_progress

    def peak_alpha(self) -> float:
        """Return effective bottom gradient alpha at the current rise progress."""
        t = get_theme_tokens(self._theme_mode)
        max_alpha = 0.18 if t.mode == "dark" else 0.32
        return max_alpha * self._rise_progress

    def set_theme_mode(self, theme_mode: str) -> None:
        self._theme_mode = theme_mode
        self.update()

    def _on_anim_value(self, value: object) -> None:
        try:
            self._rise_progress = max(0.0, min(1.0, float(value)))  # type: ignore[arg-type]
            self.update()
        except (TypeError, ValueError):
            pass

    def show_gradient(self, *, animate: bool = True) -> None:
        """Slowly rise the ambient gradient upward from the bottom edge."""
        self._anim.stop()
        if not animate or not self.isVisible():
            self._rise_progress = 1.0
            self.update()
            return
        self._anim.setDuration(650)
        self._anim.setStartValue(self._rise_progress)
        self._anim.setEndValue(1.0)
        self._anim.start()

    def hide_gradient(self, *, animate: bool = True) -> None:
        """Smoothly recede the ambient gradient back to the bottom edge."""
        self._anim.stop()
        if not animate or not self.isVisible():
            self._rise_progress = 0.0
            self.update()
            return
        self._anim.setDuration(420)
        self._anim.setStartValue(self._rise_progress)
        self._anim.setEndValue(0.0)
        self._anim.start()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        if self._rise_progress <= 0.001:
            return
        h = float(self.height())
        w = float(self.width())
        if h <= 0 or w <= 0:
            return

        t = get_theme_tokens(self._theme_mode)
        base = QColor(t.accent_primary)
        max_alpha = 0.18 if t.mode == "dark" else 0.32
        mid_factor = 0.42 if t.mode == "dark" else 0.48
        height_ratio = 0.45 if t.mode == "dark" else 0.55

        bottom_color = QColor(base)
        bottom_color.setAlphaF(max_alpha * self._rise_progress)

        mid_color = QColor(base)
        mid_color.setAlphaF(max_alpha * mid_factor * self._rise_progress)

        top_color = QColor(base)
        top_color.setAlphaF(0.0)

        rise_h = max(40.0, h * height_ratio * self._rise_progress)
        grad = QLinearGradient(0.0, h, 0.0, h - rise_h)
        grad.setColorAt(0.0, bottom_color)
        grad.setColorAt(0.45, mid_color)
        grad.setColorAt(1.0, top_color)

        painter = QPainter(self)
        painter.fillRect(self.rect(), grad)
        painter.end()


class LinkPreviewCard(QFrame):
    """Expandable media preview shown inside the bottom of DownloadBox (or standalone)."""

    TARGET_HEIGHT = 52

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        thumbnail_cache: ThumbnailCache | None = None,
        theme_mode: str = "dark",
        embedded: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("LinkPreviewCard")
        self._embedded = bool(embedded)
        self._target_height = self.TARGET_HEIGHT
        self.setMinimumHeight(0)
        if self._embedded:
            self.setMaximumHeight(0)
        else:
            self.setFixedHeight(48)
        self._thumb_cache = thumbnail_cache
        self._theme_mode = theme_mode
        self._current_url = ""
        self._thumb_url = ""
        self._resolved_info: MediaInfo | None = None
        self._platform_name = "Media"

        if self._thumb_cache is not None:
            self._thumb_cache.thumbnail_ready.connect(self._on_thumbnail_ready)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.dismiss)

        self._expand_anim = QPropertyAnimation(self, b"maximumHeight", self)
        self._expand_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._collapsing = False
        self._expand_anim.finished.connect(self._on_expand_anim_finished)

        root = QHBoxLayout(self)
        root.setContentsMargins(12, 6, 12, 6)
        root.setSpacing(10)

        self.thumb_label = QLabel()
        self.thumb_label.setObjectName("ThumbnailBox")
        self.thumb_label.setFixedSize(48, 30)
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(self.thumb_label)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(1)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(8)

        self.platform_badge = QLabel()
        self.platform_badge.setObjectName("PreviewBadge")
        self.platform_badge.setFixedSize(18, 18)
        self.platform_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top_row.addWidget(self.platform_badge)

        self.title_label = QLabel()
        self.title_label.setObjectName("CardTitle")
        self.title_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top_row.addWidget(self.title_label, 1)
        text_col.addLayout(top_row)

        self.meta_label = QLabel()
        self.meta_label.setObjectName("CardMeta")
        self.meta_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        text_col.addWidget(self.meta_label)

        root.addLayout(text_col, 1)
        self.hide()

    def current_url(self) -> str:
        return self._current_url

    def resolved_info(self) -> MediaInfo | None:
        return self._resolved_info

    def platform_name(self) -> str:
        return self._platform_name

    def _update_platform_logo(self, platform: str) -> None:
        self._platform_name = platform
        fallback = get_theme_tokens(self._theme_mode).text_muted
        self.platform_badge.setText("")
        self.platform_badge.setToolTip(platform)
        self.platform_badge.setPixmap(render_brand_logo_pixmap(platform, 16, fallback))

    def set_theme_mode(self, theme_mode: str) -> None:
        self._theme_mode = theme_mode
        if self._current_url:
            self._update_platform_logo(self._platform_name)
        if self._current_url and not self._thumb_url:
            is_audio = is_audio_platform_url(self._current_url)
            self.thumb_label.setPixmap(
                render_placeholder(48, 30, is_audio=is_audio, theme_mode=theme_mode, radius=5)
            )

    def _cancel_exit_animation(self) -> None:
        self._collapsing = False
        self._expand_anim.stop()
        exit_anim = getattr(self, "_exit_fade_anim", None)
        if exit_anim is not None:
            exit_anim.stop()
        if self.graphicsEffect() is not None:
            self.setGraphicsEffect(None)

    def _on_expand_anim_finished(self) -> None:
        if self._collapsing:
            self._collapsing = False
            self.setMaximumHeight(0)
            self.hide()

    def _expand_open(self, *, animate: bool = True) -> None:
        self._collapsing = False
        self._expand_anim.stop()
        was_hidden = self.isHidden()
        self.show()
        if self._embedded:
            parent = self.parentWidget()
            if animate and parent is not None and parent.isVisible():
                start_h = 0 if was_hidden else self.maximumHeight()
                self.setMaximumHeight(start_h)
                self._expand_anim.setDuration(200)
                self._expand_anim.setStartValue(start_h)
                self._expand_anim.setEndValue(self._target_height)
                self._expand_anim.start()
            else:
                self.setMaximumHeight(self._target_height)
        else:
            self.raise_()
            if was_hidden and animate:
                animate_fade_in(self, 180)

    def _on_thumbnail_ready(self, url: str, pixmap: QPixmap) -> None:
        if url == self._thumb_url and not pixmap.isNull():
            rounded = (
                self._thumb_cache.get_or_fetch(url, width=48, height=30, radius=5)
                if self._thumb_cache is not None
                else None
            )
            if rounded is None or rounded.isNull():
                rounded = round_pixmap(pixmap, 48, 30, 5)
            if not rounded.isNull():
                self.thumb_label.setPixmap(rounded)

    def show_loading(
        self,
        url: str,
        theme_mode: str = "dark",
        duration_ms: int = 3000,
    ) -> None:
        """Display immediate loading preview for a pasted URL and start the 3-second timer."""
        self._cancel_exit_animation()
        clean_url = url.strip()
        self._current_url = clean_url
        self._thumb_url = ""
        self._resolved_info = None
        self._theme_mode = theme_mode

        self._update_platform_logo(detect_platform_label(clean_url))
        self.title_label.setText(clean_url)
        self.meta_label.setText("Fetching link preview…")

        is_audio = is_audio_platform_url(clean_url)
        self.thumb_label.setPixmap(
            render_placeholder(48, 30, is_audio=is_audio, theme_mode=theme_mode, radius=5)
        )

        self._expand_open(animate=True)
        if not self._embedded:
            self._hide_timer.start(max(50, int(duration_ms)))

    def show_media_info(
        self,
        info: MediaInfo,
        theme_mode: str = "dark",
        thumbnail_cache: ThumbnailCache | None = None,
        duration_ms: int = 3000,
    ) -> None:
        """Populate preview card with resolved metadata and ensure 3-second auto-dismiss."""
        self._cancel_exit_animation()
        self._current_url = info.url.strip()
        self._resolved_info = info
        self._theme_mode = theme_mode
        cache = thumbnail_cache or self._thumb_cache

        self._update_platform_logo(
            detect_platform_label(info.url, is_playlist=info.is_playlist)
        )
        self.title_label.setText((info.title or info.url).strip())

        meta_parts: list[str] = []
        if info.uploader:
            meta_parts.append(info.uploader)
        if info.is_playlist and info.entries:
            unit = "tracks" if is_audio_platform_url(info.url) else "items"
            meta_parts.append(f"{len(info.entries)} {unit}")
        elif info.duration:
            meta_parts.append(format_duration(info.duration))
        if not meta_parts:
            meta_parts.append(info.webpage_url or info.url)
        self.meta_label.setText("  ·  ".join(meta_parts))

        is_audio = is_audio_platform_url(info.url)
        self._thumb_url = (info.thumbnail or "").strip()
        applied_thumb = False
        if self._thumb_url and cache is not None:
            pix = cache.get_or_fetch(self._thumb_url, width=48, height=30, radius=5)
            if pix is not None and not pix.isNull():
                self.thumb_label.setPixmap(pix)
                applied_thumb = True
        if not applied_thumb:
            self.thumb_label.setPixmap(
                render_placeholder(48, 30, is_audio=is_audio, theme_mode=theme_mode, radius=5)
            )

        self._expand_open(animate=True)
        if not self._embedded and not self._hide_timer.isActive():
            self._hide_timer.start(max(50, int(duration_ms)))

    def show_error(self, message: str = "Ready to download") -> None:
        """Show fallback subtitle if preview metadata lookup fails while keeping preview open."""
        if not self.isHidden():
            self.meta_label.setText(message)

    def dismiss(self, *, animate: bool = True) -> None:
        """Collapse / fade out and hide the preview card."""
        self._hide_timer.stop()
        if self.isHidden():
            return
        if self._embedded:
            self._expand_anim.stop()
            parent = self.parentWidget()
            if animate and parent is not None and parent.isVisible() and self.maximumHeight() > 0:
                self._collapsing = True
                self._expand_anim.setDuration(180)
                self._expand_anim.setStartValue(self.maximumHeight())
                self._expand_anim.setEndValue(0)
                self._expand_anim.start()
            else:
                self._collapsing = False
                self.setMaximumHeight(0)
                self.hide()
            return
        if animate and self.isVisible():
            animate_fade_out(self, self.hide, 180)
        else:
            self._cancel_exit_animation()
            self.hide()


class SegmentedPillSwitcher(QWidget):
    """Pill-shaped tab container with a sliding, lighter inner indicator pill."""

    current_changed = Signal(int)

    def __init__(
        self,
        tabs: list[str] | tuple[str, ...] = ("Queue", "History"),
        parent: QWidget | None = None,
        *,
        theme_mode: str = "dark",
        pill_height: int = 36,
        min_segment_width: int = 96,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("SegmentedPillSwitcher")
        self._pill_height = max(24, int(pill_height))
        self._min_segment_width = max(44, int(min_segment_width))
        self.setFixedHeight(self._pill_height)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

        self._tabs = list(tabs) if tabs else ["Queue", "History"]
        self._disabled_indices: set[int] = set()
        self._theme_mode = theme_mode
        self._current_index = 0
        self._hovered_index: int | None = None
        self._slide_pos = 0.0

        self._slide_anim = QVariantAnimation(self)
        self._slide_anim.setDuration(200)
        self._slide_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide_anim.valueChanged.connect(self._on_slide_tick)

    def sizeHint(self) -> QSize:  # type: ignore[override]
        fm = self.fontMetrics()
        max_w = max((fm.horizontalAdvance(label) for label in self._tabs), default=48)
        seg_w = max(self._min_segment_width, max_w + 30)
        return QSize(seg_w * max(1, len(self._tabs)) + 8, self._pill_height)

    def is_tab_enabled(self, index: int) -> bool:
        return 0 <= index < len(self._tabs) and index not in self._disabled_indices

    def set_tab_enabled(self, index: int, enabled: bool) -> None:
        if not (0 <= index < len(self._tabs)):
            return
        if enabled:
            self._disabled_indices.discard(index)
        else:
            self._disabled_indices.add(index)
            if self._hovered_index == index:
                self._hovered_index = None
            if self._current_index == index:
                for alt in range(len(self._tabs)):
                    if alt not in self._disabled_indices:
                        self.set_current_index(alt, animate=False)
                        break
        self.update()

    def minimumSizeHint(self) -> QSize:  # type: ignore[override]
        return self.sizeHint()

    def current_index(self) -> int:
        return self._current_index

    def slide_progress(self) -> float:
        return self._slide_pos

    def tab_text(self, index: int) -> str:
        if 0 <= index < len(self._tabs):
            return self._tabs[index]
        return ""

    def set_tab_text(self, index: int, text: str) -> None:
        if 0 <= index < len(self._tabs) and self._tabs[index] != text:
            self._tabs[index] = text
            self.updateGeometry()
            self.update()

    def set_theme_mode(self, theme_mode: str) -> None:
        self._theme_mode = theme_mode
        self.update()

    def set_current_index(self, index: int, *, animate: bool = True) -> None:
        if not self._tabs:
            return
        clamped = max(0, min(len(self._tabs) - 1, int(index)))
        if clamped in self._disabled_indices:
            return
        changed = clamped != self._current_index
        self._current_index = clamped
        target = float(clamped)

        self._slide_anim.stop()
        if animate and self.isVisible() and abs(self._slide_pos - target) > 0.001:
            self._slide_anim.setStartValue(self._slide_pos)
            self._slide_anim.setEndValue(target)
            self._slide_anim.start()
        else:
            self._slide_pos = target
            self.update()

        if changed:
            self.current_changed.emit(clamped)

    def _on_slide_tick(self, value: object) -> None:
        try:
            self._slide_pos = float(value)  # type: ignore[arg-type]
            self.update()
        except (TypeError, ValueError):
            pass

    def _index_at(self, x: float) -> int | None:
        count = len(self._tabs)
        if count <= 0:
            return None
        inset = 4.0
        inner_w = max(1.0, float(self.width()) - 2.0 * inset)
        seg_w = inner_w / count
        idx = int((x - inset) / seg_w)
        if 0 <= idx < count:
            return idx
        return None

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            idx = self._index_at(event.position().x())
            if idx is not None and idx not in self._disabled_indices:
                self.set_current_index(idx, animate=True)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        idx = self._index_at(event.position().x())
        if idx is not None and idx in self._disabled_indices:
            self.setCursor(Qt.CursorShape.ForbiddenCursor)
            effective_hover = None
        else:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            effective_hover = idx
        if effective_hover != self._hovered_index:
            self._hovered_index = effective_hover
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        if self._hovered_index is not None:
            self._hovered_index = None
            self.update()
        super().leaveEvent(event)

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Left:
            self.set_current_index(max(0, self._current_index - 1), animate=True)
            event.accept()
            return
        if event.key() == Qt.Key.Key_Right:
            self.set_current_index(min(len(self._tabs) - 1, self._current_index + 1), animate=True)
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        w = float(self.width())
        h = float(self.height())
        if w <= 4.0 or h <= 4.0 or not self._tabs:
            return

        t = get_theme_tokens(self._theme_mode)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Outer pill-shaped track
        outer_rect = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
        outer_radius = outer_rect.height() / 2.0
        painter.setPen(QPen(QColor(t.pill_track_border), 1.5))
        painter.setBrush(QColor(t.pill_track_bg))
        painter.drawRoundedRect(outer_rect, outer_radius, outer_radius)

        # Smaller, lighter inner selection pill
        count = len(self._tabs)
        inset = 4.0
        inner_w = max(1.0, w - 2.0 * inset)
        seg_w = inner_w / count
        thumb_x = inset + self._slide_pos * seg_w
        thumb_rect = QRectF(thumb_x, inset, seg_w, h - 2.0 * inset)
        thumb_radius = thumb_rect.height() / 2.0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(t.pill_thumb_bg))
        painter.drawRoundedRect(thumb_rect, thumb_radius, thumb_radius)

        # Tab labels
        base_font = QFont(self.font())
        for i, label in enumerate(self._tabs):
            seg_rect = QRectF(inset + i * seg_w, 0.0, seg_w, h)
            if i in self._disabled_indices:
                text_color = QColor(t.text_muted)
                text_color.setAlphaF(0.36)
            else:
                active_weight = max(0.0, 1.0 - abs(self._slide_pos - float(i)))
                inactive_color = t.text_secondary if i == self._hovered_index else t.text_muted
                text_color = blend_colors(inactive_color, t.text_primary, active_weight)

            font = QFont(base_font)
            font.setWeight(
                QFont.Weight.DemiBold if i == self._current_index else QFont.Weight.Medium
            )
            painter.setFont(font)
            painter.setPen(text_color)
            painter.drawText(seg_rect, int(Qt.AlignmentFlag.AlignCenter), label)

        painter.end()


HISTORY_PLATFORM_OPTIONS: tuple[tuple[str, str, str | None, str], ...] = (
    ("all", "All", None, "All"),
    ("youtube", "", "youtube", "YouTube"),
    ("spotify", "", "spotify", "Spotify"),
    ("soundcloud", "", "soundcloud", "SoundCloud"),
    ("other", "Other", None, "Other"),
)


class PlatformFilterPill(QWidget):
    """Compact child pill switcher for filtering History by source platform."""

    filter_changed = Signal(str)

    _PILL_HEIGHT = 32
    _INSET = 3.5
    _ICON_SIZE = 15
    _ICON_COUNT_GAP = 5

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        theme_mode: str = "dark",
    ) -> None:
        super().__init__(parent)
        self.setObjectName("PlatformFilterPill")
        self.setFixedHeight(self._PILL_HEIGHT)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

        self._options = list(HISTORY_PLATFORM_OPTIONS)
        self._counts: dict[str, int] = {opt[0]: 0 for opt in self._options}
        self._theme_mode = theme_mode
        self._current_index = 0
        self._hovered_index: int | None = None
        self._slide_pos = 0.0

        self._slide_anim = QVariantAnimation(self)
        self._slide_anim.setDuration(200)
        self._slide_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide_anim.valueChanged.connect(self._on_slide_tick)

    def option_keys(self) -> list[str]:
        return [opt[0] for opt in self._options]

    def current_index(self) -> int:
        return self._current_index

    def current_key(self) -> str:
        return self._options[self._current_index][0]

    def count_for(self, key: str) -> int:
        return self._counts.get(key, 0)

    def set_theme_mode(self, theme_mode: str) -> None:
        self._theme_mode = theme_mode
        self.update()

    def set_counts(self, counts: dict[str, int]) -> None:
        updated = {opt[0]: max(0, int(counts.get(opt[0], 0))) for opt in self._options}
        if updated != self._counts:
            self._counts = updated
            self.updateGeometry()
            self._sync_hover_tooltip()
            self.update()

    def set_current_key(self, key: str, *, animate: bool = True) -> None:
        target_key = (key or "all").strip().lower()
        for idx, opt in enumerate(self._options):
            if opt[0] == target_key:
                self.set_current_index(idx, animate=animate)
                return

    def set_current_index(self, index: int, *, animate: bool = True) -> None:
        if not self._options:
            return
        clamped = max(0, min(len(self._options) - 1, int(index)))
        changed = clamped != self._current_index
        self._current_index = clamped
        target = float(clamped)

        self._slide_anim.stop()
        if animate and self.isVisible() and abs(self._slide_pos - target) > 0.001:
            self._slide_anim.setStartValue(self._slide_pos)
            self._slide_anim.setEndValue(target)
            self._slide_anim.start()
        else:
            self._slide_pos = target
            self.update()

        if changed:
            self.filter_changed.emit(self.current_key())

    def _on_slide_tick(self, value: object) -> None:
        try:
            self._slide_pos = float(value)  # type: ignore[arg-type]
            self.update()
        except (TypeError, ValueError):
            pass

    def _segment_font(self, active: bool) -> QFont:
        font = QFont(self.font())
        px = font.pixelSize()
        if px > 0:
            font.setPixelSize(max(11, px - 1))
        else:
            pt = font.pointSizeF()
            if pt > 0:
                font.setPointSizeF(max(8.5, pt - 0.5))
        font.setWeight(QFont.Weight.DemiBold if active else QFont.Weight.Medium)
        return font

    def _segment_widths(self) -> list[float]:
        bold_font = self._segment_font(active=True)
        fm = self.fontMetrics()
        # Use DemiBold metrics so widths never jitter when selection changes.
        bfm = QFontMetrics(bold_font)
        widths: list[float] = []
        for key, label, icon_platform, _tip in self._options:
            count = self._counts.get(key, 0)
            if icon_platform:
                content_w = float(self._ICON_SIZE)
                if count > 0:
                    content_w += self._ICON_COUNT_GAP + bfm.horizontalAdvance(str(count))
                widths.append(max(44.0, content_w + 24.0))
            else:
                text = f"{label}  {count}" if count > 0 else label
                content_w = float(max(bfm.horizontalAdvance(text), fm.horizontalAdvance(text)))
                widths.append(max(50.0, content_w + 24.0))
        return widths

    def _segment_rects(self) -> list[QRectF]:
        widths = self._segment_widths()
        total_desired = sum(widths)
        inner_w = max(1.0, float(self.width()) - 2.0 * self._INSET)
        scale = inner_w / total_desired if total_desired > 0 else 1.0
        rects: list[QRectF] = []
        x = self._INSET
        for w in widths:
            sw = w * scale
            rects.append(QRectF(x, 0.0, sw, float(self.height())))
            x += sw
        return rects

    def sizeHint(self) -> QSize:  # type: ignore[override]
        total_w = int(math.ceil(sum(self._segment_widths()) + 2.0 * self._INSET))
        return QSize(total_w, self._PILL_HEIGHT)

    def minimumSizeHint(self) -> QSize:  # type: ignore[override]
        return self.sizeHint()

    def _index_at(self, x: float) -> int | None:
        for i, rect in enumerate(self._segment_rects()):
            if rect.left() <= x <= rect.right():
                return i
        return None

    def _sync_hover_tooltip(self) -> None:
        if self._hovered_index is None or not (0 <= self._hovered_index < len(self._options)):
            self.setToolTip("")
            return
        key, _label, _icon, title = self._options[self._hovered_index]
        count = self._counts.get(key, 0)
        self.setToolTip(f"{title} · {count}" if count > 0 else title)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            idx = self._index_at(event.position().x())
            if idx is not None:
                self.set_current_index(idx, animate=True)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        idx = self._index_at(event.position().x())
        if idx != self._hovered_index:
            self._hovered_index = idx
            self._sync_hover_tooltip()
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        if self._hovered_index is not None:
            self._hovered_index = None
            self.setToolTip("")
            self.update()
        super().leaveEvent(event)

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Left:
            self.set_current_index(max(0, self._current_index - 1), animate=True)
            event.accept()
            return
        if event.key() == Qt.Key.Key_Right:
            self.set_current_index(min(len(self._options) - 1, self._current_index + 1), animate=True)
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        w = float(self.width())
        h = float(self.height())
        if w <= 4.0 or h <= 4.0 or not self._options:
            return

        t = get_theme_tokens(self._theme_mode)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Outer pill-shaped track (matches SegmentedPillSwitcher)
        outer_rect = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
        outer_radius = outer_rect.height() / 2.0
        painter.setPen(QPen(QColor(t.pill_track_border), 1.5))
        painter.setBrush(QColor(t.pill_track_bg))
        painter.drawRoundedRect(outer_rect, outer_radius, outer_radius)

        rects = self._segment_rects()
        n = len(rects)
        lo = max(0, min(n - 1, int(math.floor(self._slide_pos))))
        hi = max(0, min(n - 1, int(math.ceil(self._slide_pos))))
        frac = self._slide_pos - lo

        thumb_x = rects[lo].x() + (rects[hi].x() - rects[lo].x()) * frac
        thumb_w = rects[lo].width() + (rects[hi].width() - rects[lo].width()) * frac
        thumb_rect = QRectF(thumb_x, self._INSET, thumb_w, h - 2.0 * self._INSET)
        thumb_radius = thumb_rect.height() / 2.0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(t.pill_thumb_bg))
        painter.drawRoundedRect(thumb_rect, thumb_radius, thumb_radius)

        # Segment contents (text or brand icon + optional compact count)
        for i, (key, label, icon_platform, _tip) in enumerate(self._options):
            seg_rect = rects[i]
            count = self._counts.get(key, 0)
            active_weight = max(0.0, 1.0 - abs(self._slide_pos - float(i)))
            is_active = i == self._current_index
            is_hovered = i == self._hovered_index
            inactive_color = t.text_secondary if is_hovered else t.text_muted
            text_color = blend_colors(inactive_color, t.text_primary, active_weight)

            font = self._segment_font(active=is_active)
            painter.setFont(font)
            painter.setPen(text_color)

            if icon_platform:
                use_brand_color = is_active or is_hovered or active_weight > 0.35
                pix = render_brand_logo_pixmap(
                    icon_platform,
                    self._ICON_SIZE,
                    fallback_color=t.text_muted,
                    monochrome_color=None if use_brand_color else t.text_muted,
                )
                count_str = str(count) if count > 0 else ""
                count_w = QFontMetrics(font).horizontalAdvance(count_str) if count_str else 0
                group_w = self._ICON_SIZE + (self._ICON_COUNT_GAP + count_w if count_str else 0)
                start_x = seg_rect.center().x() - group_w / 2.0
                icon_y = (h - self._ICON_SIZE) / 2.0
                painter.drawPixmap(QRectF(start_x, icon_y, self._ICON_SIZE, self._ICON_SIZE), pix, QRectF(pix.rect()))
                if count_str:
                    text_rect = QRectF(
                        start_x + self._ICON_SIZE + self._ICON_COUNT_GAP,
                        0.0,
                        count_w + 2.0,
                        h,
                    )
                    painter.drawText(
                        text_rect,
                        int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                        count_str,
                    )
            else:
                text = f"{label}  {count}" if count > 0 else label
                painter.drawText(seg_rect, int(Qt.AlignmentFlag.AlignCenter), text)

        painter.end()


class CollapsibleFilterBar(QWidget):
    """Smoothly sliding/collapsing child container for the History platform filter pill."""

    _TOP_MARGIN = 8

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        theme_mode: str = "dark",
    ) -> None:
        super().__init__(parent)
        self.setObjectName("HistoryFilterBar")
        self._expanded = False
        self._collapsing = False
        self._target_height = PlatformFilterPill._PILL_HEIGHT + self._TOP_MARGIN

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, self._TOP_MARGIN, 0, 0)
        layout.setSpacing(0)

        self.filter_pill = PlatformFilterPill(self, theme_mode=theme_mode)
        layout.addWidget(self.filter_pill, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        layout.addStretch(1)

        self._anim = QPropertyAnimation(self, b"maximumHeight", self)
        self._anim.finished.connect(self._on_anim_finished)

        self.setMaximumHeight(0)
        self.hide()

    def is_expanded(self) -> bool:
        return self._expanded

    def set_theme_mode(self, theme_mode: str) -> None:
        self.filter_pill.set_theme_mode(theme_mode)

    def _on_anim_finished(self) -> None:
        if self._collapsing:
            self._collapsing = False
            self.hide()

    def set_expanded(self, expanded: bool, *, animate: bool = True) -> None:
        if expanded == self._expanded and (self.isVisible() == expanded):
            return
        self._expanded = expanded
        self._anim.stop()

        parent = self.parentWidget()
        can_animate = animate and parent is not None and parent.isVisible()

        if expanded:
            self._collapsing = False
            was_hidden = self.isHidden()
            if was_hidden:
                self.setMaximumHeight(0)
                self.show()
            if can_animate:
                self._anim.setDuration(190)
                self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
                self._anim.setStartValue(self.maximumHeight())
                self._anim.setEndValue(self._target_height)
                self._anim.start()
            else:
                self.setMaximumHeight(self._target_height)
        else:
            if self.isHidden():
                self.setMaximumHeight(0)
                return
            if can_animate and self.maximumHeight() > 0:
                self._collapsing = True
                self._anim.setDuration(150)
                self._anim.setEasingCurve(QEasingCurve.Type.InOutCubic)
                self._anim.setStartValue(self.maximumHeight())
                self._anim.setEndValue(0)
                self._anim.start()
            else:
                self._collapsing = False
                self.setMaximumHeight(0)
                self.hide()


class ThemeTransitionOverlay(QWidget):
    """High-DPI snapshot cross-fade overlay for silky-smooth light/dark theme switches."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._snapshot = QPixmap()
        self._opacity = 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_value)
        self._anim.finished.connect(self._on_anim_finished)
        self.hide()

    def opacity(self) -> float:
        return self._opacity

    def is_transitioning(self) -> bool:
        return self._anim.state() == QVariantAnimation.State.Running

    def stop_and_hide(self) -> None:
        self._anim.stop()
        self._snapshot = QPixmap()
        self._opacity = 0.0
        self.hide()

    def start_transition(self, snapshot: QPixmap, duration_ms: int = 260) -> None:
        """Cross-fade from a pre-switch window snapshot down to the newly themed UI."""
        self._anim.stop()
        parent = self.parentWidget()
        if snapshot.isNull() or parent is None or not parent.isVisible():
            self._snapshot = QPixmap()
            self._opacity = 0.0
            self.hide()
            return

        self._snapshot = snapshot
        self._opacity = 1.0
        self.setGeometry(parent.rect())
        self.show()
        self.raise_()
        self._anim.setDuration(max(50, int(duration_ms)))
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.start()

    def _on_anim_value(self, value: object) -> None:
        try:
            self._opacity = max(0.0, min(1.0, float(value)))  # type: ignore[arg-type]
            self.update()
        except (TypeError, ValueError):
            pass

    def _on_anim_finished(self) -> None:
        self._snapshot = QPixmap()
        self._opacity = 0.0
        self.hide()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        if self._snapshot.isNull() or self._opacity <= 0.001:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.setOpacity(self._opacity)
        painter.drawPixmap(self.rect(), self._snapshot)
        painter.end()


class InWindowModalOverlay(QWidget):
    """Centered in-window modal host with darkened backdrop and smooth fade transitions."""

    WIDTH_RATIO = 0.70
    MAX_HEIGHT_RATIO = 0.94
    MAX_BACKDROP_OPACITY = 0.58
    ANIM_DURATION_MS = 180

    def __init__(self, parent: QWidget | None = None, *, theme_mode: str = "dark") -> None:
        super().__init__(parent)
        self.setObjectName("InWindowModalOverlay")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._theme_mode = theme_mode
        self._backdrop_opacity = 0.0
        self._active_panel: QWidget | None = None
        self._is_closing = False

        self.card = QFrame(self)
        self.card.setObjectName("ModalCard")
        self.card_layout = QVBoxLayout(self.card)
        self.card_layout.setContentsMargins(0, 0, 0, 0)
        self.card_layout.setSpacing(0)

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(self.ANIM_DURATION_MS)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_value)
        self._anim.finished.connect(self._on_anim_finished)

        self.hide()

    def active_panel(self) -> QWidget | None:
        return None if self._is_closing else self._active_panel

    def is_open(self) -> bool:
        return self.isVisible() and not self._is_closing and self._active_panel is not None

    def backdrop_opacity(self) -> float:
        return self._backdrop_opacity

    def card_rect(self) -> QRect:
        return self.card.geometry()

    def width_ratio(self) -> float:
        return self.card.width() / max(1, self.width())

    def set_theme_mode(self, theme_mode: str) -> None:
        self._theme_mode = theme_mode
        if self._active_panel is not None and hasattr(self._active_panel, "refresh_theme"):
            self._active_panel.refresh_theme(theme_mode)  # type: ignore[attr-defined]
        self.update()

    def _stop_card_animations(self) -> None:
        for attr in ("_enter_anim", "_exit_fade_anim"):
            anim = getattr(self.card, attr, None)
            if anim is not None:
                try:
                    anim.stop()
                except RuntimeError:
                    pass
        if self.card.graphicsEffect() is not None:
            self.card.setGraphicsEffect(None)

    def _detach_panel(self) -> None:
        panel = self._active_panel
        self._active_panel = None
        self._is_closing = False
        if panel is None:
            return
        if hasattr(panel, "content_changed"):
            try:
                panel.content_changed.disconnect(self.update_card_geometry)
            except (RuntimeError, TypeError):
                pass
        self.card_layout.removeWidget(panel)
        panel.hide()
        panel.setParent(None)
        panel.deleteLater()

    def update_card_geometry(self) -> None:
        """Center the modal card at 70% window width and fit content up to 88% height."""
        ow = self.width()
        oh = self.height()
        if ow <= 0 or oh <= 0:
            return

        card_w = max(200, int(round(ow * self.WIDTH_RATIO)))
        max_h = max(260, int(round(oh * self.MAX_HEIGHT_RATIO)))
        min_h = min(260, max(120, oh - 24))

        panel = self._active_panel
        if panel is not None and hasattr(panel, "preferred_content_height"):
            desired_h = int(panel.preferred_content_height(card_w))  # type: ignore[attr-defined]
        else:
            desired_h = self.card.sizeHint().height()

        card_h = max(min_h, min(max_h, desired_h))
        cx = (ow - card_w) // 2
        cy = (oh - card_h) // 2
        self.card.setGeometry(cx, cy, card_w, card_h)

    def show_panel(
        self,
        panel: QDialog,
        *,
        on_accepted: Callable[[], None] | None = None,
        on_rejected: Callable[[], None] | None = None,
        animate: bool = True,
    ) -> None:
        """Display a dialog panel centered inside the main window over a darkened backdrop."""
        self._is_closing = False
        self._anim.stop()
        self._stop_card_animations()
        self._detach_panel()

        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(parent.rect())

        self._active_panel = panel
        panel.setParent(self.card, Qt.WindowType.Widget)
        if hasattr(panel, "set_embedded_modal"):
            panel.set_embedded_modal(True)
        if hasattr(panel, "refresh_theme"):
            panel_mode = getattr(panel, "_theme_mode", None)
            if panel_mode is None or normalize_theme_mode(panel_mode) != normalize_theme_mode(self._theme_mode):
                panel.refresh_theme(self._theme_mode)  # type: ignore[attr-defined]

        def _handle_accepted() -> None:
            if self._active_panel is not panel or self._is_closing:
                return
            if on_accepted is not None:
                on_accepted()
            self.close_panel(animate=animate)

        def _handle_rejected() -> None:
            if self._active_panel is not panel or self._is_closing:
                return
            if on_rejected is not None:
                on_rejected()
            self.close_panel(animate=animate)

        panel.accepted.connect(_handle_accepted)
        panel.rejected.connect(_handle_rejected)
        if hasattr(panel, "content_changed"):
            panel.content_changed.connect(self.update_card_geometry)

        self.card_layout.addWidget(panel)
        panel.show()
        self.card.show()
        self.show()
        self.raise_()
        self.update_card_geometry()
        panel.setFocus(Qt.FocusReason.PopupFocusReason)

        if not animate or not self.isVisible():
            self._backdrop_opacity = self.MAX_BACKDROP_OPACITY
            self.update()
            return

        self._backdrop_opacity = 0.0
        self.update()
        self._anim.setDuration(self.ANIM_DURATION_MS)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(self.MAX_BACKDROP_OPACITY)
        self._anim.start()
        animate_fade_in(self.card, self.ANIM_DURATION_MS)

    def dismiss(self, *, animate: bool = True) -> None:
        """Dismiss the active panel as a cancellation (same as clicking Cancel)."""
        panel = self._active_panel
        if panel is None or self._is_closing:
            return
        if hasattr(panel, "reject"):
            panel.reject()
        else:
            self.close_panel(animate=animate)

    def close_panel(self, *, animate: bool = True) -> None:
        """Fade out and remove the active modal panel."""
        if self._active_panel is None and self.isHidden():
            return
        self._is_closing = True
        self._anim.stop()
        self._stop_card_animations()

        if not animate or not self.isVisible():
            self._finish_close()
            return

        self._anim.setDuration(self.ANIM_DURATION_MS)
        self._anim.setStartValue(self._backdrop_opacity)
        self._anim.setEndValue(0.0)
        self._anim.start()
        animate_fade_out(self.card, None, self.ANIM_DURATION_MS)

    def _finish_close(self) -> None:
        self._stop_card_animations()
        self._detach_panel()
        self._backdrop_opacity = 0.0
        self.hide()
        self.update()

    def _on_anim_value(self, value: object) -> None:
        try:
            self._backdrop_opacity = max(0.0, min(self.MAX_BACKDROP_OPACITY, float(value)))  # type: ignore[arg-type]
            self.update()
        except (TypeError, ValueError):
            pass

    def _on_anim_finished(self) -> None:
        if self._is_closing:
            self._finish_close()

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            if not self.card.geometry().contains(pos):
                self.dismiss()
                event.accept()
                return
        event.accept()

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Escape:
            self.dismiss()
            event.accept()
            return
        super().keyPressEvent(event)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self.update_card_geometry()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        if self._backdrop_opacity <= 0.001:
            return
        alpha = max(0, min(255, int(round(255.0 * self._backdrop_opacity))))
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, alpha))
        painter.end()


class EmbeddedModalDialog(QDialog):
    """Shared base dialog for scrollable in-window modals with pinned footer buttons."""

    def __init__(self, parent: QWidget | None = None, *, theme_mode: str = "dark") -> None:
        super().__init__(parent)
        self._theme_mode = theme_mode
        self._tokens = get_theme_tokens(theme_mode)
        self._embedded_modal = False
        self._settled = False
        self._pinned_buttons: list[QPushButton] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 16)
        layout.setSpacing(10)
        self._outer_layout = layout

        self.content_scroll = QScrollArea(self)
        self.content_scroll.setObjectName("ModalScrollArea")
        self.content_scroll.setWidgetResizable(True)
        self.content_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.content_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.scroll_content = QWidget()
        self.scroll_content.setObjectName("ModalScrollContent")
        content_layout = QVBoxLayout(self.scroll_content)
        content_layout.setContentsMargins(0, 0, 2, 0)
        content_layout.setSpacing(8)
        self._content_layout = content_layout

        self.content_scroll.setWidget(self.scroll_content)
        layout.addWidget(self.content_scroll, 1)

    def theme_mode_getter(self) -> Callable[[], str]:
        return lambda: self._theme_mode

    @staticmethod
    def populate_data_combo(
        combo: QComboBox,
        items: list[tuple[str, str]] | tuple[tuple[str, str], ...],
        selected_data: str | None = None,
        *,
        min_contents_length: int | None = None,
    ) -> None:
        """Populate a QComboBox from (key, label) pairs and select matching item data."""
        if min_contents_length is not None:
            combo.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            combo.setMinimumContentsLength(min_contents_length)
        for key, label in items:
            combo.addItem(label, key)
        if selected_data is not None:
            idx = combo.findData(selected_data)
            if idx >= 0:
                combo.setCurrentIndex(idx)

    def build_directory_row(
        self,
        initial_dir: str,
        dialog_title: str,
    ) -> tuple[QHBoxLayout, QLineEdit, QPushButton]:
        """Build a folder path input paired with a themed Browse button."""
        row = QHBoxLayout()
        edit = QLineEdit(initial_dir)
        btn = create_themed_button(
            "Browse...",
            "",
            theme_mode_getter=self.theme_mode_getter(),
            icon_size=14,
        )
        btn.setIcon(glyph_icon("folder", self._tokens.text_muted, 14))

        def _browse() -> None:
            chosen = QFileDialog.getExistingDirectory(
                self,
                dialog_title,
                edit.text().strip() or str(Path.home()),
            )
            if chosen:
                edit.setText(chosen)

        btn.clicked.connect(_browse)
        row.addWidget(edit, 1)
        row.addWidget(btn)
        return row, edit, btn

    def build_template_preset_row(
        self,
        initial_template: str,
        placeholder_label: str,
        presets: list[tuple[str, str]],
        *,
        min_contents_length: int = 12,
    ) -> tuple[QHBoxLayout, QLineEdit, QComboBox]:
        """Build a filename template input paired with a preset selector combo."""
        row = QHBoxLayout()
        edit = QLineEdit(initial_template)
        combo = QComboBox()
        combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        combo.setMinimumContentsLength(min_contents_length)
        combo.addItem(placeholder_label, "")
        for tpl, label in presets:
            combo.addItem(label, tpl)

        def _picked(index: int) -> None:
            val = combo.itemData(index)
            if val:
                edit.setText(str(val))

        combo.currentIndexChanged.connect(_picked)
        row.addWidget(edit, 1)
        row.addWidget(combo)
        return row, edit, combo

    def set_embedded_modal(self, embedded: bool = True) -> None:
        """Configure whether this dialog renders inside the main window overlay."""
        self._embedded_modal = bool(embedded)
        self._settled = False
        self.setProperty("embeddedModal", self._embedded_modal)
        if self._embedded_modal:
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            if self.isWindow():
                parent = self.parentWidget()
                if parent is not None:
                    self.setParent(parent, Qt.WindowType.Widget)
                else:
                    self.setWindowFlags(Qt.WindowType.Widget)
        else:
            self.setWindowFlags(Qt.WindowType.Dialog)
        style = self.style()
        style.unpolish(self)
        style.polish(self)

    def preferred_content_height(self, available_width: int | None = None) -> int:
        """Return ideal modal height to fit visible sections and pinned bottom buttons."""
        self._content_layout.activate()
        self._outer_layout.activate()
        m = self._outer_layout.contentsMargins()
        if available_width and available_width > 0:
            inner_w = max(200, available_width - m.left() - m.right() - 12)
            if self.scroll_content.hasHeightForWidth():
                scroll_h = self.scroll_content.heightForWidth(inner_w)
            else:
                scroll_h = self.scroll_content.sizeHint().height()
        else:
            scroll_h = self.scroll_content.sizeHint().height()
        btn_h = max((b.sizeHint().height() for b in self._pinned_buttons), default=32)
        return m.top() + scroll_h + self._outer_layout.spacing() + btn_h + m.bottom() + 4

    def _on_before_close(self) -> None:
        """Hook for subclasses to cancel or detach background workers before closing."""

    def _finish_embedded(self, code: QDialog.DialogCode) -> None:
        if self._settled:
            return
        self._settled = True
        val = int(code)
        self.setResult(val)
        if code == QDialog.DialogCode.Accepted:
            self.accepted.emit()
        else:
            self.rejected.emit()
        self.finished.emit(val)

    def accept(self) -> None:
        self._on_before_close()
        if self._embedded_modal:
            self._finish_embedded(QDialog.DialogCode.Accepted)
            return
        super().accept()

    def reject(self) -> None:
        self._on_before_close()
        if self._embedded_modal:
            self._finish_embedded(QDialog.DialogCode.Rejected)
            return
        super().reject()

    def done(self, result: int) -> None:
        self._on_before_close()
        if self._embedded_modal:
            if result == int(QDialog.DialogCode.Accepted):
                self.accept()
            else:
                self.reject()
            return
        super().done(result)

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
            event.accept()
            return
        super().keyPressEvent(event)

    def close(self) -> bool:
        self._on_before_close()
        return super().close()

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self._on_before_close()
        super().closeEvent(event)


class CustomTitleBar(QFrame):
    """Theme-aware frameless title bar with centered brand, tool icons, and window controls."""

    BAR_HEIGHT = 38

    theme_toggle_requested = Signal()
    settings_requested = Signal()
    minimize_requested = Signal()
    maximize_restore_requested = Signal()
    close_requested = Signal()

    def __init__(
        self,
        brand_family: str,
        theme_mode: str = "dark",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("TitleBar")
        self.setFixedHeight(self.BAR_HEIGHT)
        self._theme_mode = normalize_theme_mode(theme_mode)
        self._is_maximized = False
        self._close_hovered = False
        self._drag_press_pos: QPoint | None = None
        self._drag_global_pos: QPoint | None = None
        self._manual_dragging = False
        self._drag_win_origin = QPoint()

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 0, 0)
        layout.setSpacing(0)

        # Top-left theme-aware brand logo (mouse-transparent for window dragging)
        self.logo_label = QLabel(self)
        self.logo_label.setObjectName("TitleBarLogo")
        self.logo_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.logo_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self.logo_label)

        layout.addStretch(1)

        # Tool buttons (just before window action buttons)
        self.btn_theme_toggle = QPushButton("", self)
        self.btn_theme_toggle.setObjectName("TitleBarToolBtn")
        self.btn_theme_toggle.setFixedSize(32, 28)
        self.btn_theme_toggle.setIconSize(QSize(15, 15))
        self.btn_theme_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_theme_toggle.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_theme_toggle.clicked.connect(self.theme_toggle_requested.emit)
        layout.addWidget(self.btn_theme_toggle)

        layout.addSpacing(2)

        self.btn_settings = QPushButton("", self)
        self.btn_settings.setObjectName("TitleBarToolBtn")
        self.btn_settings.setFixedSize(32, 28)
        self.btn_settings.setIconSize(QSize(15, 15))
        self.btn_settings.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_settings.setToolTip("Settings")
        self.btn_settings.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_settings.clicked.connect(self.settings_requested.emit)
        layout.addWidget(self.btn_settings)

        layout.addSpacing(8)

        self._divider = QFrame(self)
        self._divider.setObjectName("TitleBarDivider")
        self._divider.setFixedSize(1, 16)
        layout.addWidget(self._divider)

        layout.addSpacing(6)

        # Window action buttons (Minimize, Maximize/Restore, Close)
        self.btn_minimize = QPushButton("", self)
        self.btn_minimize.setObjectName("TitleBarWinBtn")
        self.btn_minimize.setFixedSize(42, self.BAR_HEIGHT - 1)
        self.btn_minimize.setIconSize(QSize(13, 13))
        self.btn_minimize.setToolTip("Minimize")
        self.btn_minimize.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_minimize.clicked.connect(self.minimize_requested.emit)
        layout.addWidget(self.btn_minimize)

        self.btn_maximize = QPushButton("", self)
        self.btn_maximize.setObjectName("TitleBarWinBtn")
        self.btn_maximize.setFixedSize(42, self.BAR_HEIGHT - 1)
        self.btn_maximize.setIconSize(QSize(13, 13))
        self.btn_maximize.setToolTip("Maximize")
        self.btn_maximize.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_maximize.clicked.connect(self.maximize_restore_requested.emit)
        layout.addWidget(self.btn_maximize)

        self.btn_close = QPushButton("", self)
        self.btn_close.setObjectName("TitleBarCloseBtn")
        self.btn_close.setFixedSize(44, self.BAR_HEIGHT - 1)
        self.btn_close.setIconSize(QSize(13, 13))
        self.btn_close.setToolTip("Close")
        self.btn_close.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_close.installEventFilter(self)
        self.btn_close.clicked.connect(self.close_requested.emit)
        layout.addWidget(self.btn_close)

        # Truly centered brand label (overlay child, mouse-transparent for dragging)
        self.brand_label = QLabel("MediaDownloader", self)
        self.brand_label.setObjectName("TitleBarBrand")
        brand_font = QFont(brand_family, 13)
        brand_font.setWeight(QFont.Weight.ExtraBold)
        self.brand_label.setFont(brand_font)
        self.brand_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.brand_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self.set_theme_mode(self._theme_mode)
        self._center_brand()

    def _center_brand(self) -> None:
        self.brand_label.adjustSize()
        lw = self.brand_label.width()
        lh = self.brand_label.height()
        ideal_x = (self.width() - lw) // 2
        # Keep clear of both the top-left logo and the right-side controls on narrow widths
        left_limit = (self.logo_label.x() + self.logo_label.width() + 10) if self.logo_label.width() > 0 else 12
        right_limit = self.btn_theme_toggle.x() - 10 if self.btn_theme_toggle.x() > 0 else self.width()
        x = max(left_limit, min(ideal_x, right_limit - lw))
        y = max(0, (self.height() - lh) // 2)
        self.brand_label.setGeometry(x, y, lw, lh)

    def set_theme_mode(self, theme_mode: str) -> None:
        self._theme_mode = normalize_theme_mode(theme_mode)
        t = get_theme_tokens(self._theme_mode)
        is_dark = self._theme_mode == "dark"

        logo_pix = load_titlebar_logo_pixmap(self._theme_mode, target_height=20)
        if not logo_pix.isNull():
            dpr = logo_pix.devicePixelRatio() or 1.0
            self.logo_label.setFixedSize(
                int(round(logo_pix.width() / dpr)),
                int(round(logo_pix.height() / dpr)),
            )
            self.logo_label.setPixmap(logo_pix)
            self.logo_label.show()
        else:
            self.logo_label.clear()
            self.logo_label.hide()

        self.btn_theme_toggle.setIcon(glyph_icon("sun" if is_dark else "moon", t.text_muted, 15))
        self.btn_theme_toggle.setToolTip(
            "Switch to light theme (#f8f5f2)" if is_dark else "Switch to dark theme (#333232)"
        )
        self.btn_settings.setIcon(glyph_icon("settings", t.text_muted, 15))
        self.btn_minimize.setIcon(glyph_icon("win_minimize", t.text_secondary, 13))
        self._update_maximize_icon()
        self._update_close_icon()

    def set_maximized(self, maximized: bool) -> None:
        self._is_maximized = bool(maximized)
        self._update_maximize_icon()

    def _update_maximize_icon(self) -> None:
        t = get_theme_tokens(self._theme_mode)
        glyph = "win_restore" if self._is_maximized else "win_maximize"
        self.btn_maximize.setIcon(glyph_icon(glyph, t.text_secondary, 13))
        self.btn_maximize.setToolTip("Restore" if self._is_maximized else "Maximize")

    def _update_close_icon(self) -> None:
        t = get_theme_tokens(self._theme_mode)
        color = "#ffffff" if self._close_hovered else t.text_secondary
        self.btn_close.setIcon(glyph_icon("win_close", color, 13))

    def eventFilter(self, watched, event) -> bool:  # type: ignore[override]
        if watched is self.btn_close:
            etype = event.type()
            if etype == QEvent.Type.Enter:
                self._close_hovered = True
                self._update_close_icon()
            elif etype == QEvent.Type.Leave:
                self._close_hovered = False
                self._update_close_icon()
        return super().eventFilter(watched, event)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._center_brand()

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        self._center_brand()

    def _is_interactive_child(self, pos: QPoint) -> bool:
        child = self.childAt(pos)
        return isinstance(child, QPushButton)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            if not self._is_interactive_child(pos):
                self._drag_press_pos = pos
                self._drag_global_pos = event.globalPosition().toPoint()
                self._manual_dragging = False
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if (
            self._drag_press_pos is not None
            and (event.buttons() & Qt.MouseButton.LeftButton)
        ):
            pos = event.position().toPoint()
            gpos = event.globalPosition().toPoint()
            win = self.window()
            if not self._manual_dragging:
                if (pos - self._drag_press_pos).manhattanLength() < 4:
                    event.accept()
                    return
                handle = win.windowHandle() if win is not None else None
                if handle is not None and handle.startSystemMove():
                    self._drag_press_pos = None
                    self._drag_global_pos = None
                    event.accept()
                    return
                if win is not None:
                    if win.isMaximized():
                        win.showNormal()
                    self._drag_win_origin = win.frameGeometry().topLeft()
                    self._drag_global_pos = gpos
                    self._manual_dragging = True
            if self._manual_dragging and win is not None and self._drag_global_pos is not None:
                win.move(self._drag_win_origin + (gpos - self._drag_global_pos))
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        self._drag_press_pos = None
        self._drag_global_pos = None
        self._manual_dragging = False
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            if not self._is_interactive_child(event.position().toPoint()):
                self._drag_press_pos = None
                self._manual_dragging = False
                self.maximize_restore_requested.emit()
                event.accept()
                return
        super().mouseDoubleClickEvent(event)


class PieProgressWidget(QWidget):
    """Smoothly animated, antialiased circular donut progress indicator."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        size: int = 24,
        thickness: float = 3.5,
        theme_mode: str = "dark",
    ) -> None:
        super().__init__(parent)
        self.setObjectName("PieProgress")
        self._size = max(16, int(size))
        self._thickness = max(2.0, float(thickness))
        self.setFixedSize(self._size, self._size)
        self._theme_mode = theme_mode
        self._tone = "normal"
        self.setProperty("tone", self._tone)
        self._value = 0.0
        self._target_value = 0

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(160)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_tick)

    def _on_anim_tick(self, value: object) -> None:
        try:
            self._value = max(0.0, min(100.0, float(value)))  # type: ignore[arg-type]
            self.update()
        except (TypeError, ValueError):
            pass

    def value(self) -> float:
        return self._value

    def target_value(self) -> int:
        return self._target_value

    def thickness(self) -> float:
        return self._thickness

    def tone(self) -> str:
        return self._tone

    def set_tone(self, tone: str) -> None:
        normalized = (tone or "normal").strip().lower()
        if self._tone != normalized:
            self._tone = normalized
            self.setProperty("tone", normalized)
            self.update()

    def set_theme_mode(self, theme_mode: str) -> None:
        self._theme_mode = theme_mode
        self.update()

    def setValue(self, pct: float) -> None:
        clamped = max(0.0, min(100.0, float(pct)))
        self._anim.stop()
        self._value = clamped
        self._target_value = int(round(clamped))
        self.setToolTip(f"{self._target_value}%")
        self.update()

    def set_smooth_value(self, pct: float, *, animate: bool = True) -> None:
        """Update progress target, animating smoothly when visible."""
        clamped = max(0.0, min(100.0, float(pct)))
        self._target_value = int(round(clamped))
        self.setToolTip(f"{self._target_value}%")

        if not animate or not self.isVisible() or abs(clamped - self._value) <= 0.5:
            self._anim.stop()
            self._value = clamped
            self.update()
            return

        self._anim.stop()
        self._anim.setStartValue(self._value)
        self._anim.setEndValue(clamped)
        self._anim.start()

    def _fill_color(self) -> QColor:
        t = get_theme_tokens(self._theme_mode)
        if self._tone == "paused":
            return QColor(t.progress_paused)
        if self._tone == "failed":
            return QColor(t.progress_failed)
        if self._tone == "processing":
            return QColor(t.progress_processing)
        return QColor(t.accent_primary)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        side = float(min(self.width(), self.height()))
        if side <= 6.0:
            return

        t = get_theme_tokens(self._theme_mode)
        stroke = min(self._thickness, side / 4.0)
        inset = stroke / 2.0 + 1.0
        diam = side - 2.0 * inset
        x = (float(self.width()) - diam) / 2.0
        y = (float(self.height()) - diam) / 2.0
        rect = QRectF(x, y, diam, diam)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        # Donut ring track (subtle contrast so 0% is crisp in both dark and light modes)
        track_color = blend_colors(t.progress_bg, t.text_muted, 0.28)
        track_pen = QPen(track_color, stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap)
        painter.setPen(track_pen)
        painter.drawEllipse(rect)

        # Active donut progress arc sweeping clockwise from 12 o'clock
        if self._value > 0.01:
            arc_pen = QPen(self._fill_color(), stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(arc_pen)
            if self._value >= 99.9:
                painter.drawEllipse(rect)
            else:
                start_angle = 90 * 16
                span_angle = -int(round((self._value / 100.0) * 360.0 * 16.0))
                painter.drawArc(rect, start_angle, span_angle)

        painter.end()
