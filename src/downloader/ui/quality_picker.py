"""Custom quality selector popover with Video/Audio pill switcher and thick stepped slider."""

from __future__ import annotations

from downloader.core.audio_platforms import is_audio_platform_url
from downloader.core.models import (
    AUDIO_BITRATE_TICKS,
    VIDEO_QUALITY_TICKS,
    MediaInfo,
)
from downloader.ui.animations import install_button_hover_animation
from downloader.ui.glyphs import render_glyph_pixmap
from downloader.ui.qt import (
    QApplication,
    QColor,
    QEasingCurve,
    QFont,
    QFontMetrics,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPainter,
    QPainterPath,
    QPen,
    QPoint,
    QPushButton,
    QRectF,
    QSize,
    QSizePolicy,
    Qt,
    QVariantAnimation,
    QVBoxLayout,
    QWidget,
    Signal,
)
from downloader.ui.theme import get_theme_tokens
from downloader.ui.widgets import SegmentedPillSwitcher


def supported_video_ticks(media_info: MediaInfo | None) -> list[tuple[str, str, int]]:
    """Return video resolution ticks capped to the max resolution supported by media_info."""
    if media_info is None or not media_info.formats:
        return list(VIDEO_QUALITY_TICKS)
    heights = [
        int(fmt.height)
        for fmt in media_info.formats
        if fmt.height is not None and fmt.height > 0 and not fmt.is_audio_only
    ]
    if not heights:
        return list(VIDEO_QUALITY_TICKS)
    max_h = max(heights)
    filtered = [tick for tick in VIDEO_QUALITY_TICKS if tick[2] <= max_h]
    return filtered if filtered else [VIDEO_QUALITY_TICKS[0]]


def supported_audio_ticks(media_info: MediaInfo | None) -> list[tuple[str, str, int]]:
    """Return audio bitrate ticks capped to the max audio bitrate supported by media_info."""
    if media_info is None or not media_info.formats:
        return list(AUDIO_BITRATE_TICKS)
    abrs = [
        float(fmt.tbr)
        for fmt in media_info.formats
        if fmt.is_audio_only and fmt.tbr is not None and fmt.tbr > 0
    ]
    if not abrs:
        return list(AUDIO_BITRATE_TICKS)
    max_abr = max(abrs)
    # Small tolerance (+16 kbps) so ~129k/192k/256k/320k streams cleanly unlock their tier.
    filtered = [tick for tick in AUDIO_BITRATE_TICKS if tick[2] <= max_abr + 16.0]
    return filtered if filtered else [AUDIO_BITRATE_TICKS[0]]


def parse_quality_preset(preset: str) -> tuple[str, str, str]:
    """Parse a preset string into (mode, tick_key, audio_ext)."""
    clean = (preset or "best").strip().lower()
    if clean.startswith("audio_"):
        audio_ext = "m4a" if clean.startswith("audio_m4a") else "mp3"
        for key, _label, _kbps in AUDIO_BITRATE_TICKS:
            if clean.endswith(f"_{key}"):
                return ("audio", key, audio_ext)
        return ("audio", "320k", audio_ext)
    if clean == "best":
        return ("video", "2160p", "mp3")
    for key, _label, _h in VIDEO_QUALITY_TICKS:
        if clean == key:
            return ("video", key, "mp3")
    return ("video", "2160p", "mp3")


def compose_quality_preset(mode: str, tick_key: str, audio_ext: str = "mp3") -> str:
    """Compose a canonical quality_preset string from mode, tick key, and audio format."""
    if mode == "audio":
        ext = "m4a" if audio_ext == "m4a" else "mp3"
        return f"audio_{ext}_{tick_key}"
    return tick_key


def format_quality_button_label(preset: str) -> str:
    """Return a compact, readable label for the quality trigger button."""
    mode, tick_key, audio_ext = parse_quality_preset(preset)
    if mode == "audio":
        return f"Audio · {audio_ext.upper()} {tick_key}"
    for key, label, _h in VIDEO_QUALITY_TICKS:
        if tick_key == key:
            return label
    return tick_key


