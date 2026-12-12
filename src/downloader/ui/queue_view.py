"""Minimal card list views for the Download Queue and Download History."""

from __future__ import annotations

from pathlib import Path

from typing import Callable

from downloader.core.audio_platforms import detect_platform_label, platform_filter_key
from downloader.core.models import (
    DownloadTask,
    TaskStatus,
    format_bytes,
    format_duration,
    format_speed,
)
from downloader.core.thumbnail_cache import ThumbnailCache, render_placeholder
from downloader.ui.animations import (
    animate_card_remove,
    animate_fade_in,
    install_card_hover_animation,
    refresh_button_hover_animations,
)
from downloader.ui.glyphs import glyph_icon, render_brand_logo_pixmap
from downloader.ui.qt import (
    QDesktopServices,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPixmap,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    Qt,
    QUrl,
    QVBoxLayout,
    QWidget,
    Signal,
)
from downloader.ui.theme import get_theme_tokens
from downloader.ui.widgets import PieProgressWidget, StatusBadge, create_themed_button, open_in_file_manager

SEP = "  ·  "


def _ghost(
    text: str,
    kind: str = "GhostButton",
    theme_mode_getter: Callable[[], str] | str = "dark",
) -> QPushButton:
    return create_themed_button(
        text,
        kind,
        theme_mode_getter=theme_mode_getter,
        icon_size=14,
    )


