"""Verification tests for V4 optimizations, caching, deduplication, and non-blocking settings."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from downloader import __version__ as pkg_version
from downloader.config import APP_VERSION, SUPPORTED_URL_PREFIXES
from downloader.core.batch_import import is_supported_media_url
from downloader.core.ffmpeg_utils import (
    get_cached_ffmpeg_version,
    get_cached_ytdlp_version,
    invalidate_binary_cache,
)
from downloader.core.models import AppSettings, DownloadOptions, DownloadTask, TaskStatus
from downloader.core.queue_manager import QueueManager
from downloader.core.thumbnail_cache import ThumbnailCache, render_placeholder
from downloader.db.repository import DownloadRepository
from downloader.ui.add_dialog import AddDownloadDialog
from downloader.ui.main_window import MainWindow
from downloader.ui.qt import QApplication, QGroupBox, QPixmap, Qt
from downloader.ui.settings_dialog import SettingsDialog
from downloader.ui.widgets import EmbeddedModalDialog


class TestV4Features(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._prev_data_dir = os.environ.get("MEDIADOWNLOADER_DATA_DIR")
        os.environ["MEDIADOWNLOADER_DATA_DIR"] = self._tmpdir.name
        self.db_path = Path(self._tmpdir.name) / "v4_test.db"
        self.repo = DownloadRepository(self.db_path)
        self.qm = QueueManager(self.repo)

    def tearDown(self) -> None:
        self.qm.shutdown()
        invalidate_binary_cache()
        if self._prev_data_dir is None:
            os.environ.pop("MEDIADOWNLOADER_DATA_DIR", None)
        else:
            os.environ["MEDIADOWNLOADER_DATA_DIR"] = self._prev_data_dir
        self._tmpdir.cleanup()

    def test_v4_version_url_helper_and_download_options(self) -> None:
        self.assertEqual(APP_VERSION, "4.0.0")
        self.assertEqual(pkg_version, "4.0.0")
        self.assertEqual(SUPPORTED_URL_PREFIXES, ("http://", "https://", "spotify:"))

        self.assertTrue(is_supported_media_url("https://youtube.com/watch?v=1"))
        self.assertTrue(is_supported_media_url("http://example.com/file.mp4"))
        self.assertTrue(is_supported_media_url("spotify:track:4uLU6hMCjMI75M1A2tKUQC"))
        self.assertFalse(is_supported_media_url("ftp://example.com/file.mp4"))
        self.assertFalse(is_supported_media_url(""))

        # Spotify URLs always resolve as audio even if preset is video, and even with custom format
        best_custom = DownloadOptions(quality_preset="best", custom_format_id="137")
        self.assertTrue(
            best_custom.is_audio_for_url("https://open.spotify.com/track/abc", respect_custom_format=True)
        )
        self.assertTrue(
            best_custom.is_audio_for_url("https://soundcloud.com/artist/track", respect_custom_format=False)
        )
        self.assertFalse(
            best_custom.is_audio_for_url("https://soundcloud.com/artist/track", respect_custom_format=True)
        )
        self.assertFalse(
            best_custom.is_audio_for_url("https://youtube.com/watch?v=abc", respect_custom_format=True)
        )

        audio_m4a = DownloadOptions(quality_preset="audio_m4a")
        self.assertTrue(
            audio_m4a.is_audio_for_url("https://youtube.com/watch?v=abc", respect_custom_format=True)
        )
        self.assertEqual(audio_m4a.resolved_audio_ext(), "m4a")
        self.assertEqual(DownloadOptions(quality_preset="audio_mp3").resolved_audio_ext(), "mp3")

    def test_repository_settings_cache_and_bulk_insert(self) -> None:
        first = self.repo.get_settings()
        self.assertEqual(first.theme_mode, "dark")

        # Subsequent reads must use the in-memory cache and return isolated copies
        with patch.object(self.repo.db, "connect", side_effect=AssertionError("DB hit on cached settings")):
            cached = self.repo.get_settings()
            self.assertEqual(cached.theme_mode, "dark")
            cached.theme_mode = "light"
            again = self.repo.get_settings()
            self.assertEqual(again.theme_mode, "dark")

        updated = AppSettings(theme_mode="light", max_concurrent_downloads=4)
        self.repo.save_settings(updated)
        with patch.object(self.repo.db, "connect", side_effect=AssertionError("DB hit after save_settings")):
            loaded = self.repo.get_settings()
            self.assertEqual(loaded.theme_mode, "light")
            self.assertEqual(loaded.max_concurrent_downloads, 4)

        bulk = self.repo.add_tasks_bulk(
            [
                DownloadTask(id=None, url="https://example.com/1", title="One"),
                DownloadTask(id=None, url="https://example.com/2", title="Two"),
                DownloadTask(id=None, url="https://example.com/3", title="Three"),
            ]
        )
        self.assertEqual(len(bulk), 3)
        self.assertTrue(all(t.id is not None for t in bulk))
        queued = self.repo.list_queue_tasks()
        self.assertEqual({t.title for t in queued}, {"One", "Two", "Three"})

    def test_thumbnail_cache_separates_rendered_sizes_and_caches_placeholders(self) -> None:
        cache_dir = Path(self._tmpdir.name) / "thumbs"
        cache = ThumbnailCache(cache_dir)

        url = "https://example.com/thumb.png"
        src = QPixmap(160, 90)
        src.fill(Qt.GlobalColor.darkCyan)
        disk_file = cache._disk_path(url)
        self.assertTrue(src.save(str(disk_file), "PNG"))

        small = cache.get_or_fetch(url, width=48, height=30, radius=5)
        large = cache.get_or_fetch(url, width=72, height=42, radius=6)
        self.assertIsNotNone(small)
        self.assertIsNotNone(large)
        assert small is not None and large is not None
        self.assertEqual((small.width(), small.height()), (48, 30))
        self.assertEqual((large.width(), large.height()), (72, 42))
        self.assertIn((url, 48, 30, 5), cache._mem)
        self.assertIn((url, 72, 42, 6), cache._mem)

        p1 = render_placeholder(72, 42, is_audio=False, theme_mode="dark", radius=6)
        p2 = render_placeholder(72, 42, is_audio=False, theme_mode="dark", radius=6)
        self.assertIs(p1, p2)

    def test_shared_embedded_modal_base_and_settings_structure(self) -> None:
        settings = self.repo.get_settings()
        with patch("downloader.ui.settings_dialog.get_cached_ytdlp_version", return_value="2026.01.01"), patch(
            "downloader.ui.settings_dialog.get_cached_ffmpeg_version", return_value="7.1"
        ):
            sdlg = SettingsDialog(settings)
        adlg = AddDownloadDialog("https://example.com/video", settings, fetch_metadata=False)

        self.assertIsInstance(sdlg, EmbeddedModalDialog)
        self.assertIsInstance(adlg, EmbeddedModalDialog)

        group_titles = [g.title() for g in sdlg.scroll_content.findChildren(QGroupBox)]
        self.assertEqual(group_titles, ["GENERAL", "EXTRAS", "ENGINE"])
        self.assertEqual(sdlg.ytdlp_ver_label.text(), "Active yt-dlp Version:  2026.01.01")
        self.assertEqual(sdlg.ffmpeg_ver_label.text(), "Active FFmpeg:  7.1")

        sdlg.close()
        adlg.close()

    def test_settings_dialog_nonblocking_cold_probe_and_fast_warm_open(self) -> None:
        invalidate_binary_cache()
        self.assertIsNone(get_cached_ffmpeg_version())
        self.assertIn("(Built-in)", get_cached_ytdlp_version() or "")

        def _slow_ytdlp(custom_path: str = "") -> str:
            time.sleep(0.12)
            return "2026.99.99"

        def _slow_ffmpeg(custom_path: str = "") -> str:
            time.sleep(0.12)
            return "7.99"

        settings = self.repo.get_settings()
        # First warm up Qt widget class construction once if needed
        with patch("downloader.ui.settings_dialog.get_cached_ytdlp_version", return_value="warm"), patch(
            "downloader.ui.settings_dialog.get_cached_ffmpeg_version", return_value="warm"
        ):
            warm_pre = SettingsDialog(settings)
            warm_pre.close()

        with patch("downloader.ui.settings_dialog.get_cached_ytdlp_version", return_value=None), patch(
            "downloader.ui.settings_dialog.get_cached_ffmpeg_version", return_value=None
        ), patch("downloader.ui.settings_dialog.get_ytdlp_version", side_effect=_slow_ytdlp), patch(
            "downloader.ui.settings_dialog.get_ffmpeg_version", side_effect=_slow_ffmpeg
        ):
            t0 = time.perf_counter()
            cold_dlg = SettingsDialog(settings)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

            # Dialog must return immediately instead of blocking ~240ms on probes
            self.assertLess(elapsed_ms, 80.0)
            self.assertEqual(cold_dlg.ytdlp_ver_label.text(), "Active yt-dlp Version:  Detecting…")
            self.assertEqual(cold_dlg.ffmpeg_ver_label.text(), "Active FFmpeg:  Detecting…")

            deadline = time.monotonic() + 2.0
            while (
                "Detecting…" in cold_dlg.ytdlp_ver_label.text()
                or "Detecting…" in cold_dlg.ffmpeg_ver_label.text()
            ) and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)

            self.assertEqual(cold_dlg.ytdlp_ver_label.text(), "Active yt-dlp Version:  2026.99.99")
            self.assertEqual(cold_dlg.ffmpeg_ver_label.text(), "Active FFmpeg:  7.99")
            cold_dlg.close()

    def test_main_window_progress_update_avoids_full_table_reads(self) -> None:
        win = MainWindow(self.repo, self.qm)
        task = self.qm.enqueue("https://example.com/item", title="Sample", auto_start=False)
        assert task.id is not None
        win._on_task_changed(task.id)
        win._update_status_summary()

        with patch.object(
            self.repo, "list_queue_tasks", side_effect=AssertionError("Unexpected list_queue_tasks")
        ), patch.object(
            self.repo, "list_history_tasks", side_effect=AssertionError("Unexpected list_history_tasks")
        ):
            self.repo.update_progress(task.id, status=TaskStatus.DOWNLOADING, progress=42.0, speed_bps=500000.0)
            win._on_task_changed(task.id)

            with patch.object(
                self.repo.db, "connect", side_effect=AssertionError("Unexpected SQLite open during status summary")
            ):
                win._update_status_summary()

        self.assertEqual(win.tab_switcher.tab_text(0), "Queue  1")
        win.close()

    def test_input_tokens_gradient_hover_and_pie_progress(self) -> None:
        from downloader.core.models import DownloadOptions, DownloadTask
        from downloader.ui.animations import install_button_hover_animation
        from downloader.ui.qt import QColor, QPushButton
        from downloader.ui.queue_view import TaskCardWidget
        from downloader.ui.theme import compile_stylesheet, get_theme_tokens
        from downloader.ui.widgets import PieProgressWidget

        # 1. Dedicated input tokens decoupled from bg_surface in both modes
        for mode in ("dark", "light"):
            tokens = get_theme_tokens(mode)
            self.assertNotEqual(tokens.bg_input, tokens.bg_surface)
            qss = compile_stylesheet(mode)
            self.assertNotIn("{BG_INPUT}", qss)
            self.assertNotIn("{BORDER_INPUT}", qss)
            self.assertIn(tokens.bg_input, qss)
            self.assertIn(tokens.border_input, qss)
            # TaskCard hover uses top-to-bottom linear gradient instead of accent border highlight
            self.assertIn(
                f"qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {tokens.bg_surface}, stop:1 {tokens.bg_elevated})",
                qss,
            )

        # 2. Pill hover animator renders top-to-bottom gradient with border: none and ~2px grow
        btn = QPushButton("Pause")
        btn.setObjectName("GhostButton")
        anim = install_button_hover_animation(btn, "dark")
        self.assertIn("border: none;", btn.styleSheet())
        self.assertIn("margin: 2px;", btn.styleSheet())
        self.assertNotIn("qlineargradient", btn.styleSheet())
        anim.set_hover_progress(1.0)
        self.assertIn("qlineargradient(x1:0, y1:0, x2:0, y2:1,", btn.styleSheet())
        self.assertIn("border: none;", btn.styleSheet())
        self.assertIn("margin: 0px;", btn.styleSheet())
        self.assertIn("padding: 7px 14px;", btn.styleSheet())

        # 3. Circular donut PieProgressWidget + percentage label on TaskCardWidget
        task = DownloadTask(
            id=99,
            url="https://example.com/pie-test",
            title="Pie Progress Sample",
            status=TaskStatus.DOWNLOADING,
            progress=45.0,
            options=DownloadOptions(),
        )
        card = TaskCardWidget(task, theme_mode="dark")
        self.assertIsInstance(card.progress_bar, PieProgressWidget)
        self.assertIs(card.progress_pie, card.progress_bar)
        self.assertEqual(card.progress_pie.target_value(), 45)
        self.assertEqual(card.progress_pct_label.text(), "45%")
        self.assertEqual(card.progress_pie.tone(), "normal")
        self.assertEqual(
            card.progress_pie._fill_color().name(),
            QColor(get_theme_tokens("dark").accent_primary).name(),
        )

        # Tone & theme switching updates donut fill colors; Paused hides redundant left status text
        task.status = TaskStatus.PAUSED
        card.update_from_task(task)
        self.assertEqual(card.progress_pie.tone(), "paused")
        self.assertTrue(card.stats_label.isHidden())
        self.assertFalse(card.progress_pie.isHidden())
        self.assertFalse(card.progress_pct_label.isHidden())
        self.assertEqual(
            card.progress_pie._fill_color().name(),
            QColor(get_theme_tokens("dark").progress_paused).name(),
        )

        card.refresh_theme_icons("light")
        self.assertEqual(
            card.progress_pie._fill_color().name(),
            QColor(get_theme_tokens("light").progress_paused).name(),
        )

        task.status = TaskStatus.POST_PROCESSING
        card.update_from_task(task)
        self.assertEqual(
            card.progress_pie._fill_color().name(),
            QColor(get_theme_tokens("light").progress_processing).name(),
        )

        task.status = TaskStatus.FAILED
        card.update_from_task(task)
        self.assertFalse(card.stats_label.isHidden())
        self.assertEqual(
            card.progress_pie._fill_color().name(),
            QColor(get_theme_tokens("light").progress_failed).name(),
        )

        # Canceled hides both donut, percentage label, and redundant left status text
        task.status = TaskStatus.CANCELED
        card.update_from_task(task)
        self.assertTrue(card.progress_pie.isHidden())
        self.assertTrue(card.progress_pct_label.isHidden())
        self.assertTrue(card.stats_label.isHidden())

        # Layout alignment: StatusBadge -> Donut -> Percentage -> Pause, all vertically centered
        task.status = TaskStatus.DOWNLOADING
        card.update_from_task(task)
        card.resize(680, 84)
        card.show()
        self.app.processEvents()
        self.assertFalse(card.stats_label.isHidden())
        self.assertIn("45%", card.stats_label.text())
        self.assertLess(card.status_badge.x(), card.progress_pie.x())
        self.assertLess(card.progress_pie.x(), card.progress_pct_label.x())
        self.assertLess(card.progress_pct_label.x(), card.btn_pause.x())
        self.assertLessEqual(
            abs(card.status_badge.geometry().center().y() - card.btn_pause.geometry().center().y()),
            2,
        )
        self.assertLessEqual(
            abs(card.progress_pie.geometry().center().y() - card.btn_pause.geometry().center().y()),
            2,
        )
        self.assertLessEqual(
            abs(card.progress_pct_label.geometry().center().y() - card.btn_pause.geometry().center().y()),
            2,
        )
        card.close()

    def test_history_platform_filter_pill_and_combined_search(self) -> None:
        from downloader.core.audio_platforms import platform_filter_key
        from downloader.ui.glyphs import render_brand_logo_pixmap

        self.assertEqual(platform_filter_key("https://www.youtube.com/watch?v=abc"), "youtube")
        self.assertEqual(platform_filter_key("https://open.spotify.com/track/123"), "spotify")
        self.assertEqual(platform_filter_key("https://soundcloud.com/artist/track"), "soundcloud")
        self.assertEqual(platform_filter_key("https://vimeo.com/12345"), "other")

        # Monochrome vs colored brand logos render distinct non-null pixmaps
        for platform in ("youtube", "spotify", "soundcloud"):
            colored = render_brand_logo_pixmap(platform, 15)
            mono = render_brand_logo_pixmap(platform, 15, monochrome_color="#8f8b99")
            self.assertFalse(colored.isNull())
            self.assertFalse(mono.isNull())
            self.assertNotEqual(colored.toImage(), mono.toImage())

        t_yt1 = self.repo.add_task(
            DownloadTask(
                id=None,
                url="https://www.youtube.com/watch?v=1",
                title="Lo-fi Beats",
                status=TaskStatus.COMPLETED,
            )
        )
        t_yt2 = self.repo.add_task(
            DownloadTask(
                id=None,
                url="https://youtu.be/2",
                title="Python Tutorial",
                status=TaskStatus.COMPLETED,
            )
        )
        t_sp = self.repo.add_task(
            DownloadTask(
                id=None,
                url="https://open.spotify.com/track/xyz",
                title="Lo-fi Chill",
                status=TaskStatus.COMPLETED,
            )
        )
        t_sc = self.repo.add_task(
            DownloadTask(
                id=None,
                url="https://soundcloud.com/dj/mix",
                title="Night Mix",
                status=TaskStatus.COMPLETED,
            )
        )
        t_other = self.repo.add_task(
            DownloadTask(
                id=None,
                url="https://vimeo.com/999",
                title="Indie Short",
                status=TaskStatus.COMPLETED,
            )
        )

        win = MainWindow(self.repo, self.qm)
        pill = win.history_platform_filter
        bar = win.history_filter_bar

        # Starts on Queue tab: child filter bar is hidden & collapsed, slimmer than parent
        self.assertEqual(pill.option_keys(), ["all", "youtube", "spotify", "soundcloud", "other"])
        self.assertEqual(pill.current_key(), "all")
        self.assertLess(pill.height(), win.tab_switcher.height())
        self.assertFalse(bar.is_expanded())
        self.assertTrue(bar.isHidden())

        # Counts match completed history tasks
        self.assertEqual(pill.count_for("all"), 5)
        self.assertEqual(pill.count_for("youtube"), 2)
        self.assertEqual(pill.count_for("spotify"), 1)
        self.assertEqual(pill.count_for("soundcloud"), 1)
        self.assertEqual(pill.count_for("other"), 1)

        # Open History tab -> child filter bar expands & becomes visible
        win.tab_switcher.set_current_index(1, animate=False)
        self.app.processEvents()
        self.assertTrue(bar.is_expanded())
        self.assertFalse(bar.isHidden())

        def visible_ids() -> set[int]:
            return {
                tid
                for tid, card in win.history_view._cards.items()
                if not card.isHidden()
            }

        self.assertEqual(visible_ids(), {t_yt1.id, t_yt2.id, t_sp.id, t_sc.id, t_other.id})

        # Filter by YouTube
        pill.set_current_key("youtube", animate=False)
        self.assertEqual(visible_ids(), {t_yt1.id, t_yt2.id})

        # Combine with History search ("lo-fi")
        win.history_search.setText("lo-fi")
        self.assertEqual(visible_ids(), {t_yt1.id})

        # Switch to Spotify with same search text -> matches Spotify Lo-fi track
        pill.set_current_key("spotify", animate=False)
        self.assertEqual(visible_ids(), {t_sp.id})

        # Clear search -> SoundCloud and Other filters work cleanly
        win.history_search.setText("")
        pill.set_current_key("soundcloud", animate=False)
        self.assertEqual(visible_ids(), {t_sc.id})
        pill.set_current_key("other", animate=False)
        self.assertEqual(visible_ids(), {t_other.id})

        # Switching Queue -> History remembers selected platform filter during the session
        win.tab_switcher.set_current_index(0, animate=False)
        self.app.processEvents()
        self.assertFalse(bar.is_expanded())
        self.assertTrue(bar.isHidden())

        win.tab_switcher.set_current_index(1, animate=False)
        self.app.processEvents()
        self.assertTrue(bar.is_expanded())
        self.assertEqual(pill.current_key(), "other")
        self.assertEqual(visible_ids(), {t_other.id})

        # Paint sanity check in both dark and light themes
        self.assertFalse(pill.grab().isNull())
        win._switch_theme_smoothly("light")
        self.app.processEvents()
        self.assertFalse(pill.grab().isNull())

        win.close()

    def test_quality_popover_slider_media_capping_and_audio_lock(self) -> None:
        from downloader.core.models import FormatOption, MediaInfo
        from downloader.core.ytdlp_client import build_download_args
        from downloader.ui.quality_picker import (
            QualityPickerButton,
            supported_audio_ticks,
            supported_video_ticks,
        )

        # 1. Media capping: a 1080p video with max 192k audio must trim higher ticks
        info_1080 = MediaInfo(
            url="https://www.youtube.com/watch?v=cap1080",
            title="1080p Clip",
            formats=[
                FormatOption(format_id="135", ext="mp4", height=480, vcodec="avc1", acodec="none"),
                FormatOption(format_id="137", ext="mp4", height=1080, vcodec="avc1", acodec="none"),
                FormatOption(format_id="140", ext="m4a", vcodec="none", acodec="mp4a", tbr=128.0),
                FormatOption(format_id="251", ext="webm", vcodec="none", acodec="opus", tbr=185.0),
            ],
        )
        self.assertEqual([t[0] for t in supported_video_ticks(info_1080)], ["360p", "480p", "720p", "1080p"])
        self.assertEqual([t[0] for t in supported_audio_ticks(info_1080)], ["128k", "192k"])

        # 2. Picker button + popover across MainWindow, AddDownloadDialog, and SettingsDialog
        win = MainWindow(self.repo, self.qm)
        picker = win.quick_preset_combo
        self.assertIsInstance(picker, QualityPickerButton)
        pop = picker.popover

        # Default unrestricted video ladder has 6 ticks (360p..4K)
        self.assertEqual([t[0] for t in pop.slider.ticks()], ["360p", "480p", "720p", "1080p", "1440p", "2160p"])
        self.assertTrue(pop.mode_switcher.is_tab_enabled(0))

        # Apply 1080p media constraints -> reduces slider to 4 ticks and clamps from 4K to 1080p
        picker.set_media_constraints(url=info_1080.url, media_info=info_1080, emit=False)
        self.assertEqual([t[0] for t in pop.slider.ticks()], ["360p", "480p", "720p", "1080p"])
        self.assertEqual(picker.currentData(), "1080p")
        self.assertEqual(pop.value_label.text(), "1080p")

        # Switch to Audio -> shows MP3/M4A switcher and trims audio ticks to 128k, 192k
        pop.mode_switcher.set_current_index(1, animate=False)
        self.assertFalse(pop.audio_fmt_switcher.isHidden())
        self.assertEqual([t[0] for t in pop.slider.ticks()], ["128k", "192k"])
        self.assertEqual(picker.currentData(), "audio_mp3_192k")

        # Switch audio format to M4A and lower bitrate to 128k
        pop.audio_fmt_switcher.set_current_index(1, animate=False)
        pop.slider.set_current_index(0, animate=False, emit=True)
        self.assertEqual(picker.currentData(), "audio_m4a_128k")
        self.assertEqual(pop.value_label.text(), "128 kbps")

        # Spotify URL -> Video tab is greyed out/disabled and locked to Audio
        picker.set_media_constraints(url="https://open.spotify.com/track/abc123", media_info=None, emit=False)
        self.assertTrue(pop.is_video_disabled())
        self.assertFalse(pop.mode_switcher.is_tab_enabled(0))
        pop.mode_switcher.set_current_index(0, animate=False)
        self.assertEqual(pop.mode_switcher.current_index(), 1)

        # yt-dlp args honor 360p and explicit audio bitrates
        task_360 = DownloadTask(
            id=1,
            url="https://www.youtube.com/watch?v=a",
            options=DownloadOptions(quality_preset="360p"),
        )
        args_360 = build_download_args(task_360)
        self.assertTrue(any("height<=360" in a for a in args_360))

        task_audio = DownloadTask(
            id=2,
            url="https://www.youtube.com/watch?v=b",
            options=DownloadOptions(quality_preset="audio_m4a_192k", audio_only=True, audio_ext="m4a"),
        )
        args_audio = build_download_args(task_audio)
        self.assertIn("m4a", args_audio)
        self.assertIn("192K", args_audio)
        self.assertIn("192k", task_audio.options.summary_badge(task_audio.url))

        # AddDownloadDialog and SettingsDialog also use QualityPickerButton
        add_dlg = AddDownloadDialog(
            "https://open.spotify.com/track/abc123",
            self.repo.get_settings(),
            fetch_metadata=False,
        )
        self.assertIsInstance(add_dlg.preset_combo, QualityPickerButton)
        self.assertTrue(add_dlg.preset_combo.popover.is_video_disabled())
        add_dlg.close()

        settings_dlg = SettingsDialog(self.repo.get_settings())
        self.assertIsInstance(settings_dlg.quality_combo, QualityPickerButton)
        settings_dlg.quality_combo.set_preset("720p", emit=False)
        self.assertEqual(settings_dlg.build_settings().default_quality_preset, "720p")
        settings_dlg.close()

        # Paint sanity check in dark and light themes
        self.assertFalse(pop.grab().isNull())
        win._switch_theme_smoothly("light")
        self.app.processEvents()
        self.assertFalse(pop.grab().isNull())
        win.close()


if __name__ == "__main__":
    unittest.main()