class ThickSteppedSlider(QWidget):
    """Thick pill-shaped stepped slider with theme-matched solid fill, tick dots, and labels."""

    value_changed = Signal(int)

    _TRACK_H = 26.0
    _LABEL_GAP = 6.0
    _LABEL_H = 16.0
    _PAD_X = 16.0

    def __init__(
        self,
        ticks: list[tuple[str, str, int]] | None = None,
        parent: QWidget | None = None,
        *,
        theme_mode: str = "dark",
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ThickSteppedSlider")
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedHeight(int(self._TRACK_H + self._LABEL_GAP + self._LABEL_H))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        self._ticks: list[tuple[str, str, int]] = list(ticks or VIDEO_QUALITY_TICKS)
        self._theme_mode = theme_mode
        self._index = max(0, len(self._ticks) - 1)
        self._anim_pos = float(self._index)
        self._dragging = False
        self._hovered = False

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_tick)

    def ticks(self) -> list[tuple[str, str, int]]:
        return list(self._ticks)

    def current_index(self) -> int:
        return self._index

    def current_key(self) -> str:
        if 0 <= self._index < len(self._ticks):
            return self._ticks[self._index][0]
        return ""

    def current_label(self) -> str:
        if 0 <= self._index < len(self._ticks):
            return self._ticks[self._index][1]
        return ""

    def set_theme_mode(self, theme_mode: str) -> None:
        self._theme_mode = theme_mode
        self.update()

    def set_ticks(
        self,
        ticks: list[tuple[str, str, int]],
        *,
        preferred_key: str | None = None,
        emit: bool = False,
    ) -> None:
        new_ticks = list(ticks) if ticks else list(VIDEO_QUALITY_TICKS)
        old_key = self.current_key()
        self._ticks = new_ticks

        target_key = preferred_key if preferred_key is not None else old_key
        new_idx = len(self._ticks) - 1
        for i, (key, _label, _val) in enumerate(self._ticks):
            if key == target_key:
                new_idx = i
                break

        changed = (new_idx != self._index) or (self.current_key() != old_key)
        self._anim.stop()
        self._index = new_idx
        self._anim_pos = float(new_idx)
        self.update()
        if emit and changed:
            self.value_changed.emit(self._index)

    def set_current_index(self, index: int, *, animate: bool = True, emit: bool = True) -> None:
        if not self._ticks:
            return
        clamped = max(0, min(len(self._ticks) - 1, int(index)))
        changed = clamped != self._index
        self._index = clamped
        target = float(clamped)

        self._anim.stop()
        if animate and self.isVisible() and abs(self._anim_pos - target) > 0.001:
            self._anim.setStartValue(self._anim_pos)
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self._anim_pos = target
            self.update()

        if emit and changed:
            self.value_changed.emit(clamped)

    def set_current_key(self, key: str, *, animate: bool = False, emit: bool = False) -> None:
        for i, (t_key, _label, _val) in enumerate(self._ticks):
            if t_key == key:
                self.set_current_index(i, animate=animate, emit=emit)
                return
        # Fallback: clamp to max available tick
        self.set_current_index(len(self._ticks) - 1, animate=animate, emit=emit)

    def _on_anim_tick(self, value: object) -> None:
        try:
            self._anim_pos = float(value)  # type: ignore[arg-type]
            self.update()
        except (TypeError, ValueError):
            pass

    def _track_rect(self) -> QRectF:
        return QRectF(
            self._PAD_X,
            0.0,
            max(self._TRACK_H + 4.0, float(self.width()) - 2.0 * self._PAD_X),
            self._TRACK_H,
        )

    def _tick_center_x(self, pos: float) -> float:
        track = self._track_rect()
        left_cx = track.left() + self._TRACK_H / 2.0
        right_cx = track.right() - self._TRACK_H / 2.0
        n = len(self._ticks)
        if n <= 1:
            return right_cx
        t = max(0.0, min(1.0, pos / float(n - 1)))
        return left_cx + t * (right_cx - left_cx)

    def _index_for_x(self, x: float) -> int:
        n = len(self._ticks)
        if n <= 1:
            return 0
        track = self._track_rect()
        left_cx = track.left() + self._TRACK_H / 2.0
        right_cx = track.right() - self._TRACK_H / 2.0
        span = max(1.0, right_cx - left_cx)
        ratio = max(0.0, min(1.0, (x - left_cx) / span))
        return int(round(ratio * (n - 1)))

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            idx = self._index_for_x(event.position().x())
            self.set_current_index(idx, animate=True, emit=True)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._dragging:
            idx = self._index_for_x(event.position().x())
            if idx != self._index:
                self.set_current_index(idx, animate=False, emit=True)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def enterEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def wheelEvent(self, event) -> None:  # type: ignore[override]
        delta = event.angleDelta().y()
        if delta > 0:
            self.set_current_index(self._index + 1, animate=True, emit=True)
            event.accept()
            return
        if delta < 0:
            self.set_current_index(self._index - 1, animate=True, emit=True)
            event.accept()
            return
        super().wheelEvent(event)

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Down):
            self.set_current_index(self._index - 1, animate=True, emit=True)
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Right, Qt.Key.Key_Up):
            self.set_current_index(self._index + 1, animate=True, emit=True)
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        if not self._ticks or self.width() <= 10:
            return

        t = get_theme_tokens(self._theme_mode)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        track = self._track_rect()
        radius = self._TRACK_H / 2.0
        cy = track.center().y()
        thumb_cx = self._tick_center_x(self._anim_pos)
        thumb_r = (self._TRACK_H - 4.0) / 2.0

        # 1. Outer thick pill track (flat theme surface, no glow/effects)
        painter.setPen(QPen(QColor(t.pill_track_border), 1.25))
        painter.setBrush(QColor(t.pill_track_bg))
        painter.drawRoundedRect(track, radius, radius)

        # 2. Active solid fill clipped cleanly inside the track (stops cleanly at thumb center)
        clip_path = QPainterPath()
        clip_rect = track.adjusted(0.75, 0.75, -0.75, -0.75)
        clip_path.addRoundedRect(clip_rect, clip_rect.height() / 2.0, clip_rect.height() / 2.0)

        painter.save()
        painter.setClipPath(clip_path)
        fill_color = QColor(t.accent_hover if (self._dragging or self._hovered) else t.accent_primary)
        fill_rect = QRectF(track.left(), track.top(), max(0.0, thumb_cx - track.left()), track.height())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill_color)
        painter.drawRect(fill_rect)
        painter.restore()

        # 3. Subtle tick dots inside the track
        dot_r = 2.2
        for i in range(len(self._ticks)):
            cx = self._tick_center_x(float(i))
            if abs(cx - thumb_cx) < thumb_r - 1.0:
                continue
            if cx < thumb_cx:
                dot_color = QColor("#ffffff" if t.mode == "light" else t.accent_text)
                dot_color.setAlphaF(0.68)
            else:
                dot_color = QColor(t.text_muted)
                dot_color.setAlphaF(0.50)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(dot_color)
            painter.drawEllipse(QRectF(cx - dot_r, cy - dot_r, dot_r * 2.0, dot_r * 2.0))

        # 4. Crisp circular thumb (black fill + white outline in dark mode; white fill + accent outline in light mode)
        stroke_w = 2.5 if t.mode == "dark" else 2.25
        inner_r = thumb_r - stroke_w / 2.0
        thumb_rect = QRectF(thumb_cx - inner_r, cy - inner_r, inner_r * 2.0, inner_r * 2.0)
        if t.mode == "dark":
            painter.setPen(QPen(QColor("#ffffff"), stroke_w))
            painter.setBrush(QColor("#000000"))
        else:
            painter.setPen(QPen(QColor(t.accent_primary), stroke_w))
            painter.setBrush(QColor("#ffffff"))
        painter.drawEllipse(thumb_rect)

        # 5. Compact tick labels aligned directly beneath each dot
        label_y = self._TRACK_H + self._LABEL_GAP
        base_font = QFont(self.font())
        base_font.setPixelSize(11)
        for i, (_key, label, _val) in enumerate(self._ticks):
            cx = self._tick_center_x(float(i))
            is_active = i == self._index
            font = QFont(base_font)
            font.setWeight(QFont.Weight.DemiBold if is_active else QFont.Weight.Medium)
            painter.setFont(font)
            painter.setPen(QColor(t.text_primary if is_active else t.text_muted))
            text_w = max(36.0, float(QFontMetrics(font).horizontalAdvance(label)) + 8.0)
            rect = QRectF(cx - text_w / 2.0, label_y, text_w, self._LABEL_H)
            painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), label)

        painter.end()


