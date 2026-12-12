"""Advanced Add Dialog with Format/Quality Picker, Subtitle/SponsorBlock options, and Playlist Checklist."""

from __future__ import annotations

import threading
from typing import Any

from downloader.config import FILENAME_TEMPLATE_PRESETS, SPONSORBLOCK_MODES
from downloader.core.audio_platforms import is_audio_platform_url
from downloader.core.models import (
    QUALITY_PRESETS,
    AppSettings,
    DownloadOptions,
    MediaInfo,
    format_duration,
)
from downloader.core.ytdlp_client import YtDlpClient
from downloader.ui.animations import animate_fade_in, refresh_button_hover_animations
from downloader.ui.glyphs import glyph_icon
from downloader.ui.qt import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QObject,
    QSizePolicy,
    Qt,
    QVBoxLayout,
    QWidget,
    Signal,
)
from downloader.ui.quality_picker import QualityPickerButton
from downloader.ui.theme import get_theme_tokens
from downloader.ui.widgets import EmbeddedModalDialog, create_themed_button


class MetadataFetchWorker(QObject):
    """Background daemon-thread worker running yt-dlp --dump-single-json safely."""

    succeeded = Signal(object)  # MediaInfo
    failed = Signal(str)

    def __init__(self, client: YtDlpClient, url: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.client = client
        self.url = url
        self._cancelled = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="MetadataFetch", daemon=True)
        self._thread.start()

    def cancel(self) -> None:
        self._cancelled.set()

    def _run(self) -> None:
        if self._cancelled.is_set():
            return
        try:
            info = self.client.extract_info(self.url, allow_playlist=True)
            if not self._cancelled.is_set():
                try:
                    self.succeeded.emit(info)
                except RuntimeError:
                    pass
        except Exception as exc:
            if not self._cancelled.is_set():
                try:
                    self.failed.emit(str(exc))
                except RuntimeError:
                    pass


