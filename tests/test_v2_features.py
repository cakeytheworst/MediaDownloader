"""Unit & headless UI tests for MediaDownloader v2.0 features."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from downloader.core.batch_import import parse_urls_from_file, parse_urls_from_text
from downloader.core.models import DownloadOptions, DownloadTask, TaskStatus
from downloader.core.queue_manager import QueueManager
from downloader.core.thumbnail_cache import ThumbnailCache, render_placeholder, round_pixmap
from downloader.db.repository import DownloadRepository
from downloader.ui.add_dialog import AddDownloadDialog
from downloader.ui.animations import SmoothProgressBar
from downloader.ui.glyphs import glyph_icon, render_glyph_pixmap
from downloader.ui.main_window import MainWindow
from downloader.ui.qt import QApplication, QPixmap
from downloader.ui.theme import (
    apply_theme,
    compile_stylesheet,
    get_theme_tokens,
    load_custom_fonts,
)


class TestV2Features(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._prev_data_dir = os.environ.get("MEDIADOWNLOADER_DATA_DIR")
        os.environ["MEDIADOWNLOADER_DATA_DIR"] = self._tmpdir.name
        self.db_path = Path(self._tmpdir.name) / "v2_test.db"
        self.repo = DownloadRepository(self.db_path)
        self.qm = QueueManager(self.repo)

    def tearDown(self) -> None:
        self.qm.shutdown()
        if self._prev_data_dir is None:
            os.environ.pop("MEDIADOWNLOADER_DATA_DIR", None)
        else:
            os.environ["MEDIADOWNLOADER_DATA_DIR"] = self._prev_data_dir
        self._tmpdir.cleanup()

    def test_batch_import_text_and_files(self) -> None:
        raw = """
        # Comment line
        https://youtube.com/watch?v=1
        https://youtube.com/watch?v=2 # trailing note
        not-a-url
        https://youtube.com/watch?v=1
        http://example.com/media.mp4
        """
        urls = parse_urls_from_text(raw)
        self.assertEqual(
            urls,
            [
                "https://youtube.com/watch?v=1",
                "https://youtube.com/watch?v=2",
                "http://example.com/media.mp4",
            ],
        )

        txt_file = Path(self._tmpdir.name) / "links.txt"
        txt_file.write_text(raw, encoding="utf-8")
        self.assertEqual(parse_urls_from_file(txt_file), urls)

        csv_file = Path(self._tmpdir.name) / "links.csv"
        csv_file.write_text(
            "title,url\nVideo A,https://vimeo.com/111\nVideo B,https://vimeo.com/222\nDup,https://vimeo.com/111\n",
            encoding="utf-8",
        )
        self.assertEqual(
            parse_urls_from_file(csv_file),
            ["https://vimeo.com/111", "https://vimeo.com/222"],
        )

    def test_theme_compilation_and_montserrat_font(self) -> None:
        family = load_custom_fonts()
        self.assertEqual(family, "Montserrat")

        dark_tokens = get_theme_tokens("dark")
        light_tokens = get_theme_tokens("light")
        self.assertEqual(dark_tokens.bg_main, "#000000")
        self.assertEqual(light_tokens.bg_main, "#f7f7f7")
        self.assertEqual(light_tokens.bg_button, "#f5f5f5")
        self.assertEqual(light_tokens.accent_primary, "#d37373")
        self.assertEqual(dark_tokens.accent_primary, "#fdfdfe")
        self.assertEqual(dark_tokens.text_primary, "#f9fbf2")

        dark_qss = compile_stylesheet("dark")
        light_qss = compile_stylesheet("light")
        self.assertIn(dark_tokens.bg_main, dark_qss)
        self.assertIn(light_tokens.bg_main, light_qss)
        self.assertIn("Montserrat", dark_qss)
        self.assertIn("font-weight: 900", dark_qss)
        self.assertNotIn("{BG_MAIN}", dark_qss)
        self.assertNotIn("{CHEVRON_ICON}", light_qss)

        applied = apply_theme(self.app, "dark")
        self.assertEqual(applied.mode, "dark")

    def test_glyph_rendering(self) -> None:
        names = (
            "folder",
            "settings",
            "download",
            "paste",
            "import",
            "options",
            "play",
            "pause",
            "resume",
            "retry",
            "cancel",
            "remove",
            "trash",
            "search",
            "sun",
            "moon",
            "video",
            "audio",
            "check",
            "chevron_down",
            "globe",
        )
        for name in names:
            pix = render_glyph_pixmap(name, "#b497d6", 16)
            self.assertFalse(pix.isNull(), f"Glyph {name} rendered null pixmap")
            icon = glyph_icon(name, "#f9fbf2", 16)
            self.assertFalse(icon.isNull(), f"Glyph {name} rendered null icon")

    def test_thumbnail_cache_and_placeholder(self) -> None:
        ph_video = render_placeholder(is_audio=False, theme_mode="dark")
        ph_audio = render_placeholder(is_audio=True, theme_mode="light")
        self.assertEqual(ph_video.width(), 72)
        self.assertEqual(ph_video.height(), 42)
        self.assertFalse(ph_audio.isNull())

        src = QPixmap(160, 90)
        src.fill()
        rounded = round_pixmap(src, 72, 42, 6)
        self.assertEqual(rounded.width(), 72)
        self.assertEqual(rounded.height(), 42)

        cache = ThumbnailCache(Path(self._tmpdir.name) / "thumbs")
        self.assertIsNone(cache.get_or_fetch(""))

    def test_sponsorblock_badge_and_add_dialog(self) -> None:
        opts = DownloadOptions(quality_preset="1080p", sponsorblock_mode="remove")
        self.assertIn("SB", opts.summary_badge())

        settings = self.repo.get_settings()
        settings.sponsorblock_mode = "mark"
        dlg = AddDownloadDialog("https://youtube.com/watch?v=abc", settings)
        built = dlg.build_options()
        self.assertEqual(built.sponsorblock_mode, "mark")
        dlg.close()

    def test_main_window_theme_toggle_history_filter_and_smooth_progress(self) -> None:
        win = MainWindow(self.repo, self.qm)
        self.assertEqual(win.brand_label.font().family(), "Montserrat")
        self.assertEqual(win._theme_mode, "dark")

        # Toggle theme dark -> light
        win._on_toggle_theme()
        self.assertEqual(win._theme_mode, "light")
        self.assertEqual(self.repo.get_settings().theme_mode, "light")

        # Enqueue & complete two tasks to test history search filtering
        t1 = self.qm.enqueue("https://example.com/alpha", title="Python Tutorial", uploader="DevChannel", auto_start=False)
        t2 = self.qm.enqueue("https://example.com/beta", title="Jazz Piano Live", uploader="MusicHall", auto_start=False)
        assert t1.id is not None and t2.id is not None

        for tid in (t1.id, t2.id):
            self.repo.update_progress(tid, status=TaskStatus.COMPLETED, progress=100.0)
            win._on_task_changed(tid)

        self.assertEqual(len(win.history_view._cards), 2)
        win.history_search.setText("piano")
        self.assertTrue(win.history_view._cards[t2.id].isHidden() is False)
        self.assertTrue(win.history_view._cards[t1.id].isHidden())

        win.history_search.setText("nonexistent-xyz")
        self.assertFalse(win.history_view.empty_label.isHidden())

        # SmoothProgressBar updates synchronously when offscreen/hidden
        bar = SmoothProgressBar()
        bar.set_smooth_value(64.6)
        self.assertEqual(bar.value(), 65)
        self.assertEqual(bar.target_value(), 65)

        win.close()


if __name__ == "__main__":
    unittest.main()