class QualityPopover(QFrame):
    """Floating rectangular popover containing Video/Audio switch, format toggle, and thick slider."""

    preset_changed = Signal(str)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        theme_mode: str = "dark",
    ) -> None:
        super().__init__(
            parent,
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setObjectName("QualityPopover")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedWidth(316)

        self._theme_mode = theme_mode
        self._mode = "video"  # "video" | "audio"
        self._audio_ext = "mp3"  # "mp3" | "m4a"
        self._video_ticks = list(VIDEO_QUALITY_TICKS)
        self._audio_ticks = list(AUDIO_BITRATE_TICKS)
        self._video_key = "2160p"
        self._audio_key = "320k"
        self._audio_only_locked = False
        self._syncing = False

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        # Top row: Video / Audio pill switcher + compact MP3 / M4A toggle when in Audio mode
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(8)

        self.mode_switcher = SegmentedPillSwitcher(
            ["Video", "Audio"],
            self,
            theme_mode=theme_mode,
            pill_height=32,
            min_segment_width=68,
        )
        self.mode_switcher.current_changed.connect(self._on_mode_switched)
        top_row.addWidget(self.mode_switcher)
        top_row.addStretch(1)

        self.audio_fmt_switcher = SegmentedPillSwitcher(
            ["MP3", "M4A"],
            self,
            theme_mode=theme_mode,
            pill_height=28,
            min_segment_width=46,
        )
        self.audio_fmt_switcher.current_changed.connect(self._on_audio_fmt_switched)
        self.audio_fmt_switcher.setVisible(False)
        top_row.addWidget(self.audio_fmt_switcher)
        root.addLayout(top_row)

        # Header row: "Quality" on left, bold active value on right
        header_row = QHBoxLayout()
        header_row.setContentsMargins(2, 0, 2, 0)
        header_row.setSpacing(8)

        self.header_title = QLabel("Quality")
        self.value_label = QLabel("4K")
        self.value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        header_row.addWidget(self.header_title)
        header_row.addStretch(1)
        header_row.addWidget(self.value_label)
        root.addLayout(header_row)

        # Thick stepped slider
        self.slider = ThickSteppedSlider(self._video_ticks, self, theme_mode=theme_mode)
        self.slider.value_changed.connect(self._on_slider_changed)
        root.addWidget(self.slider)

        self._apply_label_styles()
        self._sync_ui_from_state()

    def _apply_label_styles(self) -> None:
        t = get_theme_tokens(self._theme_mode)
        self.header_title.setStyleSheet(
            f"color: {t.text_muted}; font-size: 12px; font-weight: 500; background: transparent;"
        )
        self.value_label.setStyleSheet(
            f"color: {t.text_primary}; font-size: 13px; font-weight: 700; background: transparent;"
        )

    def set_theme_mode(self, theme_mode: str) -> None:
        self._theme_mode = theme_mode
        self.mode_switcher.set_theme_mode(theme_mode)
        self.audio_fmt_switcher.set_theme_mode(theme_mode)
        self.slider.set_theme_mode(theme_mode)
        self._apply_label_styles()
        self.update()

    def current_preset(self) -> str:
        tick_key = self._audio_key if self._mode == "audio" else self._video_key
        return compose_quality_preset(self._mode, tick_key, self._audio_ext)

    def is_video_disabled(self) -> bool:
        return self._audio_only_locked

    def set_preset(self, preset: str, *, emit: bool = False) -> None:
        mode, tick_key, audio_ext = parse_quality_preset(preset)
        if self._audio_only_locked:
            mode = "audio"
        self._mode = mode
        if mode == "audio":
            self._audio_key = tick_key
            self._audio_ext = audio_ext
        else:
            self._video_key = tick_key
        self._sync_ui_from_state()
        if emit:
            self.preset_changed.emit(self.current_preset())

    def set_media_constraints(
        self,
        *,
        url: str = "",
        media_info: MediaInfo | None = None,
        emit: bool = True,
    ) -> None:
        """Update Audio-only lock and trim slider ticks to only supported qualities."""
        prev_preset = self.current_preset()
        audio_only = bool(url and is_audio_platform_url(url))
        self._audio_only_locked = audio_only
        self._video_ticks = supported_video_ticks(media_info)
        self._audio_ticks = supported_audio_ticks(media_info)

        # Clamp stored keys to the newly supported range
        if self._video_key not in [t[0] for t in self._video_ticks]:
            self._video_key = self._video_ticks[-1][0]
        if self._audio_key not in [t[0] for t in self._audio_ticks]:
            self._audio_key = self._audio_ticks[-1][0]

        if audio_only:
            self._mode = "audio"

        self._sync_ui_from_state()
        if emit and self.current_preset() != prev_preset:
            self.preset_changed.emit(self.current_preset())

    def _sync_ui_from_state(self) -> None:
        self._syncing = True
        try:
            self.mode_switcher.set_tab_enabled(0, not self._audio_only_locked)
            self.mode_switcher.set_current_index(1 if self._mode == "audio" else 0, animate=False)
            self.audio_fmt_switcher.setVisible(self._mode == "audio")
            self.audio_fmt_switcher.set_current_index(1 if self._audio_ext == "m4a" else 0, animate=False)

            if self._mode == "audio":
                self.slider.set_ticks(self._audio_ticks, preferred_key=self._audio_key, emit=False)
                self._audio_key = self.slider.current_key()
                kbps = self._audio_key[:-1] if self._audio_key.endswith("k") else self._audio_key
                self.value_label.setText(f"{kbps} kbps")
            else:
                self.slider.set_ticks(self._video_ticks, preferred_key=self._video_key, emit=False)
                self._video_key = self.slider.current_key()
                self.value_label.setText(self.slider.current_label())
        finally:
            self._syncing = False
        self.adjustSize()

    def _on_mode_switched(self, index: int) -> None:
        if self._syncing:
            return
        self._mode = "audio" if index == 1 else "video"
        self._sync_ui_from_state()
        self.preset_changed.emit(self.current_preset())

    def _on_audio_fmt_switched(self, index: int) -> None:
        if self._syncing:
            return
        self._audio_ext = "m4a" if index == 1 else "mp3"
        self.preset_changed.emit(self.current_preset())

    def _on_slider_changed(self, _index: int) -> None:
        if self._syncing:
            return
        key = self.slider.current_key()
        if self._mode == "audio":
            self._audio_key = key
            kbps = key[:-1] if key.endswith("k") else key
            self.value_label.setText(f"{kbps} kbps")
        else:
            self._video_key = key
            self.value_label.setText(self.slider.current_label())
        self.preset_changed.emit(self.current_preset())

    def paintEvent(self, event) -> None:  # type: ignore[override]
        t = get_theme_tokens(self._theme_mode)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(1.0, 1.0, float(self.width()) - 2.0, float(self.height()) - 2.0)
        painter.setPen(QPen(QColor(t.border_subtle), 1.5))
        painter.setBrush(QColor(t.bg_elevated))
        painter.drawRoundedRect(rect, 14.0, 14.0)
        painter.end()


class QualityPickerButton(QPushButton):
    """Drop-in replacement for quality QComboBoxes that opens the custom QualityPopover."""

    preset_changed = Signal(str)
    currentIndexChanged = Signal(int)

    def __init__(
        self,
        initial_preset: str = "best",
        parent: QWidget | None = None,
        *,
        theme_mode_getter=None,
        theme_mode: str = "dark",
    ) -> None:
        super().__init__(parent)
        self.setObjectName("QualityPickerButton")
        self._theme_mode_getter = theme_mode_getter
        self._theme_mode = theme_mode_getter() if callable(theme_mode_getter) else theme_mode
        self._preset = initial_preset or "best"
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty("cornerRadius", 10)
        self.setMinimumHeight(34)

        self.popover = QualityPopover(self, theme_mode=self._theme_mode)
        self.popover.set_preset(self._preset, emit=False)
        self.popover.preset_changed.connect(self._on_popover_preset_changed)

        self.clicked.connect(self.toggle_popover)
        if theme_mode_getter is not None:
            install_button_hover_animation(self, theme_mode_getter)
        self._refresh_button_text()

    def _active_theme_mode(self) -> str:
        if callable(self._theme_mode_getter):
            return self._theme_mode_getter()
        return self._theme_mode

    def set_theme_mode(self, theme_mode: str) -> None:
        self._theme_mode = theme_mode
        self.popover.set_theme_mode(theme_mode)
        self.update()

    def currentData(self) -> str:
        return self._preset

    def current_preset(self) -> str:
        return self._preset

    def findData(self, preset: str) -> int:
        # Compatibility helper for callers expecting QComboBox.findData
        return 0 if preset else -1

    def setCurrentIndex(self, _index: int) -> None:
        # Compatibility no-op; use set_preset for explicit preset changes
        pass

    def set_preset(self, preset: str, *, emit: bool = False) -> None:
        clean = (preset or "best").strip()
        changed = clean != self._preset
        self._preset = clean
        self.popover.set_preset(clean, emit=False)
        self._refresh_button_text()
        if emit and changed:
            self.preset_changed.emit(self._preset)
            self.currentIndexChanged.emit(0)

    def set_media_constraints(
        self,
        *,
        url: str = "",
        media_info: MediaInfo | None = None,
        emit: bool = True,
    ) -> None:
        self.popover.set_media_constraints(url=url, media_info=media_info, emit=False)
        new_preset = self.popover.current_preset()
        # Preserve legacy "best" when unrestricted and user hasn't picked a lower cap
        if (
            self._preset == "best"
            and not self.popover.is_video_disabled()
            and new_preset == "2160p"
            and media_info is None
        ):
            self._refresh_button_text()
            return
        changed = new_preset != self._preset
        self._preset = new_preset
        self._refresh_button_text()
        if emit and changed:
            self.preset_changed.emit(self._preset)
            self.currentIndexChanged.emit(0)

    def _on_popover_preset_changed(self, preset: str) -> None:
        self._preset = preset
        self._refresh_button_text()
        self.preset_changed.emit(preset)
        self.currentIndexChanged.emit(0)

    def _refresh_button_text(self) -> None:
        self.setText(format_quality_button_label(self._preset))
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:  # type: ignore[override]
        fm = self.fontMetrics()
        text_w = fm.horizontalAdvance(self.text())
        # Left padding (12) + text + gap (10) + chevron (12) + right padding (10)
        return QSize(max(86, text_w + 46), 34)

    def toggle_popover(self) -> None:
        if self.popover.isVisible():
            self.popover.hide()
            return
        self.popover.set_theme_mode(self._active_theme_mode())
        self.popover.adjustSize()
        pos = self.mapToGlobal(QPoint(0, self.height() + 6))
        screen = QApplication.screenAt(pos) or QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            max_x = avail.right() - self.popover.width() - 8
            max_y = avail.bottom() - self.popover.height() - 8
            x = max(avail.left() + 8, min(pos.x(), max_x))
            y = pos.y()
            if y > max_y:
                above_y = self.mapToGlobal(QPoint(0, 0)).y() - self.popover.height() - 6
                y = max(avail.top() + 8, above_y)
            pos = QPoint(x, y)
        self.popover.move(pos)
        self.popover.show()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        super().paintEvent(event)
        t = get_theme_tokens(self._active_theme_mode())
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pix = render_glyph_pixmap("chevron_down", t.text_muted, 12)
        x = float(self.width()) - 22.0
        y = (float(self.height()) - 12.0) / 2.0
        painter.drawPixmap(QRectF(x, y, 12.0, 12.0), pix, QRectF(pix.rect()))
        painter.end()
