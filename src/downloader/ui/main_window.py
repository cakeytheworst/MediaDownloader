"""Main Application Window for MediaDownloader v3.0."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import TYPE_CHECKING

from downloader.config import SUPPORTED_URL_PREFIXES
from downloader.core.batch_import import (
    is_supported_media_url,
    parse_urls_from_file,
    parse_urls_from_text,
)
from downloader.core.ffmpeg_utils import resolve_ffmpeg_path, warm_binary_version_cache_async
from downloader.core.models import QUALITY_PRESETS, MediaInfo, TaskStatus, format_speed
from downloader.core.queue_manager import QueueManager
from downloader.core.thumbnail_cache import ThumbnailCache
from downloader.core.ytdlp_client import YtDlpClient
from downloader.db.repository import DownloadRepository
from downloader.ui.animations import (
    animate_fade_in,
    pulse_widget_border,
    refresh_button_hover_animations,
)
from downloader.ui.glyphs import glyph_icon
from downloader.ui.qt import (
    QAction,
    QApplication,
    QColor,
    QComboBox,
    QEvent,
    QFileDialog,
    QFont,
    QFrame,
    QHBoxLayout,
    QKeySequence,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPixmap,
    QPoint,
    QStatusBar,
    QSystemTrayIcon,
    Qt,
    QTabWidget,
    QTimer,
    QVBoxLayout,
    QWidget,
)
from downloader.ui.quality_picker import QualityPickerButton
from downloader.ui.queue_view import TaskListView
from downloader.ui.theme import (
    apply_theme,
    get_theme_tokens,
    load_custom_fonts,
    normalize_theme_mode,
)
from downloader.ui.widgets import (
    BottomGradientOverlay,
    CollapsibleFilterBar,
    CustomTitleBar,
    InWindowModalOverlay,
    LinkPreviewCard,
    SegmentedPillSwitcher,
    ThemeTransitionOverlay,
    create_app_icon,
    create_themed_button,
    open_in_file_manager,
)

if TYPE_CHECKING:
    from downloader.ui.add_dialog import AddDownloadDialog, MetadataFetchWorker
    from downloader.ui.settings_dialog import SettingsDialog

# Shorter labels for the compact quality selector in the main window.
SHORT_PRESET_LABELS = {
    "best": "Best quality",
    "2160p": "4K",
    "1440p": "1440p",
    "1080p": "1080p",
    "720p": "720p",
    "480p": "480p",
    "audio_mp3": "Audio · MP3",
    "audio_m4a": "Audio · M4A",
}


class MainWindow(QMainWindow):
    """Primary window: URL bar, batch import, Queue/History tabs, theme toggle & system tray."""

    def __init__(self, repository: DownloadRepository, queue_manager: QueueManager) -> None:
        super().__init__()
        self.repo = repository
        self.qm = queue_manager
        self._force_quit = False
        self._last_clipboard_url = ""
        self._known_statuses: dict[int, TaskStatus] = {}
        self._preview_worker: MetadataFetchWorker | None = None
        self._preview_url = ""
        self._preview_duration_ms = 3000
        self._suppress_text_preview = False

        settings = self.repo.get_settings()
        self._theme_mode = normalize_theme_mode(settings.theme_mode)
        brand_family = load_custom_fonts()
        self._thumb_cache = ThumbnailCache(parent=self)
        get_mode = lambda: self._theme_mode

        self.setWindowTitle("MediaDownloader")
        self.setWindowIcon(create_app_icon())
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinMaxButtonsHint
        )
        self._resize_margin = 6
        self._resize_cursor_active = False
        self.setMouseTracking(True)
        self.resize(920, 698)
        self.setMinimumSize(700, 518)

        # ---------------- Custom Title Bar ----------------
        self.title_bar = CustomTitleBar(brand_family, theme_mode=self._theme_mode, parent=self)
        self.title_bar.setMouseTracking(True)
        self.title_bar.theme_toggle_requested.connect(self._on_toggle_theme)
        self.title_bar.settings_requested.connect(self._on_open_settings)
        self.title_bar.minimize_requested.connect(self.showMinimized)
        self.title_bar.maximize_restore_requested.connect(self._on_toggle_maximize)
        self.title_bar.close_requested.connect(self.close)
        self.setMenuWidget(self.title_bar)

        self.logo_label = self.title_bar.logo_label
        self.brand_label = self.title_bar.brand_label
        self.btn_theme_toggle = self.title_bar.btn_theme_toggle
        self.btn_settings = self.title_bar.btn_settings

        central = QWidget()
        central.setObjectName("Central")
        central.setMouseTracking(True)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(28, 18, 28, 10)
        root.setSpacing(0)

        # ---------------- Download box (URL bar + options row) ----------------
        self.download_box = QFrame()
        self.download_box.setObjectName("DownloadBox")
        download_box_layout = QVBoxLayout(self.download_box)
        download_box_layout.setContentsMargins(16, 14, 16, 12)
        download_box_layout.setSpacing(10)

        url_row = QHBoxLayout()
        url_row.setSpacing(8)

        self.url_input = QLineEdit()
        self.url_input.setObjectName("UrlInput")
        self.url_input.setPlaceholderText("Paste a YouTube, Spotify, SoundCloud, or playlist link")
        self.url_input.setClearButtonEnabled(True)
        self.url_input.returnPressed.connect(self._on_quick_download)
        self.url_input.textChanged.connect(self._on_url_text_changed)
        self.url_input.installEventFilter(self)
        url_row.addWidget(self.url_input, 1)

        self.btn_quick_dl = create_themed_button(
            "Download",
            "PrimaryButton",
            tip="Queue now with the selected quality (Enter)",
            theme_mode_getter=get_mode,
            corner_radius=11,
        )
        self.btn_quick_dl.setMinimumHeight(42)
        self.btn_quick_dl.clicked.connect(self._on_quick_download)
        url_row.addWidget(self.btn_quick_dl)
        download_box_layout.addLayout(url_row)

        opt_row = QHBoxLayout()
        opt_row.setSpacing(6)

        self.btn_paste = create_themed_button(
            "Paste",
            tip="Paste link(s) from clipboard",
            theme_mode_getter=get_mode,
            corner_radius=10,
        )
        self.btn_paste.clicked.connect(self._on_paste_url)
        opt_row.addWidget(self.btn_paste)

        self.btn_import_batch = create_themed_button(
            "Import…",
            tip="Import links from a .txt or .csv file",
            theme_mode_getter=get_mode,
            corner_radius=10,
        )
        self.btn_import_batch.clicked.connect(self._on_import_batch)
        opt_row.addWidget(self.btn_import_batch)

        self.quick_preset_combo = QualityPickerButton(
            settings.default_quality_preset,
            theme_mode_getter=get_mode,
        )
        self.quick_preset_combo.setToolTip("Quality used by Download")
        self.quick_preset_combo.preset_changed.connect(self._on_quick_preset_changed)
        opt_row.addWidget(self.quick_preset_combo)

        self.btn_advanced_dl = create_themed_button(
            "More options…",
            "GhostAccent",
            tip="Pick an exact format, subtitles, SponsorBlock, or playlist items",
            theme_mode_getter=get_mode,
            corner_radius=10,
        )
        self.btn_advanced_dl.clicked.connect(lambda: self._on_advanced_download())
        opt_row.addWidget(self.btn_advanced_dl)

        self.btn_open_downloads = create_themed_button(
            "Downloads folder",
            tip="Open the default save folder",
            theme_mode_getter=get_mode,
            corner_radius=10,
        )
        self.btn_open_downloads.clicked.connect(self._on_open_downloads_dir)
        opt_row.addWidget(self.btn_open_downloads)

        opt_row.addStretch(1)
        download_box_layout.addLayout(opt_row)

        self.link_preview = LinkPreviewCard(
            self.download_box,
            thumbnail_cache=self._thumb_cache,
            theme_mode=self._theme_mode,
            embedded=True,
        )
        download_box_layout.addWidget(self.link_preview)

        root.addWidget(self.download_box)
        root.addSpacing(18)

        # ---------------- Segmented pill switcher + inline queue / history actions ----------------
        tabs_header = QHBoxLayout()
        tabs_header.setContentsMargins(0, 0, 0, 0)
        tabs_header.setSpacing(8)

        self.tab_switcher = SegmentedPillSwitcher(
            ["Queue", "History"],
            theme_mode=self._theme_mode,
        )
        tabs_header.addWidget(self.tab_switcher)
        tabs_header.addStretch(1)

        self.btn_resume_all = create_themed_button("Resume all", theme_mode_getter=get_mode)
        self.btn_resume_all.clicked.connect(self.qm.resume_all)
        self.btn_pause_all = create_themed_button("Pause all", theme_mode_getter=get_mode)
        self.btn_pause_all.clicked.connect(self.qm.pause_all)

        self.history_search = QLineEdit()
        self.history_search.setObjectName("HistorySearch")
        self.history_search.setPlaceholderText("Search history…")
        self.history_search.setClearButtonEnabled(True)
        self._search_action = self.history_search.addAction(
            glyph_icon("search", get_theme_tokens(self._theme_mode).text_muted, 13),
            QLineEdit.ActionPosition.LeadingPosition,
        )

        self.btn_clear_completed = create_themed_button("Clear history", theme_mode_getter=get_mode)
        self.btn_clear_completed.clicked.connect(self._on_clear_completed)

        for w in (self.btn_resume_all, self.btn_pause_all, self.history_search, self.btn_clear_completed):
            tabs_header.addWidget(w)

        root.addLayout(tabs_header)

        # ---------------- Child History platform filter pill bar ----------------
        self.history_filter_bar = CollapsibleFilterBar(central, theme_mode=self._theme_mode)
        self.history_platform_filter = self.history_filter_bar.filter_pill
        root.addWidget(self.history_filter_bar)
        root.addSpacing(8)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().hide()
        self.queue_view = TaskListView(
            "Nothing in the queue.\nPaste a link above to get started.",
            thumbnail_cache=self._thumb_cache,
            theme_mode=self._theme_mode,
        )
        self.history_view = TaskListView(
            "Finished downloads will appear here.",
            thumbnail_cache=self._thumb_cache,
            theme_mode=self._theme_mode,
        )

        for view in (self.queue_view, self.history_view):
            view.pause_requested.connect(self.qm.pause_task)
            view.resume_requested.connect(self.qm.resume_task)
            view.retry_requested.connect(self.qm.retry_task)
            view.cancel_requested.connect(self.qm.cancel_task)
            view.remove_requested.connect(self.qm.remove_task)

        self.tabs.addTab(self.queue_view, "Queue")
        self.tabs.addTab(self.history_view, "History")
        self.history_search.textChanged.connect(self.history_view.set_filter_text)
        self.history_platform_filter.filter_changed.connect(self.history_view.set_platform_filter)
        self.tab_switcher.current_changed.connect(self._on_switcher_tab_changed)
        self.tabs.currentChanged.connect(self._on_tab_changed)

        root.addWidget(self.tabs, 1)

        # ---------------- Ambient overlays (no layout shifts) ----------------
        self.gradient_overlay = BottomGradientOverlay(central, theme_mode=self._theme_mode)
        self.modal_overlay = InWindowModalOverlay(central, theme_mode=self._theme_mode)
        self.theme_overlay = ThemeTransitionOverlay(self)
        self._position_overlays()

        # ---------------- Status bar ----------------
        self.status_bar = QStatusBar()
        self.status_bar.setSizeGripEnabled(False)
        self.status_bar.setMouseTracking(True)
        self.setStatusBar(self.status_bar)

        app_instance = QApplication.instance()
        if app_instance is not None:
            app_instance.installEventFilter(self)

        self.qm.task_added.connect(self._on_task_changed)
        self.qm.task_updated.connect(self._on_task_changed)
        self.qm.task_removed.connect(self._on_task_removed)
        self.qm.queue_changed.connect(self._update_status_summary)

        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.dataChanged.connect(self._on_clipboard_changed)

        self.tray_icon: QSystemTrayIcon | None = None
        self._init_system_tray()

        self._seed_known_statuses()
        self.apply_current_theme()
        self._sync_corner_actions(animate=False)
        self.refresh_all_views()
        warm_binary_version_cache_async(settings.custom_ytdlp_path, settings.custom_ffmpeg_path)
        central.setFocus()

    # ------------------------------------------------------------------
    # Theme & Glyph Synchronization
    # ------------------------------------------------------------------
    def _switch_theme_smoothly(self, next_mode: str) -> None:
        if next_mode == self._theme_mode:
            return
        snapshot = QPixmap()
        if self.isVisible():
            self.theme_overlay.stop_and_hide()
            snapshot = self.grab()
        self._theme_mode = next_mode
        self.apply_current_theme()
        if not snapshot.isNull() and self.isVisible():
            self.theme_overlay.start_transition(snapshot, duration_ms=260)

    def _on_toggle_theme(self) -> None:
        next_mode = "light" if self._theme_mode == "dark" else "dark"
        settings = self.repo.get_settings()
        settings.theme_mode = next_mode
        self.repo.save_settings(settings)
        self._switch_theme_smoothly(next_mode)

    def apply_current_theme(self) -> None:
        """Apply compiled QSS and update all window glyphs for the active theme."""
        app = QApplication.instance()
        if isinstance(app, QApplication):
            apply_theme(app, self._theme_mode)

        t = get_theme_tokens(self._theme_mode)

        self.title_bar.set_theme_mode(self._theme_mode)
        self.btn_open_downloads.setIcon(glyph_icon("folder", t.text_muted, 14))
        self.btn_quick_dl.setIcon(glyph_icon("download", t.accent_text, 15))
        self.btn_paste.setIcon(glyph_icon("paste", t.text_muted, 14))
        self.btn_import_batch.setIcon(glyph_icon("import", t.text_muted, 14))
        self.btn_advanced_dl.setIcon(glyph_icon("options", t.accent_primary, 14))
        self.btn_resume_all.setIcon(glyph_icon("resume", t.accent_primary, 13))
        self.btn_pause_all.setIcon(glyph_icon("pause", t.text_muted, 13))
        self.btn_clear_completed.setIcon(glyph_icon("trash", t.text_muted, 13))
        self._search_action.setIcon(glyph_icon("search", t.text_muted, 13))

        self.tab_switcher.set_theme_mode(self._theme_mode)
        self.quick_preset_combo.set_theme_mode(self._theme_mode)
        self.history_filter_bar.set_theme_mode(self._theme_mode)
        self.gradient_overlay.set_theme_mode(self._theme_mode)
        self.link_preview.set_theme_mode(self._theme_mode)
        self.modal_overlay.set_theme_mode(self._theme_mode)
        self.queue_view.refresh_theme(self._theme_mode)
        self.history_view.refresh_theme(self._theme_mode)
        refresh_button_hover_animations(self)
        self._apply_windows_frame_polish()

    def _on_toggle_maximize(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()
        self.title_bar.set_maximized(self.isMaximized())

    def _apply_windows_frame_polish(self) -> None:
        """Apply Windows 11 rounded corners and theme-matched DWM border when supported."""
        if sys.platform != "win32":
            return
        if not self.testAttribute(Qt.WidgetAttribute.WA_WState_Created):
            return
        try:
            import ctypes

            hwnd = int(self.winId())
            if not hwnd:
                return
            dwmapi = ctypes.windll.dwmapi
            # DWMWA_WINDOW_CORNER_PREFERENCE (33) = DWMWCP_ROUND (2)
            corner_pref = ctypes.c_int(2)
            dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner_pref), ctypes.sizeof(corner_pref))
            # DWMWA_BORDER_COLOR (34) expects COLORREF (0x00BBGGRR)
            border_col = QColor(get_theme_tokens(self._theme_mode).border_subtle)
            if border_col.isValid():
                colorref = ctypes.c_uint(
                    border_col.red() | (border_col.green() << 8) | (border_col.blue() << 16)
                )
                dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(colorref), ctypes.sizeof(colorref))
        except Exception:
            pass

    def _resize_edges_at(self, global_pos: QPoint) -> Qt.Edge:
        edges = Qt.Edge(0)
        if self.isMaximized() or self.isFullScreen():
            return edges
        local = self.mapFromGlobal(global_pos)
        r = self.rect()
        if not r.contains(local):
            return edges
        m = self._resize_margin
        if local.x() <= m:
            edges |= Qt.Edge.LeftEdge
        elif local.x() >= r.width() - m:
            edges |= Qt.Edge.RightEdge
        if local.y() <= m:
            edges |= Qt.Edge.TopEdge
        elif local.y() >= r.height() - m:
            edges |= Qt.Edge.BottomEdge
        return edges

    @staticmethod
    def _cursor_for_edges(edges: Qt.Edge) -> Qt.CursorShape | None:
        left = bool(edges & Qt.Edge.LeftEdge)
        right = bool(edges & Qt.Edge.RightEdge)
        top = bool(edges & Qt.Edge.TopEdge)
        bottom = bool(edges & Qt.Edge.BottomEdge)
        if (left and top) or (right and bottom):
            return Qt.CursorShape.SizeFDiagCursor
        if (right and top) or (left and bottom):
            return Qt.CursorShape.SizeBDiagCursor
        if left or right:
            return Qt.CursorShape.SizeHorCursor
        if top or bottom:
            return Qt.CursorShape.SizeVerCursor
        return None

    def _clear_resize_cursor(self) -> None:
        if self._resize_cursor_active:
            self.unsetCursor()
            self._resize_cursor_active = False

    # ------------------------------------------------------------------
    # System Tray & Notifications
    # ------------------------------------------------------------------
    def _init_system_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(create_app_icon(), self)
        tray.setToolTip("MediaDownloader")

        menu = QMenu(self)
        act_show = QAction("Open MediaDownloader", self)
        act_show.triggered.connect(self._restore_from_tray)
        act_resume = QAction("Resume all", self)
        act_resume.triggered.connect(self.qm.resume_all)
        act_pause = QAction("Pause all", self)
        act_pause.triggered.connect(self.qm.pause_all)
        act_quit = QAction("Quit", self)
        act_quit.triggered.connect(self._quit_from_tray)

        menu.addAction(act_show)
        menu.addSeparator()
        menu.addAction(act_resume)
        menu.addAction(act_pause)
        menu.addSeparator()
        menu.addAction(act_quit)

        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self.tray_icon = tray

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._restore_from_tray()

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _quit_from_tray(self) -> None:
        self._force_quit = True
        self.close()

    def _seed_known_statuses(self) -> None:
        for task in self.repo.list_tasks():
            if task.id is not None:
                self._known_statuses[task.id] = task.status

    def _maybe_notify_task(self, title: str, status: TaskStatus, error_message: str = "") -> None:
        settings = self.repo.get_settings()
        if not settings.notify_on_complete:
            return
        if self.tray_icon is None or not self.tray_icon.isVisible():
            return
        if status == TaskStatus.COMPLETED:
            self.tray_icon.showMessage(
                "Download Complete",
                title or "Media download finished.",
                QSystemTrayIcon.MessageIcon.Information,
                4000,
            )
        elif status == TaskStatus.FAILED:
            self.tray_icon.showMessage(
                "Download Failed",
                f"{title}: {error_message}" if error_message else title,
                QSystemTrayIcon.MessageIcon.Warning,
                5000,
            )

    # ------------------------------------------------------------------
    # Overlays, Focus Gradient & 3-Second Link Preview
    # ------------------------------------------------------------------
    def _position_overlays(self) -> None:
        central = self.centralWidget()
        if central is None:
            return
        self.gradient_overlay.setGeometry(central.rect())
        self.gradient_overlay.raise_()

        if hasattr(self, "modal_overlay"):
            self.modal_overlay.setGeometry(central.rect())
            if not self.modal_overlay.isHidden():
                self.modal_overlay.raise_()

        if hasattr(self, "theme_overlay") and self.theme_overlay.isVisible():
            self.theme_overlay.setGeometry(self.rect())
            self.theme_overlay.raise_()

    @staticmethod
    def _looks_like_single_url(text: str) -> bool:
        return is_supported_media_url(text)

    def _create_preview_client(self) -> YtDlpClient:
        settings = self.repo.get_settings()
        return YtDlpClient(
            custom_ytdlp_path=settings.custom_ytdlp_path,
            custom_ffmpeg_path=settings.custom_ffmpeg_path,
        )

    def _cancel_preview_worker(self) -> None:
        if self._preview_worker is not None:
            self._preview_worker.cancel()
            self._preview_worker = None

    def _trigger_link_preview(self, url: str, duration_ms: int | None = None) -> None:
        clean = (url or "").strip()
        if not self._looks_like_single_url(clean):
            return
        dur = self._preview_duration_ms if duration_ms is None else duration_ms
        self._preview_url = clean
        self._position_overlays()
        self.link_preview.show_loading(clean, self._theme_mode, duration_ms=dur)

        self._cancel_preview_worker()
        from downloader.ui.add_dialog import MetadataFetchWorker

        worker = MetadataFetchWorker(self._create_preview_client(), clean, self)
        worker.succeeded.connect(lambda info, expected=clean: self._on_preview_metadata_ready(expected, info))
        worker.failed.connect(lambda err, expected=clean: self._on_preview_metadata_failed(expected, err))
        self._preview_worker = worker
        worker.start()

    def _on_preview_metadata_ready(self, expected_url: str, info: MediaInfo) -> None:
        if expected_url != self._preview_url or self.link_preview.isHidden():
            return
        self.quick_preset_combo.set_media_constraints(url=expected_url, media_info=info, emit=False)
        self.link_preview.show_media_info(
            info,
            self._theme_mode,
            self._thumb_cache,
            duration_ms=self._preview_duration_ms,
        )

    def _on_preview_metadata_failed(self, expected_url: str, err_msg: str) -> None:
        if expected_url != self._preview_url or self.link_preview.isHidden():
            return
        self.link_preview.show_error("Ready to download")

    def _on_url_input_pasted(self) -> None:
        text = self.url_input.text().strip()
        if self._looks_like_single_url(text):
            self._trigger_link_preview(text)

    def _on_url_text_changed(self, text: str) -> None:
        if self._suppress_text_preview:
            return
        stripped = (text or "").strip()
        if not stripped or not self._looks_like_single_url(stripped):
            self._preview_url = ""
            self._cancel_preview_worker()
            self.link_preview.dismiss()
            self.quick_preset_combo.set_media_constraints(url="", media_info=None, emit=False)
            self.quick_preset_combo.set_preset(self.repo.get_settings().default_quality_preset, emit=False)
            return
        self.quick_preset_combo.set_media_constraints(url=stripped, media_info=None, emit=False)
        if stripped != self._preview_url and self._looks_like_single_url(stripped):
            clipboard = QApplication.clipboard()
            clip_text = (clipboard.text() or "").strip() if clipboard is not None else ""
            if clip_text == stripped:
                self._trigger_link_preview(stripped)

    def eventFilter(self, watched, event) -> bool:  # type: ignore[override]
        if watched is self.url_input:
            etype = event.type()
            if etype == QEvent.Type.FocusIn:
                self._position_overlays()
                self.gradient_overlay.show_gradient()
            elif etype == QEvent.Type.FocusOut:
                self.gradient_overlay.hide_gradient()
            elif etype == QEvent.Type.KeyPress:
                if hasattr(event, "matches") and event.matches(QKeySequence.StandardKey.Paste):
                    QTimer.singleShot(0, self._on_url_input_pasted)
        elif (
            isinstance(watched, QWidget)
            and self.isVisible()
            and watched.window() is self
            and not self.isMaximized()
        ):
            etype = event.type()
            if etype == QEvent.Type.MouseMove and hasattr(event, "globalPosition"):
                if event.buttons() == Qt.MouseButton.NoButton:
                    edges = self._resize_edges_at(event.globalPosition().toPoint())
                    shape = self._cursor_for_edges(edges)
                    if shape is not None:
                        self.setCursor(shape)
                        self._resize_cursor_active = True
                    else:
                        self._clear_resize_cursor()
            elif (
                etype == QEvent.Type.MouseButtonPress
                and hasattr(event, "button")
                and event.button() == Qt.MouseButton.LeftButton
                and hasattr(event, "globalPosition")
            ):
                edges = self._resize_edges_at(event.globalPosition().toPoint())
                if edges:
                    handle = self.windowHandle()
                    if handle is not None and handle.startSystemResize(edges):
                        return True
        return super().eventFilter(watched, event)

    def changeEvent(self, event) -> None:  # type: ignore[override]
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self.title_bar.set_maximized(self.isMaximized())
            if self.isMaximized():
                self._clear_resize_cursor()

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._position_overlays()

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        self._apply_windows_frame_polish()
        self._position_overlays()

    # ------------------------------------------------------------------
    # URL, Batch Import & Clipboard Monitor Handlers
    # ------------------------------------------------------------------
    def _get_validated_url(self) -> str | None:
        url = self.url_input.text().strip()
        if not url:
            self.url_input.setFocus()
            self.status_bar.showMessage("Paste a link first.", 3000)
            return None
        if not url.startswith(SUPPORTED_URL_PREFIXES):
            QMessageBox.warning(
                self,
                "Invalid link",
                "The link must start with http://, https://, or spotify:",
            )
            self.url_input.setFocus()
            return None
        return url

    def _enqueue_batch_urls(self, urls: list[str], *, source: str) -> int:
        if not urls:
            return 0
        opts = self.repo.get_settings().default_download_options()
        items = [{"url": u} for u in urls]
        created = self.qm.enqueue_many(items, base_options=opts)
        self.link_preview.dismiss(animate=False)
        self.url_input.clear()
        self.tabs.setCurrentWidget(self.queue_view)
        self.status_bar.showMessage(f"Queued {len(created)} links from {source}.", 4000)
        return len(created)

    def _on_paste_url(self) -> None:
        clipboard = QApplication.clipboard()
        if not clipboard:
            return
        text = (clipboard.text() or "").strip()
        if not text:
            return
        urls = parse_urls_from_text(text)
        if len(urls) > 1:
            self._enqueue_batch_urls(urls, source="clipboard")
            return
        self._suppress_text_preview = True
        self.url_input.setText(text)
        self._suppress_text_preview = False
        self.url_input.setFocus()
        if self._looks_like_single_url(text):
            self._trigger_link_preview(text)

    def _on_import_batch(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "Import Batch URL List",
            str(Path.home()),
            "URL Lists (*.txt *.csv);;All Files (*)",
        )
        if not chosen:
            return
        try:
            urls = parse_urls_from_file(chosen)
        except OSError as exc:
            QMessageBox.warning(self, "Import Failed", f"Could not read file:\n{exc}")
            return
        if not urls:
            QMessageBox.information(
                self,
                "No Links Found",
                "The selected file did not contain any valid http:// or https:// links.",
            )
            return
        self._enqueue_batch_urls(urls, source=Path(chosen).name)

    def _on_clipboard_changed(self) -> None:
        settings = self.repo.get_settings()
        if not settings.clipboard_monitor:
            return
        clipboard = QApplication.clipboard()
        if not clipboard:
            return
        text = (clipboard.text() or "").strip()
        if not is_supported_media_url(text):
            return
        if text == self._last_clipboard_url:
            return
        if self.url_input.text().strip():
            return

        self._last_clipboard_url = text
        self._suppress_text_preview = True
        self.url_input.setText(text)
        self._suppress_text_preview = False
        pulse_widget_border(self.url_input)
        self._trigger_link_preview(text)
        self.status_bar.showMessage("Link captured from clipboard — press Enter to download", 4000)

    def _on_quick_preset_changed(self, *_args) -> None:
        preset = str(self.quick_preset_combo.currentData() or "best")
        settings = self.repo.get_settings()
        if settings.default_quality_preset != preset:
            settings.default_quality_preset = preset
            self.repo.save_settings(settings)

    def _on_quick_download(self) -> None:
        raw = self.url_input.text().strip()
        multi = parse_urls_from_text(raw)
        if len(multi) > 1:
            self._enqueue_batch_urls(multi, source="input")
            return
        url = self._get_validated_url()
        if not url:
            return
        opts = self.repo.get_settings().default_download_options()
        active_preset = str(self.quick_preset_combo.currentData() or opts.quality_preset)
        opts.quality_preset = active_preset
        opts.audio_only = active_preset.startswith("audio_")
        opts.audio_ext = opts.resolved_audio_ext()
        preview_title = ""
        preview_uploader = ""
        preview_duration: float | None = None
        preview_thumb = ""
        if self.link_preview.current_url() == url and not self.link_preview.isHidden():
            info = self.link_preview.resolved_info()
            if info is not None:
                preview_title = info.title
                preview_uploader = info.uploader
                preview_duration = info.duration
                preview_thumb = info.thumbnail
        self.link_preview.dismiss(animate=False)
        self.qm.enqueue(
            url,
            options=opts,
            title=preview_title,
            uploader=preview_uploader,
            duration=preview_duration,
            thumbnail=preview_thumb,
        )
        self.url_input.clear()
        self.tabs.setCurrentWidget(self.queue_view)

    def _on_advanced_download(self, *, fetch_metadata: bool = True) -> AddDownloadDialog | None:
        url = self._get_validated_url()
        if not url:
            return None
        self.link_preview.dismiss(animate=False)
        from downloader.ui.add_dialog import AddDownloadDialog

        dlg = AddDownloadDialog(
            url,
            self.repo.get_settings(),
            self.modal_overlay.card,
            fetch_metadata=fetch_metadata,
        )
        self.modal_overlay.show_panel(
            dlg,
            on_accepted=lambda d=dlg, target_url=url: self._apply_advanced_download(d, target_url),
        )
        return dlg

    def _apply_advanced_download(self, dlg: AddDownloadDialog, url: str) -> None:
        opts = dlg.build_options()
        pl_items = dlg.get_selected_playlist_items()
        if pl_items:
            self.qm.enqueue_many(pl_items, base_options=opts)
        else:
            info = dlg.media_info
            self.qm.enqueue(
                url,
                options=opts,
                title=info.title if info else "",
                uploader=info.uploader if info else "",
                duration=info.duration if info else None,
                thumbnail=info.thumbnail if info else "",
            )
        self.url_input.clear()
        self.tabs.setCurrentWidget(self.queue_view)

    def _on_open_downloads_dir(self) -> None:
        open_in_file_manager("", self.repo.get_settings().output_dir)

    def _on_open_settings(self) -> SettingsDialog:
        self.link_preview.dismiss(animate=False)
        from downloader.ui.settings_dialog import SettingsDialog

        dlg = SettingsDialog(self.repo.get_settings(), self.modal_overlay.card)
        self.modal_overlay.show_panel(
            dlg,
            on_accepted=lambda d=dlg: self._apply_settings_dialog(d),
        )
        return dlg

    def _apply_settings_dialog(self, dlg: SettingsDialog) -> None:
        updated = dlg.build_settings()
        self.repo.save_settings(updated)
        self.quick_preset_combo.set_preset(updated.default_quality_preset, emit=False)
        new_theme = normalize_theme_mode(updated.theme_mode)
        if new_theme != self._theme_mode:
            self._switch_theme_smoothly(new_theme)
        self.qm.schedule()
        self._update_status_summary()

    def _on_clear_completed(self) -> None:
        self.qm.clear_completed()
        self.refresh_all_views()

    def _on_switcher_tab_changed(self, index: int) -> None:
        if self.tabs.currentIndex() != index:
            self.tabs.setCurrentIndex(index)

    def _on_tab_changed(self, index: int = -1) -> None:
        current_idx = index if index >= 0 else self.tabs.currentIndex()
        if self.tab_switcher.current_index() != current_idx:
            self.tab_switcher.set_current_index(current_idx, animate=True)
        self._sync_corner_actions(animate=True)
        current = self.tabs.currentWidget()
        if current is not None:
            animate_fade_in(current, 140)

    def _sync_corner_actions(self, *, animate: bool = False) -> None:
        on_queue = self.tabs.currentWidget() is self.queue_view
        self.btn_resume_all.setVisible(on_queue)
        self.btn_pause_all.setVisible(on_queue)
        self.history_search.setVisible(not on_queue)
        self.btn_clear_completed.setVisible(not on_queue)
        self.history_filter_bar.set_expanded(not on_queue, animate=animate)

    # ------------------------------------------------------------------
    # View synchronization
    # ------------------------------------------------------------------
    def _on_task_changed(self, task_id: int) -> None:
        task = self.repo.get_task(task_id)
        if task is None:
            self._known_statuses.pop(task_id, None)
            self.refresh_all_views()
            return

        prev_status = self._known_statuses.get(task_id)
        self._known_statuses[task_id] = task.status
        if prev_status is not None and prev_status != task.status:
            if task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED):
                self._maybe_notify_task(task.display_title, task.status, task.error_message)

        done = task.status == TaskStatus.COMPLETED
        self.queue_view.update_single_task(task, should_belong=not done)
        self.history_view.update_single_task(task, should_belong=done)
        self._update_status_summary()

    def _on_task_removed(self, task_id: int) -> None:
        self._known_statuses.pop(task_id, None)
        self.queue_view.remove_task_card(task_id)
        self.history_view.remove_task_card(task_id)
        self._update_status_summary()

    def refresh_all_views(self) -> None:
        self.queue_view.sync_tasks(self.repo.list_queue_tasks())
        self.history_view.sync_tasks(self.repo.list_history_tasks())
        self._update_status_summary()

    def _update_status_summary(self) -> None:
        queue_tasks = self.queue_view.tasks()
        q_count = len(queue_tasks)
        h_count = self.history_view.task_count()

        q_label = f"Queue  {q_count}" if q_count else "Queue"
        h_label = f"History  {h_count}" if h_count else "History"
        if self.tabs.tabText(0) != q_label:
            self.tabs.setTabText(0, q_label)
        if self.tabs.tabText(1) != h_label:
            self.tabs.setTabText(1, h_label)
        self.tab_switcher.set_tab_text(0, q_label)
        self.tab_switcher.set_tab_text(1, h_label)
        self.history_platform_filter.set_counts(self.history_view.platform_counts())

        active = [t for t in queue_tasks if t.status.is_active]
        settings = self.repo.get_settings()
        ffmpeg_ok = resolve_ffmpeg_path(settings.custom_ffmpeg_path) is not None

        parts: list[str] = []
        if active:
            total_speed = sum(t.speed_bps for t in active if t.speed_bps)
            parts.append(f"{len(active)} active · {format_speed(total_speed)}")
        else:
            parts.append("Idle")
        if settings.clipboard_monitor:
            parts.append("Clipboard watch on")
        if not ffmpeg_ok:
            parts.append("FFmpeg not found — merging and conversion disabled")
        parts.append(settings.output_dir)
        msg = "    ".join(parts)
        if self.status_bar.currentMessage() != msg:
            self.status_bar.showMessage(msg)

    def closeEvent(self, event) -> None:  # type: ignore[override]
        settings = self.repo.get_settings()
        if (
            not self._force_quit
            and settings.minimize_to_tray
            and self.tray_icon is not None
            and self.tray_icon.isVisible()
        ):
            event.ignore()
            self.hide()
            self.tray_icon.showMessage(
                "MediaDownloader",
                "Still running in the system tray.",
                QSystemTrayIcon.MessageIcon.Information,
                2500,
            )
            return

        app_instance = QApplication.instance()
        if app_instance is not None:
            app_instance.removeEventFilter(self)
        self._cancel_preview_worker()
        if self.tray_icon is not None:
            self.tray_icon.hide()
        self.qm.shutdown()
        super().closeEvent(event)
