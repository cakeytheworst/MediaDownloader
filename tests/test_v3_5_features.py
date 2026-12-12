"""Unit & headless UI tests for MediaDownloader v3.5 in-window modal popups."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from downloader.config import APP_VERSION
from downloader.core.models import MediaInfo, PlaylistEntry
from downloader.core.queue_manager import QueueManager
from downloader.db.repository import DownloadRepository
from downloader.ui.add_dialog import AddDownloadDialog
from downloader.ui.main_window import MainWindow
from downloader.ui.qt import (
    QApplication,
    QEvent,
    QGroupBox,
    QMouseEvent,
    QPointF,
    QSpinBox,
    QVariantAnimation,
    Qt,
    QtGui,
)
from downloader.ui.settings_dialog import SettingsDialog
from downloader.ui.theme import compile_stylesheet
from downloader.ui.widgets import InWindowModalOverlay


class TestV35Features(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._prev_data_dir = os.environ.get("MEDIADOWNLOADER_DATA_DIR")
        os.environ["MEDIADOWNLOADER_DATA_DIR"] = self._tmpdir.name
        self.db_path = Path(self._tmpdir.name) / "v3_5_test.db"
        self.repo = DownloadRepository(self.db_path)
        self.qm = QueueManager(self.repo)

    def tearDown(self) -> None:
        self.qm.shutdown()
        if self._prev_data_dir is None:
            os.environ.pop("MEDIADOWNLOADER_DATA_DIR", None)
        else:
            os.environ["MEDIADOWNLOADER_DATA_DIR"] = self._prev_data_dir
        self._tmpdir.cleanup()

    def _pump_animations(self, win: MainWindow, timeout_s: float = 1.5) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            self.app.processEvents()
            modal_running = win.modal_overlay._anim.state() == QVariantAnimation.State.Running
            theme_running = win.theme_overlay.is_transitioning()
            if not modal_running and not theme_running:
                break
            time.sleep(0.015)
        self.app.processEvents()

    def test_qss_contains_modal_rules_and_version_is_3_5(self) -> None:
        self.assertEqual(APP_VERSION, "4.0.0")
        for mode in ("dark", "light"):
            qss = compile_stylesheet(mode)
            self.assertIn("QFrame#ModalCard", qss)
            self.assertIn("QScrollArea#ModalScrollArea", qss)
            self.assertIn("QWidget#ModalScrollContent", qss)
            self.assertIn("QSpinBox::up-button, QSpinBox::down-button", qss)

    def test_settings_opens_in_main_window_70pct_width_and_darkened_backdrop(self) -> None:
        win = MainWindow(self.repo, self.qm)
        self.assertIsInstance(win.modal_overlay, InWindowModalOverlay)
        win.show()
        self.app.processEvents()

        dlg = win._on_open_settings()
        self.assertIsInstance(dlg, SettingsDialog)
        self._pump_animations(win)

        # Embedded inside main window (not a separate OS window)
        self.assertTrue(win.modal_overlay.is_open())
        self.assertFalse(dlg.isWindow())
        self.assertTrue(win.centralWidget().isAncestorOf(dlg))
        self.assertGreaterEqual(win.modal_overlay.backdrop_opacity(), 0.50)

        # Existing sections kept intact inside scrollable body; Cancel/Save pinned outside scroll area
        titles = [gb.title() for gb in dlg.scroll_content.findChildren(QGroupBox)]
        self.assertEqual(titles, ["GENERAL", "EXTRAS", "ENGINE"])
        self.assertFalse(dlg.content_scroll.isAncestorOf(dlg.btn_cancel))
        self.assertFalse(dlg.content_scroll.isAncestorOf(dlg.btn_save))
        self.assertEqual(dlg.concurrent_spin.buttonSymbols(), QSpinBox.ButtonSymbols.NoButtons)

        # Centered at ~70% width across resizes
        for width, height in ((920, 660), (700, 480), (1120, 780)):
            win.resize(width, height)
            self.app.processEvents()
            overlay_rect = win.modal_overlay.rect()
            card_rect = win.modal_overlay.card_rect()
            self.assertAlmostEqual(card_rect.width() / overlay_rect.width(), 0.70, delta=0.01)
            self.assertLessEqual(
                card_rect.height(),
                int(round(overlay_rect.height() * win.modal_overlay.MAX_HEIGHT_RATIO)) + 2,
            )
            if (width, height) == (1120, 780):
                self.assertGreaterEqual(
                    card_rect.height(), dlg.preferred_content_height(card_rect.width()) - 2
                )
            self.assertLessEqual(abs(card_rect.center().x() - overlay_rect.center().x()), 1)
            self.assertLessEqual(abs(card_rect.center().y() - overlay_rect.center().y()), 1)

        win.modal_overlay.close_panel(animate=False)
        win.close()

    def test_more_options_opens_in_main_window_and_enqueues_on_accept(self) -> None:
        win = MainWindow(self.repo, self.qm)
        win.show()
        self.app.processEvents()

        test_url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        win.url_input.setText(test_url)
        dlg = win._on_advanced_download(fetch_metadata=False)
        assert dlg is not None
        self.assertIsInstance(dlg, AddDownloadDialog)
        self._pump_animations(win)

        self.assertTrue(win.modal_overlay.is_open())
        self.assertFalse(dlg.isWindow())
        self.assertTrue(win.centralWidget().isAncestorOf(dlg))
        self.assertGreaterEqual(win.modal_overlay.backdrop_opacity(), 0.50)
        self.assertAlmostEqual(win.modal_overlay.width_ratio(), 0.70, delta=0.01)
        default_card_rect = win.modal_overlay.card_rect()
        self.assertGreaterEqual(
            default_card_rect.height(),
            dlg.preferred_content_height(default_card_rect.width()) - 2,
        )

        # Existing interior groups preserved; Cancel / Add to queue pinned below scroll area
        titles = [gb.title() for gb in dlg.scroll_content.findChildren(QGroupBox)]
        self.assertEqual(titles, ["MEDIA", "FORMAT", "EXTRAS", "PLAYLIST", "SAVE TO"])
        self.assertFalse(dlg.content_scroll.isAncestorOf(dlg.btn_cancel))
        self.assertFalse(dlg.content_scroll.isAncestorOf(dlg.btn_add))

        # Playlist metadata expansion re-centers and respects max height
        pl_info = MediaInfo(
            url=test_url,
            title="Test Playlist",
            uploader="Test Channel",
            is_playlist=True,
            entries=[
                PlaylistEntry(index=1, id="a", title="Item 1", url="https://youtube.com/watch?v=a", duration=60.0),
                PlaylistEntry(index=2, id="b", title="Item 2", url="https://youtube.com/watch?v=b", duration=90.0),
            ],
        )
        dlg._on_metadata_ready(pl_info)
        self.app.processEvents()
        self.assertTrue(dlg.playlist_group.isVisible())
        self.assertLessEqual(
            win.modal_overlay.card_rect().height(),
            int(round(win.modal_overlay.height() * win.modal_overlay.MAX_HEIGHT_RATIO)) + 2,
        )

        # Deselect item 2, accept via button click, and verify queue + clean dismissal
        item2 = dlg.playlist_list.item(1)
        assert item2 is not None
        item2.setCheckState(Qt.CheckState.Unchecked)
        self.qm.schedule = lambda: None  # type: ignore[method-assign]
        dlg.btn_add.click()
        self._pump_animations(win)

        self.assertTrue(win.modal_overlay.isHidden())
        self.assertAlmostEqual(win.modal_overlay.backdrop_opacity(), 0.0)
        self.assertEqual(win.url_input.text(), "")
        queued = self.repo.list_queue_tasks()
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0].url, "https://youtube.com/watch?v=a")
        win.close()

    def test_backdrop_click_and_escape_dismiss_modal(self) -> None:
        win = MainWindow(self.repo, self.qm)
        win.show()
        self.app.processEvents()

        # 1. Backdrop click outside the centered card dismisses Settings without saving
        dlg = win._on_open_settings()
        self._pump_animations(win)
        dlg.concurrent_spin.setValue(7)

        outside_pt = QPointF(4.0, 4.0)
        self.assertFalse(win.modal_overlay.card_rect().contains(outside_pt.toPoint()))
        click_evt = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            outside_pt,
            outside_pt,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        win.modal_overlay.mousePressEvent(click_evt)
        self._pump_animations(win)

        self.assertTrue(win.modal_overlay.isHidden())
        self.assertAlmostEqual(win.modal_overlay.backdrop_opacity(), 0.0)
        self.assertNotEqual(self.repo.get_settings().max_concurrent_downloads, 7)

        # 2. Esc key dismisses More options without enqueueing
        win.url_input.setText("https://example.com/video")
        adv_dlg = win._on_advanced_download(fetch_metadata=False)
        assert adv_dlg is not None
        self._pump_animations(win)

        esc_evt = QtGui.QKeyEvent(
            QEvent.Type.KeyPress,
            Qt.Key.Key_Escape,
            Qt.KeyboardModifier.NoModifier,
        )
        adv_dlg.keyPressEvent(esc_evt)
        self._pump_animations(win)

        self.assertTrue(win.modal_overlay.isHidden())
        self.assertAlmostEqual(win.modal_overlay.backdrop_opacity(), 0.0)
        self.assertEqual(self.repo.list_queue_tasks(), [])
        win.close()

    def test_settings_save_persists_changes_and_switches_theme(self) -> None:
        win = MainWindow(self.repo, self.qm)
        win.show()
        self.app.processEvents()

        dlg = win._on_open_settings()
        self._pump_animations(win)

        dlg.concurrent_spin.setValue(5)
        dlg.theme_combo.setCurrentIndex(dlg.theme_combo.findData("light"))
        dlg.btn_save.click()
        self._pump_animations(win)

        saved = self.repo.get_settings()
        self.assertEqual(saved.max_concurrent_downloads, 5)
        self.assertEqual(saved.theme_mode, "light")
        self.assertEqual(win._theme_mode, "light")
        self.assertTrue(win.modal_overlay.isHidden())
        self.assertAlmostEqual(win.modal_overlay.backdrop_opacity(), 0.0)
        win.close()


if __name__ == "__main__":
    unittest.main()