class TaskCardWidget(QFrame):
    """Compact card representing a single download task."""

    pause_clicked = Signal(int)
    resume_clicked = Signal(int)
    retry_clicked = Signal(int)
    cancel_clicked = Signal(int)
    remove_clicked = Signal(int)

    def __init__(
        self,
        task: DownloadTask,
        parent: QWidget | None = None,
        *,
        thumbnail_cache: ThumbnailCache | None = None,
        theme_mode: str = "dark",
    ) -> None:
        super().__init__(parent)
        self.setObjectName("TaskCard")
        self.task_id = task.id or 0
        self._task = task
        self._thumb_cache = thumbnail_cache
        self._theme_mode = theme_mode
        self._has_real_thumb = False
        self._last_title_key: tuple[str, str] | None = None
        self._last_logo_key: tuple[str, str] | None = None
        self._last_meta_text: str | None = None
        self._last_thumb_key: tuple[str, bool, str] | None = None
        self._last_stats_key: tuple[str, str] | None = None

        root = QHBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(12)

        # Left: vertically centered 72x42 thumbnail
        self.thumb_label = QLabel()
        self.thumb_label.setObjectName("ThumbnailBox")
        self.thumb_label.setFixedSize(72, 42)
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(self.thumb_label, 0, Qt.AlignmentFlag.AlignVCenter)

        # Center: title, metadata, and optional stats stacked and vertically centered
        info_col = QVBoxLayout()
        info_col.setContentsMargins(0, 0, 0, 0)
        info_col.setSpacing(3)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        self.platform_logo = QLabel()
        self.platform_logo.setFixedSize(18, 18)
        self.platform_logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(self.platform_logo, 0, Qt.AlignmentFlag.AlignVCenter)
        self.title_label = QLabel()
        self.title_label.setObjectName("CardTitle")
        self.title_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top.addWidget(self.title_label, 1, Qt.AlignmentFlag.AlignVCenter)
        info_col.addLayout(top)

        self.meta_label = QLabel()
        self.meta_label.setObjectName("CardMeta")
        self.meta_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        info_col.addWidget(self.meta_label)

        self.stats_label = QLabel()
        self.stats_label.setObjectName("CardStats")
        self.stats_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        info_col.addWidget(self.stats_label)

        info_container = QWidget()
        info_container.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        info_container.setStyleSheet("background: transparent;")
        info_container.setLayout(info_col)
        root.addWidget(info_container, 1, Qt.AlignmentFlag.AlignVCenter)

        # Right: status badge, circular donut progress + percentage, and action buttons — all centered vertically
        actions_row = QHBoxLayout()
        actions_row.setContentsMargins(0, 0, 0, 0)
        actions_row.setSpacing(8)

        self.status_badge = StatusBadge(task.status, theme_mode=theme_mode)
        actions_row.addWidget(self.status_badge, 0, Qt.AlignmentFlag.AlignVCenter)

        progress_group = QHBoxLayout()
        progress_group.setContentsMargins(0, 0, 0, 0)
        progress_group.setSpacing(5)
        self.progress_bar = PieProgressWidget(size=24, theme_mode=theme_mode)
        self.progress_pie = self.progress_bar
        self.progress_pct_label = QLabel("0%")
        self.progress_pct_label.setObjectName("CardProgressPct")
        self.progress_pct_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.progress_pct_label.setMinimumWidth(30)
        progress_group.addWidget(self.progress_bar, 0, Qt.AlignmentFlag.AlignVCenter)
        progress_group.addWidget(self.progress_pct_label, 0, Qt.AlignmentFlag.AlignVCenter)
        actions_row.addLayout(progress_group)

        get_mode = lambda: self._theme_mode
        self.btn_pause = _ghost("Pause", theme_mode_getter=get_mode)
        self.btn_resume = _ghost("Resume", "GhostAccent", theme_mode_getter=get_mode)
        self.btn_retry = _ghost("Retry", "GhostAccent", theme_mode_getter=get_mode)
        self.btn_cancel = _ghost("Cancel", theme_mode_getter=get_mode)
        self.btn_play = _ghost("Play", "GhostAccent", theme_mode_getter=get_mode)
        self.btn_folder = _ghost("Show in folder", theme_mode_getter=get_mode)
        self.btn_remove = _ghost("Remove", "GhostDanger", theme_mode_getter=get_mode)

        self.btn_pause.clicked.connect(lambda: self.pause_clicked.emit(self.task_id))
        self.btn_resume.clicked.connect(lambda: self.resume_clicked.emit(self.task_id))
        self.btn_retry.clicked.connect(lambda: self.retry_clicked.emit(self.task_id))
        self.btn_cancel.clicked.connect(lambda: self.cancel_clicked.emit(self.task_id))
        self.btn_play.clicked.connect(self._on_play_file)
        self.btn_folder.clicked.connect(self._on_open_folder)
        self.btn_remove.clicked.connect(lambda: self.remove_clicked.emit(self.task_id))

        for btn in (
            self.btn_play,
            self.btn_resume,
            self.btn_retry,
            self.btn_pause,
            self.btn_cancel,
            self.btn_folder,
            self.btn_remove,
        ):
            actions_row.addWidget(btn, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(actions_row, 0)

        self._card_hover_animator = install_card_hover_animation(self, get_mode)
        self.refresh_theme_icons(theme_mode)
        self.update_from_task(task)

    def _set_progress_tone(self, tone: str) -> None:
        self.progress_bar.set_tone(tone)

    def _update_platform_logo(self, fallback_color: str) -> None:
        logo_key = (self._task.url, self._theme_mode)
        if self._last_logo_key == logo_key:
            return
        self._last_logo_key = logo_key
        platform = detect_platform_label(self._task.url)
        self.platform_logo.setToolTip(platform)
        self.platform_logo.setPixmap(render_brand_logo_pixmap(platform, 16, fallback_color))

    def refresh_theme_icons(self, theme_mode: str) -> None:
        """Re-tint action glyphs, status badge, and placeholder thumbnail for active theme."""
        self._theme_mode = theme_mode
        tokens = get_theme_tokens(theme_mode)

        self.status_badge.set_theme_mode(theme_mode)
        self.progress_bar.set_theme_mode(theme_mode)
        self._last_logo_key = None
        self._update_platform_logo(tokens.text_muted)
        self.btn_play.setIcon(glyph_icon("play", tokens.accent_primary, 14))
        self.btn_resume.setIcon(glyph_icon("resume", tokens.accent_primary, 14))
        self.btn_retry.setIcon(glyph_icon("retry", tokens.accent_primary, 14))
        self.btn_pause.setIcon(glyph_icon("pause", tokens.text_muted, 14))
        self.btn_cancel.setIcon(glyph_icon("cancel", tokens.text_muted, 14))
        self.btn_folder.setIcon(glyph_icon("folder", tokens.text_muted, 14))
        self.btn_remove.setIcon(glyph_icon("trash", tokens.text_muted, 14))

        if not self._has_real_thumb:
            self._apply_placeholder_thumb()
        self._card_hover_animator.refresh_theme()
        refresh_button_hover_animations(self)

    def _apply_placeholder_thumb(self) -> None:
        self._last_thumb_key = (
            (self._task.thumbnail or "").strip(),
            self._task.is_audio_task,
            self._theme_mode,
        )
        self.thumb_label.setPixmap(
            render_placeholder(is_audio=self._task.is_audio_task, theme_mode=self._theme_mode)
        )

    def _refresh_thumbnail(self) -> None:
        thumb_url = (self._task.thumbnail or "").strip()
        thumb_key = (thumb_url, self._task.is_audio_task, self._theme_mode)
        if self._last_thumb_key == thumb_key:
            return
        self._last_thumb_key = thumb_key
        if thumb_url and self._thumb_cache is not None:
            pix = self._thumb_cache.get_or_fetch(thumb_url)
            if pix is not None and not pix.isNull():
                self._has_real_thumb = True
                self.thumb_label.setPixmap(pix)
                return
        if self._has_real_thumb and thumb_url:
            return
        self._has_real_thumb = False
        self._apply_placeholder_thumb()

    def set_thumbnail_if_matching(self, url: str, pixmap: QPixmap) -> None:
        """Apply asynchronously downloaded thumbnail if it matches this task."""
        if (self._task.thumbnail or "").strip() == url and not pixmap.isNull():
            self._has_real_thumb = True
            self._last_thumb_key = (url, self._task.is_audio_task, self._theme_mode)
            self.thumb_label.setPixmap(pixmap)

    def update_from_task(self, task: DownloadTask) -> None:
        """Refresh card contents in place."""
        self._task = task
        self.task_id = task.id or 0

        title = task.display_title
        title_key = (title, task.url)
        if self._last_title_key != title_key:
            self._last_title_key = title_key
            self.title_label.setText(title)
            self.title_label.setToolTip(f"{title}\n{task.url}")

        self.status_badge.set_status(task.status, self._theme_mode)
        self._update_platform_logo(get_theme_tokens(self._theme_mode).text_muted)

        meta_parts: list[str] = []
        if task.uploader:
            meta_parts.append(task.uploader)
        if task.duration:
            meta_parts.append(format_duration(task.duration))
        meta_parts.append(task.options.summary_badge(task.url))
        meta_text = SEP.join(meta_parts)
        if self._last_meta_text != meta_text:
            self._last_meta_text = meta_text
            self.meta_label.setText(meta_text)

        self._refresh_thumbnail()

        pct = max(0.0, min(100.0, float(task.progress)))
        self.progress_bar.set_smooth_value(pct)
        pct_text = f"{int(round(pct))}%"
        if self.progress_pct_label.text() != pct_text:
            self.progress_pct_label.setText(pct_text)
        show_progress = task.status not in (TaskStatus.COMPLETED, TaskStatus.CANCELED)
        if self.progress_bar.isHidden() == show_progress:
            self.progress_bar.setVisible(show_progress)
        if self.progress_pct_label.isHidden() == show_progress:
            self.progress_pct_label.setVisible(show_progress)
        tone = {
            TaskStatus.PAUSED: "paused",
            TaskStatus.FAILED: "failed",
            TaskStatus.POST_PROCESSING: "processing",
        }.get(task.status, "normal")
        self._set_progress_tone(tone)

        s = task.status
        stats_tip = ""
        if s == TaskStatus.DOWNLOADING:
            size = (
                f"{format_bytes(task.downloaded_bytes)} of {format_bytes(task.total_bytes)}"
                if task.total_bytes
                else format_bytes(task.downloaded_bytes)
            )
            parts = [f"{task.progress:.0f}%", size, format_speed(task.speed_bps)]
            if task.eta_seconds is not None:
                parts.append(f"{format_duration(task.eta_seconds)} left")
            text = SEP.join(parts)
            show_stats = True
        elif s == TaskStatus.FAILED:
            err = task.error_message or "Download failed"
            text = err
            stats_tip = err
            show_stats = True
        elif s == TaskStatus.COMPLETED:
            out = task.output_path or task.options.output_dir
            text = Path(out).name if task.output_path else out
            stats_tip = out
            show_stats = bool(text)
        else:
            # Avoid repeating status text on the left when StatusBadge already displays it
            text = ""
            show_stats = False

        if self.stats_label.isHidden() == show_stats:
            self.stats_label.setVisible(show_stats)
        stats_key = (text, stats_tip)
        if self._last_stats_key != stats_key:
            self._last_stats_key = stats_key
            self.stats_label.setToolTip(stats_tip)
            self.stats_label.setText(text)

        running_or_queued = s in (TaskStatus.QUEUED, TaskStatus.FETCHING_INFO, TaskStatus.DOWNLOADING)
        file_exists = (s == TaskStatus.COMPLETED) and bool(
            task.output_path and Path(task.output_path).is_file()
        )

        self.btn_pause.setVisible(running_or_queued)
        self.btn_resume.setVisible(s == TaskStatus.PAUSED)
        self.btn_retry.setVisible(s in (TaskStatus.FAILED, TaskStatus.CANCELED))
        self.btn_cancel.setVisible(running_or_queued or s == TaskStatus.PAUSED)
        self.btn_play.setVisible(s == TaskStatus.COMPLETED and file_exists)
        self.btn_folder.setVisible(s == TaskStatus.COMPLETED)
        self.btn_remove.setVisible(not s.is_active)

    def _on_open_folder(self) -> None:
        open_in_file_manager(self._task.output_path, self._task.options.output_dir)

    def _on_play_file(self) -> None:
        if self._task.output_path and Path(self._task.output_path).is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self._task.output_path).resolve())))