class AddDownloadDialog(EmbeddedModalDialog):
    """Dialog for selecting exact quality/format, FFmpeg embedding options, SponsorBlock, and playlist items."""

    content_changed = Signal()

    def __init__(
        self,
        url: str,
        settings: AppSettings,
        parent: QWidget | None = None,
        *,
        fetch_metadata: bool = True,
    ) -> None:
        super().__init__(parent, theme_mode=settings.theme_mode)
        self.setWindowTitle("Download options")
        self.resize(680, 620)
        self.url = url.strip()
        self.settings = settings
        self.media_info: MediaInfo | None = None
        self._worker: MetadataFetchWorker | None = None
        get_mode = self.theme_mode_getter()
        content_layout = self._content_layout

        # 1. Media Summary Banner
        info_group = QGroupBox("MEDIA")
        info_layout = QVBoxLayout(info_group)
        self.title_label = QLabel("Loading details…")
        self.title_label.setStyleSheet(
            f"font-size: 14px; font-weight: 600; color: {self._tokens.text_muted};"
        )
        self.title_label.setWordWrap(True)
        info_layout.addWidget(self.title_label)

        self.sub_info_label = QLabel(self.url)
        self.sub_info_label.setStyleSheet(f"color: {self._tokens.text_muted}; font-size: 12px;")
        self.sub_info_label.setWordWrap(True)
        info_layout.addWidget(self.sub_info_label)
        content_layout.addWidget(info_group)

        # 2. Quality & Format Selection
        format_group = QGroupBox("FORMAT")
        form = QFormLayout(format_group)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.setSpacing(8)

        self.preset_combo = QualityPickerButton(
            settings.default_quality_preset,
            theme_mode_getter=get_mode,
        )
        self.preset_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.preset_combo.preset_changed.connect(self._on_preset_changed)
        form.addRow("Quality Preset:", self.preset_combo)

        self.stream_combo = QComboBox()
        self.stream_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.stream_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.stream_combo.setMinimumContentsLength(14)
        self.stream_combo.addItem("Use Quality Preset Above (Recommended)", "")
        self.stream_combo.setEnabled(False)
        form.addRow("Specific Stream:", self.stream_combo)

        content_layout.addWidget(format_group)

        # 3. FFmpeg Post-Processing, Subtitles & SponsorBlock
        extra_group = QGroupBox("EXTRAS")
        extra_layout = QVBoxLayout(extra_group)
        extra_layout.setSpacing(8)

        checks_row = QHBoxLayout()
        checks_row.setSpacing(4)
        self.chk_metadata = QCheckBox("Embed Metadata")
        self.chk_metadata.setChecked(settings.embed_metadata)
        self.chk_thumbnail = QCheckBox("Embed Thumbnail")
        self.chk_thumbnail.setChecked(settings.embed_thumbnail)
        self.chk_subtitles = QCheckBox("Embed Subtitles")
        self.chk_subtitles.setChecked(settings.embed_subtitles)
        self.chk_subtitles.toggled.connect(lambda checked: self.sub_lang_edit.setEnabled(checked))

        checks_row.addWidget(self.chk_metadata)
        checks_row.addWidget(self.chk_thumbnail)
        checks_row.addWidget(self.chk_subtitles)
        extra_layout.addLayout(checks_row)

        sub_row = QHBoxLayout()
        sub_row.addWidget(QLabel("Subtitle Languages:"))
        self.sub_lang_edit = QLineEdit(settings.subtitle_langs or "en.*,en")
        self.sub_lang_edit.setPlaceholderText("e.g., en.*,en,es,ja")
        self.sub_lang_edit.setEnabled(settings.embed_subtitles)
        sub_row.addWidget(self.sub_lang_edit, 1)
        extra_layout.addLayout(sub_row)

        sb_row = QHBoxLayout()
        sb_row.addWidget(QLabel("SponsorBlock:"))
        self.sb_combo = QComboBox()
        self.populate_data_combo(
            self.sb_combo,
            SPONSORBLOCK_MODES,
            settings.sponsorblock_mode,
            min_contents_length=12,
        )
        sb_row.addWidget(self.sb_combo, 1)
        extra_layout.addLayout(sb_row)

        content_layout.addWidget(extra_group)

        # 4. Playlist Item Selector (Shown dynamically when URL is a playlist)
        self.playlist_group = QGroupBox("PLAYLIST")
        pl_layout = QVBoxLayout(self.playlist_group)
        pl_btn_row = QHBoxLayout()
        self.pl_count_label = QLabel("0 items")
        pl_btn_row.addWidget(self.pl_count_label)
        pl_btn_row.addStretch(1)

        btn_sel_all = create_themed_button(
            "Select All",
            "GhostButton",
            theme_mode_getter=get_mode,
        )
        btn_sel_all.clicked.connect(lambda: self._set_all_playlist_items(True))
        btn_desel_all = create_themed_button(
            "Deselect All",
            "GhostButton",
            theme_mode_getter=get_mode,
        )
        btn_desel_all.clicked.connect(lambda: self._set_all_playlist_items(False))
        pl_btn_row.addWidget(btn_sel_all)
        pl_btn_row.addWidget(btn_desel_all)
        pl_layout.addLayout(pl_btn_row)

        self.playlist_list = QListWidget()
        self.playlist_list.setMinimumHeight(130)
        pl_layout.addWidget(self.playlist_list)
        self.playlist_group.setVisible(False)
        content_layout.addWidget(self.playlist_group, 1)

        # 5. Output Destination & Filename Template
        dest_group = QGroupBox("SAVE TO")
        dest_form = QFormLayout(dest_group)
        dest_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        dir_row, self.dir_edit, self.btn_browse = self.build_directory_row(
            settings.output_dir,
            "Select Download Folder",
        )
        dest_form.addRow("Save Folder:", dir_row)

        tpl_row, self.template_edit, self.template_preset_combo = self.build_template_preset_row(
            settings.filename_template,
            "Presets...",
            FILENAME_TEMPLATE_PRESETS,
            min_contents_length=10,
        )
        dest_form.addRow("Filename Template:", tpl_row)

        content_layout.addWidget(dest_group)
        content_layout.addStretch(1)

        # 6. Dialog Buttons (pinned below scrollable content)
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.btn_cancel = create_themed_button("Cancel", "", theme_mode_getter=get_mode)
        self.btn_cancel.clicked.connect(self.reject)

        self.btn_add = create_themed_button(
            "Add to queue",
            "PrimaryButton",
            theme_mode_getter=get_mode,
            icon_size=14,
        )
        self.btn_add.setIcon(glyph_icon("download", self._tokens.accent_text, 14))
        self.btn_add.clicked.connect(self._on_accept)
        self._pinned_buttons = [self.btn_cancel, self.btn_add]

        btn_row.addWidget(self.btn_cancel)
        btn_row.addWidget(self.btn_add)
        self._outer_layout.addLayout(btn_row)

        self.preset_combo.set_media_constraints(url=self.url, media_info=None, emit=False)
        if is_audio_platform_url(self.url):
            self.sb_combo.setEnabled(False)

        self._on_preset_changed()
        if fetch_metadata:
            self._start_metadata_fetch()

    def refresh_theme(self, theme_mode: str) -> None:
        """Synchronize icons and button animations with the active theme."""
        self._theme_mode = theme_mode
        self._tokens = get_theme_tokens(theme_mode)
        self.preset_combo.set_theme_mode(theme_mode)
        self.btn_browse.setIcon(glyph_icon("folder", self._tokens.text_muted, 14))
        self.btn_add.setIcon(glyph_icon("download", self._tokens.accent_text, 14))
        refresh_button_hover_animations(self)

    def _start_metadata_fetch(self) -> None:
        client = YtDlpClient(
            custom_ytdlp_path=self.settings.custom_ytdlp_path,
            custom_ffmpeg_path=self.settings.custom_ffmpeg_path,
        )
        self._worker = MetadataFetchWorker(client, self.url, self)
        self._worker.succeeded.connect(self._on_metadata_ready)
        self._worker.failed.connect(self._on_metadata_failed)
        self._worker.start()

    def _on_metadata_ready(self, info: MediaInfo) -> None:
        self.media_info = info
        self.title_label.setText(info.title or self.url)
        self.title_label.setStyleSheet(
            f"font-size: 14px; font-weight: 600; color: {self._tokens.text_primary};"
        )

        meta_bits: list[str] = []
        if info.uploader:
            meta_bits.append(f"Channel: {info.uploader}")
        if info.duration:
            meta_bits.append(f"Duration: {format_duration(info.duration)}")
        if info.subtitles:
            langs_preview = ", ".join(info.subtitles[:8])
            if len(info.subtitles) > 8:
                langs_preview += f" (+{len(info.subtitles) - 8} more)"
            meta_bits.append(f"Subtitles: {langs_preview}")
        self.sub_info_label.setText("  ·  ".join(meta_bits) if meta_bits else self.url)

        if info.formats:
            self.preset_combo.set_media_constraints(url=self.url, media_info=info, emit=False)
            self._on_preset_changed()
            self.stream_combo.clear()
            self.stream_combo.addItem("Use Quality Preset Above (Recommended)", "")
            for fmt in info.formats:
                self.stream_combo.addItem(fmt.display_label(), fmt.format_id)
            self.stream_combo.setEnabled(True)

        if info.is_playlist and info.entries:
            self.playlist_group.setVisible(True)
            unit = "tracks" if is_audio_platform_url(self.url) else "videos"
            self.pl_count_label.setText(f"{len(info.entries)} {unit} found in playlist")
            self.playlist_list.clear()
            for entry in info.entries:
                dur = f" ({format_duration(entry.duration)})" if entry.duration else ""
                item = QListWidgetItem(f"#{entry.index:02d}   {entry.title}{dur}")
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked)
                item.setData(Qt.ItemDataRole.UserRole, entry)
                self.playlist_list.addItem(item)
            animate_fade_in(self.playlist_group, 180)
        self.content_changed.emit()

    def _on_metadata_failed(self, err_msg: str) -> None:
        self.title_label.setText("Could not pre-fetch stream details (you can still queue with a preset)")
        self.title_label.setStyleSheet(
            f"font-size: 13px; font-weight: 500; color: {self._tokens.status_paused};"
        )
        first_line = err_msg.splitlines()[-1] if err_msg else "Unknown error"
        self.sub_info_label.setText(first_line[:140])
        self.content_changed.emit()

    def _on_preset_changed(self, *_args) -> None:
        preset = str(self.preset_combo.currentData() or "best")
        is_audio = preset.startswith("audio_")
        self.chk_subtitles.setEnabled(not is_audio)

    def _set_all_playlist_items(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for i in range(self.playlist_list.count()):
            item = self.playlist_list.item(i)
            if item:
                item.setCheckState(state)

    def build_options(self) -> DownloadOptions:
        """Construct a DownloadOptions object from the dialog's current controls."""
        preset = str(self.preset_combo.currentData() or "best")
        custom_fmt = str(self.stream_combo.currentData() or "")
        is_audio = preset.startswith("audio_")
        audio_ext = "m4a" if preset.startswith("audio_m4a") else "mp3"
        sb_mode = str(self.sb_combo.currentData() or "off")

        return DownloadOptions(
            quality_preset=preset,
            custom_format_id=custom_fmt,
            audio_only=is_audio,
            audio_ext=audio_ext,
            container_ext="mp4",
            embed_metadata=self.chk_metadata.isChecked(),
            embed_thumbnail=self.chk_thumbnail.isChecked(),
            embed_subtitles=self.chk_subtitles.isChecked() and not is_audio,
            subtitle_langs=self.sub_lang_edit.text().strip() or "en.*,en",
            output_dir=self.dir_edit.text().strip() or self.settings.output_dir,
            filename_template=self.template_edit.text().strip() or self.settings.filename_template,
            no_playlist=True,
            sponsorblock_mode=sb_mode,
            sponsorblock_categories=self.settings.sponsorblock_categories,
        )

    def get_selected_playlist_items(self) -> list[dict[str, Any]]:
        """Return list of selected playlist entry dicts if this is a playlist."""
        if not self.media_info or not self.media_info.is_playlist:
            return []
        selected: list[dict[str, Any]] = []
        for i in range(self.playlist_list.count()):
            item = self.playlist_list.item(i)
            if item and item.checkState() == Qt.CheckState.Checked:
                entry = item.data(Qt.ItemDataRole.UserRole)
                selected.append(
                    {
                        "url": entry.url,
                        "title": entry.title,
                        "uploader": entry.uploader or self.media_info.uploader,
                        "duration": entry.duration,
                        "thumbnail": entry.thumbnail,
                    }
                )
        return selected

    def _on_before_close(self) -> None:
        if self._worker is not None:
            self._worker.cancel()

    def _on_accept(self) -> None:
        if self.media_info and self.media_info.is_playlist and self.playlist_list.count() > 0:
            if not self.get_selected_playlist_items():
                QMessageBox.warning(
                    self,
                    "No Playlist Items Selected",
                    "Please select at least one video from the playlist.",
                )
                return
        self.accept()
