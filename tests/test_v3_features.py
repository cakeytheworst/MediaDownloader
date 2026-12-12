"""Unit & headless UI tests for MediaDownloader v3.0 final polish features."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from downloader.config import APP_VERSION
from downloader.core.models import TaskStatus
from downloader.core.queue_manager import QueueManager
from downloader.db.repository import DownloadRepository
from downloader.ui.animations import (
    ButtonHoverAnimator,
    install_button_hover_animation,
    parse_css_color,
)
from downloader.ui.main_window import MainWindow
from downloader.ui.qt import QApplication, QColor, QEvent, QFrame, QMouseEvent, QPointF, QPushButton, Qt
from downloader.ui.theme import (
    compile_stylesheet,
    compute_pill_hover_color,
    compute_unhovered_pill_color,
    get_theme_tokens,
)
from downloader.ui.widgets import CustomTitleBar, SegmentedPillSwitcher, ThemeTransitionOverlay


class TestV3Features(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._prev_data_dir = os.environ.get("MEDIADOWNLOADER_DATA_DIR")
        os.environ["MEDIADOWNLOADER_DATA_DIR"] = self._tmpdir.name
        self.db_path = Path(self._tmpdir.name) / "v3_test.db"
        self.repo = DownloadRepository(self.db_path)
        self.qm = QueueManager(self.repo)

    def tearDown(self) -> None:
        self.qm.shutdown()
        if self._prev_data_dir is None:
            os.environ.pop("MEDIADOWNLOADER_DATA_DIR", None)
        else:
            os.environ["MEDIADOWNLOADER_DATA_DIR"] = self._prev_data_dir
        self._tmpdir.cleanup()

    def test_app_version_and_pill_lightness_delta(self) -> None:
        self.assertEqual(APP_VERSION, "4.0.0")

        for mode in ("dark", "light"):
            tokens = get_theme_tokens(mode)
            pairs = [
                (tokens.bg_button, tokens.bg_button_hover),
                (tokens.accent_primary, tokens.accent_hover),
                (tokens.accent_pill_bg, tokens.accent_pill_hover),
                (tokens.danger_pill_bg, tokens.danger_pill_hover),
            ]
            for unhovered_hex, hovered_hex in pairs:
                u_col = QColor(unhovered_hex)
                h_col = QColor(hovered_hex)
                self.assertEqual(u_col.alpha(), 255)
                self.assertEqual(h_col.alpha(), 255)
                self.assertNotEqual(unhovered_hex.lower(), hovered_hex.lower())

        # Roundtrip helper check
        dark_hover = compute_pill_hover_color("#3d3b3c", "dark")
        self.assertNotEqual(dark_hover, "#3d3b3c")
        self.assertAlmostEqual(
            QColor(compute_unhovered_pill_color(dark_hover, "dark")).lightnessF(),
            QColor("#3d3b3c").lightnessF(),
            delta=0.008,
        )

    def test_flicker_free_button_hover_animator(self) -> None:
        mode_box = {"mode": "dark"}
        for obj_name in ("PrimaryButton", "GhostButton", "GhostAccent", "GhostDanger", ""):
            btn = QPushButton("Action")
            if obj_name:
                btn.setObjectName(obj_name)
            animator = install_button_hover_animation(btn, lambda m=mode_box: m["mode"])
            self.assertIsInstance(animator, ButtonHoverAnimator)
            # Inline style with :hover and :pressed must exist at progress=0.0
            qss0 = btn.styleSheet()
            self.assertIn("background-color:", qss0)
            self.assertIn(":hover", qss0)
            self.assertIn(":pressed", qss0)

            # Hover to 1.0 and ensure mouse press does not reset progress or clear QSS
            animator.set_hover_progress(1.0)
            qss1 = btn.styleSheet()
            self.assertNotEqual(qss0, qss1)
            press_evt = QMouseEvent(
                QEvent.Type.MouseButtonPress,
                QPointF(5.0, 5.0),
                QPointF(5.0, 5.0),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            animator.eventFilter(btn, press_evt)
            self.assertAlmostEqual(animator.hover_progress(), 1.0)
            self.assertIn("background-color:", btn.styleSheet())

            # Switching theme refreshes inline QSS immediately
            mode_box["mode"] = "light"
            animator.refresh_theme()
            qss_light = btn.styleSheet()
            self.assertNotEqual(qss1, qss_light)

            # Reset back to dark for next button kind
            mode_box["mode"] = "dark"

    def test_download_box_wrapping_and_qss(self) -> None:
        dark_qss = compile_stylesheet("dark")
        light_qss = compile_stylesheet("light")
        dark_tokens = get_theme_tokens("dark")
        light_tokens = get_theme_tokens("light")
        self.assertIn("QFrame#DownloadBox", dark_qss)
        self.assertIn("border: 4px solid", dark_qss)
        self.assertIn("border-radius: 18px", dark_qss)
        self.assertIn(dark_tokens.bg_download_box, dark_qss)
        self.assertIn(light_tokens.bg_download_box, light_qss)
        self.assertEqual(dark_tokens.brand_text, "#c1b9b9")
        self.assertEqual(light_tokens.brand_text, "#0a0a0a")
        self.assertIn(light_tokens.brand_text, light_qss)

        win = MainWindow(self.repo, self.qm)
        self.assertIsInstance(win.download_box, QFrame)
        self.assertEqual(win.download_box.objectName(), "DownloadBox")
        for child in (
            win.url_input,
            win.btn_quick_dl,
            win.btn_paste,
            win.btn_import_batch,
            win.quick_preset_combo,
            win.btn_advanced_dl,
            win.btn_open_downloads,
        ):
            self.assertTrue(win.download_box.isAncestorOf(child))

        # Controls inside DownloadBox use box-matched corner radii; outside buttons stay pills
        self.assertIn("border-radius: 11px", win.btn_quick_dl.styleSheet())
        for inner_btn in (win.btn_paste, win.btn_import_batch, win.btn_advanced_dl, win.btn_open_downloads):
            self.assertIn("border-radius: 10px", inner_btn.styleSheet())
        self.assertIn("border-radius: 14px", win.btn_resume_all.styleSheet())

        # Custom title bar placement, centered brand, and right-aligned tool + window action buttons
        self.assertTrue(bool(win.windowFlags() & Qt.WindowType.FramelessWindowHint))
        self.assertIsInstance(win.title_bar, CustomTitleBar)
        self.assertIs(win.menuWidget(), win.title_bar)
        self.assertTrue(win.title_bar.isAncestorOf(win.brand_label))
        self.assertEqual(win.brand_label.text(), "MediaDownloader")
        self.assertEqual(win.btn_theme_toggle.text(), "")
        self.assertEqual(win.btn_settings.text(), "")
        self.assertEqual(win.btn_open_downloads.text(), "Downloads folder")
        self.assertIn("QFrame#TitleBar", dark_qss)
        self.assertIn(get_theme_tokens("dark").bg_titlebar, dark_qss)
        self.assertIn(get_theme_tokens("light").bg_titlebar, light_qss)

        win.show()
        self.app.processEvents()
        win._position_overlays()
        # Brand centered horizontally inside title bar
        bar_center_x = win.title_bar.width() // 2
        brand_center_x = win.brand_label.geometry().center().x()
        self.assertLessEqual(abs(brand_center_x - bar_center_x), 2)
        # Tool buttons appear just before window action buttons (theme -> settings -> min -> max -> close)
        ordered_x = [
            win.btn_theme_toggle.x(),
            win.btn_settings.x(),
            win.title_bar.btn_minimize.x(),
            win.title_bar.btn_maximize.x(),
            win.title_bar.btn_close.x(),
        ]
        self.assertEqual(ordered_x, sorted(ordered_x))
        self.assertEqual(len(set(ordered_x)), len(ordered_x))
        # Downloads folder sits next to More options inside DownloadBox
        self.assertGreater(win.btn_open_downloads.x(), win.btn_advanced_dl.x())
        # Embedded link preview sits inside DownloadBox below the URL bar
        self.assertTrue(win.download_box.isAncestorOf(win.link_preview))
        win.link_preview.show_loading("https://example.com/v", theme_mode="dark")
        self.app.processEvents()
        url_global_bottom = win.url_input.mapTo(win.centralWidget(), win.url_input.rect().bottomLeft()).y()
        preview_global_top = win.link_preview.mapTo(win.centralWidget(), win.link_preview.rect().topLeft()).y()
        self.assertGreaterEqual(preview_global_top, url_global_bottom)
        win.close()

    def test_segmented_pill_switcher_and_sync(self) -> None:
        switcher = SegmentedPillSwitcher(["Queue", "History"], theme_mode="dark")
        self.assertEqual(switcher.current_index(), 0)
        self.assertAlmostEqual(switcher.slide_progress(), 0.0)
        switcher.set_current_index(1, animate=False)
        self.assertEqual(switcher.current_index(), 1)
        self.assertAlmostEqual(switcher.slide_progress(), 1.0)
        switcher.set_tab_text(0, "Queue  3")
        self.assertEqual(switcher.tab_text(0), "Queue  3")

        win = MainWindow(self.repo, self.qm)
        self.assertTrue(win.tabs.tabBar().isHidden())
        self.assertEqual(win.tab_switcher.current_index(), 0)

        # Clicking / changing via tab_switcher switches MainWindow.tabs
        win.tab_switcher.set_current_index(1, animate=False)
        self.assertEqual(win.tabs.currentWidget(), win.history_view)

        # Switching MainWindow.tabs programmatically updates tab_switcher
        win.tabs.setCurrentWidget(win.queue_view)
        self.assertEqual(win.tab_switcher.current_index(), 0)

        # Adding tasks updates tab_switcher counts too
        t1 = self.qm.enqueue("https://example.com/v1", title="Sample", auto_start=False)
        assert t1.id is not None
        win.refresh_all_views()
        self.assertEqual(win.tab_switcher.tab_text(0), "Queue  1")
        self.repo.update_progress(t1.id, status=TaskStatus.COMPLETED, progress=100.0)
        win._on_task_changed(t1.id)
        self.assertEqual(win.tab_switcher.tab_text(1), "History  1")
        win.close()

    def test_smooth_theme_transition_overlay(self) -> None:
        win = MainWindow(self.repo, self.qm)
        self.assertIsInstance(win.theme_overlay, ThemeTransitionOverlay)
        win.show()
        self.app.processEvents()

        self.assertEqual(win._theme_mode, "dark")
        win._on_toggle_theme()
        self.assertEqual(win._theme_mode, "light")
        self.assertTrue(win.theme_overlay.is_transitioning())
        self.assertGreater(win.theme_overlay.opacity(), 0.0)
        self.assertTrue(win.theme_overlay.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))

        # Wait for the 260ms fade-out transition to finish cleanly
        import time

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and win.theme_overlay.is_transitioning():
            self.app.processEvents()
            time.sleep(0.02)

        self.assertFalse(win.theme_overlay.is_transitioning())
        self.assertTrue(win.theme_overlay.isHidden())
        self.assertAlmostEqual(win.theme_overlay.opacity(), 0.0)

        # Verify button hover animators updated their inline QSS to the new theme
        btn_style = win.btn_quick_dl.styleSheet()
        self.assertIn("background-color:", btn_style)
        # Light mode primary color is #e05a47 -> (224, 90, 71)
        expected_rgb = parse_css_color(get_theme_tokens("light").accent_primary)
        self.assertIn(f"rgba({expected_rgb.red()}, {expected_rgb.green()}, {expected_rgb.blue()}", btn_style)
        win.close()


if __name__ == "__main__":
    unittest.main()