class TaskListView(QWidget):
    """Scrollable list of TaskCardWidgets with animated add/remove and text filtering."""

    pause_requested = Signal(int)
    resume_requested = Signal(int)
    retry_requested = Signal(int)
    cancel_requested = Signal(int)
    remove_requested = Signal(int)

    def __init__(
        self,
        empty_message: str,
        parent: QWidget | None = None,
        *,
        thumbnail_cache: ThumbnailCache | None = None,
        theme_mode: str = "dark",
    ) -> None:
        super().__init__(parent)
        self._cards: dict[int, TaskCardWidget] = {}
        self._empty_message = empty_message
        self._filter_text = ""
        self._platform_filter = "all"
        self._theme_mode = theme_mode
        self._thumb_cache = thumbnail_cache or ThumbnailCache(parent=self)
        self._thumb_cache.thumbnail_ready.connect(self._on_thumbnail_ready)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.container = QWidget()
        self.container.setObjectName("ListContainer")
        self.cards_layout = QVBoxLayout(self.container)
        self.cards_layout.setContentsMargins(0, 12, 4, 12)
        self.cards_layout.setSpacing(8)

        self.empty_label = QLabel(empty_message)
        self.empty_label.setObjectName("EmptyState")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setWordWrap(True)
        self.empty_label.setContentsMargins(24, 80, 24, 80)
        self.cards_layout.addWidget(self.empty_label)
        self.cards_layout.addStretch(1)

        self.scroll.setWidget(self.container)
        outer.addWidget(self.scroll)

    def tasks(self) -> list[DownloadTask]:
        """Return the current DownloadTask snapshots held by cards in this view."""
        return [card._task for card in self._cards.values()]

    def task_count(self) -> int:
        """Return the number of task cards currently tracked by this view."""
        return len(self._cards)

    def remove_task_card(self, task_id: int) -> bool:
        """Remove a single card if present and refresh empty/filter state."""
        if task_id not in self._cards:
            return False
        self._drop_card(task_id)
        self._apply_filter()
        return True

    def _on_thumbnail_ready(self, url: str, pixmap: QPixmap) -> None:
        for card in self._cards.values():
            card.set_thumbnail_if_matching(url, pixmap)

    def _make_card(self, task: DownloadTask) -> TaskCardWidget:
        card = TaskCardWidget(
            task,
            self.container,
            thumbnail_cache=self._thumb_cache,
            theme_mode=self._theme_mode,
        )
        card.pause_clicked.connect(self.pause_requested.emit)
        card.resume_clicked.connect(self.resume_requested.emit)
        card.retry_clicked.connect(self.retry_requested.emit)
        card.cancel_clicked.connect(self.cancel_requested.emit)
        card.remove_clicked.connect(self.remove_requested.emit)
        return card

    def _drop_card(self, task_id: int) -> None:
        card = self._cards.pop(task_id, None)
        if card is None:
            return

        def _cleanup() -> None:
            self.cards_layout.removeWidget(card)
            card.deleteLater()

        animate_card_remove(card, _cleanup)

    def _matches_filter(self, task: DownloadTask) -> bool:
        if self._platform_filter != "all":
            if platform_filter_key(task.url) != self._platform_filter:
                return False
        if not self._filter_text:
            return True
        haystack = " ".join(
            [
                task.display_title,
                task.uploader,
                task.url,
                task.options.summary_badge(task.url),
            ]
        ).lower()
        return self._filter_text in haystack

    def platform_filter(self) -> str:
        """Return the active platform filter key ('all', 'youtube', 'spotify', 'soundcloud', 'other')."""
        return self._platform_filter

    def set_platform_filter(self, platform: str) -> None:
        """Filter visible cards by source platform combined with any active search query."""
        normalized = (platform or "all").strip().lower()
        if normalized not in ("all", "youtube", "spotify", "soundcloud", "other"):
            normalized = "all"
        if normalized != self._platform_filter:
            self._platform_filter = normalized
            self._apply_filter()

    def platform_counts(self) -> dict[str, int]:
        """Return per-platform counts across all cards currently tracked by this view."""
        counts = {"all": 0, "youtube": 0, "spotify": 0, "soundcloud": 0, "other": 0}
        for card in self._cards.values():
            counts["all"] += 1
            key = platform_filter_key(card._task.url)
            counts[key] = counts.get(key, 0) + 1
        return counts

    def _apply_filter(self) -> None:
        visible_count = 0
        for card in self._cards.values():
            matches = self._matches_filter(card._task)
            card.setVisible(matches)
            if matches:
                visible_count += 1

        if not self._cards:
            self.empty_label.setText(self._empty_message)
            self.empty_label.setVisible(True)
        elif visible_count == 0:
            self.empty_label.setText("No matching downloads found.")
            self.empty_label.setVisible(True)
        else:
            self.empty_label.setVisible(False)

    def set_filter_text(self, query: str) -> None:
        """Filter visible cards in-place using a case-insensitive substring query."""
        self._filter_text = (query or "").strip().lower()
        self._apply_filter()

    def refresh_theme(self, theme_mode: str) -> None:
        """Update icons and placeholder thumbnails on all cards when theme switches."""
        self._theme_mode = theme_mode
        for card in self._cards.values():
            card.refresh_theme_icons(theme_mode)

    def sync_tasks(self, tasks: list[DownloadTask]) -> None:
        """Synchronize displayed cards with the provided task list."""
        incoming_ids = {t.id for t in tasks if t.id is not None}
        for existing_id in list(self._cards.keys()):
            if existing_id not in incoming_ids:
                self._drop_card(existing_id)

        for task in tasks:
            if task.id is None:
                continue
            card = self._cards.get(task.id)
            if card is None:
                card = self._make_card(task)
                self._cards[task.id] = card
                self.cards_layout.insertWidget(self.cards_layout.count() - 1, card)
                if self._matches_filter(task):
                    animate_fade_in(card)
            else:
                card.update_from_task(task)

        self._apply_filter()

    def update_single_task(self, task: DownloadTask | None, should_belong: bool) -> None:
        """Update, add, or remove a single card when a task changes."""
        if task is None or task.id is None:
            return
        tid = task.id
        if not should_belong:
            if tid not in self._cards:
                return
            self._drop_card(tid)
            self._apply_filter()
            return

        card = self._cards.get(tid)
        if card is not None:
            card.update_from_task(task)
            if self._filter_text or self._platform_filter != "all":
                self._apply_filter()
        else:
            card = self._make_card(task)
            self._cards[tid] = card
            self.cards_layout.insertWidget(self.cards_layout.count() - 1, card)
            if self._matches_filter(task):
                animate_fade_in(card)
            self._apply_filter()
