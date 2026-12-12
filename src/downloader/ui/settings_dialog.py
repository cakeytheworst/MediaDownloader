"""Application Settings and In-App yt-dlp Updater Dialog."""

from __future__ import annotations

import threading

from downloader.config import (
    DEFAULT_FILENAME_TEMPLATE,
    FILENAME_TEMPLATE_PRESETS,
    SPONSORBLOCK_MODES,
)
from downloader.core.ffmpeg_utils import (
    get_cached_ffmpeg_version,
    get_cached_ytdlp_version,
    get_ffmpeg_version,
    get_ytdlp_version,
)
from downloader.core.models import QUALITY_PRESETS, AppSettings
from downloader.core.updater import UpdateResult, check_ytdlp_update, update_ytdlp
from downloader.ui.animations import refresh_button_hover_animations
from downloader.ui.glyphs import glyph_icon
from downloader.ui.qt import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QObject,
    QSizePolicy,
    QSpinBox,
    Qt,
    QThread,
    QVBoxLayout,
    QWidget,
    Signal,
)
from downloader.ui.quality_picker import QualityPickerButton
from downloader.ui.theme import get_theme_tokens, normalize_theme_mode
from downloader.ui.widgets import EmbeddedModalDialog, create_themed_button


class UpdaterWorker(QThread):
    """Background worker for checking or applying yt-dlp updates."""

    finished_op = Signal(object)  # UpdateResult

    def __init__(self, mode: str, custom_path: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.mode = mode  # "check" | "update"
        self.custom_path = custom_path

    def run(self) -> None:
        if self.mode == "check":
            res = check_ytdlp_update(self.custom_path)
        else:
            res = update_ytdlp(self.custom_path)
        self.finished_op.emit(res)


class _VersionProbeWorker(QObject):
    """Background daemon-thread probe for uncached yt-dlp and FFmpeg versions."""

    versions_ready = Signal(str, str)

    def __init__(
        self,
        custom_ytdlp_path: str,
        custom_ffmpeg_path: str,
        need_ytdlp: bool,
        need_ffmpeg: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._custom_ytdlp_path = custom_ytdlp_path
        self._custom_ffmpeg_path = custom_ffmpeg_path
        self._need_ytdlp = need_ytdlp
        self._need_ffmpeg = need_ffmpeg
        self._cancelled = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="VersionProbe", daemon=True)
        self._thread.start()

    def cancel(self) -> None:
        self._cancelled.set()

    def _run(self) -> None:
        yt_ver = ""
        ff_ver = ""
        if self._need_ytdlp and not self._cancelled.is_set():
            yt_ver = get_ytdlp_version(self._custom_ytdlp_path)
        if self._need_ffmpeg and not self._cancelled.is_set():
            ff_ver = get_ffmpeg_version(self._custom_ffmpeg_path)
        if not self._cancelled.is_set():
            try:
                self.versions_ready.emit(yt_ver, ff_ver)
            except RuntimeError:
                pass


class SettingsDialog(EmbeddedModalDialog):
    """Dialog for configuring global defaults, theme, SponsorBlock, automation, and updating yt-dlp."""

    def __init__(self, current_settings: AppSettings, parent: QWidget | None = None) -> None:
        super().__init__(parent, theme_mode=current_settings.theme_mode)
        self.setWindowTitle("Settings")
        self.resize(650, 640)
        self._settings = current_settings
        self._updater_worker: UpdaterWorker | None = None
        self._version_worker: _VersionProbeWorker | None = None
        get_mode = self.theme_mode_getter()
        content_layout = self._content_layout

        # 1. General & Smart Default Settings
        gen_group = QGroupBox("GENERAL")
        gen_form = QFormLayout(gen_group)
        gen_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        gen_form.setSpacing(8)

        dir_row, self.dir_edit, self.btn_browse = self.build_directory_row(
            current_settings.output_dir,
            "Select Default Download Folder",
        )
        gen_form.addRow("Default Output Folder:", dir_row)

        tpl_row, self.tpl_edit, self.tpl_combo = self.build_template_preset_row(
            current_settings.filename_template,
            "Template Presets...",
            FILENAME_TEMPLATE_PRESETS,
            min_contents_length=12,
        )
        gen_form.addRow("Filename Template:", tpl_row)

        self.quality_combo = QualityPickerButton(
            current_settings.default_quality_preset,
            theme_mode_getter=get_mode,
        )
        self.quality_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        gen_form.addRow("Smart Default Quality:", self.quality_combo)

        row_conc_theme = QHBoxLayout()
        self.concurrent_spin = QSpinBox()
        self.concurrent_spin.setRange(1, 8)
        self.concurrent_spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.concurrent_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.concurrent_spin.setMinimumWidth(64)
        self.concurrent_spin.setValue(max(1, int(current_settings.max_concurrent_downloads or 2)))
        row_conc_theme.addWidget(self.concurrent_spin)
        row_conc_theme.addSpacing(16)
        row_conc_theme.addWidget(QLabel("Theme:"))
        self.theme_combo = QComboBox()
        self.populate_data_combo(
            self.theme_combo,
            [("dark", "Dark (#333232)"), ("light", "Light (#f8f5f2)")],
            normalize_theme_mode(current_settings.theme_mode),
        )
        row_conc_theme.addWidget(self.theme_combo, 1)
        gen_form.addRow("Max Simultaneous:", row_conc_theme)

        behavior_col = QVBoxLayout()
        behavior_col.setSpacing(6)
        self.chk_clipboard_monitor = QCheckBox("Watch clipboard for media links")
        self.chk_clipboard_monitor.setChecked(bool(current_settings.clipboard_monitor))
        self.chk_notify_complete = QCheckBox("Show desktop notification when download finishes")
        self.chk_notify_complete.setChecked(bool(current_settings.notify_on_complete))
        self.chk_minimize_tray = QCheckBox("Minimize to system tray on close")
        self.chk_minimize_tray.setChecked(bool(current_settings.minimize_to_tray))
        behavior_col.addWidget(self.chk_clipboard_monitor)
        behavior_col.addWidget(self.chk_notify_complete)
        behavior_col.addWidget(self.chk_minimize_tray)
        gen_form.addRow("Behavior:", behavior_col)

        content_layout.addWidget(gen_group)

        # 2. FFmpeg Post-Processing & SponsorBlock Defaults
        pp_group = QGroupBox("EXTRAS")
        pp_layout = QVBoxLayout(pp_group)
        pp_layout.setSpacing(8)

        chk_row = QHBoxLayout()
        chk_row.setSpacing(4)
        self.chk_metadata = QCheckBox("Embed Metadata")
        self.chk_metadata.setChecked(current_settings.embed_metadata)
        self.chk_thumbnail = QCheckBox("Embed Thumbnail")
        self.chk_thumbnail.setChecked(current_settings.embed_thumbnail)
        self.chk_subtitles = QCheckBox("Embed Subtitles")
        self.chk_subtitles.setChecked(current_settings.embed_subtitles)
        chk_row.addWidget(self.chk_metadata)
        chk_row.addWidget(self.chk_thumbnail)
        chk_row.addWidget(self.chk_subtitles)
        pp_layout.addLayout(chk_row)

        sub_row = QHBoxLayout()
        sub_row.addWidget(QLabel("Default Subtitle Languages:"))
        self.sub_langs_edit = QLineEdit(current_settings.subtitle_langs or "en.*,en")
        sub_row.addWidget(self.sub_langs_edit, 1)
        pp_layout.addLayout(sub_row)

        sb_row = QHBoxLayout()
        sb_row.addWidget(QLabel("Default SponsorBlock:"))
        self.sb_combo = QComboBox()
        self.populate_data_combo(
            self.sb_combo,
            SPONSORBLOCK_MODES,
            current_settings.sponsorblock_mode,
            min_contents_length=12,
        )
        sb_row.addWidget(self.sb_combo, 1)
        pp_layout.addLayout(sb_row)

        content_layout.addWidget(pp_group)

        # 3. Media Engine & In-App Updater
        engine_group = QGroupBox("ENGINE")
        engine_layout = QVBoxLayout(engine_group)
        engine_layout.setSpacing(8)

        cached_ytdlp = get_cached_ytdlp_version(current_settings.custom_ytdlp_path)
        cached_ffmpeg = get_cached_ffmpeg_version(current_settings.custom_ffmpeg_path)

        self.ytdlp_ver_label = QLabel(
            f"Active yt-dlp Version:  {cached_ytdlp or 'Detecting…'}"
        )
        self.ytdlp_ver_label.setStyleSheet(
            f"font-weight: 500; color: {self._tokens.text_primary};"
        )
        engine_layout.addWidget(self.ytdlp_ver_label)

        self.ffmpeg_ver_label = QLabel(
            f"Active FFmpeg:  {cached_ffmpeg or 'Detecting…'}"
        )
        self.ffmpeg_ver_label.setStyleSheet(
            f"color: {self._tokens.text_muted}; font-size: 12px;"
        )
        self.ffmpeg_ver_label.setWordWrap(True)
        engine_layout.addWidget(self.ffmpeg_ver_label)

        upd_btn_row = QHBoxLayout()
        self.btn_check_update = create_themed_button(
            "Check for update",
            "",
            theme_mode_getter=get_mode,
            icon_size=14,
        )
        self.btn_check_update.setIcon(glyph_icon("retry", self._tokens.text_muted, 14))
        self.btn_check_update.clicked.connect(lambda: self._run_updater("check"))

        self.btn_apply_update = create_themed_button(
            "Update yt-dlp",
            "GhostAccent",
            theme_mode_getter=get_mode,
            icon_size=14,
        )
        self.btn_apply_update.setIcon(glyph_icon("download", self._tokens.accent_primary, 14))
        self.btn_apply_update.clicked.connect(lambda: self._run_updater("update"))

        upd_btn_row.addWidget(self.btn_check_update)
        upd_btn_row.addWidget(self.btn_apply_update)
        upd_btn_row.addStretch(1)
        engine_layout.addLayout(upd_btn_row)

        self.update_status_label = QLabel("Keep yt-dlp updated so site extractors stay working.")
        self.update_status_label.setStyleSheet(
            f"color: {self._tokens.text_muted}; font-size: 12px;"
        )
        self.update_status_label.setWordWrap(True)
        engine_layout.addWidget(self.update_status_label)

        content_layout.addWidget(engine_group)
        content_layout.addStretch(1)

        # 4. Save / Cancel Buttons (pinned below scrollable content)
        bottom_row = QHBoxLayout()
        bottom_row.addStretch(1)
        self.btn_cancel = create_themed_button("Cancel", "", theme_mode_getter=get_mode)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_save = create_themed_button("Save", "PrimaryButton", theme_mode_getter=get_mode)
        self.btn_save.clicked.connect(self.accept)
        self._pinned_buttons = [self.btn_cancel, self.btn_save]
        bottom_row.addWidget(self.btn_cancel)
        bottom_row.addWidget(self.btn_save)
        self._outer_layout.addLayout(bottom_row)

        if cached_ytdlp is None or cached_ffmpeg is None:
            self._version_worker = _VersionProbeWorker(
                current_settings.custom_ytdlp_path,
                current_settings.custom_ffmpeg_path,
                need_ytdlp=cached_ytdlp is None,
                need_ffmpeg=cached_ffmpeg is None,
                parent=self,
            )
            self._version_worker.versions_ready.connect(self._on_versions_ready)
            self._version_worker.start()

    def _on_versions_ready(self, ytdlp_ver: str, ffmpeg_ver: str) -> None:
        if ytdlp_ver:
            self.ytdlp_ver_label.setText(f"Active yt-dlp Version:  {ytdlp_ver}")
        if ffmpeg_ver:
            self.ffmpeg_ver_label.setText(f"Active FFmpeg:  {ffmpeg_ver}")

    def refresh_theme(self, theme_mode: str) -> None:
        """Synchronize icons, label styles, and button animations with the active theme."""
        self._theme_mode = theme_mode
        self._tokens = get_theme_tokens(theme_mode)
        self.quality_combo.set_theme_mode(theme_mode)
        self.btn_browse.setIcon(glyph_icon("folder", self._tokens.text_muted, 14))
        self.btn_check_update.setIcon(glyph_icon("retry", self._tokens.text_muted, 14))
        self.btn_apply_update.setIcon(glyph_icon("download", self._tokens.accent_primary, 14))
        self.ytdlp_ver_label.setStyleSheet(
            f"font-weight: 500; color: {self._tokens.text_primary};"
        )
        self.ffmpeg_ver_label.setStyleSheet(
            f"color: {self._tokens.text_muted}; font-size: 12px;"
        )
        refresh_button_hover_animations(self)

    def _run_updater(self, mode: str) -> None:
        self.btn_check_update.setEnabled(False)
        self.btn_apply_update.setEnabled(False)
        self.update_status_label.setStyleSheet(
            f"color: {self._tokens.accent_primary}; font-size: 12px;"
        )
        self.update_status_label.setText(
            "Checking GitHub for latest yt-dlp release..."
            if mode == "check"
            else "Downloading and installing latest yt-dlp binary..."
        )
        self._updater_worker = UpdaterWorker(mode, self._settings.custom_ytdlp_path, self)
        self._updater_worker.finished_op.connect(self._on_updater_done)
        self._updater_worker.start()

    def _on_updater_done(self, result: UpdateResult) -> None:
        self.btn_check_update.setEnabled(True)
        self.btn_apply_update.setEnabled(True)
        self.ytdlp_ver_label.setText(f"Active yt-dlp Version:  {result.current_version}")
        color = self._tokens.status_completed if result.success else self._tokens.status_failed
        self.update_status_label.setStyleSheet(f"color: {color}; font-size: 12px; font-weight: 600;")
        self.update_status_label.setText(result.message)

    def build_settings(self) -> AppSettings:
        """Return updated AppSettings from dialog inputs."""
        return AppSettings(
            output_dir=self.dir_edit.text().strip() or self._settings.output_dir,
            filename_template=self.tpl_edit.text().strip() or DEFAULT_FILENAME_TEMPLATE,
            default_quality_preset=str(self.quality_combo.currentData() or "best"),
            max_concurrent_downloads=int(self.concurrent_spin.value()),
            embed_metadata=self.chk_metadata.isChecked(),
            embed_thumbnail=self.chk_thumbnail.isChecked(),
            embed_subtitles=self.chk_subtitles.isChecked(),
            subtitle_langs=self.sub_langs_edit.text().strip() or "en.*,en",
            custom_ffmpeg_path=self._settings.custom_ffmpeg_path,
            custom_ytdlp_path=self._settings.custom_ytdlp_path,
            theme_mode=str(self.theme_combo.currentData() or "dark"),
            sponsorblock_mode=str(self.sb_combo.currentData() or "off"),
            sponsorblock_categories=self._settings.sponsorblock_categories,
            clipboard_monitor=self.chk_clipboard_monitor.isChecked(),
            notify_on_complete=self.chk_notify_complete.isChecked(),
            minimize_to_tray=self.chk_minimize_tray.isChecked(),
        )

    def _detach_worker(self) -> None:
        if self._version_worker is not None:
            self._version_worker.cancel()
            try:
                self._version_worker.versions_ready.disconnect(self._on_versions_ready)
            except (RuntimeError, TypeError):
                pass
            self._version_worker = None
        if self._updater_worker is not None and self._updater_worker.isRunning():
            try:
                self._updater_worker.finished_op.disconnect(self._on_updater_done)
            except (RuntimeError, TypeError):
                pass
            self._updater_worker.setParent(None)
            self._updater_worker.finished.connect(self._updater_worker.deleteLater)
            self._updater_worker = None

    def _on_before_close(self) -> None:
        self._detach_worker()
